"""Subagent runner and execution engine for CecioClaw delegation.

Manages isolated execution of specialist agents (TalpaBot, RiccBot) and ephemeral
general workers (general_worker) with zero token pollution of the orchestrator context window.
"""

from __future__ import annotations

import asyncio
import copy
import logging
import threading
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from core.common import Paths
from core.config import ConfigStore, get_store
from core.dispatcher import ToolDispatcher
from core.engine.engine_manager import CecioEngine
from core.memory import MemoryManager

logger = logging.getLogger("cecioclaw.subagents.runner")


class SubagentConfigStore(ConfigStore):
    """Isolated ConfigStore clone that holds agent overrides without mutating global configuration."""

    def __init__(self, base_store: ConfigStore, overrides: Optional[Dict[str, Any]] = None):
        self._config_path = getattr(base_store, "_config_path", Paths.config)
        self._template_path = getattr(base_store, "_template_path", Paths.config_template)
        # Deep-copy raw config dictionary to avoid mutating the base store
        raw_source = getattr(base_store, "_raw", {})
        self._raw = copy.deepcopy(raw_source) if raw_source else {}
        self._template = getattr(base_store, "_template", {})

        self._lock = threading.RLock()
        self._callbacks_lock = threading.Lock()
        self._loop = None
        self._cache: Dict[str, Any] = {}
        self._callbacks = []
        self._reload_callback = None
        self._watching = False
        self._watch_thread = None

        if overrides:
            for key_path, val in overrides.items():
                self._apply_nested_override(key_path, val)

    def _apply_nested_override(self, key_path: str, val: Any) -> None:
        """Apply a dot-notation key override into self._raw."""
        parts = key_path.split(".")
        target = self._raw
        for part in parts[:-1]:
            if part not in target or not isinstance(target[part], dict):
                target[part] = {}
            target = target[part]
        target[parts[-1]] = val
        self._cache.clear()


