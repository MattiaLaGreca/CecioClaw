"""Command routing for CecioEngine.

SystemCommands are strictly user-facing runtime/session/channel controls and are
never exposed to LLM agents. All operational tools (including system tools) are
resolved via ToolDispatcher and governed per-agent in config.yaml.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import shlex
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Set

from core.common.actions import InteractiveAction, format_cli_actions_hint, normalize_actions
from core.security.context import ToolExecutionContext

from .telemetry import GenerationMetrics

logger = logging.getLogger("cecioclaw.engine.commands")


async def send_command_output(
    text: str,
    reply_callback: Optional[Any] = None,
    *,
    engine: Optional[Any] = None,
    markdown: bool = False,
    reply_markup: Optional[Any] = None,
    actions: Optional[List[Any]] = None,
) -> None:
    """Deliver command output through a channel callback or local CLI engine printer."""
    if reply_callback:
        sig = inspect.signature(reply_callback)
        has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
        kwargs: Dict[str, Any] = {}
        if actions is not None and ("actions" in sig.parameters or has_varkw):
            kwargs["actions"] = actions
        if reply_markup is not None and ("reply_markup" in sig.parameters or has_varkw):
            kwargs["reply_markup"] = reply_markup
        res = reply_callback(text, **kwargs)
        if inspect.isawaitable(res):
            await res
        return

    if engine is None:
        return

    if markdown:
        engine._print_markdown(text)
    else:
        engine._print(text)
    if actions:
        engine._last_actions = normalize_actions(actions)
        hint = format_cli_actions_hint(actions)
        if hint:
            engine._print(hint)


@dataclass
class SystemCommand:
    """Definition of a user-only runtime/system slash command."""

    name: str
    description: str
    usage: str
    handler: Callable
    disabled_channels: Set[str] = field(default_factory=set)
    allow_during_turn: bool = False


class CommandRouter:
    """Routes user-only SystemCommands and direct tool invocations (/tool_name)."""

    restart_callback: Optional[Callable] = None
    shutdown_callback: Optional[Callable] = None
    scheduler: Optional[Any] = None

    def __init__(self, engine: Any) -> None:
        self._engine = engine
        self._system_commands: Dict[str, SystemCommand] = {}
        self._register_default_commands()

    def _register_default_commands(self) -> None:
        commands = [
            SystemCommand(
                name="ferma",
                description="Interrompe l'elaborazione o l'inferenza in corso",
                usage="/ferma",
                handler=self._cmd_ferma,
                allow_during_turn=True,
            ),
            SystemCommand(
                name="riprova",
                description="Rinvia l'ultimo messaggio utente della sessione (utile dopo un errore o interruzione)",
                usage="/riprova",
                handler=self._cmd_riprova,
            ),
            SystemCommand(
                name="riavvia",
                description="Riavvia CecioClaw e ricarica il codice",
                usage="/riavvia",
                handler=self._cmd_riavvia,
                allow_during_turn=True,
            ),
            SystemCommand(
                name="modello",
                description="Cambia il modello attivo a runtime o mostra la lista disponibile",
                usage="/modello [provider/modello]",
                handler=self._cmd_modello,
            ),
            SystemCommand(
                name="nuova_sessione",
                description="Avvia una nuova sessione (sintetizza la corrente)",
                usage="/nuova_sessione",
                handler=self._cmd_nuova_sessione,
            ),
            SystemCommand(
                name="compatta",
                description="Esegue manualmente il trim RAM di thinking e output tool passati",
                usage="/compatta",
                handler=self._cmd_compatta,
            ),
            SystemCommand(
                name="riassumi",
                description="Riassume la sessione attiva o una specificata in archivio",
                usage="/riassumi [session_id] [--structural|--llm]",
                handler=self._cmd_riassumi,
            ),
            SystemCommand(
                name="consolida",
                description="Promuove i riassunti nella memoria a lungo termine (memory.md)",
                usage="/consolida",
                handler=self._cmd_consolida,
            ),
            SystemCommand(
                name="stato",
                description="Mostra statistiche sessione/contesto ('/stato debug' per diagnostica e memoria)",
                usage="/stato [debug | contesto | memoria]",
                handler=self._cmd_stato,
                allow_during_turn=True,
            ),
            SystemCommand(
                name="ragionamento",
                description="Attiva o disattiva a runtime la visualizzazione del ragionamento (<think>)",
                usage="/ragionamento [on | off | auto]",
                handler=self._cmd_ragionamento,
                allow_during_turn=True,
            ),
            SystemCommand(
                name="strumenti",
                description="Attiva o disattiva a runtime la visualizzazione della catena di tool chiamati",
                usage="/strumenti [on | off]",
                handler=self._cmd_strumenti,
                allow_during_turn=True,
            ),
            SystemCommand(
                name="ricarica",
                description="Ricarica configurazione e tool plugin a caldo",
                usage="/ricarica",
                handler=self._cmd_ricarica,
            ),
            SystemCommand(
                name="aiuto",
                description="Mostra questo messaggio di aiuto",
                usage="/aiuto",
                handler=self._cmd_aiuto,
                allow_during_turn=True,
            ),
        ]

        for cmd in commands:
            self._system_commands[cmd.name] = cmd

    def _infer_channel(self, explicit_channel: Optional[str] = None) -> str:
        if explicit_channel:
            return str(explicit_channel).strip().lower()
        client_id = str(getattr(self._engine, "client_id", "cli") or "cli").lower()
        if client_id.startswith("tg_"):
            return "telegram"
        if client_id.startswith("web"):
            return "web"
        return "cli"

    def is_command_allowed(self, cmd: SystemCommand, channel: Optional[str] = None) -> bool:
        """Check whether a SystemCommand is enabled for the given channel."""
        eff_ch = self._infer_channel(channel)
        if eff_ch in cmd.disabled_channels:
            return False
        return True

    def get_system_commands(self, channel: Optional[str] = None) -> List[SystemCommand]:
        """Return unique SystemCommands allowed for the specified channel."""
        unique_cmds: List[SystemCommand] = []
        seen: Set[str] = set()
        for cmd in self._system_commands.values():
            if cmd.name in seen:
                continue
            seen.add(cmd.name)
            if channel is None or self.is_command_allowed(cmd, channel):
                unique_cmds.append(cmd)
        return unique_cmds

    async def _send_output(
        self,
        text: str,
        reply_callback: Optional[Any] = None,
        markdown: bool = False,
        reply_markup: Optional[Any] = None,
        actions: Optional[List[Any]] = None,
    ) -> None:
        await send_command_output(
            text,
            reply_callback=reply_callback,
            engine=self._engine,
            markdown=markdown,
            reply_markup=reply_markup,
            actions=actions,
        )

    def can_run_during_turn(self, raw_text: str) -> bool:
        """Return True if raw_text invokes a safe out-of-band SystemCommand."""
        if not raw_text or not raw_text.startswith("/"):
            return False
        parts = raw_text.split(None, 1)
        cmd = parts[0][1:].split("@", 1)[0].strip()
        command = self._system_commands.get(cmd)
        return bool(command and command.allow_during_turn)

    async def route(
        self,
        raw_text: str,
        dispatcher: Any,
        memory_mgr: Any,
        reply_callback: Optional[Any] = None,
        channel: Optional[str] = None,
        gate_callback: Optional[Any] = None,
    ) -> bool:
        """Handle input starting with '/' as a SystemCommand or direct tool execution."""
        if not raw_text.startswith("/"):
            return False

        parts = raw_text.split(None, 1)
        cmd = parts[0][1:].split("@", 1)[0].strip()
        args = parts[1].strip() if len(parts) > 1 else ""
        eff_channel = self._infer_channel(channel)

        if cmd in self._system_commands:
            command = self._system_commands[cmd]
            if not self.is_command_allowed(command, eff_channel):
                await self._send_output(
                    f"❌ Il comando '/{command.name}' non è consentito sul canale '{eff_channel}'.",
                    reply_callback=reply_callback,
                )
                return True

            sig = inspect.signature(command.handler)
            extra_kwargs: Dict[str, Any] = {}
            if "channel" in sig.parameters:
                extra_kwargs["channel"] = eff_channel
            if "gate_callback" in sig.parameters:
                extra_kwargs["gate_callback"] = gate_callback
            await command.handler(args, dispatcher, memory_mgr, reply_callback, **extra_kwargs)
            return True

        tool_handled = await self._execute_direct_tool(cmd, args, dispatcher, reply_callback)
        if tool_handled:
            return True

        await self._send_output(
            f"❌ Comando o Tool non riconosciuto: /{cmd}\nDigita /aiuto per la lista.",
            reply_callback=reply_callback,
        )
        return True

    async def _cmd_ferma(self, args: str, dispatcher, memory_mgr, reply_callback=None) -> None:
        was_aborted = await self._engine.abort_current_turn() if hasattr(self._engine, "abort_current_turn") else False
        msg = "🛑 Elaborazione interrotta." if was_aborted else "ℹ️ Nessuna operazione in corso da interrompere."
        await self._send_output(msg, reply_callback=reply_callback)

    async def _cmd_riprova(
        self,
        args: str,
        dispatcher,
        memory_mgr,
        reply_callback=None,
        gate_callback=None,
    ) -> None:
        context_window = getattr(self._engine, "context_window", None)
        last_user_idx: Optional[int] = None
        if isinstance(context_window, list):
            for idx in range(len(context_window) - 1, -1, -1):
                msg = context_window[idx]
                if msg.get("role") == "user" and str(msg.get("content", "")).strip():
                    last_user_idx = idx
                    break

        if last_user_idx is not None:
            target_text = str(context_window[last_user_idx]["content"])
            removed_count = len(context_window) - last_user_idx
            del context_window[last_user_idx:]
            if removed_count > 1:
                self._engine.exact_context_tokens = 0
        elif getattr(self._engine, "last_user_message", None) and str(self._engine.last_user_message).strip():
            target_text = str(self._engine.last_user_message)
        else:
            await self._send_output(
                "ℹ️ Nessun messaggio recente da riprovare in questa sessione.",
                reply_callback=reply_callback,
            )
            return

        single_line = " ".join(target_text.split())
        preview = f"{single_line[:79]}…" if len(single_line) > 80 else single_line
        await self._send_output(
            f'🔁 Riprovo l\'ultimo messaggio: "{preview}"',
            reply_callback=reply_callback,
        )

        self._engine.last_user_message = target_text
        await self._engine._executor.process_input(
            target_text,
            dispatcher,
            memory_mgr,
            reply_callback=reply_callback,
            gate_callback=gate_callback,
        )
        if hasattr(self._engine, "post_turn_compaction"):
            res = self._engine.post_turn_compaction(dispatcher, memory_mgr)
            if inspect.isawaitable(res):
                await res

    async def _cmd_riavvia(self, args: str, dispatcher, memory_mgr, reply_callback=None) -> None:
        await self._send_output("🔄 Riavvio CecioClaw in corso...", reply_callback=reply_callback)
        if CommandRouter.restart_callback:
            res = CommandRouter.restart_callback()
            if asyncio.iscoroutine(res):
                asyncio.create_task(res)
        else:
            await self._send_output("⚠️ Callback di riavvio non configurata.", reply_callback=reply_callback)

    async def _cmd_modello(self, args: str, dispatcher, memory_mgr, reply_callback=None) -> None:
        models = self._engine.list_available_models() if hasattr(self._engine, "list_available_models") else []
        if not args:
            current = getattr(self._engine, "model_key", "N/D")
            lines = [f"🧠 **Modello attivo:** `{current}` (`{self._engine.model_config.get('id', '?')}`)\n"]
            actions: List[Dict[str, Any]] = []
            if models:
                lines.append("**Modelli configurati:**")
                for idx, m_key in enumerate(models):
                    marker = "🟢" if m_key == current else "⚪"
                    lines.append(f"- {marker} `{m_key}`")
                    actions.append(
                        InteractiveAction(
                            id=f"model_{idx}",
                            label=f"{'✅ ' if m_key == current else ''}{m_key}",
                            command=f"/modello {m_key}",
                            row=idx,
                        ).to_dict()
                    )
                lines.append("\nUsa `/modello <provider/modello>` o scegli un'opzione:")
            else:
                lines.append("ℹ️ Nessun modello configurato sotto `providers`.")
            await self._send_output("\n".join(lines), reply_callback=reply_callback, markdown=True, actions=actions)
            return

        target_model = args.strip()
        try:
            resolved = self._engine.apply_runtime_model(target_model)
            msg = (
                f"✅ Modello attivo impostato a runtime su `{resolved}` "
                f"(id: `{self._engine.model_config.get('id', '?')}`, ctx: {self._engine.context_max_tokens})."
            )
            await self._send_output(msg, reply_callback=reply_callback, markdown=True)
        except Exception as exc:
            await self._send_output(f"❌ {exc}", reply_callback=reply_callback)

    async def _cmd_nuova_sessione(self, args: str, dispatcher, memory_mgr, reply_callback=None) -> None:
        await self._send_output("🔄 Avvio nuova sessione e reset del contesto in corso...", reply_callback=reply_callback)
        try:
            await self._engine._auto_roll_session(dispatcher, memory_mgr)
            await self._send_output(f"✅ Contesto resettato. Nuova sessione: {self._engine.session_id}", reply_callback=reply_callback)
        except Exception as exc:
            await self._send_output(f"❌ Errore durante il reset della sessione: {exc}", reply_callback=reply_callback)

    async def _cmd_compatta(self, args: str, dispatcher, memory_mgr, reply_callback=None) -> None:
        if not hasattr(self._engine, "manual_compact_ram"):
            await self._send_output("⚠️ Compattazione manuale non supportata da questo engine.", reply_callback=reply_callback)
            return
        res = self._engine.manual_compact_ram()
        if not res.get("compacted"):
            await self._send_output(
                "ℹ️ Nessun blocco `<think>` o output tool da compattare nel contesto corrente.",
                reply_callback=reply_callback,
                markdown=True,
            )
            return
        msg = (
            f"🗜️ **Pre-compattazione RAM completata:**\n"
            f"- Blocch `<think>` rimossi: **{res['think_stripped']}**\n"
            f"- Output tool accorciati: **{res['tool_cropped']}**\n"
            f"- Caratteri: `{res['chars_before']}` → `{res['chars_after']}`\n"
            f"- Token stimati: `{res['tokens_before']}` → `{res['tokens_after']}` (risparmiati ~**{res['saved_tokens']}**)"
        )
        await self._send_output(msg, reply_callback=reply_callback, markdown=True)

    async def _cmd_riassumi(self, args: str, dispatcher, memory_mgr, reply_callback=None) -> None:
        from core.memory.session_summarizer import SessionSummarizer

        tokens = shlex.split(args) if args else []
        mode = "auto"
        model_override: Optional[str] = None
        session_id: Optional[str] = None

        i = 0
        while i < len(tokens):
            tok = tokens[i]
            if tok in ("--structural", "--no-llm", "-s"):
                mode = "structural"
            elif tok == "--llm":
                mode = "llm"
            elif tok in ("--mode", "-m") and i + 1 < len(tokens):
                mode = tokens[i + 1].lower()
                i += 1
            elif tok.startswith("--mode="):
                mode = tok.split("=", 1)[1].lower()
            elif tok == "--model" and i + 1 < len(tokens):
                model_override = tokens[i + 1]
                i += 1
            elif tok.startswith("--model="):
                model_override = tok.split("=", 1)[1]
            elif not tok.startswith("-") and session_id is None:
                session_id = tok
            i += 1

        res = await SessionSummarizer.summarize_session(
            agent_name=self._engine.current_agent,
            session_id=session_id,
            mode=mode,
            model=model_override,
            active_session_id=getattr(self._engine, "session_id", None),
            context_messages=getattr(self._engine, "context_window", None),
            update_memory=True,
            sessions_dir=getattr(self._engine, "_sessions_dir", None),
            memory_mgr=memory_mgr,
            config_store=self._engine.config,
        )
        await self._send_output(str(res.output), reply_callback=reply_callback, markdown=True)

    async def _cmd_consolida(self, args: str, dispatcher, memory_mgr, reply_callback=None) -> None:
        agent_name = self._engine.current_agent
        await self._send_output(
            f"🧠 Consolidamento memoria in corso per **{agent_name}**...",
            reply_callback=reply_callback,
            markdown=True,
        )
        try:
            res = memory_mgr.consolidate_memory(agent_name)
            if res.get("status") == "empty":
                await self._send_output("ℹ️ Nessuna sessione chiusa da consolidare in memoria.", reply_callback=reply_callback)
                return

            msg_lines = [
                f"✅ Memoria consolidata con successo per **{agent_name}**!",
                f"- 📌 Fatti promossi in Generale: {len(res.get('added_general', []))}",
                f"- 💡 Lezioni promosse: {len(res.get('added_lessons', []))}",
                f"- 🧹 Sessioni temporanee rimosse dal buffer: {res.get('cleared_sessions_count', 0)}",
            ]
            await self._send_output("\n".join(msg_lines), reply_callback=reply_callback, markdown=True)
        except Exception as exc:
            logger.error("Memory consolidation failed: %s", exc)
            await self._send_output(f"❌ Errore durante il consolidamento: {exc}", reply_callback=reply_callback)

    def _format_memory_report(self, agent_name: str, memory_mgr: Any) -> str:
        status = memory_mgr.get_memory_status(agent_name)
        lines = [
            f"🧠 **STATO MEMORIA — `{agent_name}`**",
            f"📁 **File**: `agents/{agent_name}/memory.md`",
            f"📏 **Dimensione**: {status['char_count']} caratteri (~{status['estimated_tokens']} token stima preventiva)\n",
            f"📌 **Sezione Generale**: {status['general_count']} fatti registrati",
        ]
        for item in status["general_items"][:4]:
            lines.append(f"  • {item[:90]}{'...' if len(item) > 90 else ''}")
        if status["general_count"] > 4:
            lines.append(f"  *(...altri {status['general_count'] - 4} fatti)*")

        lines.append(f"\n💡 **Lezioni Apprese**: {status['lessons_count']} regole/lezioni")
        for item in status["lessons_items"][:3]:
            lines.append(f"  • {item[:90]}{'...' if len(item) > 90 else ''}")
        if status["lessons_count"] > 3:
            lines.append(f"  *(...altre {status['lessons_count'] - 3} lezioni)*")

        lines.append(f"\n🔄 **Rolling Buffer (Sessioni Chiuse)**: {status['closed_sessions_count']} attive in memoria")
        for s in status["closed_sessions"]:
            lines.append(f"  • `{s['session_id']}`")

        lines.append(f"\n📂 **Archivio Storico su Disco (`sessions/{agent_name}/`)**:")
        lines.append(f"  • 💾 Riassunti (.summary.md): **{status['archived_summaries_count']}**")
        lines.append(f"  • 📦 Log archiviati (.jsonl.summarized): **{status['archived_logs_count']}**")
        if status["pending_sessions_count"] > 0:
            lines.append(
                f"  • ⏳ Sessioni aperte/non riassunte (.jsonl): **{status['pending_sessions_count']}** "
                f"(`{', '.join(status['pending_sessions'][:3])}`)"
            )
        else:
            lines.append("  • ⏳ Sessioni aperte/non riassunte: **0**")
        return "\n".join(lines)

    async def _cmd_stato(self, args: str, dispatcher, memory_mgr, reply_callback=None) -> None:
        clean_args = args.strip().lower()

        if clean_args in ("memoria", "memory"):
            try:
                report = self._format_memory_report(self._engine.current_agent, memory_mgr)
                await self._send_output(report, reply_callback=reply_callback, markdown=True)
            except Exception as exc:
                await self._send_output(f"❌ Errore recupero stato memoria: {exc}", reply_callback=reply_callback)
            return

        if clean_args in ("contesto", "context", "ctx"):
            from core.common import LoggerManager, Paths

            run_dir = LoggerManager.get_run_dir(Paths.logs)
            last_context_file = run_dir / "last_context.md"
            if last_context_file.exists():
                try:
                    ctx_text = last_context_file.read_text(encoding="utf-8")
                    lines = ["🔍 **ISPEZIONE ULTIMO CONTESTO GENERATO**", f"📄 Snapshot: `{last_context_file}`\n"]
                    in_table = False
                    table_lines = []
                    for line in ctx_text.splitlines():
                        if "| Sezione |" in line or "|---" in line or in_table:
                            if line.startswith("|"):
                                in_table = True
                                table_lines.append(line)
                            else:
                                in_table = False
                        if "## 📊 Statistiche Generali" in line or "## 🗂️ Scomposizione" in line:
                            lines.append(line)
                        if "Totale Stimato" in line or "Messaggi nella Finestra" in line or "Tool Registrati" in line:
                            lines.append(f"- {line.strip().lstrip('-* ')}")
                    if table_lines:
                        lines.append("\n**Scomposizione Sezioni System Prompt:**")
                        lines.extend(table_lines)
                    lines.append(f"\n*(File completo disponibile in: `{last_context_file}`)*")
                    await self._send_output("\n".join(lines), reply_callback=reply_callback, markdown=True)
                    return
                except Exception as exc:
                    logger.debug("Failed reading last_context.md: %s", exc)

            stats = self._engine._get_context_size_info()
            await self._send_output(
                f"ℹ️ Nessuno snapshot context salvato in `{run_dir}`.\n"
                f"Contesto attivo: {stats['tokens']}/{self._engine.context_max_tokens} token, {stats['messages']} messaggi.",
                reply_callback=reply_callback,
                markdown=True,
            )
            return

        if clean_args == "debug":
            from core.common import LoggerManager, Paths
            from core.engine.reflex_layer import ReflexLayer

            reflex_inst = ReflexLayer.get_instance()
            reflex_status = "🟢 Abilitato (System 1)" if reflex_inst.is_enabled() else "⚪ Disabilitato"
            stats = self._engine._get_context_size_info()
            run_dir = LoggerManager.get_run_dir(Paths.logs)
            last_context_file = run_dir / "last_context.md"

            msg_lines = [
                "🛠️ **DIAGNOSTICA & DEBUG CECIOCLAW**",
                f"- **Agente**: `{self._engine.current_agent}` | **Sessione**: `{self._engine.session_id}`",
                f"- **Modello**: `{self._engine.model_key}` ({self._engine.model_config.get('id', '?')})",
                f"- **Finestra Contesto**: {stats['tokens']}/{self._engine.context_max_tokens} tok ({stats['messages']} msg)",
                f"- **Reflex Layer (Laya)**: {reflex_status}",
                f"- **Directory Log**: `{run_dir}`",
                f"  ↳ Ultimo context snapshot: `{'✅ Presente' if last_context_file.exists() else '⏳ In attesa del primo turno'}`",
            ]
            if memory_mgr and hasattr(memory_mgr, "get_memory_status"):
                try:
                    msg_lines.append("\n" + self._format_memory_report(self._engine.current_agent, memory_mgr))
                except Exception:
                    pass
            msg_lines.extend([
                "\n**Sottocomandi disponibili:**",
                "- `/stato contesto` : scomposizione del system prompt e token per sezione",
                "- `/stato memoria` : dettaglio memoria e archivio sessioni",
            ])
            await self._send_output("\n".join(msg_lines), reply_callback=reply_callback, markdown=True)
            return

        stats = self._engine._get_context_size_info()
        token_source = "esatto da API" if stats.get("exact_tokens", 0) > 0 else "stima preventiva"
        token_status = (
            f"{stats['tokens']}/{self._engine.context_max_tokens} tokens"
            if stats["tokens"] > 0
            else f"not available yet/{self._engine.context_max_tokens} tokens"
        )
        msg = (
            f"📊 Agent: {self._engine.current_agent} | Session: {self._engine.session_id}\n"
            f"   Model: {self._engine.model_key} → {self._engine.model_config.get('id', '?')}\n"
            f"   Provider: {self._engine.provider_config.get('name')} "
            f"({self._engine.provider_config.get('base_url')})\n"
            f"   Context: {token_status} ({token_source}), {stats['messages']} messages"
        )

        last_metrics = getattr(self._engine, "last_generation_metrics", None)
        if isinstance(last_metrics, GenerationMetrics) or (
            last_metrics and isinstance(getattr(last_metrics, "tokens_per_second", None), (int, float))
        ):
            ttft_ms = last_metrics.ttft_seconds * 1000.0
            msg += (
                f"\n⚡ Ultima Inferenza:\n"
                f"   - Velocità: {last_metrics.tokens_per_second:.1f} tok/s\n"
                f"   - TTFT: {ttft_ms:.0f} ms\n"
                f"   - Token: {last_metrics.completion_tokens} completamento / {last_metrics.prompt_tokens} prompt\n"
                f"   - Modello: {last_metrics.model_name} ({last_metrics.total_duration_seconds:.2f}s)"
            )
        await self._send_output(msg, reply_callback=reply_callback)

    async def _cmd_ragionamento(self, args: str, dispatcher, memory_mgr, reply_callback=None) -> None:
        clean = args.strip().lower()
        if clean in ("auto", "reset", "default"):
            self._engine.show_thinking_override = None
            if hasattr(self._engine, "save_agent_preferences"):
                self._engine.save_agent_preferences()
            await self._send_output("💭 Visualizzazione ragionamento ripristinata a configurazione default (`auto`).", reply_callback=reply_callback, markdown=True)
            return

        if clean in ("on", "true", "1", "si", "sì"):
            new_val = True
        elif clean in ("off", "false", "0", "no"):
            new_val = False
        elif not clean:
            curr = getattr(self._engine, "show_thinking_override", None)
            if curr is None:
                curr = bool(
                    self._engine.agent_config.get("show_thinking")
                    if self._engine.agent_config.get("show_thinking") is not None
                    else self._engine.model_config.get("enable_thinking", False)
                )
            new_val = not bool(curr)
        else:
            await self._send_output("❌ Uso: `/ragionamento [on | off | auto]`", reply_callback=reply_callback, markdown=True)
            return

        self._engine.show_thinking_override = new_val
        if hasattr(self._engine, "save_agent_preferences"):
            self._engine.save_agent_preferences()
        state_lbl = "🟢 Visibile (`on`)" if new_val else "🙈 Nascosto (`off`)"
        await self._send_output(f"💭 Visualizzazione ragionamento (`<think>`): {state_lbl}", reply_callback=reply_callback, markdown=True)

    async def _cmd_strumenti(self, args: str, dispatcher, memory_mgr, reply_callback=None) -> None:
        clean = args.strip().lower()
        if clean in ("on", "true", "1", "si", "sì"):
            new_val = True
        elif clean in ("off", "false", "0", "no"):
            new_val = False
        elif not clean:
            new_val = not bool(getattr(self._engine, "show_tools", False))
        else:
            await self._send_output("❌ Uso: `/strumenti [on | off]`", reply_callback=reply_callback, markdown=True)
            return

        self._engine.show_tools = new_val
        if hasattr(self._engine, "save_agent_preferences"):
            self._engine.save_agent_preferences()
        state_lbl = "🟢 Visibile (`on`)" if new_val else "🙈 Nascosto (`off`)"
        await self._send_output(f"🔧 Catena strumenti chiamati: {state_lbl}", reply_callback=reply_callback, markdown=True)

    async def _cmd_ricarica(self, args: str, dispatcher, memory_mgr, reply_callback=None) -> None:
        try:
            if hasattr(self._engine.config, "reload"):
                self._engine.config.reload()
            if hasattr(self._engine, "async_refresh_config"):
                await self._engine.async_refresh_config()
            elif hasattr(self._engine, "refresh_config"):
                self._engine.refresh_config()
            if dispatcher:
                if hasattr(dispatcher, "reload_tools"):
                    await dispatcher.reload_tools()
                elif hasattr(dispatcher, "load_tools"):
                    await dispatcher.load_tools()
            count = len(getattr(dispatcher, "tools_registry", {}) or {})
            await self._send_output(
                f"🔄 Configurazione e plugin ricaricati con successo ({count} tool registrati).",
                reply_callback=reply_callback,
            )
        except Exception as exc:
            await self._send_output(f"❌ Errore durante il ricaricamento: {exc}", reply_callback=reply_callback)

    async def _cmd_aiuto(
        self,
        args: str,
        dispatcher,
        memory_mgr,
        reply_callback=None,
        channel: Optional[str] = None,
    ) -> None:
        eff_channel = self._infer_channel(channel)
        sys_cmds = self.get_system_commands(channel=eff_channel)
        sys_help = "⚙️ **COMANDI DI SISTEMA**\n"
        for cmd in sys_cmds:
            sys_help += f"  {cmd.usage} - {cmd.description}\n"

        tools_help = f"\n🛠️ **TOOL DISPONIBILI ({self._engine.current_agent})**\n"
        schemas = dispatcher.get_tools_schema(self._engine.current_agent) if dispatcher else []
        if schemas:
            for schema in schemas:
                func = schema.get("function", {})
                name = func.get("name", "")
                cfg = dispatcher.get_tool_config(name)
                if cfg and not getattr(cfg, "user_command", True):
                    continue
                if cfg and getattr(cfg, "tool_instance", None) is not None:
                    if getattr(cfg.tool_instance, "user_command", True) is False:
                        continue
                desc = func.get("description", "Esegue il tool")
                desc_short = desc.split(".")[0].split("\n")[0].strip()
                tools_help += f"  /{name} - {desc_short}\n"
        else:
            tools_help += "  Nessun tool disponibile per questo agente.\n"

        await self._send_output(f"{sys_help}{tools_help}", reply_callback=reply_callback)

    async def _execute_direct_tool(
        self,
        cmd: str,
        args: str,
        dispatcher: Any,
        reply_callback: Optional[Any] = None,
    ) -> bool:
        """Execute an enabled tool directly from slash command (/tool_name)."""
        if not dispatcher:
            return False

        actual_cmd = cmd.replace("-", "_")
        tool_config = dispatcher.get_tool_config(actual_cmd)
        if not tool_config:
            actual_cmd = cmd
            tool_config = dispatcher.get_tool_config(actual_cmd)
        if not tool_config:
            return False

        allowed_tools = self._engine.config.get_dict(f"agents.{self._engine.current_agent}.tools") or {}
        canonical_cmd = tool_config.name
        if actual_cmd not in allowed_tools and canonical_cmd not in allowed_tools:
            await self._send_output(
                f"⚠️ Tool '{actual_cmd}' non consentito per agente '{self._engine.current_agent}'.",
                reply_callback=reply_callback,
            )
            return True

        try:
            yaml_settings = allowed_tools.get(canonical_cmd) or allowed_tools.get(actual_cmd) or {}
            if not isinstance(yaml_settings, dict):
                yaml_settings = {}
            tool_settings = {**tool_config.default_settings, **yaml_settings}
            out_chars = int(tool_settings.get("show_output_chars", 0))

            if tool_config.tool_instance and hasattr(tool_config.tool_instance, "parse_cli_args"):
                parsed_args = tool_config.tool_instance.parse_cli_args(args)
            else:
                try:
                    parsed_args = shlex.split(args) if args else []
                except ValueError:
                    parsed_args = [str(args)] if args else []

            logger.info("Executing direct tool '%s' by USER (context: %s)", actual_cmd, self._engine.current_agent)

            exec_ctx = ToolExecutionContext(
                is_sandbox=bool(getattr(self._engine, "is_sandbox", False)),
                sandbox_id=getattr(self._engine, "sandbox_id", None),
                workspace_dir=getattr(self._engine, "workspace_dir", None),
                agent_id=self._engine.current_agent,
                client_id=getattr(self._engine, "client_id", "unknown"),
            )

            func_sig = inspect.signature(tool_config.func)
            call_kwargs: Dict[str, Any] = {}
            if "agent_name" in func_sig.parameters:
                call_kwargs["agent_name"] = self._engine.current_agent
            if "execution_context" in func_sig.parameters:
                call_kwargs["execution_context"] = exec_ctx

            result = await tool_config.func(parsed_args, **call_kwargs)

            raw_input = f"/{cmd} {args}".strip()
            if not dispatcher.parse_no_ctx_flag(raw_input):
                await self._engine._append_session({"role": "user_tool", "content": raw_input, "output": str(result)})

            display_text = str(result)
            if out_chars > 0 and len(display_text) > out_chars:
                half = (out_chars - 5) // 2
                display_text = display_text[:half] + " ... " + display_text[-half:]

            actions = None
            if hasattr(result, "data") and isinstance(result.data, dict):
                actions = result.data.get("actions")

            await self._send_output(display_text, reply_callback=reply_callback, markdown=True, actions=actions)
            return True
        except Exception as exc:
            logger.error("Direct tool execution failed: %s", exc)
            await self._send_output(f"❌ {exc}", reply_callback=reply_callback)
            return True
