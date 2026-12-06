"""Core Background Scheduler, Deterministic Timers, Unified Routines and Autonomous Heartbeat Engine for CecioClaw."""

import asyncio
from dataclasses import asdict, dataclass, field
from datetime import datetime, time as dtime, timedelta
from enum import Enum
import json
import logging
import os
from pathlib import Path
import re
import tempfile
from typing import Any, Callable, Dict, List, Optional, Set, Union
import uuid
import yaml

from core.common import Paths, TaskTracker, ValidationError
from core.common.file_io import sync_atomic_write_json
from core.dispatcher.base_tool import ToolResult

logger = logging.getLogger("cecioclaw.scheduler")

ROUTINES_YAML_HEADER = """# ══════════════════════════════════════════════════════════════════════════════
# CecioClaw — Configurazione Routine Pianificate (routines.yaml)
# ══════════════════════════════════════════════════════════════════════════════
# Questo file definisce i task periodici schedulati tramite espressioni cron.
#
# GUIDA AI CAMPI PER CIASCUNA ROUTINE:
#   - id:                  Identificativo univoco testuale (es. controllo_bacheca)
#   - nome:                Nome descrittivo per visualizzazione e log
#   - quando:              Espressione cron standard a 5 campi (min ora giorno_mese mese giorno_settimana)
#   - ripeti:              true per esecuzione ricorrente, false per one-shot (auto-disabilitata dopo l'esecuzione)
#   - tipo:                Modalità di esecuzione:
#                            * "tool":     esegue direttamente un tool senza invocare l'LLM (deterministico)
#                            * "agentico": invoca l'LLM con un prompt strutturato e accesso a tutti i tool dell'agente
#                            * "ibrido":   esegue prima un tool deterministico e passa l'output all'LLM
#   - tool:                Nome del tool da eseguire (per tipo 'tool' o 'ibrido', es. read_file, finanza)
#   - tool_args:           Argomenti per il tool (dizionario o stringa)
#   - prompt:              Prompt testuale inviato all'agente (per tipo 'agentico' o 'ibrido')
#   - agente:              Agente assegnatario del task (es. default)
#   - canale:              Canale di notifica output: "cli", "telegram", o "auto" (ultimo canale attivo)
#   - ask_before_execute:  Se true, invia una richiesta di conferma interattiva prima di eseguire
#   - misfire_policy:      Comportamento se l'orario di esecuzione è stato superato durante il downtime:
#                            * "run_once": recupera eseguendo una volta all'avvio
#                            * "skip":     salta e aspetta la prossima scadenza
#                            * "catchup":  esegue tutti gli intervalli mancati
#   - session_policy:      "ephemeral" (crea sessione isolata temporanea) o "persistent" (continua sessione principale)
#   - enabled:             true per abilitare l'esecuzione automatica, false per disattivare
#   - last_run:            Timestamp ISO dell'ultima esecuzione completata (gestito dal sistema)
#   - next_run:            Timestamp ISO della prossima esecuzione pianificata (gestito dal sistema)
#   - status:              Stato attuale: "pending", "running", "completed", "failed", "waiting_approval"
# ══════════════════════════════════════════════════════════════════════════════

"""

HEARTBEAT_YAML_HEADER = """# ══════════════════════════════════════════════════════════════════════════════
# CecioClaw — Configurazione Heartbeat Autonomo Multi-Agente (heartbeat.yaml)
# ══════════════════════════════════════════════════════════════════════════════
# Questo file definisce il risveglio autonomo periodico di background degli agenti.
#
# GUIDA AI PARAMETRI GLOBALI:
#   - enabled:             Abilita o disabilita il ciclo di heartbeat globale (true / false)
#   - interval_minutes:    Intervallo di tempo tra cicli consecutivi (in minuti, es. 30)
#   - active_hours:        Finestra oraria consentita in formato "HH:MM-HH:MM" (es. "00:00-23:59" o "08:00-22:00")
#   - skip_on_overlap:     Se true, salta il ciclo se un'interazione utente o un altro heartbeat è ancora in corso
#   - silence_token:       Stringa sentinella (default: "HEARTBEAT_OK"). Se l'agente restituisce questo token,
#                          il messaggio è considerato vuoto e non viene inviato all'utente.
#   - default_channel:     Canale predefinito di emissione ("telegram", "cli", o "auto")
#
# GUIDA AI PARAMETRI PER AGENTE (agents):
#   - agente:              Nome dell'agente risvegliato (es. default)
#   - enabled:             Abilita o esclude questo agente specifico dal ciclo di heartbeat
#   - checklist:           Istruzioni e prompt operativo per guidare l'ispezione autonoma
#   - forced_tools:        Elenco di tool deterministici da eseguire prima della valutazione (opzionale)
#   - canale:              Canale di notifica specifico per questo agente (default: telegram)
# ══════════════════════════════════════════════════════════════════════════════

"""


# =============================================================================
# Cron & Time Calculation Utilities (Zero External Dependencies)
# =============================================================================

def parse_cron_field(field_str: str, min_val: int, max_val: int) -> Set[int]:
    """Parse a single cron field component into a set of matching integers."""
    result: Set[int] = set()
    for part in field_str.split(","):
        part = part.strip()
        if not part:
            continue
        if part == "*":
            result.update(range(min_val, max_val + 1))
        elif part.startswith("*/"):
            step = int(part[2:])
            result.update(range(min_val, max_val + 1, step))
        elif "-" in part:
            if "/" in part:
                range_part, step_part = part.split("/", 1)
                start, end = map(int, range_part.split("-"))
                step = int(step_part)
                result.update(range(start, end + 1, step))
            else:
                start, end = map(int, part.split("-"))
                result.update(range(start, end + 1))
        else:
            val = int(part)
            if min_val <= val <= max_val:
                result.add(val)
    return result


def parse_cron_dow(field_str: str) -> Set[int]:
    """
    Parse day-of-week field (0-7, where 0 and 7 are Sunday).
    Converts to Python weekday format (0=Monday, ..., 6=Sunday).
    """
    raw_set = parse_cron_field(field_str, 0, 7)
    python_dow: Set[int] = set()
    for d in raw_set:
        if d in (0, 7):
            python_dow.add(6)  # Sunday in Python is 6
        else:
            python_dow.add(d - 1)  # 1(Mon)->0, ..., 6(Sat)->5
    return python_dow


def compute_next_cron(cron_expr: str, base_dt: Optional[datetime] = None) -> datetime:
    """Compute the next timezone-aware datetime matching a standard 5-part cron expression."""
    now = base_dt or datetime.now().astimezone()

    parts = cron_expr.strip().split()
    if len(parts) != 5:
        raise ValidationError(f"Espressione cron non valida (attesi 5 campi): '{cron_expr}'", field="cron")

    m_allowed = parse_cron_field(parts[0], 0, 59)
    h_allowed = parse_cron_field(parts[1], 0, 23)
    dom_allowed = parse_cron_field(parts[2], 1, 31)
    month_allowed = parse_cron_field(parts[3], 1, 12)
    dow_allowed = parse_cron_dow(parts[4])

    # Start at current minute + 1, 0 seconds, 0 microseconds
    current = (now + timedelta(minutes=1)).replace(second=0, microsecond=0)

    # Search window up to 5 years
    max_steps = 5 * 366 * 24 * 60
    steps = 0
    while steps < max_steps:
        if current.month not in month_allowed:
            if current.month == 12:
                current = current.replace(year=current.year + 1, month=1, day=1, hour=0, minute=0)
            else:
                current = current.replace(month=current.month + 1, day=1, hour=0, minute=0)
            steps += 60
            continue

        is_dom_star = parts[2] == "*"
        is_dow_star = parts[4] == "*"

        dom_match = current.day in dom_allowed
        dow_match = current.weekday() in dow_allowed

        if not is_dom_star and not is_dow_star:
            day_match = dom_match or dow_match
        elif not is_dom_star:
            day_match = dom_match
        elif not is_dow_star:
            day_match = dow_match
        else:
            day_match = True

        if not day_match:
            current = (current + timedelta(days=1)).replace(hour=0, minute=0)
            steps += 60
            continue

        if current.hour not in h_allowed:
            current = (current + timedelta(hours=1)).replace(minute=0)
            steps += 60
            continue

        if current.minute in m_allowed:
            return current

        current += timedelta(minutes=1)
        steps += 1

    raise ValidationError(f"Impossibile calcolare una data futura per cron: '{cron_expr}'", field="cron")


def compute_next_run(quando: str, ripeti: bool = False, base_dt: Optional[datetime] = None) -> datetime:
    """
    Calculate next execution datetime for both One-Shot and Periodic schedules.
    Supports:
      - Relative intervals with 'ogni ': 'ogni 30m', 'ogni 2h', 'ogni 1d'
      - Standard 5-field cron: '0 8 * * *', '*/15 * * * *', '30 9 * * 1-5'
      - Absolute / relative times supported by BackgroundScheduler.parse_time
    """
    current = base_dt or datetime.now().astimezone()
    raw = quando.strip()

    # 1. Interval with 'ogni ' prefix
    if raw.lower().startswith("ogni "):
        interval_str = raw[5:].strip()
        return BackgroundScheduler.parse_time(f"in {interval_str}", now=current)

    # 2. Standard 5-field cron
    parts = raw.split()
    if len(parts) == 5 and all(re.match(r'^[\d*,\-\/]+$', p) for p in parts):
        return compute_next_cron(raw, base_dt=current)

    # 3. Standard relative or absolute time
    target_dt = BackgroundScheduler.parse_time(raw, now=current)
    if ripeti and target_dt <= current:
        target_dt += timedelta(days=1)
    return target_dt