class SubagentRunner:
    """Manages the lifecycle and execution of an isolated subagent turn."""

    def __init__(
        self,
        agente: str = "",
        compito: str = "",
        file_contesto: Optional[List[str]] = None,
        dettagli: str = "",
        depth: int = 0,
        timeout: float = 180.0,
        config: Optional[ConfigStore] = None,
        dispatcher: Optional[Any] = None,
        memory_mgr: Optional[Any] = None,
        parent_agent: str = "BradiBot",
        parent_client_id: Optional[str] = None,
    ):
        self.agente = agente
        self.compito = compito
        self.file_contesto = file_contesto or []
        self.dettagli = dettagli
        self.depth = depth
        self.timeout = timeout
        self.config = config
        self.dispatcher = dispatcher
        self.memory_mgr = memory_mgr
        self.parent_agent = parent_agent
        self.parent_client_id = parent_client_id

    def resolve_target_agent(self, name: str) -> str:
        """Resolve target agent name to a valid specialist or generic worker.
        
        Supports 'generico', 'general_worker', and registered specialist names.
        """
        raw_name = (name or "").strip()
        if not raw_name:
            raise ValueError("Nome agente destinatario non specificato.")

        lower_name = raw_name.lower()
        if lower_name in ("generico", "general_worker", "generic_worker", "generic", "worker"):
            return "general_worker"

        store = self.config or get_store()
        agents_dict = store.get_dict("agents") if store.has("agents") else {}

        # Exact match
        if raw_name in agents_dict:
            return raw_name

        # Case-insensitive match
        for existing_agent in agents_dict.keys():
            if existing_agent.lower() == lower_name:
                return existing_agent

        raise ValueError(
            f"Agente '{raw_name}' non riconosciuto. Agenti disponibili: "
            f"{', '.join(k for k in agents_dict.keys() if not k.startswith('<'))} o 'general_worker'/'generico'."
        )

    def build_subagent_prompt(self, compito: str, file_contesto: List[str], dettagli: str = "") -> str:
        """Build the full initial user prompt for the subagent, injecting directives and context files."""
        parts: List[str] = []

        # 1. Direttive esecutive in sola lettura
        directive_path = Paths.root / "main_workspace" / "_context" / "optional" / "subagent_directive.md"
        directive_content = ""
        if directive_path.exists():
            try:
                directive_content = directive_path.read_text(encoding="utf-8").strip()
            except Exception as e:
                logger.warning(f"Could not read subagent_directive.md: {e}")

        if directive_content:
            parts.append(
                f"### DIRETTIVE SUBAGENTE (main_workspace/_context/optional/subagent_directive.md)\n"
                f"{directive_content}"
            )

        # 2. Compito delegato
        task_block = f"### COMPITO DELEGATO\n{compito.strip()}"
        if dettagli and dettagli.strip():
            task_block += f"\n\n### DETTAGLI ADDIZIONALI\n{dettagli.strip()}"
        parts.append(task_block)

        # 3. File di contesto allegati
        if file_contesto:
            context_files_parts = []
            for item in file_contesto:
                raw_item = str(item).strip()
                if not raw_item:
                    continue
                file_p = Path(raw_item)
                if not file_p.is_absolute():
                    file_p = (Paths.root / file_p).resolve()

                if file_p.exists() and file_p.is_file():
                    try:
                        content = file_p.read_text(encoding="utf-8")
                        # Truncate extremely large context files (> 50k chars) to prevent overflow
                        if len(content) > 50000:
                            content = content[:50000] + "\n... [CONTENUTO TRONCATO PER DIMENSIONE] ..."
                        context_files_parts.append(f"--- File: {raw_item} ---\n{content}")
                    except Exception as e:
                        context_files_parts.append(f"--- File: {raw_item} ---\n[Errore nella lettura del file: {e}]")
                else:
                    context_files_parts.append(f"--- File: {raw_item} ---\n[File non trovato nel filesystem]")

            if context_files_parts:
                parts.append("### FILE DI CONTESTO ALLEGATI\n" + "\n\n".join(context_files_parts))

        return "\n\n".join(parts)

    async def run(
        self,
        agente: Optional[str] = None,
        compito: Optional[str] = None,
        file_contesto: Optional[List[str]] = None,
        dettagli: Optional[str] = None,
        timeout: Optional[float] = None,
    ) -> str:
        """Execute the delegated task in an isolated engine instance and return the structured synthesis."""
        target_agent_raw = agente if agente is not None else self.agente
        task_desc = compito if compito is not None else self.compito
        context_files = file_contesto if file_contesto is not None else self.file_contesto
        additional_details = dettagli if dettagli is not None else self.dettagli
        effective_timeout = timeout if timeout is not None else self.timeout

        # Anti-recursion guard (max_depth = 1)
        if self.depth >= 1:
            logger.warning("Delegation anti-recursion guard triggered (depth=%d >= 1)", self.depth)
            return (
                "**Esito:** Fallito (Recursion Denied)\n"
                "**Sintesi Esecutiva:** Violazione guardrail anti-ricorsione: un subagente (depth >= 1) non può delegare ulteriori compiti.\n"
                "**Dati / Dettagli Chiave:** `max_depth = 1` imposto dal Delegation Engine.\n"
                "**File Generati / Modificati:** Nessuno."
            )

        # Resolve target agent
        try:
            target_agent = self.resolve_target_agent(target_agent_raw)
        except ValueError as e:
            return (
                f"**Esito:** Fallito\n"
                f"**Sintesi Esecutiva:** Destinatario della delega non valido: {e}\n"
                f"**Dati / Dettagli Chiave:** Impossibile allocare subagente per '{target_agent_raw}'.\n"
                f"**File Generati / Modificati:** Nessuno."
            )

        base_store = self.config or get_store()

        # Build isolated configuration store
        overrides: Dict[str, Any] = {}
        if target_agent == "general_worker":
            # Ephemeral lightweight worker configuration
            def_model = base_store.get_default("global.default_model", "LMStudio/Qwen3.6-35b-general")
            overrides["agents.general_worker"] = {
                "model": def_model,
                "working_dir": "main_workspace",
                "shared_dirs": [
                    "main_workspace/ResearchResults",
                    "main_workspace/data",
                ],
                "load_optional_context": ["subagent_directive.md"],
                "tools": {
                    "read_file": {},
                    "write_file": {},
                    "list_directory": {},
                },
                "new_session_on_startup": True,
                "summarize_sessions_on_startup": False,
            }
        else:
            # Specialist agent (TalpaBot, RiccBot): strip 'delega' and inject subagent_directive.md
            spec_tools = base_store.get_dict(f"agents.{target_agent}.tools") if base_store.has(f"agents.{target_agent}.tools") else {}
            filtered_tools = {
                k: v for k, v in spec_tools.items()
                if k not in ("delega", "delega_task")
            }
            overrides[f"agents.{target_agent}.tools"] = filtered_tools

            # Ensure subagent_directive.md is in load_optional_context
            curr_opt = base_store.get_default(f"agents.{target_agent}.load_optional_context", [])
            if isinstance(curr_opt, str):
                curr_opt = [curr_opt]
            curr_opt = list(curr_opt)
            if "subagent_directive.md" not in curr_opt:
                curr_opt.append("subagent_directive.md")
            overrides[f"agents.{target_agent}.load_optional_context"] = curr_opt
            overrides[f"agents.{target_agent}.new_session_on_startup"] = True

        sub_store = SubagentConfigStore(base_store, overrides)

        # Create subagent dispatcher with anti-recursion enforcement
        sub_dispatcher = ToolDispatcher()
        sub_dispatcher._config = sub_store
        if self.dispatcher and getattr(self.dispatcher, "tools_registry", None):
            sub_dispatcher.tools_registry = dict(self.dispatcher.tools_registry)
            sub_dispatcher.command_aliases = dict(self.dispatcher.command_aliases)
        else:
            await sub_dispatcher.load_tools()

        sub_mem_mgr = self.memory_mgr or MemoryManager(sub_store)

        # Unique subagent client ID
        unique_id = uuid.uuid4().hex[:8]
        client_id = f"sub_{target_agent}_{unique_id}"

        sub_engine = CecioEngine(config=sub_store, client_id=client_id, agent_name=target_agent)

        task_prompt = self.build_subagent_prompt(task_desc, context_files, additional_details)

        captured_replies: List[str] = []

        async def capture_reply(text: str):
            if text and text.strip():
                captured_replies.append(text.strip())

        start_time = asyncio.get_running_loop().time()
        logger.info(
            "[SubagentRunner] 🚀 Avvio subagente '%s' (tipo: %s | sub_id: %s) richiesto da '%s' (chat/client: %s)",
            target_agent,
            "generico" if target_agent == "general_worker" else "specialista",
            client_id,
            self.parent_agent,
            self.parent_client_id or "sconosciuto",
        )
        logger.info("[SubagentRunner] 📋 Compito assegnato: %s", task_desc.strip().replace("\n", " ")[:160])
        if context_files:
            logger.info("[SubagentRunner] 📁 File contesto allegati (%d): %s", len(context_files), context_files)

        try:
            await asyncio.wait_for(
                sub_engine.process_input(
                    task_prompt,
                    dispatcher=sub_dispatcher,
                    memory_mgr=sub_mem_mgr,
                    reply_callback=capture_reply,
                ),
                timeout=effective_timeout,
            )
        except asyncio.TimeoutError:
            elapsed = asyncio.get_running_loop().time() - start_time
            logger.error("[SubagentRunner] ⏱️ Timeout subagente '%s' dopo %.2fs (limite %ss)", target_agent, elapsed, effective_timeout)
            await sub_engine.abort_current_turn()
            return (
                f"**Esito:** Fallito (Timeout)\n"
                f"**Sintesi Esecutiva:** L'esecuzione del subagente '{target_agent}' ha superato il timeout massimo configurato ({effective_timeout}s).\n"
                f"**Dati / Dettagli Chiave:** Operazione interrotta per salvaguardare la reattività dell'orchestratore.\n"
                f"**File Generati / Modificati:** Nessuno."
            )
        except Exception as e:
            elapsed = asyncio.get_running_loop().time() - start_time
            logger.error("[SubagentRunner] ❌ Errore esecuzione subagente '%s' dopo %.2fs: %s", target_agent, elapsed, e, exc_info=True)
            return (
                f"**Esito:** Fallito (Errore)\n"
                f"**Sintesi Esecutiva:** Si è verificato un errore durante l'esecuzione del subagente '{target_agent}': {e}\n"
                f"**Dati / Dettagli Chiave:** Dettagli eccezione: {type(e).__name__}.\n"
                f"**File Generati / Modificati:** Nessuno."
            )
        finally:
            await sub_engine.close()

        elapsed = asyncio.get_running_loop().time() - start_time

        # Extract final synthesis
        final_text = ""
        if captured_replies:
            final_text = captured_replies[-1]
        else:
            # Fallback to last assistant message in engine context window
            for msg in reversed(sub_engine.context_window):
                if msg.get("role") == "assistant" and msg.get("content"):
                    final_text = str(msg["content"]).strip()
                    break

        if not final_text:
            final_text = (
                f"**Esito:** Completato\n"
                f"**Sintesi Esecutiva:** Il subagente '{target_agent}' ha completato il compito senza emettere testo aggiuntivo.\n"
                f"**Dati / Dettagli Chiave:** Esecuzione regolare dei tool conclusa.\n"
                f"**File Generati / Modificati:** Nessuno specificato."
            )

        logger.info(
            "[SubagentRunner] ✅ Completato subagente '%s' (sub_id: %s) in %.2fs per '%s' (chat/client: %s) | Output: %d caratteri",
            target_agent,
            client_id,
            elapsed,
            self.parent_agent,
            self.parent_client_id or "sconosciuto",
            len(final_text),
        )
        return final_text
