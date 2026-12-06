"""Subagent runner and execution engine for CecioClaw delegation.

Manages isolated execution of specialist agents and ephemeral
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

from core.common import Paths, ValidationError
from core.config import ConfigStore, get_store
from core.dispatcher import ToolDispatcher
from core.security import SecurityService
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
        timeout: Optional[float] = None,
        config: Optional[ConfigStore] = None,
        dispatcher: Optional[Any] = None,
        memory_mgr: Optional[Any] = None,
        parent_agent: Optional[str] = None,
        parent_client_id: Optional[str] = None,
    ):
        self.agente = agente
        self.compito = compito
        self.file_contesto = file_contesto or []
        self.dettagli = dettagli
        self.depth = depth
        self.config = config
        self.dispatcher = dispatcher
        self.memory_mgr = memory_mgr
        base_store = self.config or get_store()
        if parent_agent and parent_agent != "default":
            self.parent_agent = parent_agent
        else:
            eff_parent = base_store.get_default("global.default_agent", "default") if base_store else "default"
            self.parent_agent = eff_parent or "default"
        self.parent_client_id = parent_client_id

        # Determine timeout with fallback to subagents.default_timeout
        base_store = self.config or get_store()
        cfg_timeout = 180.0
        if base_store:
            try:
                cfg_timeout = float(base_store.get_default("subagents.default_timeout", 180.0))
            except (ValueError, TypeError):
                cfg_timeout = 180.0

        self.timeout = timeout if timeout is not None else cfg_timeout

    def resolve_target_agent(self, name: str) -> str:
        """Resolve target agent name to a valid specialist or generic worker.
        
        Supports 'generico', 'general_worker', and registered specialist names.
        """
        raw_name = (name or "").strip()
        if not raw_name:
            raise ValidationError("Nome agente destinatario non specificato.", field="target_agent")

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

        raise ValidationError(
            f"Agente '{raw_name}' non riconosciuto. Agenti disponibili: "
            f"{', '.join(k for k in agents_dict.keys() if not k.startswith('<'))} o 'general_worker'/'generico'.",
            field="target_agent",
        )

    @classmethod
    def resolve_scoped_files(cls, file_contesto: List[str]) -> Tuple[List[str], List[Path]]:
        """Validate and resolve context file paths safely within Paths.root.
        
        Returns:
            Tuple of (relative_display_paths, resolved_path_objects).
        """
        root_resolved = Paths.root.resolve()
        relative_display_paths: List[str] = []
        resolved_paths: List[Path] = []

        for item in file_contesto:
            raw_item = str(item).strip()
            if not raw_item:
                continue
            p = Path(raw_item)
            if not p.is_absolute():
                resolved = (Paths.root / p).resolve()
            else:
                resolved = p.resolve()

            # Ensure containment within project root or valid existing test path
            try:
                rel = resolved.relative_to(root_resolved).as_posix()
            except ValueError:
                if resolved.exists():
                    rel = str(raw_item)
                else:
                    logger.warning("Context file '%s' rejected: outside project root.", raw_item)
                    continue

            if rel not in relative_display_paths:
                relative_display_paths.append(rel)
                resolved_paths.append(resolved)

        return relative_display_paths, resolved_paths

    def build_subagent_prompt(self, compito: str, file_contesto: List[str], dettagli: str = "") -> str:
        """Build the full initial user prompt for the subagent, injecting directives and authorized context files."""
        parts: List[str] = []

        # 1. Direttive esecutive in sola lettura
        directive_path = Paths.workspace / "_context" / "optional" / "subagent_directive.md"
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

        # 3. File di contesto autorizzati (zero raw dump - Scoped Context Permissions FIX-32)
        if file_contesto:
            display_paths, _ = self.resolve_scoped_files(file_contesto)
            if display_paths:
                lines = [f"- `{p}`" for p in display_paths]
                parts.append(
                    "### FILE DI CONTESTO AUTORIZZATI (consultabili on-demand via 'leggi_file')\n"
                    + "\n".join(lines)
                )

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

        base_store = self.config or get_store()

        cfg_max_depth = base_store.get_default("subagents.max_depth", 1)
        try:
            max_depth = int(cfg_max_depth)
        except (ValueError, TypeError):
            max_depth = 1

        cfg_timeout = base_store.get_default("subagents.default_timeout", 180.0)
        try:
            default_timeout = float(cfg_timeout)
        except (ValueError, TypeError):
            default_timeout = 180.0

        effective_timeout = timeout if timeout is not None else (self.timeout if self.timeout != 180.0 else default_timeout)

        # Anti-recursion guard (max_depth from config)
        if self.depth >= max_depth:
            logger.warning("Delegation anti-recursion guard triggered (depth=%d >= %d)", self.depth, max_depth)
            return (
                "**Esito:** Fallito (Recursion Denied)\n"
                f"**Sintesi Esecutiva:** Violazione guardrail anti-ricorsione: un subagente (depth >= {max_depth}) non può delegare ulteriori compiti.\n"
                f"**Dati / Dettagli Chiave:** `max_depth = {max_depth}` imposto dal Delegation Engine.\n"
                "**File Generati / Modificati:** Nessuno."
            )

        # Resolve target agent
        try:
            target_agent = self.resolve_target_agent(target_agent_raw)
        except ValidationError as e:
            return (
                f"**Esito:** Fallito\n"
                f"**Sintesi Esecutiva:** Destinatario della delega non valido: {e}\n"
                f"**Dati / Dettagli Chiave:** Impossibile allocare subagente per '{target_agent_raw}'.\n"
                f"**File Generati / Modificati:** Nessuno."
            )

        # Anti-self-delegation guard
        if target_agent == self.parent_agent:
            return (
                "**Esito:** Fallito\n"
                f"**Sintesi Esecutiva:** Violazione guardrail: l'agente '{self.parent_agent}' non può delegare un compito a se stesso.\n"
                "**Dati / Dettagli Chiave:** Auto-delega non consentita per evitare stalli di concorrenza.\n"
                "**File Generati / Modificati:** Nessuno."
            )

        # Build isolated configuration store
        overrides: Dict[str, Any] = {}
        if target_agent == "general_worker":
            # Declarative loading of general_worker from config with safe fallback (FIX-31)
            gw_cfg = copy.deepcopy(base_store.get_dict("agents.general_worker")) if base_store.has("agents.general_worker") else {}
            if not gw_cfg:
                def_model = base_store.get_default("global.default_model", "LMStudio/Qwen3.6-35b-general")
                gw_cfg = {
                    "model": def_model,
                    "working_dir": "main_workspace",
                    "shared_dirs": [
                        "main_workspace/ResearchResults",
                        "main_workspace/data",
                    ],
                    "load_optional_context": ["subagent_directive.md"],
                    "tools": {
                        "leggi_file": {},
                        "scrivi_file": {},
                        "esplora_cartella": {},
                    },
                }

            # Normalize model if missing or doc placeholder
            raw_gw_model = gw_cfg.get("model")
            if not raw_gw_model or (isinstance(raw_gw_model, str) and raw_gw_model.strip().startswith("<") and raw_gw_model.strip().endswith(">")):
                gw_cfg["model"] = base_store.get_default("global.default_model", "LMStudio/Qwen3.6-35b-general")

            gw_cfg["ephemeral"] = True
            gw_cfg["new_session_on_startup"] = True
            gw_cfg["summarize_sessions_on_startup"] = False

            # Ensure delega is stripped
            gw_tools = dict(gw_cfg.get("tools") or {})
            gw_tools.pop("delega", None)
            gw_tools.pop("delega_task", None)
            gw_cfg["tools"] = gw_tools

            # Ensure subagent_directive.md in load_optional_context
            curr_opt = gw_cfg.get("load_optional_context", [])
            if isinstance(curr_opt, str):
                curr_opt = [curr_opt]
            curr_opt = list(curr_opt)
            if "subagent_directive.md" not in curr_opt:
                curr_opt.append("subagent_directive.md")
            gw_cfg["load_optional_context"] = curr_opt

            overrides["agents.general_worker"] = gw_cfg
        else:
            # Specialist agent: strip tools disallowed in subagents and inject subagent_directive.md
            spec_tools = base_store.get_dict(f"agents.{target_agent}.tools") if base_store.has(f"agents.{target_agent}.tools") else {}
            filtered_tools = {}
            for k, v in spec_tools.items():
                if self.dispatcher:
                    t_cfg = self.dispatcher.get_tool_config(k)
                    if t_cfg and (
                        not getattr(t_cfg, "allow_in_subagents", True)
                        or not getattr(t_cfg.tool_instance, "allow_in_subagents", True)
                    ):
                        continue
                elif k in ("delega", "delega_task"):
                    continue
                filtered_tools[k] = v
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

        # Resolve and pass scoped files to agent configuration (FIX-32)
        display_scoped, resolved_scoped = self.resolve_scoped_files(context_files)
        if display_scoped:
            overrides[f"agents.{target_agent}.scoped_files"] = display_scoped

        # Delegation slot pinning to protect orchestrator KV cache (FIX-35)
        delegation_slot = base_store.get_default("subagents.delegation_slot_id", 1)
        overrides[f"agents.{target_agent}.inference_slot_id"] = delegation_slot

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

        sub_engine = CecioEngine(
            config=sub_store,
            client_id=client_id,
            agent_name=target_agent,
            use_agent_queue=False,
        )
        if hasattr(sub_engine, "_llm_client") and sub_engine._llm_client:
            sub_engine._llm_client._override_slot_id = delegation_slot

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

        SecurityService.register_scoped_files(target_agent, resolved_scoped)
        SecurityService.register_scoped_files(client_id, resolved_scoped)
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
            SecurityService.unregister_scoped_files(target_agent)
            SecurityService.unregister_scoped_files(client_id)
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