def is_within_active_hours(dt: datetime, active_hours: Optional[str]) -> bool:
    """Check if the given datetime falls within the configured active_hours window (HH:MM-HH:MM)."""
    if not active_hours or active_hours.strip().lower() in ("", "00:00-23:59", "null", "none"):
        return True
    try:
        parts = active_hours.strip().split("-")
        if len(parts) != 2:
            return True
        sh, sm = map(int, parts[0].split(":"))
        eh, em = map(int, parts[1].split(":"))
        current_time = dt.time()
        start_t = dtime(hour=sh, minute=sm, second=0)
        end_t = dtime(hour=eh, minute=em, second=0)
        if start_t <= end_t:
            return start_t <= current_time <= end_t
        else:
            # Crosses midnight (e.g. 22:00-06:00)
            return current_time >= start_t or current_time <= end_t
    except Exception as e:
        logger.warning("Error evaluating active_hours '%s': %s", active_hours, e)
        return True


def compute_next_heartbeat(
    interval_minutes: int = 30,
    active_hours: Optional[str] = "00:00-23:59",
    base_dt: Optional[datetime] = None,
) -> datetime:
    """
    Compute next synchronized heartbeat datetime (e.g., exactly at :00 and :30 for 30m intervals),
    respecting the active_hours window.
    """
    now = base_dt or datetime.now().astimezone()
    if interval_minutes <= 0:
        interval_minutes = 30

    # Start checking from current second zeroed + 1 second forward
    current = (now + timedelta(seconds=1)).replace(microsecond=0)
    if current.second != 0:
        current = (current + timedelta(minutes=1)).replace(second=0)

    # Check forward in 1-minute steps until minute % interval_minutes == 0 and within active hours
    max_steps = 60 * 24 * 7  # Up to 7 days
    steps = 0
    while steps < max_steps:
        if current.minute % interval_minutes == 0 and current > now:
            if is_within_active_hours(current, active_hours):
                return current
            else:
                # Advance by interval_minutes to avoid minute-by-minute scanning outside window
                current += timedelta(minutes=interval_minutes)
                steps += interval_minutes
                continue
        current += timedelta(minutes=1)
        steps += 1

    return current


# =============================================================================
# Temporal Events & Data Models: SchedulerEvent, TimerEntry, RoutineEntry
# =============================================================================

class SchedulerEventType(str, Enum):
    TIMER_TRIGGERED = "timer_triggered"
    ROUTINE_APPROVAL_REQUEST = "routine_approval_request"
    ROUTINE_COMPLETED = "routine_completed"
    ROUTINE_FAILED = "routine_failed"
    HEARTBEAT_TRIGGERED = "heartbeat_triggered"


@dataclass
class SchedulerEvent:
    event_type: SchedulerEventType
    agent: str = "default"
    channel: str = "auto"
    chat_id: Optional[str] = None
    data: Dict[str, Any] = field(default_factory=dict)
    timestamp: str = field(default_factory=lambda: datetime.now().astimezone().isoformat())


@dataclass
class TimerEntry:
    """Represents a scheduled deterministic timer."""

    id: str
    due_at: str  # ISO-formatted datetime string
    created_at: str  # ISO-formatted datetime string
    messaggio: str
    agente: str = "default"
    canale: str = "auto"
    chat_id: Optional[str] = None
    status: str = "pending"  # "pending", "completed", "cancelled"

    def to_dict(self) -> Dict[str, Any]:
        """Convert entry to dictionary for JSON serialization."""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "TimerEntry":
        """Reconstruct entry from dictionary."""
        return cls(
            id=data["id"],
            due_at=data["due_at"],
            created_at=data["created_at"],
            messaggio=data["messaggio"],
            agente=data.get("agente", "default"),
            canale=data.get("canale", "auto"),
            chat_id=data.get("chat_id"),
            status=data.get("status", "pending"),
        )


@dataclass
class RoutineEntry:
    """Represents a scheduled unified routine (one-shot, periodic, or sequential pipeline)."""

    id: str
    nome: str
    quando: str
    ripeti: bool = False
    tipo: str = "tool"  # "tool", "pipeline", "agentico", "ibrido"
    tool: Optional[str] = None
    tool_args: Optional[Any] = None
    pipeline: Optional[List[Dict[str, Any]]] = None
    tools: Optional[List[Any]] = None
    prompt: Optional[str] = None
    agente: str = "default"
    canale: str = "auto"
    ask_before_execute: bool = False
    misfire_policy: str = "run_once"  # "run_once", "skip", "run_all"
    session_policy: str = "ephemeral"  # "ephemeral", "persist"
    enabled: bool = True
    last_run: Optional[str] = None
    next_run: Optional[str] = None
    status: str = "pending"  # "pending", "running", "completed", "waiting_approval"

    def validate(self) -> None:
        """Validate presence and consistency of required configuration fields."""
        if not self.id or not str(self.id).strip():
            raise ValidationError("ID routine obbligatorio.", field="id")
        if not self.nome or not str(self.nome).strip():
            raise ValidationError("Nome routine obbligatorio.", field="nome")
        if not self.quando or not str(self.quando).strip():
            raise ValidationError("Campo 'quando' obbligatorio.", field="quando")
        if self.tipo not in ("tool", "pipeline", "agentico", "ibrido"):
            raise ValidationError(f"Tipo routine non valido: '{self.tipo}'. Valori ammessi: tool, pipeline, agentico, ibrido.", field="tipo")
        if self.tipo in ("tool", "ibrido") and not self.tool:
            raise ValidationError(f"Per le routine di tipo '{self.tipo}', il campo 'tool' è obbligatorio.", field="tool")
        if self.tipo == "pipeline":
            steps = self.pipeline or self.tools
            if not steps or not isinstance(steps, list):
                raise ValidationError("Per le routine di tipo 'pipeline', il campo 'pipeline' o 'tools' deve essere una lista non vuota.", field="pipeline")
            for idx, step in enumerate(steps, 1):
                if not isinstance(step, dict):
                    raise ValidationError(f"Passo {idx} della pipeline non valido: deve essere un dizionario.", field="pipeline")
                tool_name = step.get("tool") or step.get("name")
                if not tool_name or not isinstance(tool_name, str) or not tool_name.strip():
                    raise ValidationError(f"Passo {idx} della pipeline non valido: campo 'tool' obbligatorio e non vuoto.", field="pipeline")
        if self.tipo in ("agentico", "ibrido") and not self.prompt:
            raise ValidationError(f"Per le routine di tipo '{self.tipo}', il campo 'prompt' è obbligatorio.", field="prompt")

    def to_dict(self) -> Dict[str, Any]:
        """Convert entry to dictionary for YAML serialization."""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "RoutineEntry":
        """Reconstruct and validate routine entry from dictionary."""
        pipeline_data = data.get("pipeline") or data.get("tools")
        tipo = str(data.get("tipo", "pipeline" if pipeline_data else "tool")).strip().lower()
        raw_agente = data.get("agente")
        if not raw_agente or str(raw_agente).strip() == "default":
            try:
                from core.config import get_store
                store = get_store()
                eff_agent = store.get_default("global.default_agent", "default") if store else "default"
                resolved_agente = str(eff_agent or "default").strip()
            except Exception:
                resolved_agente = "default"
        else:
            resolved_agente = str(raw_agente).strip()
        entry = cls(
            id=str(data["id"]).strip(),
            nome=str(data.get("nome", data["id"])).strip(),
            quando=str(data["quando"]).strip(),
            ripeti=bool(data.get("ripeti", False)),
            tipo=tipo,
            tool=str(data["tool"]).strip() if data.get("tool") else None,
            tool_args=data.get("tool_args"),
            pipeline=pipeline_data if isinstance(pipeline_data, list) else None,
            tools=pipeline_data if isinstance(pipeline_data, list) else None,
            prompt=str(data["prompt"]).strip() if data.get("prompt") else None,
            agente=resolved_agente,
            canale=str(data.get("canale", "auto")).strip(),
            ask_before_execute=bool(data.get("ask_before_execute", False)),
            misfire_policy=str(data.get("misfire_policy", "run_once")).strip().lower(),
            session_policy=str(data.get("session_policy", "ephemeral")).strip().lower(),
            enabled=bool(data.get("enabled", True)),
            last_run=data.get("last_run"),
            next_run=data.get("next_run"),
            status=str(data.get("status", "pending")),
        )
        entry.validate()
        return entry


@dataclass
class HeartbeatAgentConfig:
    """Configuration for an agent participating in autonomous Heartbeat wakeups."""

    agente: str
    enabled: bool = False
    forced_tools: List[Dict[str, Any]] = field(default_factory=list)
    checklist: str = ""
    canale: Optional[str] = None

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "HeartbeatAgentConfig":
        return cls(
            agente=str(data.get("agente", "")).strip(),
            enabled=bool(data.get("enabled", False)),
            forced_tools=list(data.get("forced_tools", []) or []),
            checklist=str(data.get("checklist", "") or "").strip(),
            canale=data.get("canale"),
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "agente": self.agente,
            "enabled": self.enabled,
            "forced_tools": self.forced_tools,
            "checklist": self.checklist,
            "canale": self.canale,
        }


