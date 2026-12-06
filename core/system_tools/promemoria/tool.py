"""Thin adapter for Promemoria (Timers) delegating all logic to BackgroundScheduler."""

from datetime import datetime
from typing import Any, Dict, List, Union

from core.common.actions import InteractiveAction
from core.dispatcher.base_tool import BaseTool, ToolResult
from core.scheduler import BackgroundScheduler


class PromemoriaTool(BaseTool):
    """Interfaccia sottile per gestire promemoria e timer deterministici."""

    name = "promemoria"
    aliases = ["sveglia"]
    user_command = True
    description = "Gestisce promemoria e timer deterministici: crea, elenca, posticipa (snooze) o cancella."
    reflex_criteria = "impostare, avviare, elencare, posticipare o cancellare un timer, conto alla rovescia, sveglia o promemoria a tempo"
    parameters = {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["set", "create", "list", "get", "cancel", "snooze"], "default": "set"},
            "quando": {"type": "string", "description": "Intervallo o orario (es. 'in 10m', '19:00', 'domani 08:30')."},
            "messaggio": {"type": "string", "description": "Testo del promemoria."},
            "canale": {"type": "string", "default": "auto"},
            "timer_id": {"type": "string"},
            "minutes": {"type": "integer", "description": "Minuti di posticipo per action='snooze'."},
        },
    }

    def get_primary_parameter(self) -> str:
        return "quando"

    def parse_cli_args(self, raw: Union[str, list, dict]) -> Dict[str, Any]:
        if isinstance(raw, dict):
            return raw
        txt = " ".join(str(x) for x in raw).strip() if isinstance(raw, list) else str(raw).strip()
        if not txt:
            return {"action": "list"}
        parts = txt.split()
        head = parts[0].lower()
        if head in ("list", "ls"):
            return {"action": "list"}
        if head in ("cancel", "rm", "delete", "elimina") and len(parts) > 1:
            return {"action": "cancel", "timer_id": parts[1].strip()}
        if head == "snooze" and len(parts) >= 2:
            mins = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 5
            return {"action": "snooze", "timer_id": parts[1].strip(), "minutes": mins}
        if head == "in":
            p = txt.split(None, 2)
            if len(p) >= 3:
                return {"action": "set", "quando": f"{p[0]} {p[1]}", "messaggio": p[2]}
        p2 = txt.split(None, 1)
        return {"action": "set", "quando": p2[0], "messaggio": p2[1] if len(p2) > 1 else "Promemoria"}

    async def execute(self, args: Dict[str, Any], agent_name: str = "default", execution_context: Any = None) -> ToolResult:
        sched = BackgroundScheduler.get_instance()
        if not sched:
            return ToolResult(success=False, output="❌ Scheduler non disponibile.", error="unavailable")

        action = str(args.get("action") or ("set" if "quando" in args else "list")).lower().strip()
        t_id = str(args.get("timer_id") or args.get("id") or "").strip()

        if action == "list":
            timers_obj = sched.get_active_timers()
            timers = [t.to_dict() if hasattr(t, "to_dict") else t.__dict__ for t in timers_obj]
            if not timers_obj:
                return ToolResult(success=True, output="ℹ️ Nessun promemoria attivo.", data={"timers": []})
            lines = ["⏱️ **PROMEMORIA ATTIVI:**"]
            actions: List[Dict[str, Any]] = []
            for idx, t in enumerate(timers_obj):
                try:
                    due_str = datetime.fromisoformat(t.due_at).strftime("%d/%m %H:%M:%S")
                except Exception:
                    due_str = t.due_at
                lines.append(f"- `[{t.id}]` ⏰ **{due_str}**: {t.messaggio} *(agente: {t.agente}, canale: {t.canale})*")
                actions.append(InteractiveAction(id=f"prom_done_{t.id}", label=f"✅ Elimina {t.id}", command=f"/promemoria cancel {t.id}", callback_data=f"timer_done_{t.id}", row=idx).to_dict())
                actions.append(InteractiveAction(id=f"prom_snz_{t.id}", label=f"💤 +5m {t.id}", command=f"/promemoria snooze {t.id} 5", callback_data=f"timer_snooze_{t.id}_5", row=idx).to_dict())
            return ToolResult(success=True, output="\n".join(lines), data={"timers": timers, "actions": actions})

        if action in ("cancel", "delete", "remove"):
            ok = sched.cancel_timer(t_id)
            return ToolResult(success=ok, output=f"{'✅' if ok else '❌'} Promemoria `{t_id}` {'annullato' if ok else 'non trovato'}.")

        if action == "snooze":
            mins = int(args.get("minutes", 5) or 5)
            snoozed = sched.snooze_timer(t_id, mins)
            if not snoozed:
                return ToolResult(success=False, output=f"❌ Promemoria `{t_id}` non trovato.", error="not_found")
            return ToolResult(success=True, output=f"💤 Promemoria `{t_id}` posticipato di {mins}m (nuova scadenza: {snoozed.due_at}).")

        if action == "get":
            t = sched.get_timer(t_id)
            return ToolResult(success=bool(t), output=str(t) if t else "❌ Promemoria non trovato.", data={"timer": t.to_dict(), "id": t.id} if t else None)

        canale = args.get("canale", "auto")
        chat_id = None
        if execution_context and getattr(execution_context, "client_id", "") and str(execution_context.client_id).startswith("tg_"):
            chat_id = str(execution_context.client_id).replace("tg_", "")
            if canale == "auto":
                canale = "telegram"
        entry = sched.schedule_timer(str(args.get("quando", "")).strip(), str(args.get("messaggio", "")).strip(), agente=agent_name, canale=canale, chat_id=chat_id)
        return ToolResult(success=True, output=f"✅ Promemoria impostato! `[{entry.id}]` {entry.due_at}: {entry.messaggio}", data={"id": entry.id})