@dataclass
class HeartbeatConfig:
    """Global configuration for the autonomous Heartbeat subsystem."""

    enabled: bool = False
    interval_minutes: int = 30
    active_hours: Optional[str] = "00:00-23:59"
    skip_on_overlap: bool = True
    silence_token: str = "HEARTBEAT_OK"
    default_channel: str = "telegram"
    agents: List[HeartbeatAgentConfig] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "HeartbeatConfig":
        if "heartbeat" in data and isinstance(data["heartbeat"], dict):
            data = data["heartbeat"]
        raw_agents = data.get("agents", []) or []
        agents = [HeartbeatAgentConfig.from_dict(a) for a in raw_agents if isinstance(a, dict)]
        return cls(
            enabled=bool(data.get("enabled", False)),
            interval_minutes=int(data.get("interval_minutes", 30)),
            active_hours=data.get("active_hours", "00:00-23:59"),
            skip_on_overlap=bool(data.get("skip_on_overlap", True)),
            silence_token=str(data.get("silence_token", "HEARTBEAT_OK")).strip(),
            default_channel=str(data.get("default_channel", "telegram")).strip(),
            agents=agents,
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "enabled": self.enabled,
            "interval_minutes": self.interval_minutes,
            "active_hours": self.active_hours,
            "skip_on_overlap": self.skip_on_overlap,
            "silence_token": self.silence_token,
            "default_channel": self.default_channel,
            "agents": [a.to_dict() for a in self.agents],
        }


# =============================================================================
# BackgroundScheduler Engine
# =============================================================================

class BackgroundScheduler:
    """Asynchronous background scheduler for deterministic timers, unified routines and heartbeat."""

    _instance: Optional["BackgroundScheduler"] = None

    def __init__(
        self,
        config: Optional[Any] = None,
        channel_manager: Optional[Any] = None,
        storage_path: Optional[Path] = None,
        dispatcher: Optional[Any] = None,
        memory_mgr: Optional[Any] = None,
        routines_path: Optional[Path] = None,
        heartbeat_path: Optional[Path] = None,
        heartbeat_state_path: Optional[Path] = None,
    ) -> None:
        """Initialize the BackgroundScheduler instance.

        Args:
            config: Optional system configuration store.
            channel_manager: Optional ChannelManager instance for dispatching notifications.
            storage_path: Optional path for persisting timers.
            dispatcher: Optional ToolDispatcher for executing routines.
            memory_mgr: Optional MemoryManager for recording causal traces.
            routines_path: Optional path to routines.yaml.
            heartbeat_path: Optional path to heartbeat.yaml.
            heartbeat_state_path: Optional path to heartbeat state.
        """
        self._config = config
        self._channel_manager = channel_manager
        self._dispatcher = dispatcher
        self._memory_mgr = memory_mgr

        # Storage paths
        self.storage_path = Path(storage_path) if storage_path else Paths.timers
        self.storage_path.parent.mkdir(parents=True, exist_ok=True)
        if storage_path is None:
            self._migrate_legacy_timers_if_needed()

        if routines_path:
            self.routines_path = Path(routines_path)
        elif Paths.routines.exists():
            self.routines_path = Paths.routines
        elif (Paths.workspace / "routines.yaml").exists():
            self.routines_path = Paths.workspace / "routines.yaml"
        else:
            self.routines_path = Paths.routines
        self.routines_path.parent.mkdir(parents=True, exist_ok=True)

        if heartbeat_path:
            self.heartbeat_path = Path(heartbeat_path)
        elif Paths.heartbeat.exists():
            self.heartbeat_path = Paths.heartbeat
        elif (Paths.workspace / "heartbeat.yaml").exists():
            self.heartbeat_path = Paths.workspace / "heartbeat.yaml"
        else:
            self.heartbeat_path = Paths.heartbeat
        self.heartbeat_path.parent.mkdir(parents=True, exist_ok=True)

        self.heartbeat_state_path = Path(heartbeat_state_path or Paths.heartbeat_state)
        self.heartbeat_state_path.parent.mkdir(parents=True, exist_ok=True)

        # In-memory states
        self.timers: Dict[str, TimerEntry] = {}
        self.routines: Dict[str, RoutineEntry] = {}
        self.heartbeat_config: HeartbeatConfig = HeartbeatConfig()
        self.next_heartbeat: Optional[str] = None
        self._heartbeat_in_progress: bool = False

        self._is_running = False
        self._tick_task: Optional[asyncio.Task] = None
        self._task_tracker = TaskTracker()
        self._active_session_recorder: Optional[Callable[[Dict[str, Any]], Any]] = None
        self._event_listeners: List[Callable[[SchedulerEvent], Any]] = []

        # Load persisted states and configs
        self._load_timers()
        self._load_routines()
        self._load_heartbeat_config()

        BackgroundScheduler._instance = self

    @classmethod
    def get_instance(cls) -> Optional["BackgroundScheduler"]:
        """Retrieve active singleton instance."""
        return cls._instance

    @property
    def is_running(self) -> bool:
        """True if the scheduler tick loop is currently running."""
        return self._is_running

    def set_channel_manager(self, channel_manager: Any) -> None:
        """Set or update ChannelManager instance."""
        self._channel_manager = channel_manager

    def set_dispatcher(self, dispatcher: Any) -> None:
        """Set or update ToolDispatcher instance."""
        self._dispatcher = dispatcher

    def set_memory_manager(self, memory_mgr: Any) -> None:
        """Set or update MemoryManager instance."""
        self._memory_mgr = memory_mgr

    def set_active_session_recorder(self, recorder: Callable[[Dict[str, Any]], Any]) -> None:
        """Set hook for recording compact causal traces into active sessions."""
        self._active_session_recorder = recorder

    def add_event_listener(self, listener: Callable[[SchedulerEvent], Any]) -> None:
        """Register a callback for scheduler temporal events."""
        if listener not in self._event_listeners:
            self._event_listeners.append(listener)

    def remove_event_listener(self, listener: Callable[[SchedulerEvent], Any]) -> None:
        """Unregister a callback."""
        if listener in self._event_listeners:
            self._event_listeners.remove(listener)

    async def emit_event(self, event: SchedulerEvent) -> None:
        """Dispatch event asynchronously to all registered listeners."""
        for listener in list(self._event_listeners):
            try:
                res = listener(event)
                if asyncio.iscoroutine(res):
                    await res
            except Exception as e:
                logger.error("Error in scheduler event listener: %s", e)

    def _has_channel_listener(self, channel_name: Optional[str]) -> bool:
        """Check if any registered event listener specifically handles proactive message delivery for the channel."""
        ch = str(channel_name or "auto").strip().lower()
        for listener in self._event_listeners:
            target = getattr(listener, "__self__", None)
            if target is not None:
                target_name = str(getattr(target, "name", "")).strip().lower()
                if not target_name:
                    continue
                if ch in ("auto", "all"):
                    return True
                if target_name == ch:
                    return True
        return False

    # -------------------------------------------------------------------------
    # Flexible Time Parser
    # -------------------------------------------------------------------------

    @staticmethod
    def parse_time(time_str: str, now: Optional[datetime] = None) -> datetime:
        """Parse relative duration or absolute time strings into timezone-aware datetime."""
        raw = time_str.strip()
        current_time = now or datetime.now().astimezone()
        tz = current_time.tzinfo

        # 1. Check relative durations
        rel_text = raw.lower()
        if rel_text.startswith("in "):
            rel_text = rel_text[3:].strip()

        days_m = re.findall(r'(\d+)\s*(?:d|gg|giorn[oi])\b', rel_text)
        hours_m = re.findall(r'(\d+)\s*(?:h|ore|ora)\b', rel_text)
        mins_m = re.findall(r'(\d+)\s*(?:m|min|minut[oi])\b', rel_text)
        secs_m = re.findall(r'(\d+)\s*(?:s|sec|second[oi])\b', rel_text)

        if days_m or hours_m or mins_m or secs_m:
            total_days = sum(int(x) for x in days_m)
            total_hours = sum(int(x) for x in hours_m)
            total_mins = sum(int(x) for x in mins_m)
            total_secs = sum(int(x) for x in secs_m)
            delta = timedelta(
                days=total_days,
                hours=total_hours,
                minutes=total_mins,
                seconds=total_secs,
            )
            if delta.total_seconds() > 0:
                return current_time + delta

        # 2. Try ISO or slash date parsing
        clean_raw = raw.strip()
        try:
            parsed = datetime.fromisoformat(clean_raw)
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=tz)
            return parsed
        except ValueError:
            pass

        # European / ISO formats
        for fmt in ("%d/%m/%Y %H:%M:%S", "%d/%m/%Y %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
            try:
                parsed = datetime.strptime(clean_raw, fmt)
                return parsed.replace(tzinfo=tz)
            except ValueError:
                pass

        # 3. Handle absolute time of day ("domani ...", "oggi ...", "alle ...", "HH:MM")
        lower_raw = raw.lower().strip()
        is_tomorrow = "domani" in lower_raw
        if is_tomorrow:
            lower_raw = lower_raw.replace("domani", "").strip()

        if lower_raw.startswith("oggi"):
            lower_raw = lower_raw[4:].strip()
        if lower_raw.startswith("alle"):
            lower_raw = lower_raw[4:].strip()

        time_match = re.search(r'(\d{1,2})[:.](\d{2})(?:[:.](\d{2}))?', lower_raw)
        if time_match:
            hour = int(time_match.group(1))
            minute = int(time_match.group(2))
            second = int(time_match.group(3) or 0)

            target_date = current_time.date()
            if is_tomorrow:
                target_date += timedelta(days=1)

            target_dt = datetime(
                year=target_date.year,
                month=target_date.month,
                day=target_date.day,
                hour=hour,
                minute=minute,
                second=second,
                tzinfo=tz,
            )

            if not is_tomorrow and target_dt <= current_time:
                target_dt += timedelta(days=1)

            return target_dt

        raise ValidationError(f"Formato orario non riconosciuto: '{time_str}'", field="quando")

    # -------------------------------------------------------------------------
    # Persistence: Timers, Routines & Heartbeat
    # -------------------------------------------------------------------------

    def _migrate_legacy_timers_if_needed(self) -> None:
        """Migrate legacy timers.json (root or sessions/) into state/timers.json and remove duplicates."""
        for legacy_path in (Paths.root / "timers.json", Paths.sessions / "timers.json"):
            self._migrate_single_legacy_timers_file(legacy_path)

    def _migrate_single_legacy_timers_file(self, legacy_path: Path) -> None:
        """Migrate a single legacy timers.json file into self.storage_path."""
        try:
            if not legacy_path.exists() or legacy_path.resolve() == self.storage_path.resolve():
                return
        except OSError:
            return

        try:
            legacy_raw = legacy_path.read_text(encoding="utf-8").strip()
            legacy_data = json.loads(legacy_raw) if legacy_raw else []
        except Exception as e:
            logger.error("Failed to read legacy timers from %s: %s", legacy_path, e)
            return

        if isinstance(legacy_data, dict):
            legacy_items = list(legacy_data.values())
        elif isinstance(legacy_data, list):
            legacy_items = legacy_data
        else:
            logger.warning("Unexpected legacy timers format in %s; skipping migration.", legacy_path)
            return

        existing_items: List[Dict[str, Any]] = []
        if self.storage_path.exists():
            try:
                existing_raw = self.storage_path.read_text(encoding="utf-8").strip()
                parsed_existing = json.loads(existing_raw) if existing_raw else []
                if isinstance(parsed_existing, dict):
                    existing_items = list(parsed_existing.values())
                elif isinstance(parsed_existing, list):
                    existing_items = parsed_existing
            except Exception as e:
                logger.error("Failed to read root timers from %s during migration: %s", self.storage_path, e)
                return

        merged_items: List[Dict[str, Any]] = []
        seen_ids: Set[str] = set()
        for item in existing_items:
            if isinstance(item, dict) and item.get("id"):
                tid = str(item["id"])
                if tid not in seen_ids:
                    seen_ids.add(tid)
                    merged_items.append(item)

        migrated_count = 0
        for item in legacy_items:
            if isinstance(item, dict) and item.get("id"):
                tid = str(item["id"])
                if tid not in seen_ids:
                    seen_ids.add(tid)
                    merged_items.append(item)
                    migrated_count += 1

        sync_atomic_write_json(self.storage_path, merged_items)
        try:
            legacy_path.unlink()
        except OSError as e:
            logger.warning("Failed to remove legacy timers file %s: %s", legacy_path, e)
        logger.info(
            "Migrated %d timers from %s to %s (total=%d).",
            migrated_count,
            legacy_path,
            self.storage_path,
            len(merged_items),
        )

    def _load_timers(self) -> None:
        """Load timers atomically from storage JSON file."""
        if not self.storage_path.exists():
            self.timers = {}
            return

        try:
            content = self.storage_path.read_text(encoding="utf-8")
            if not content.strip():
                self.timers = {}
                return
            data = json.loads(content)
            self.timers = {item["id"]: TimerEntry.from_dict(item) for item in data}
            logger.info("Loaded %d timers from %s", len(self.timers), self.storage_path)
        except Exception as e:
            logger.error("Failed to load timers from %s: %s", self.storage_path, e)
            self.timers = {}

    def _save_timers(self) -> None:
        """Save timers atomically to storage JSON file using temporary file replace."""
        try:
            self.storage_path.parent.mkdir(parents=True, exist_ok=True)
            data = [t.to_dict() for t in self.timers.values()]
            encoded = json.dumps(data, indent=2, ensure_ascii=False)

            with tempfile.NamedTemporaryFile(
                "w",
                dir=str(self.storage_path.parent),
                delete=False,
                encoding="utf-8",
                suffix=".tmp",
            ) as tf:
                tf.write(encoded)
                tf.flush()
                os.fsync(tf.fileno())
                temp_name = tf.name

            os.replace(temp_name, str(self.storage_path))
        except Exception as e:
            logger.error("Failed to save timers to %s: %s", self.storage_path, e)

    def _load_routines(self) -> None:
        """Load routines from YAML configuration file."""
        if not self.routines_path.exists():
            self.routines = {}
            return

        try:
            content = self.routines_path.read_text(encoding="utf-8")
            if not content.strip():
                self.routines = {}
                return
            data = yaml.safe_load(content) or {}
            items = data.get("routines", [])
            self.routines = {}
            now = datetime.now().astimezone()
            for item in items:
                try:
                    entry = RoutineEntry.from_dict(item)
                    if not entry.next_run and entry.enabled:
                        entry.next_run = compute_next_run(entry.quando, entry.ripeti, base_dt=now).isoformat()
                    self.routines[entry.id] = entry
                except Exception as e:
                    logger.error("Error loading routine entry: %s", e)
            logger.info("Loaded %d routines from %s", len(self.routines), self.routines_path)
        except Exception as e:
            logger.error("Failed to load routines from %s: %s", self.routines_path, e)
            self.routines = {}

    def _save_routines(self) -> None:
        """Save routines atomically to YAML configuration file."""
        try:
            self.routines_path.parent.mkdir(parents=True, exist_ok=True)
            routines_list = [r.to_dict() for r in self.routines.values()]
            payload = {"routines": routines_list}
            encoded = ROUTINES_YAML_HEADER + yaml.dump(payload, sort_keys=False, allow_unicode=True)

            with tempfile.NamedTemporaryFile(
                "w",
                dir=str(self.routines_path.parent),
                delete=False,
                encoding="utf-8",
                suffix=".tmp",
            ) as tf:
                tf.write(encoded)
                tf.flush()
                os.fsync(tf.fileno())
                temp_name = tf.name

            os.replace(temp_name, str(self.routines_path))
        except Exception as e:
            logger.error("Failed to save routines to %s: %s", self.routines_path, e)

    @classmethod
    def load_heartbeat_config_file(cls, path: Union[str, Path]) -> HeartbeatConfig:
        """Load and parse Heartbeat configuration from a specific file path."""
        p = Path(path)
        if not p.exists():
            return HeartbeatConfig()
        try:
            content = p.read_text(encoding="utf-8")
            if not content.strip():
                return HeartbeatConfig()
            data = yaml.safe_load(content) or {}
            return HeartbeatConfig.from_dict(data)
        except Exception as e:
            logger.error("Failed loading heartbeat config from %s: %s", p, e)
            return HeartbeatConfig()

    _load_heartbeat_config_file = load_heartbeat_config_file

    def _load_heartbeat_config(self) -> None:
        """Load Heartbeat configuration from YAML file or set defaults."""
        now = datetime.now().astimezone()
        self.heartbeat_config = self.load_heartbeat_config_file(self.heartbeat_path)
        self.next_heartbeat = compute_next_heartbeat(
            self.heartbeat_config.interval_minutes,
            self.heartbeat_config.active_hours,
            base_dt=now,
        ).isoformat()
        logger.info(
            "Loaded Heartbeat config (enabled=%s, interval=%dm, next=%s)",
            self.heartbeat_config.enabled,
            self.heartbeat_config.interval_minutes,
            self.next_heartbeat,
        )

    def _save_heartbeat_config(self) -> None:
        """Save Heartbeat configuration atomically to YAML file."""
        try:
            self.heartbeat_path.parent.mkdir(parents=True, exist_ok=True)
            payload = self.heartbeat_config.to_dict()
            encoded = HEARTBEAT_YAML_HEADER + yaml.dump(payload, sort_keys=False, allow_unicode=True)

            with tempfile.NamedTemporaryFile(
                "w",
                dir=str(self.heartbeat_path.parent),
                delete=False,
                encoding="utf-8",
                suffix=".tmp",
            ) as tf:
                tf.write(encoded)
                tf.flush()
                os.fsync(tf.fileno())
                temp_name = tf.name

            os.replace(temp_name, str(self.heartbeat_path))
        except Exception as e:
            logger.error("Failed saving heartbeat config to %s: %s", self.heartbeat_path, e)

    def _load_heartbeat_state(self) -> Optional[Dict[str, Any]]:
        """Load latest Heartbeat execution state from last_state.json."""
        if not self.heartbeat_state_path.exists():
            return None
        try:
            content = self.heartbeat_state_path.read_text(encoding="utf-8")
            if not content.strip():
                return None
            return json.loads(content)
        except Exception as e:
            logger.error("Failed loading heartbeat state from %s: %s", self.heartbeat_state_path, e)
            return None

    def _save_heartbeat_state(self, state: Dict[str, Any]) -> None:
        """Save Heartbeat state atomically to last_state.json."""
        try:
            self.heartbeat_state_path.parent.mkdir(parents=True, exist_ok=True)
            encoded = json.dumps(state, indent=2, ensure_ascii=False)

            with tempfile.NamedTemporaryFile(
                "w",
                dir=str(self.heartbeat_state_path.parent),
                delete=False,
                encoding="utf-8",
                suffix=".tmp",
            ) as tf:
                tf.write(encoded)
                tf.flush()
                os.fsync(tf.fileno())
                temp_name = tf.name

            os.replace(temp_name, str(self.heartbeat_state_path))
        except Exception as e:
            logger.error("Failed saving heartbeat state to %s: %s", self.heartbeat_state_path, e)

    # -------------------------------------------------------------------------
    # Lifecycle: start, stop, tick loop, misfire / catch-up policies
    # -------------------------------------------------------------------------

    async def start(self) -> None:
        """Start scheduler, run catch-up/misfire policies, and begin periodic tick loop."""
        if self._is_running:
            return

        self._is_running = True

        # Run boot Catch-Up & Misfire Policies
        await self._run_catch_up_policy()
        await self._run_routines_misfire_policy()

        self._tick_task = self._task_tracker.track(asyncio.create_task(self._tick_loop()))
        logger.info("BackgroundScheduler started successfully.")

    async def stop(self) -> None:
        """Stop scheduler and cancel tick task."""
        self._is_running = False
        if self._tick_task and not self._tick_task.done():
            self._tick_task.cancel()
            try:
                await self._tick_task
            except asyncio.CancelledError:
                pass
            self._tick_task = None
        await self._task_tracker.cancel_all(timeout=2.0)
        self._save_timers()
        self._save_routines()
        self._save_heartbeat_config()
        logger.info("BackgroundScheduler stopped.")

    async def _run_catch_up_policy(self) -> None:
        """Catch-up Policy on boot for timers: notify missed timers that expired offline."""
        now = datetime.now().astimezone()
        updated = False

        for timer in list(self.timers.values()):
            if timer.status != "pending":
                continue
            try:
                due_dt = datetime.fromisoformat(timer.due_at)
                if due_dt.tzinfo is None:
                    due_dt = due_dt.replace(tzinfo=now.tzinfo)
            except Exception:
                continue

            if due_dt <= now:
                time_str = due_dt.strftime("%H:%M")
                catchup_text = (
                    f"⏰ [Promemoria scaduto alle {time_str} mentre il sistema era offline]: "
                    f"{timer.messaggio}"
                )
                logger.warning("Catching up offline timer %s (due was %s)", timer.id, timer.due_at)
                await self._dispatch_timer(timer, override_text=catchup_text)
                timer.status = "completed"
                updated = True

        if updated:
            self._save_timers()

    async def _run_routines_misfire_policy(self) -> None:
        """Misfire Policy on boot for routines: apply coalescing (max 1 run) for periodic actions."""
        now = datetime.now().astimezone()
        updated = False

        for routine in list(self.routines.values()):
            if not routine.enabled:
                continue

            if not routine.next_run:
                routine.next_run = compute_next_run(routine.quando, routine.ripeti, base_dt=now).isoformat()
                updated = True
                continue

            try:
                next_dt = datetime.fromisoformat(routine.next_run)
                if next_dt.tzinfo is None:
                    next_dt = next_dt.replace(tzinfo=now.tzinfo)
            except Exception:
                continue

            if next_dt <= now:
                logger.warning("Routine %s missed while system was offline (due was %s)", routine.id, routine.next_run)
                if routine.ripeti:
                    if routine.misfire_policy == "run_once":
                        logger.info("Applying misfire coalescing (max 1 run at boot) for periodic routine %s", routine.id)
                        await self.execute_routine(routine.id, manual_force=True)
                    elif routine.misfire_policy == "skip":
                        logger.info("Misfire policy 'skip': advancing next_run for routine %s", routine.id)
                        routine.next_run = compute_next_run(routine.quando, routine.ripeti, base_dt=now).isoformat()
                        updated = True
                    elif routine.misfire_policy == "run_all":
                        logger.info("Executing missed periodic routine %s", routine.id)
                        await self.execute_routine(routine.id, manual_force=True)
                else:
                    # One-shot routine
                    logger.info("Executing missed one-shot routine %s at boot", routine.id)
                    await self.execute_routine(routine.id, manual_force=True)

        if updated:
            self._save_routines()

    async def _tick_loop(self) -> None:
        """Periodic high-precision tick loop (1 second interval) checking timers, routines and heartbeat."""
        while self._is_running:
            try:
                await asyncio.sleep(1)
                now = datetime.now().astimezone()

                # 1. Process Timers
                timers_changed = False
                for timer in list(self.timers.values()):
                    if timer.status != "pending":
                        continue
                    try:
                        due_dt = datetime.fromisoformat(timer.due_at)
                        if due_dt.tzinfo is None:
                            due_dt = due_dt.replace(tzinfo=now.tzinfo)
                    except Exception as e:
                        logger.error("Invalid due_at for timer %s: %s", timer.id, e)
                        continue

                    if due_dt <= now:
                        logger.info("Triggering timer %s: '%s'", timer.id, timer.messaggio)
                        await self._dispatch_timer(timer)
                        timer.status = "completed"
                        timers_changed = True

                if timers_changed:
                    self._save_timers()

                # 2. Process Routines
                routines_changed = False
                for routine in list(self.routines.values()):
                    if not routine.enabled:
                        continue
                    if routine.status in ("running", "completed"):
                        continue

                    if not routine.next_run:
                        routine.next_run = compute_next_run(routine.quando, routine.ripeti, base_dt=now).isoformat()
                        routines_changed = True
                        continue

                    try:
                        due_dt = datetime.fromisoformat(routine.next_run)
                        if due_dt.tzinfo is None:
                            due_dt = due_dt.replace(tzinfo=now.tzinfo)
                    except Exception as e:
                        logger.error("Invalid next_run for routine %s: %s", routine.id, e)
                        continue

                    if due_dt <= now:
                        if routine.ask_before_execute:
                            if routine.status != "waiting_approval":
                                logger.info("Requesting interactive approval for routine %s ('%s')", routine.id, routine.nome)
                                routine.status = "waiting_approval"
                                routines_changed = True
                                self._task_tracker.track(asyncio.create_task(self._send_routine_approval_request(routine)))
                        else:
                            logger.info("Triggering scheduled routine %s ('%s')", routine.id, routine.nome)
                            self._task_tracker.track(asyncio.create_task(self.execute_routine(routine.id)))

                if routines_changed:
                    self._save_routines()

                # 3. Process Heartbeat
                if self.heartbeat_config.enabled and self.next_heartbeat:
                    try:
                        hb_due = datetime.fromisoformat(self.next_heartbeat)
                        if hb_due.tzinfo is None:
                            hb_due = hb_due.replace(tzinfo=now.tzinfo)
                    except Exception as e:
                        logger.error("Invalid next_heartbeat '%s': %s", self.next_heartbeat, e)
                        hb_due = None

                    if hb_due and hb_due <= now:
                        if self._heartbeat_in_progress:
                            if self.heartbeat_config.skip_on_overlap:
                                logger.warning("Heartbeat tick skipped on overlap: previous cycle still in progress.")
                                self.next_heartbeat = compute_next_heartbeat(
                                    interval_minutes=self.heartbeat_config.interval_minutes,
                                    active_hours=self.heartbeat_config.active_hours,
                                    base_dt=now,
                                ).isoformat()
                        else:
                            self.next_heartbeat = compute_next_heartbeat(
                                interval_minutes=self.heartbeat_config.interval_minutes,
                                active_hours=self.heartbeat_config.active_hours,
                                base_dt=now,
                            ).isoformat()
                            self._task_tracker.track(asyncio.create_task(self.trigger_heartbeat(manual_force=False)))

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error("Error in scheduler tick loop: %s", e)

    # -------------------------------------------------------------------------
    # Dispatching & Interactive Gates
    # -------------------------------------------------------------------------

    async def _dispatch_timer(self, timer: TimerEntry, override_text: Optional[str] = None, is_catchup: bool = False) -> None:
        """Emit timer triggered event and deliver plain text notification without Telegram UI/markup."""
        eff_catchup = is_catchup or (bool(override_text and "recupero" in override_text.lower()))
        actions = [
            {"id": f"timer_snz_{timer.id}_5", "label": "💤 +5m", "command": f"/promemoria snooze {timer.id} 5", "callback_data": f"timer_snooze_{timer.id}_5", "row": 0},
            {"id": f"timer_snz_{timer.id}_15", "label": "💤 +15m", "command": f"/promemoria snooze {timer.id} 15", "callback_data": f"timer_snooze_{timer.id}_15", "row": 0},
            {"id": f"timer_snz_{timer.id}_60", "label": "💤 +1h", "command": f"/promemoria snooze {timer.id} 60", "callback_data": f"timer_snooze_{timer.id}_60", "row": 0},
            {"id": f"timer_done_{timer.id}", "label": "✅ Fatto", "command": f"/promemoria cancel {timer.id}", "callback_data": f"timer_done_{timer.id}", "row": 0},
        ]
        event = SchedulerEvent(
            event_type=SchedulerEventType.TIMER_TRIGGERED,
            agent=timer.agente,
            channel=timer.canale,
            chat_id=timer.chat_id,
            data={
                "timer_id": timer.id,
                "message": override_text or timer.messaggio,
                "raw_message": timer.messaggio,
                "due_at": timer.due_at,
                "is_catchup": eff_catchup,
                "actions": actions,
            },
        )
        await self.emit_event(event)

        text = override_text or f"⏰ Promemoria: {timer.messaggio}"
        if self._channel_manager and not self._has_channel_listener(timer.canale):
            try:
                await self._channel_manager.send_proactive_message(
                    channel_name=timer.canale,
                    agent_name=timer.agente,
                    text=text,
                    chat_id=timer.chat_id,
                    actions=actions,
                )
            except Exception as e:
                logger.error("Failed to send proactive timer message for %s: %s", timer.id, e)
        elif not self._channel_manager and not self._event_listeners:
            print(f"\n{text}\n")

    async def _send_routine_approval_request(self, routine: RoutineEntry) -> None:
        """Emit routine approval request event and deliver plain notification."""
        actions = [
            {"id": f"routine_app_{routine.id}", "label": "✅ Esegui ora", "command": f"/automazione run {routine.id}", "callback_data": f"routine_approve_{routine.id}", "row": 0},
            {"id": f"routine_skip_{routine.id}", "label": "❌ Salta", "command": f"/automazione skip {routine.id}", "callback_data": f"routine_skip_{routine.id}", "row": 0},
        ]
        event = SchedulerEvent(
            event_type=SchedulerEventType.ROUTINE_APPROVAL_REQUEST,
            agent=routine.agente,
            channel=routine.canale,
            data={
                "routine_id": routine.id,
                "nome": routine.nome,
                "tipo": routine.tipo,
                "quando": routine.quando,
                "actions": actions,
            },
        )
        await self.emit_event(event)

        text = (
            f"🔔 Richiesta Approvazione Routine:\n"
            f"📌 Nome: {routine.nome}\n"
            f"🆔 {routine.id} (Tipo: {routine.tipo}, Agente: {routine.agente})\n\n"
            f"Confermi l'esecuzione immediata?"
        )

        if self._channel_manager and not self._has_channel_listener(routine.canale):
            try:
                await self._channel_manager.send_proactive_message(
                    channel_name=routine.canale,
                    agent_name=routine.agente,
                    text=text,
                    reply_markup={"action": "approval", "routine_id": routine.id},
                    actions=actions,
                )
            except Exception as e:
                logger.error("Failed to send routine approval request for %s: %s", routine.id, e)
        elif not self._channel_manager and not self._event_listeners:
            print(f"\n[APPROVAL REQUEST] {routine.nome} ({routine.id})\n")

    async def _dispatch_routine_result(self, routine: RoutineEntry, text: str) -> None:
        """Deliver routine execution result to the configured communication channel."""
        if self._channel_manager and not self._has_channel_listener(routine.canale):
            try:
                await self._channel_manager.send_proactive_message(
                    channel_name=routine.canale,
                    agent_name=routine.agente,
                    text=text,
                )
            except Exception as e:
                logger.error("Failed to dispatch routine result for %s: %s", routine.id, e)
        elif not self._channel_manager and not self._event_listeners:
            print(f"\n{text}\n")

    # -------------------------------------------------------------------------
    # Compact Causal Trace Injection (Anti-Bloat & Anti-Pattern Drift)
    # -------------------------------------------------------------------------

    async def _record_causal_trace(
        self,
        routine: RoutineEntry,
        tool_called: Optional[str] = None,
        tool_args: Any = None,
        synthesis: Optional[str] = None,
    ) -> None:
        """
        Deposit compact causal trace with obscured output in active user session:
          [Azione programmata '{nome}' eseguita alle HH:MM]
          Tool chiamato: /{tool} {args} (output elaborato e verificato)
          Risposta agente: {sintesi}
        """
        now_str = datetime.now().astimezone().strftime("%H:%M")
        lines = [f"[Azione programmata '{routine.nome}' eseguita alle {now_str}]"]

        if tool_called:
            args_str = ""
            if tool_args:
                if isinstance(tool_args, dict):
                    args_str = " " + " ".join(f"--{k} {v}" for k, v in tool_args.items())
                elif isinstance(tool_args, list):
                    args_str = " " + " ".join(str(x) for x in tool_args)
                else:
                    args_str = f" {tool_args}"
            lines.append(f"Tool chiamato: /{tool_called}{args_str} (output elaborato e verificato)")

        if synthesis:
            lines.append(f"Risposta agente: {synthesis}")

        trace_text = "\n".join(lines)
        entry = {"role": "system", "content": trace_text}

        # 1. Custom recorder hook (for testing or direct injection)
        if self._active_session_recorder:
            try:
                res = self._active_session_recorder(entry)
                if asyncio.iscoroutine(res):
                    await res
            except Exception as e:
                logger.error("Failed recording causal trace via custom recorder: %s", e)
            return

        # 2. Forward to active engines in ChannelManager
        if self._channel_manager:
            cli_ch = self._channel_manager.get_channel("cli")
            if cli_ch and hasattr(cli_ch, "engine") and cli_ch.engine:
                if getattr(cli_ch.engine, "current_agent", None) == routine.agente:
                    try:
                        await cli_ch.engine._append_session(entry)
                    except Exception as e:
                        logger.error("Failed appending causal trace to CLI session: %s", e)

            tg_ch = self._channel_manager.get_channel("telegram")
            if tg_ch and hasattr(tg_ch, "engines") and tg_ch.engines:
                eng_iter = tg_ch.engines.values() if isinstance(tg_ch.engines, dict) else tg_ch.engines
                for eng in eng_iter:
                    if getattr(eng, "current_agent", None) == routine.agente:
                        try:
                            await eng._append_session(entry)
                        except Exception as e:
                            logger.error("Failed appending causal trace to TG session: %s", e)

    async def _record_heartbeat_trace(self, trace_text: str) -> None:
        """Deposit synthetic Heartbeat notification trace into active user session history."""
        entry = {"role": "system", "content": trace_text}
        if self._active_session_recorder:
            try:
                res = self._active_session_recorder(entry)
                if asyncio.iscoroutine(res):
                    await res
            except Exception as e:
                logger.error("Failed recording heartbeat trace via custom recorder: %s", e)
            return

        if self._channel_manager:
            cli_ch = self._channel_manager.get_channel("cli")
            if cli_ch and hasattr(cli_ch, "engine") and cli_ch.engine:
                try:
                    await cli_ch.engine._append_session(entry)
                except Exception as e:
                    logger.error("Failed appending heartbeat trace to CLI session: %s", e)

            tg_ch = self._channel_manager.get_channel("telegram")
            if tg_ch and hasattr(tg_ch, "engines") and tg_ch.engines:
                eng_iter = tg_ch.engines.values() if isinstance(tg_ch.engines, dict) else tg_ch.engines
                for eng in eng_iter:
                    try:
                        await eng._append_session(entry)
                    except Exception as e:
                        logger.error("Failed appending heartbeat trace to TG session: %s", e)

    # -------------------------------------------------------------------------
    # Execution Engine for Routines: tool, agentico, ibrido
    # -------------------------------------------------------------------------

    async def _execute_tool_deterministic(self, tool_name: str, tool_args: Any, agent_name: str) -> Any:
        """Direct deterministic execution of a tool via ToolDispatcher (zero LLM token)."""
        if not self._dispatcher:
            return ToolResult(
                success=False,
                output="",
                error=f"Tool '{tool_name}' non eseguibile: dispatcher non inizializzato"
            )

        tool_config = self._dispatcher.get_tool_config(tool_name)
        if not tool_config:
            return ToolResult(
                success=False,
                output="",
                error=f"Tool '{tool_name}' non trovato nel registro"
            )

        parsed_args = tool_args
        if tool_config.tool_instance and hasattr(tool_config.tool_instance, "parse_cli_args") and isinstance(tool_args, str):
            parsed_args = tool_config.tool_instance.parse_cli_args(tool_args)

        import inspect
        sig = inspect.signature(tool_config.func)
        if "agent_name" in sig.parameters:
            if parsed_args is not None:
                return await tool_config.func(parsed_args, agent_name)
            return await tool_config.func(agent_name=agent_name)
        else:
            if parsed_args is not None:
                return await tool_config.func(parsed_args)
            return await tool_config.func()

    async def _execute_agent_isolated(self, routine: RoutineEntry, prompt: str) -> str:
        """Execute agent on a prompt inside an isolated sandbox session (state/routines/)."""
        from core.subagents.runner import SubagentRunner

        routines_sess_dir = Paths.routines_sessions
        routines_sess_dir.mkdir(parents=True, exist_ok=True)
        session_file = routines_sess_dir / f"sess_routine_{routine.id}_{uuid.uuid4().hex[:6]}.json"

        runner = SubagentRunner(
            agente=routine.agente,
            compito=prompt,
            config=self._config,
            dispatcher=self._dispatcher,
            memory_mgr=self._memory_mgr,
        )

        synthesis = await runner.run()

        # Handle session_policy
        if routine.session_policy == "ephemeral":
            if session_file.exists():
                session_file.unlink(missing_ok=True)
        else:
            session_file.write_text(
                json.dumps({"routine_id": routine.id, "prompt": prompt, "synthesis": synthesis}, indent=2, ensure_ascii=False),
                encoding="utf-8"
            )

        return synthesis

    async def execute_routine(self, routine_id: str, manual_force: bool = False) -> Any:
        """
        Execute a scheduled routine by ID:
          - tipo 'tool': zero-token deterministic tool call
          - tipo 'agentico': agent execution in isolated session
          - tipo 'ibrido': tool pre-fetch + injected agent prompt synthesis
        """
        routine = self.routines.get(routine_id)
        if not routine:
            logger.warning("Routine %s not found for execution", routine_id)
            return None

        if not manual_force and not routine.enabled:
            logger.info("Routine %s is disabled, skipping", routine_id)
            return None

        logger.info("Executing routine '%s' (type: %s, agent: %s)", routine.id, routine.tipo, routine.agente)
        routine.status = "running"
        self._save_routines()

        tool_called: Optional[str] = None
        tool_args_used: Any = None
        final_output: str = ""

        try:
            if routine.tipo == "tool":
                tool_called = routine.tool
                tool_args_used = routine.tool_args
                tool_res = await self._execute_tool_deterministic(routine.tool, routine.tool_args, routine.agente)
                final_output = str(tool_res)

                notification = f"⚙️ Routine Eseguita: {routine.nome}\n\n{final_output}"
                await self._dispatch_routine_result(routine, notification)
                await self._record_causal_trace(
                    routine=routine,
                    tool_called=tool_called,
                    tool_args=tool_args_used,
                    synthesis=final_output,
                )
                await self.emit_event(
                    SchedulerEvent(
                        event_type=SchedulerEventType.ROUTINE_COMPLETED,
                        agent=routine.agente,
                        channel=routine.canale,
                        data={
                            "routine_id": routine.id,
                            "nome": routine.nome,
                            "tipo": routine.tipo,
                            "output": final_output,
                            "success": True,
                        },
                    )
                )

            elif routine.tipo == "agentico":
                synthesis = await self._execute_agent_isolated(routine, routine.prompt or "")
                final_output = synthesis

                notification = f"🤖 Routine '{routine.nome}' ({routine.agente}):\n\n{final_output}"
                await self._dispatch_routine_result(routine, notification)
                await self._record_causal_trace(
                    routine=routine,
                    tool_called=None,
                    tool_args=None,
                    synthesis=final_output,
                )
                await self.emit_event(
                    SchedulerEvent(
                        event_type=SchedulerEventType.ROUTINE_COMPLETED,
                        agent=routine.agente,
                        channel=routine.canale,
                        data={
                            "routine_id": routine.id,
                            "nome": routine.nome,
                            "tipo": routine.tipo,
                            "output": final_output,
                            "success": True,
                        },
                    )
                )

            elif routine.tipo == "ibrido":
                tool_called = routine.tool
                tool_args_used = routine.tool_args
                # Step 1: Pre-fetch data deterministically
                tool_res = await self._execute_tool_deterministic(routine.tool, routine.tool_args, routine.agente)

                # Step 2: Inject pre-fetched data into agent prompt
                injected_prompt = (
                    f"### DATI PRE-FETCHATI DAL TOOL '{routine.tool}'\n"
                    f"{tool_res}\n\n"
                    f"### RICHIESTA\n"
                    f"{routine.prompt}"
                )
                synthesis = await self._execute_agent_isolated(routine, injected_prompt)
                final_output = synthesis

                notification = f"⚡ Routine '{routine.nome}' ({routine.agente}):\n\n{final_output}"
                await self._dispatch_routine_result(routine, notification)
                await self._record_causal_trace(
                    routine=routine,
                    tool_called=tool_called,
                    tool_args=tool_args_used,
                    synthesis=final_output,
                )
                await self.emit_event(
                    SchedulerEvent(
                        event_type=SchedulerEventType.ROUTINE_COMPLETED,
                        agent=routine.agente,
                        channel=routine.canale,
                        data={
                            "routine_id": routine.id,
                            "nome": routine.nome,
                            "tipo": routine.tipo,
                            "output": final_output,
                            "success": True,
                        },
                    )
                )

            elif routine.tipo == "pipeline":
                steps = routine.pipeline or routine.tools or []
                step_results = []
                prev_output = ""

                for idx, step in enumerate(steps, 1):
                    if isinstance(step, dict):
                        tool_name = step.get("tool") or step.get("name") or ""
                        raw_args = step.get("tool_args") if "tool_args" in step else step.get("args")
                        req_prev = step.get("requires_prev_success", False)
                    else:
                        tool_name = str(step)
                        raw_args = None
                        req_prev = False

                    if req_prev and step_results and not step_results[-1]["success"]:
                        logger.warning(
                            "Pipeline '%s' step %d (%s) skipped: previous step failed.",
                            routine.id, idx, tool_name
                        )
                        step_results.append({
                            "step": idx,
                            "tool": tool_name,
                            "success": False,
                            "error": "Skipped: previous dependency failed",
                        })
                        continue

                    resolved_args = self._resolve_pipeline_args(raw_args, prev_output)

                    try:
                        tool_res = await self._execute_tool_deterministic(tool_name, resolved_args, routine.agente)
                        is_success = getattr(tool_res, "success", not (isinstance(tool_res, str) and tool_res.startswith("[Tool '")))

                        if is_success:
                            out_str = str(getattr(tool_res, "output", tool_res))
                            err_str = None
                            step_results.append({
                                "step": idx,
                                "tool": tool_name,
                                "success": True,
                                "output": out_str,
                            })
                            prev_output = out_str
                        else:
                            err_str = str(getattr(tool_res, "error", None) or (tool_res if isinstance(tool_res, str) else "Errore sconosciuto"))
                            out_str = str(getattr(tool_res, "output", ""))
                            logger.error(
                                "Pipeline routine '%s' step %d ('%s') failed: %s",
                                routine.id, idx, tool_name, err_str or out_str
                            )
                            step_results.append({
                                "step": idx,
                                "tool": tool_name,
                                "success": False,
                                "error": err_str or out_str,
                            })
                    except Exception as step_exc:
                        logger.error(
                            "Pipeline routine '%s' step %d ('%s') raised exception: %s",
                            routine.id, idx, tool_name, step_exc, exc_info=True
                        )
                        step_results.append({
                            "step": idx,
                            "tool": tool_name,
                            "success": False,
                            "error": str(step_exc),
                        })

                ok_count = sum(1 for s in step_results if s["success"])
                total_count = len(step_results)
                summary_lines = [f"Pipeline '{routine.nome}' completata ({ok_count}/{total_count} passi con successo):"]
                for s in step_results:
                    icon = "✅" if s["success"] else "❌"
                    detail = s.get("output") if s["success"] else s.get("error")
                    short_detail = (str(detail)[:120] + "...") if detail and len(str(detail)) > 120 else str(detail)
                    summary_lines.append(f"• Passo {s['step']} [{s['tool']}]: {icon} {short_detail}")
                final_output = "\n".join(summary_lines)

                notification = f"⛓️ Routine Pipeline '{routine.nome}':\n\n{final_output}"
                await self._dispatch_routine_result(routine, notification)
                await self._record_causal_trace(
                    routine=routine,
                    tool_called=f"pipeline[{', '.join(s['tool'] for s in step_results)}]",
                    tool_args=None,
                    synthesis=final_output,
                )
                await self.emit_event(
                    SchedulerEvent(
                        event_type=SchedulerEventType.ROUTINE_COMPLETED,
                        agent=routine.agente,
                        channel=routine.canale,
                        data={
                            "routine_id": routine.id,
                            "nome": routine.nome,
                            "tipo": routine.tipo,
                            "output": final_output,
                            "step_results": step_results,
                            "success": ok_count == total_count,
                        },
                    )
                )
            else:
                raise ValidationError(f"Tipo routine non supportato: '{routine.tipo}'", field="tipo")

        except Exception as e:
            logger.error("Error executing routine %s: %s", routine.id, e, exc_info=True)
            final_output = f"❌ Errore durante l'esecuzione della routine '{routine.nome}': {e}"
            await self._dispatch_routine_result(routine, final_output)
            await self.emit_event(
                SchedulerEvent(
                    event_type=SchedulerEventType.ROUTINE_FAILED,
                    agent=routine.agente,
                    channel=routine.canale,
                    data={
                        "routine_id": routine.id,
                        "nome": routine.nome,
                        "tipo": routine.tipo,
                        "error": str(e),
                        "success": False,
                    },
                )
            )
        finally:
            now = datetime.now().astimezone()
            routine.last_run = now.isoformat()
            if routine.ripeti:
                routine.next_run = compute_next_run(routine.quando, routine.ripeti, base_dt=now).isoformat()
                routine.status = "pending"
            else:
                routine.status = "completed"
                routine.enabled = False
            self._save_routines()

        return final_output

    def skip_routine(self, routine_id: str) -> bool:
        """Skip current execution of a routine (when user clicks [❌ Salta] on Telegram)."""
        routine = self.routines.get(routine_id)
        if not routine:
            return False

        now = datetime.now().astimezone()
        if routine.ripeti:
            routine.next_run = compute_next_run(routine.quando, routine.ripeti, base_dt=now).isoformat()
            routine.status = "pending"
        else:
            routine.status = "completed"
            routine.enabled = False

        self._save_routines()
        logger.info("Routine %s skipped by user. Next run: %s", routine.id, routine.next_run)
        return True

    def toggle_routine(self, routine_id: str) -> bool:
        """Toggle routine enabled/disabled state."""
        routine = self.routines.get(routine_id)
        if not routine:
            raise ValidationError(f"Routine '{routine_id}' non trovata.", field="routine_id")

        routine.enabled = not routine.enabled
        if routine.enabled:
            now = datetime.now().astimezone()
            routine.next_run = compute_next_run(routine.quando, routine.ripeti, base_dt=now).isoformat()
            routine.status = "pending"

        self._save_routines()
        logger.info("Routine %s toggled: enabled=%s", routine.id, routine.enabled)
        return routine.enabled

    def add_or_update_routine(self, data: Dict[str, Any]) -> RoutineEntry:
        """Add a new routine or update an existing one, validating fields and saving to YAML."""
        entry = RoutineEntry.from_dict(data)
        if not entry.next_run and entry.enabled:
            now = datetime.now().astimezone()
            entry.next_run = compute_next_run(entry.quando, entry.ripeti, base_dt=now).isoformat()

        self.routines[entry.id] = entry
        self._save_routines()
        logger.info("Added or updated routine %s ('%s')", entry.id, entry.nome)
        return entry

    def get_routine(self, routine_id: str) -> Optional[RoutineEntry]:
        """Retrieve routine by ID."""
        return self.routines.get(routine_id)

    def get_routines(self) -> List[RoutineEntry]:
        """Return list of all registered routines sorted by name."""
        return sorted(list(self.routines.values()), key=lambda r: r.nome)

    def delete_routine(self, routine_id: str) -> bool:
        """Delete a routine by ID and persist changes to routines.yaml."""
        if routine_id in self.routines:
            del self.routines[routine_id]
            self._save_routines()
            logger.info("Deleted routine %s", routine_id)
            return True
        return False

    @staticmethod
    def _resolve_pipeline_args(raw_args: Any, prev_output: Any) -> Any:
        """Deterministically and recursively interpolate {prev_output} and {last_output} placeholders."""
        if raw_args is None:
            return None
        prev_str = str(prev_output) if prev_output is not None else ""
        if isinstance(raw_args, str):
            return raw_args.replace("{prev_output}", prev_str).replace("{last_output}", prev_str)
        if isinstance(raw_args, dict):
            return {
                k: BackgroundScheduler._resolve_pipeline_args(v, prev_output)
                for k, v in raw_args.items()
            }
        if isinstance(raw_args, list):
            return [
                BackgroundScheduler._resolve_pipeline_args(elem, prev_output)
                for elem in raw_args
            ]
        return raw_args

    # -------------------------------------------------------------------------
    # Autonomous Heartbeat Engine (Multi-Agent & Quiet-by-Default)
    # -------------------------------------------------------------------------

    async def trigger_heartbeat(self, manual_force: bool = False) -> Dict[str, Any]:
        """
        Execute an autonomous heartbeat turn for all enabled agents.
        Applies anti-overlap, forced tools pre-fetch, silence token check,
        and selective causal tracing.
        """
        if self._heartbeat_in_progress:
            logger.warning("Heartbeat cycle skipped: previous heartbeat turn is still in progress.")
            return {"status": "skipped", "reason": "already_in_progress"}

        if not manual_force and not self.heartbeat_config.enabled:
            return {"status": "disabled"}

        self._heartbeat_in_progress = True
        now = datetime.now().astimezone()
        now_iso = now.isoformat()
        now_hhmm = now.strftime("%H:%M")

        results: Dict[str, Any] = {}

        try:
            logger.info("Starting Heartbeat cycle (manual_force=%s)...", manual_force)
            enabled_agents = [a for a in self.heartbeat_config.agents if a.enabled]
            if not enabled_agents:
                logger.info("No enabled agents configured for Heartbeat.")
                state_payload = {
                    "timestamp": now_iso,
                    "status": "completed",
                    "agents": {},
                    "message": "Nessun agente abilitato configurato.",
                }
                self._save_heartbeat_state(state_payload)
                return state_payload

            from core.subagents.runner import SubagentRunner

            hb_sess_dir = Paths.sessions / "heartbeat"
            hb_sess_dir.mkdir(parents=True, exist_ok=True)

            for agent_cfg in enabled_agents:
                agent_name = agent_cfg.agente
                logger.info("Executing Heartbeat for agent '%s'...", agent_name)

                # 1. Pre-fetch forced_tools if configured
                forced_outputs: List[str] = []
                for ft in agent_cfg.forced_tools:
                    if not isinstance(ft, dict):
                        continue
                    t_name = ft.get("tool") or ft.get("name")
                    t_args = ft.get("args") or ft.get("tool_args")
                    if t_name:
                        try:
                            t_res = await self._execute_tool_deterministic(t_name, t_args, agent_name)
                            forced_outputs.append(f"--- Output Tool '{t_name}' ---\n{t_res}")
                        except Exception as e:
                            logger.error("Error executing forced tool '%s' for agent '%s': %s", t_name, agent_name, e)
                            forced_outputs.append(f"--- Output Tool '{t_name}' ---\n[Errore esecuzione: {e}]")

                # 2. Build user turn message (leaving System Prompt untouched to preserve KV Cache hits)
                prompt_parts: List[str] = []
                if forced_outputs:
                    prompt_parts.append("### DATI PRE-FETCHATI DAI TOOL\n" + "\n\n".join(forced_outputs))
                if agent_cfg.checklist:
                    prompt_parts.append(f"### CHECKLIST OPERATIVA HEARTBEAT\n{agent_cfg.checklist.strip()}")

                silence_token = self.heartbeat_config.silence_token
                directive = (
                    f"[DIRETTIVA DI PROTOCOLLO HEARTBEAT]\n"
                    f"Se hai completato tutte le verifiche e non ci sono azioni richieste, anomalie o novità/task completati da segnalare all'utente, rispondi ESCLUSIVAMENTE con il token: {silence_token}\n"
                    f"Non aggiungere convenevoli, preamboli o altro testo se non vi sono comunicazioni urgenti o utili per l'utente."
                )
                prompt_parts.append(directive)
                user_turn_prompt = "\n\n".join(prompt_parts)

                # 3. Execute in isolated ephemeral session
                session_id = f"sess_hb_{agent_name}_{uuid.uuid4().hex[:6]}"
                session_file = hb_sess_dir / f"{session_id}.json"

                runner = SubagentRunner(
                    agente=agent_name,
                    compito=user_turn_prompt,
                    config=self._config,
                    dispatcher=self._dispatcher,
                    memory_mgr=self._memory_mgr,
                )

                try:
                    response = await runner.run()
                except Exception as e:
                    logger.error("Heartbeat execution failed for agent '%s': %s", agent_name, e)
                    response = f"[Errore durante l'esecuzione dell'heartbeat: {e}]"

                # 4. Check Silence Protocol
                is_silent = (silence_token in response)

                if is_silent:
                    logger.info("Heartbeat for agent '%s' completed silently (%s).", agent_name, silence_token)
                    if session_file.exists():
                        session_file.unlink(missing_ok=True)
                    results[agent_name] = {
                        "status": "SILENT_OK",
                        "timestamp": now_iso,
                    }
                else:
                    logger.info("Heartbeat for agent '%s' produced operational notification!", agent_name)
                    target_ch = agent_cfg.canale or self.heartbeat_config.default_channel or "telegram"
                    notif_text = f"💓 [Heartbeat - {agent_name}]\n{response}"

                    if self._channel_manager:
                        try:
                            await self._channel_manager.send_proactive_message(
                                channel_name=target_ch,
                                agent_name=agent_name,
                                text=notif_text,
                            )
                        except Exception as e:
                            logger.error("Failed sending proactive heartbeat notification for %s: %s", agent_name, e)
                    else:
                        print(f"\n{notif_text}\n")

                    # Record compact causal trace in active user session
                    trace_text = (
                        f"[💓 Heartbeat {agent_name} alle {now_hhmm}]\n"
                        f"Notifica: {response}"
                    )
                    await self._record_heartbeat_trace(trace_text)

                    results[agent_name] = {
                        "status": "NOTIFIED",
                        "timestamp": now_iso,
                        "message": response,
                    }

            state_payload = {
                "timestamp": now_iso,
                "status": "completed",
                "agents": results,
            }
            self._save_heartbeat_state(state_payload)
            return state_payload

        finally:
            self._heartbeat_in_progress = False

    def toggle_heartbeat(self) -> bool:
        """Toggle global heartbeat enabled state at runtime."""
        self.heartbeat_config.enabled = not self.heartbeat_config.enabled
        now = datetime.now().astimezone()
        if self.heartbeat_config.enabled:
            self.next_heartbeat = compute_next_heartbeat(
                self.heartbeat_config.interval_minutes,
                self.heartbeat_config.active_hours,
                base_dt=now,
            ).isoformat()
        self._save_heartbeat_config()
        logger.info("Heartbeat toggled: enabled=%s", self.heartbeat_config.enabled)
        return self.heartbeat_config.enabled

    def get_heartbeat_status(self) -> Dict[str, Any]:
        """Return comprehensive status dictionary of the Heartbeat system."""
        last_state = self._load_heartbeat_state()
        return {
            "enabled": self.heartbeat_config.enabled,
            "interval_minutes": self.heartbeat_config.interval_minutes,
            "active_hours": self.heartbeat_config.active_hours,
            "skip_on_overlap": self.heartbeat_config.skip_on_overlap,
            "silence_token": self.heartbeat_config.silence_token,
            "default_channel": self.heartbeat_config.default_channel,
            "next_heartbeat": self.next_heartbeat,
            "in_progress": self._heartbeat_in_progress,
            "agents": [a.to_dict() for a in self.heartbeat_config.agents],
            "last_state": last_state,
        }

    # -------------------------------------------------------------------------
    # Public Management API: Timers
    # -------------------------------------------------------------------------

    def schedule_timer(
        self,
        quando: str,
        messaggio: str,
        agente: str = "default",
        canale: str = "auto",
        chat_id: Optional[str] = None,
    ) -> TimerEntry:
        """Schedule a new deterministic timer."""
        now = datetime.now().astimezone()
        due_dt = self.parse_time(quando, now=now)
        timer_id = f"tm_{uuid.uuid4().hex[:6]}"

        entry = TimerEntry(
            id=timer_id,
            due_at=due_dt.isoformat(),
            created_at=now.isoformat(),
            messaggio=messaggio.strip(),
            agente=agente,
            canale=canale,
            chat_id=str(chat_id) if chat_id else None,
            status="pending",
        )
        self.timers[entry.id] = entry
        self._save_timers()
        logger.info(
            "Scheduled timer %s for %s (%s) [agent=%s, channel=%s]",
            entry.id,
            entry.due_at,
            entry.messaggio,
            entry.agente,
            entry.canale,
        )
        return entry

    def cancel_timer(self, timer_id: str) -> bool:
        """Cancel and delete a timer by ID from memory and disk."""
        if timer_id in self.timers:
            del self.timers[timer_id]
            self._save_timers()
            logger.info("Cancelled and removed timer %s", timer_id)
            return True
        return False

    def snooze_timer(self, timer_id: str, minutes: int) -> Optional[TimerEntry]:
        """
        Postpone a timer mathematically without LLM inference.
        Sets due_at = now + timedelta(minutes=minutes) and persists to disk.
        """
        now = datetime.now().astimezone()
        timer = self.timers.get(timer_id)
        if not timer:
            return None

        new_due = now + timedelta(minutes=minutes)
        timer.due_at = new_due.isoformat()
        timer.status = "pending"
        self._save_timers()
        logger.info(
            "Snoozed timer %s by %d min to %s",
            timer.id,
            minutes,
            timer.due_at,
        )
        return timer

    def get_timer(self, timer_id: str) -> Optional[TimerEntry]:
        """Retrieve timer by ID."""
        return self.timers.get(timer_id)

    def get_active_timers(
        self,
        agente: Optional[str] = None,
        chat_id: Optional[str] = None,
    ) -> List[TimerEntry]:
        """List active pending timers, optionally filtered by agent or chat_id."""
        results: List[TimerEntry] = []
        for timer in self.timers.values():
            if timer.status != "pending":
                continue
            if agente and timer.agente != agente:
                continue
            if chat_id and timer.chat_id != str(chat_id):
                continue
            results.append(timer)

        results.sort(key=lambda t: t.due_at)
        return results
