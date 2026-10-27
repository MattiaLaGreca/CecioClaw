"""Command routing for CecioEngine."""

import logging
import asyncio
from typing import Any, Callable, List, Dict, Optional
import shlex
from dataclasses import dataclass, field
from .telemetry import GenerationMetrics

logger = logging.getLogger("cecioclaw.engine.commands")

@dataclass
class SystemCommand:
    name: str
    description: str
    usage: str
    handler: Callable
    aliases: List[str] = field(default_factory=list)

class CommandRouter:
    """Routes global commands (/agent, /new-session, /status) and direct tool calls."""
    restart_callback: Optional[Callable] = None
    scheduler: Optional[Any] = None

    def __init__(self, engine: Any) -> None:
        """Initialize CommandRouter bound to the engine.

        Args:
            engine: Reference to the CecioEngine instance.
        """
        self._engine = engine
        self._system_commands: Dict[str, SystemCommand] = {}
        self._register_default_commands()

    def _register_default_commands(self):
        commands = [
            SystemCommand(
                name="agent",
                description="Cambia l'agente attivo",
                usage="/agent <nome>",
                handler=self._cmd_agent
            ),
            SystemCommand(
                name="new_session",
                description="Avvia una nuova sessione (sintetizza la corrente)",
                usage="/new_session",
                aliases=["new", "new-session"],
                handler=self._cmd_new_session
            ),
            SystemCommand(
                name="status",
                description="Mostra le statistiche di contesto e di sessione",
                usage="/status",
                handler=self._cmd_status
            ),
            SystemCommand(
                name="restart",
                description="Riavvia l'applicazione e ricarica il codice",
                usage="/restart",
                handler=self._cmd_restart
            ),
            SystemCommand(
                name="exit",
                description="Chiude l'applicazione",
                usage="/exit",
                aliases=["quit"],
                handler=self._cmd_exit
            ),
            SystemCommand(
                name="consolidate",
                description="Consolida e promuove i riassunti della memoria a lungo termine",
                usage="/consolidate",
                aliases=["promuovi_memoria", "promuovi-memoria"],
                handler=self._cmd_consolidate
            ),
            SystemCommand(
                name="stop",
                description="Interrompe l'elaborazione o l'inferenza in corso",
                usage="/stop",
                aliases=["abort", "annulla"],
                handler=self._cmd_stop
            ),
            SystemCommand(
                name="timer",
                description="Gestisce promemoria e timer deterministici (/timer, /timer cancel <id>, /timer in <tempo> <messaggio>)",
                usage="/timer [cancel <id> | in <tempo> <messaggio>]",
                aliases=["timers", "promemoria"],
                handler=self._cmd_timer
            ),
            SystemCommand(
                name="heartbeat",
                description="Gestisce il risveglio periodico autonomo (/heartbeat, /heartbeat trigger, /heartbeat toggle)",
                usage="/heartbeat [status | trigger | toggle]",
                aliases=["hb"],
                handler=self._cmd_heartbeat
            ),
            SystemCommand(
                name="pianifica",
                description="Gestisce le routine programmate (/pianifica, /pianifica run <id>, /pianifica toggle <id>)",
                usage="/pianifica [run <id> | toggle <id>]",
                aliases=["schedule", "routine", "routines"],
                handler=self._cmd_pianifica
            ),
            SystemCommand(
                name="memory",
                description="Mostra lo stato della memoria a lungo termine e dell'archivio sessioni",
                usage="/memory [status | recall <query> | search <query> | consolidate]",
                aliases=["memoria", "ricorda"],
                handler=self._cmd_memory
            ),
            SystemCommand(
                name="debug",
                description="Strumenti di ispezione trasparente di contesto, memoria e sistema",
                usage="/debug [context | memory | status]",
                aliases=["dbg", "inspect"],
                handler=self._cmd_debug
            ),
            SystemCommand(
                name="help",
                description="Mostra questo messaggio di aiuto",
                usage="/help",
                handler=self._cmd_help
            )
        ]
        
        for cmd in commands:
            self._system_commands[cmd.name] = cmd
            for alias in cmd.aliases:
                self._system_commands[alias] = cmd

    def get_system_commands(self) -> List[SystemCommand]:
        """Returns the list of unique system commands."""
        unique_cmds = []
        seen = set()
        for cmd in self._system_commands.values():
            if cmd.name not in seen:
                unique_cmds.append(cmd)
                seen.add(cmd.name)
        return unique_cmds

    async def _send_output(self, text: str, reply_callback=None, markdown=False, reply_markup=None):
        if reply_callback:
            import inspect
            sig = inspect.signature(reply_callback)
            if "reply_markup" in sig.parameters:
                res = reply_callback(text, reply_markup=reply_markup)
            else:
                res = reply_callback(text)
            if inspect.isawaitable(res):
                await res
        elif markdown:
            self._engine._print_markdown(text)
        else:
            self._engine._print(text)

    async def route(
        self,
        raw_text: str,
        dispatcher: Any,
        memory_mgr: Any,
        reply_callback: Optional[Any] = None,
    ) -> bool:
        """Attempt to handle the input as a system command or direct tool call.

        Args:
            raw_text: Raw input starting with '/' (e.g. '/agent', '/timer').
            dispatcher: ToolDispatcher instance for tool execution.
            memory_mgr: MemoryManager for turn context and sessions.
            reply_callback: Optional async callback for returning responses.

        Returns:
            True if the input was handled as a command or tool, False otherwise.
        """
        if not raw_text.startswith("/"):
            return False

        parts = raw_text.split(None, 1)
        cmd = parts[0][1:]  # Remove leading /
        args = parts[1].strip() if len(parts) > 1 else ""
        
        # 1. Controlla se è un comando di sistema
        if cmd in self._system_commands:
            command = self._system_commands[cmd]
            await command.handler(args, dispatcher, memory_mgr, reply_callback)
            return True

        # 2. Controlla se è un tool eseguibile direttamente (fallback)
        tool_handled = await self._execute_direct_tool(cmd, args, dispatcher, reply_callback)
        if tool_handled:
            return True
            
        # 3. Non riconosciuto
        await self._send_output(f"❌ Comando o Tool non riconosciuto: /{cmd}\nDigita /help per la lista.", reply_callback=reply_callback)
        return True

    async def _cmd_agent(self, args: str, dispatcher, memory_mgr, reply_callback=None) -> None:
        """Handle /agent <name>."""
        if self._engine.client_id != "cli" or getattr(self._engine, "fixed_agent", None):
            await self._send_output(
                "❌ Lo switch tra agenti non è consentito da Telegram. Ogni bot Telegram è associato in modo permanente al proprio agente.",
                reply_callback=reply_callback
            )
            return

        if not args:
            await self._send_output("❌ Usage: /agent <agent_name>", reply_callback=reply_callback)
            return
        
        agent_name = args.strip()
        try:
            self._engine._apply_agent_config(agent_name)
            self._engine.current_agent = agent_name
            # Reset the session context correctly!
            self._engine._init_session_state()
            self._engine._update_session_writer(self._engine.current_agent, self._engine.session_id)
            self._engine.exact_context_tokens = 0 
            
            logger.info(f"Agent focus set to: {self._engine.current_agent}")
            msg = (f"🎯 Focus on agent: {self._engine.current_agent} "
                   f"(model: {self._engine.model_config.get('id', '?')}, "
                   f"ctx: {self._engine.context_max_tokens})")
            await self._send_output(msg, reply_callback=reply_callback)
        except Exception as e:
            await self._send_output(f"❌ {e}", reply_callback=reply_callback)

    async def _cmd_new_session(self, args: str, dispatcher, memory_mgr, reply_callback=None) -> None:
        """Handle /new-session."""
        await self._send_output("🔄 Avvio nuova sessione e reset del contesto in corso...", reply_callback=reply_callback)
        try:
            await self._engine._auto_roll_session(dispatcher, memory_mgr)
            await self._send_output(f"✅ Contesto resettato. Nuova sessione: {self._engine.session_id}", reply_callback=reply_callback)
        except Exception as e:
            await self._send_output(f"❌ Errore durante il reset della sessione: {e}", reply_callback=reply_callback)

    async def _cmd_status(self, args: str, dispatcher, memory_mgr, reply_callback=None) -> None:
        """Handle /status."""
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
            f"   Context: {token_status} "
            f"({token_source}), {stats['messages']} messages"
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

    async def _cmd_restart(self, args: str, dispatcher, memory_mgr, reply_callback=None) -> None:
        """Handle /restart."""
        await self._send_output("🔄 Riavvio CecioClaw in corso...", reply_callback=reply_callback)
        if CommandRouter.restart_callback:
            res = CommandRouter.restart_callback()
            if asyncio.iscoroutine(res):
                asyncio.create_task(res)
        else:
            await self._send_output("⚠️ Callback di riavvio non configurata.", reply_callback=reply_callback)
        
    async def _cmd_exit(self, args: str, dispatcher, memory_mgr, reply_callback=None) -> None:
        """Handle /exit."""
        is_telegram = self._engine.client_id != "cli" or getattr(self._engine, "fixed_agent", None)
        if is_telegram:
            await self._send_output("❌ Il comando /exit non è disponibile da Telegram (usa il terminale locale).", reply_callback=reply_callback)
        else:
            await self._send_output("👋 Per uscire, usa il terminale locale (Ctrl+C o /exit nella CLI).", reply_callback=reply_callback)

    async def _cmd_consolidate(self, args: str, dispatcher, memory_mgr, reply_callback=None) -> None:
        """Handle /consolidate and /promuovi_memoria."""
        agent_name = self._engine.current_agent
        await self._send_output(f"🧠 Consolidamento memoria in corso per **{agent_name}**...", reply_callback=reply_callback, markdown=True)
        try:
            res = memory_mgr.consolidate_memory(agent_name)
            if res.get("status") == "empty":
                await self._send_output("ℹ️ Nessuna sessione chiusa da consolidare in memoria.", reply_callback=reply_callback)
                return

            msg_lines = [
                f"✅ Memoria consolidata con successo per **{agent_name}**!",
                f"- 📌 Fatti promossi in Generale: {len(res.get('added_general', []))}",
                f"- 💡 Lezioni promosse: {len(res.get('added_lessons', []))}",
                f"- 🧹 Sessioni temporanee rimosse da memory.md: {res.get('cleared_sessions_count', 0)}"
            ]
            await self._send_output("\n".join(msg_lines), reply_callback=reply_callback, markdown=True)
        except Exception as e:
            logger.error("Memory consolidation failed: %s", e)
            await self._send_output(f"❌ Errore durante il consolidamento: {e}", reply_callback=reply_callback)

    async def _cmd_memory(self, args: str, dispatcher, memory_mgr, reply_callback=None) -> None:
        """Handle /memory [status | recall <query> | search <query> | consolidate]."""
        agent_name = self._engine.current_agent
        clean_args = args.strip()

        # 1. Subcommand: recall or search
        if clean_args.lower().startswith("recall") or clean_args.lower().startswith("search") or clean_args.lower().startswith("cerca"):
            parts = clean_args.split(None, 1)
            query = parts[1].strip() if len(parts) > 1 else ""
            if not query:
                await self._send_output("❌ Uso: `/memory recall <termini di ricerca>`", reply_callback=reply_callback, markdown=True)
                return
            await self._send_output(f"🔍 Ricerca nella memoria di **{agent_name}** per: `{query}`...", reply_callback=reply_callback, markdown=True)
            tool_reg = dispatcher.get_tool_config("cerca_memoria")
            if tool_reg:
                import inspect
                if "agent_name" in inspect.signature(tool_reg.func).parameters:
                    res = await tool_reg.func({"query": query, "limit": 4}, agent_name)
                else:
                    res = await tool_reg.func({"query": query, "limit": 4})
                out = str(res.output if hasattr(res, "output") else res)
                await self._send_output(out, reply_callback=reply_callback, markdown=True)
            else:
                await self._send_output("❌ Tool `cerca_memoria` non disponibile nel dispatcher.", reply_callback=reply_callback, markdown=True)
            return

        # 2. Subcommand: consolidate
        if clean_args.lower() in ("consolidate", "consolida", "promuovi"):
            await self._cmd_consolidate("", dispatcher, memory_mgr, reply_callback)
            return

        # 3. Default: status
        try:
            status = memory_mgr.get_memory_status(agent_name)
        except Exception as e:
            logger.error("Failed to retrieve memory status for %s: %s", agent_name, e)
            await self._send_output(f"❌ Errore durante il recupero dello stato della memoria: {e}", reply_callback=reply_callback)
            return

        char_cnt = status["char_count"]
        est_tok = status["estimated_tokens"]
        gen_cnt = status["general_count"]
        les_cnt = status["lessons_count"]
        closed_cnt = status["closed_sessions_count"]
        arch_sum = status["archived_summaries_count"]
        arch_log = status["archived_logs_count"]
        pend_cnt = status["pending_sessions_count"]

        lines = [
            f"🧠 **STATO MEMORIA — `{agent_name}`**",
            f"📁 **File**: `agents/{agent_name}/memory.md`",
            f"📏 **Dimensione**: {char_cnt} caratteri (~{est_tok} token stima preventiva)\n",
            f"📌 **Sezione Generale**: {gen_cnt} fatti registrati"
        ]

        for item in status["general_items"][:4]:
            lines.append(f"  • {item[:90]}{'...' if len(item) > 90 else ''}")
        if gen_cnt > 4:
            lines.append(f"  *(...altri {gen_cnt - 4} fatti)*")

        lines.append(f"\n💡 **Lezioni Apprese**: {les_cnt} regole/lezioni")
        for item in status["lessons_items"][:3]:
            lines.append(f"  • {item[:90]}{'...' if len(item) > 90 else ''}")
        if les_cnt > 3:
            lines.append(f"  *(...altre {les_cnt - 3} lezioni)*")

        lines.append(f"\n🔄 **Rolling Buffer (Sessioni Chiuse)**: {closed_cnt} / 3 attive in memoria")
        for s in status["closed_sessions"]:
            sid = s["session_id"]
            first_preview = ""
            for l in s["content"].splitlines()[1:]:
                if "Tool Eseguiti" in l or "Turni Utente" in l:
                    first_preview += f" ({l.strip().lstrip('-* ')})"
            lines.append(f"  • `{sid}`{first_preview}")

        lines.append(f"\n📂 **Archivio Storico su Disco (`sessions/{agent_name}/`)**:")
        lines.append(f"  • 💾 Riassunti (.summary.md): **{arch_sum}**")
        lines.append(f"  • 📦 Log archiviati (.jsonl.summarized): **{arch_log}**")
        if pend_cnt > 0:
            lines.append(f"  • ⏳ Sessioni aperte/non riassunte (.jsonl): **{pend_cnt}** (`{', '.join(status['pending_sessions'][:3])}`)")
        else:
            lines.append(f"  • ⏳ Sessioni aperte/non riassunte: **0** (tutte riassunte)")

        lines.append("\n🛠️ **Comandi rapidi**:")
        lines.append("  • `/memory recall <query>` : cerca nell'archivio storico")
        lines.append("  • `/consolidate` : promuove i riassunti in Generale e pulisce il buffer")
        lines.append("  • `/summarize` : genera riassunto dell'ultima sessione")

        await self._send_output("\n".join(lines), reply_callback=reply_callback, markdown=True)

    async def _cmd_debug(self, args: str, dispatcher, memory_mgr, reply_callback=None) -> None:
        """Handle /debug [context | memory | status]."""
        clean_args = args.strip().lower()

        if clean_args in ("memory", "memoria"):
            await self._cmd_memory("", dispatcher, memory_mgr, reply_callback)
            return

        if clean_args in ("context", "contesto", "ctx"):
            from core.common import LoggerManager, Paths
            run_dir = LoggerManager.get_run_dir(Paths.logs)
            last_context_file = run_dir / "last_context.md"

            if last_context_file.exists():
                try:
                    ctx_text = last_context_file.read_text(encoding="utf-8")
                    lines = [
                        "🔍 **ISPEZIONE ULTIMO CONTESTO GENERATO**",
                        f"📄 Snapshot: `{last_context_file}`\n"
                    ]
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
                except Exception as e:
                    logger.debug("Failed reading last_context.md: %s", e)

            stats = self._engine._get_context_size_info()
            await self._send_output(
                f"ℹ️ Nessun snapshot context salvato in `{run_dir}`.\n"
                f"Contesto attivo attuale: {stats['tokens']}/{self._engine.context_max_tokens} token, "
                f"{stats['messages']} messaggi.",
                reply_callback=reply_callback,
                markdown=True
            )
            return

        # Default: /debug o /debug status
        from core.common import LoggerManager, Paths
        from core.engine.reflex_layer import ReflexLayer
        reflex_inst = ReflexLayer.get_instance()
        reflex_status = "🟢 Abilitato (System 1)" if reflex_inst.is_enabled() else "⚪ Disabilitato (Standalone demo: python demo_laya.py)"

        stats = self._engine._get_context_size_info()
        run_dir = LoggerManager.get_run_dir(Paths.logs)
        last_context_file = run_dir / "last_context.md"

        msg_lines = [
            f"🛠️ **DIAGNOSTICA & DEBUG CECIOCLAW**",
            f"- **Agente**: `{self._engine.current_agent}` | **Sessione**: `{self._engine.session_id}`",
            f"- **Modello**: `{self._engine.model_key}` ({self._engine.model_config.get('id', '?')})",
            f"- **Finestra Contesto**: {stats['tokens']}/{self._engine.context_max_tokens} tok ({stats['messages']} msg)",
            f"- **Reflex Layer (Laya)**: {reflex_status}",
            f"- **Directory Log**: `{run_dir}`",
            f"  ↳ Ultimo context snapshot: `{'✅ Presente' if last_context_file.exists() else '⏳ In attesa del primo turno'}`",
            f"\n**Sottocomandi di Debug:**",
            f"- `/debug context` : visualizza scomposizione del system prompt e token per sezione",
            f"- `/debug memory` : visualizza stato completo di memory.md e sessioni",
            f"- `/status` : metriche di latenza e token per secondo dell'ultima inferenza",
        ]
        await self._send_output("\n".join(msg_lines), reply_callback=reply_callback, markdown=True)

    async def _cmd_stop(self, args: str, dispatcher, memory_mgr, reply_callback=None) -> None:
        """Handle /stop, /abort, /annulla."""
        await self._send_output("ℹ️ Nessuna operazione in corso da interrompere.", reply_callback=reply_callback)

    async def _cmd_timer(self, args: str, dispatcher, memory_mgr, reply_callback=None) -> None:
        """Handle /timer command (list, cancel, and fast in-registration)."""
        from datetime import datetime
        import re
        from core.scheduler import BackgroundScheduler

        scheduler = getattr(CommandRouter, "scheduler", None) or BackgroundScheduler.get_instance()
        if not scheduler:
            await self._send_output("⚠️ Scheduler non attivo o non disponibile.", reply_callback=reply_callback)
            return

        clean_args = args.strip()

        # 1. /timer (list active timers)
        if not clean_args or clean_args.lower() in ("list", "ls"):
            timers = scheduler.get_active_timers()
            if not timers:
                await self._send_output("ℹ️ Nessun promemoria attivo.", reply_callback=reply_callback)
                return

            lines = ["⏱️ **PROMEMORIA ATTIVI:**"]
            keyboard = []
            try:
                from telegram import InlineKeyboardButton, InlineKeyboardMarkup
                has_tg = True
            except ImportError:
                has_tg = False

            for t in timers:
                try:
                    due_dt = datetime.fromisoformat(t.due_at)
                    due_str = due_dt.strftime("%d/%m %H:%M:%S")
                except Exception:
                    due_str = t.due_at
                lines.append(f"- `[{t.id}]` ⏰ **{due_str}**: {t.messaggio} *(agente: {t.agente}, canale: {t.canale})*")
                if has_tg:
                    keyboard.append([
                        InlineKeyboardButton(f"❌ Elimina {t.id}", callback_data=f"timer_done_{t.id}"),
                        InlineKeyboardButton(f"💤 +5m {t.id}", callback_data=f"timer_snooze_{t.id}_5"),
                    ])

            lines.append("\nPer cancellare: `/timer cancel <id>`")
            reply_markup = InlineKeyboardMarkup(keyboard) if (has_tg and keyboard) else None
            await self._send_output("\n".join(lines), reply_callback=reply_callback, markdown=True, reply_markup=reply_markup)
            return

        # 2. /timer cancel <id>
        if clean_args.lower().startswith("cancel") or clean_args.lower().startswith("delete") or clean_args.lower().startswith("rm"):
            parts = clean_args.split()
            if len(parts) < 2:
                await self._send_output("❌ Uso: `/timer cancel <id>`", reply_callback=reply_callback, markdown=True)
                return
            timer_id = parts[1].strip()
            success = scheduler.cancel_timer(timer_id)
            if success:
                await self._send_output(f"✅ Promemoria `{timer_id}` annullato con successo.", reply_callback=reply_callback, markdown=True)
            else:
                await self._send_output(f"❌ Promemoria `{timer_id}` non trovato o già completato.", reply_callback=reply_callback, markdown=True)
            return

        # 3. /timer in <tempo> <messaggio>
        time_part = ""
        msg_part = ""

        in_match = re.match(r'^in\s+((?:\d+\s*(?:d|gg|giorn[oi]|h|ore|ora|m|min|minut[oi]|s|sec|second[oi])\s*)+)\s+(.*)$', clean_args, flags=re.IGNORECASE)
        if in_match:
            time_part = in_match.group(1).strip()
            msg_part = in_match.group(2).strip()
        elif clean_args.lower().startswith("in "):
            tokens = clean_args.split(None, 2)
            if len(tokens) >= 3:
                time_part = tokens[1]
                msg_part = tokens[2]
            elif len(tokens) == 2:
                time_part = tokens[1]
                msg_part = "Promemoria"
        else:
            abs_match = re.match(r'^(domani\s+(?:alle\s+)?\d{1,2}[:.]\d{2}(?:[:.]\d{2})?|\d{1,2}[:.]\d{2}(?:[:.]\d{2})?)\s+(.*)$', clean_args, flags=re.IGNORECASE)
            if abs_match:
                time_part = abs_match.group(1).strip()
                msg_part = abs_match.group(2).strip()
            else:
                tokens = clean_args.split(None, 1)
                if len(tokens) == 2:
                    time_part = tokens[0]
                    msg_part = tokens[1]

        if not time_part or not msg_part:
            await self._send_output(
                "❌ Sintassi non valida.\n"
                "Uso corretto:\n"
                "- `/timer` (mostra la lista)\n"
                "- `/timer cancel <id>` (annulla promemoria)\n"
                "- `/timer in <tempo> <messaggio>` (es. `/timer in 10m controllare la pasta`)",
                reply_callback=reply_callback,
                markdown=True,
            )
            return

        chat_id = None
        canale = "auto"
        is_telegram = self._engine.client_id != "cli" or getattr(self._engine, "fixed_agent", None)
        if is_telegram and self._engine.client_id.startswith("tg_"):
            chat_id = self._engine.client_id.replace("tg_", "")
            canale = "telegram"

        try:
            timer = scheduler.schedule_timer(
                quando=time_part,
                messaggio=msg_part,
                agente=self._engine.current_agent,
                canale=canale,
                chat_id=chat_id,
            )
            due_dt = datetime.fromisoformat(timer.due_at)
            due_str = due_dt.strftime("%H:%M:%S") if due_dt.date() == datetime.now().date() else due_dt.strftime("%d/%m %H:%M")
            await self._send_output(
                f"✅ Promemoria impostato per le <b>{due_str}</b> (ID: <code>{timer.id}</code>):\n<i>{timer.messaggio}</i>",
                reply_callback=reply_callback,
                markdown=True,
            )
        except Exception as e:
            await self._send_output(f"❌ Errore schedulazione promemoria: {e}", reply_callback=reply_callback)

    async def _cmd_pianifica(self, args: str, dispatcher, memory_mgr, reply_callback=None) -> None:
        """Handle /pianifica and /schedule (list, run <id>, toggle <id>)."""
        from datetime import datetime
        from core.scheduler import BackgroundScheduler

        scheduler = getattr(CommandRouter, "scheduler", None) or BackgroundScheduler.get_instance()
        if not scheduler:
            await self._send_output("⚠️ Scheduler non attivo o non disponibile.", reply_callback=reply_callback)
            return

        clean_args = args.strip()

        # 1. /pianifica (list all routines)
        if not clean_args or clean_args.lower() in ("list", "ls"):
            routines = scheduler.get_routines()
            if not routines:
                await self._send_output("ℹ️ Nessuna routine pianificata configurata in `routines.yaml`.", reply_callback=reply_callback, markdown=True)
                return

            lines = ["📅 **ROUTINE PIANIFICATE:**\n"]
            keyboard = []
            try:
                from telegram import InlineKeyboardButton, InlineKeyboardMarkup
                has_tg = True
            except ImportError:
                has_tg = False

            for r in routines:
                state_icon = "🟢 Attiva" if r.enabled else "⏸️ Disattivata"
                next_str = "N/D"
                if r.next_run:
                    try:
                        next_dt = datetime.fromisoformat(r.next_run)
                        next_str = next_dt.strftime("%d/%m %H:%M:%S")
                    except Exception:
                        next_str = r.next_run

                rec_desc = "ricorrente" if r.ripeti else "singola (one-shot)"
                lines.append(
                    f"- `[{r.id}]` **{r.nome}** ({state_icon})\n"
                    f"  ⏰ *Pianificazione:* `{r.quando}` ({rec_desc}) | ⏭️ *Prossima:* {next_str}\n"
                    f"  ⚙️ *Tipo:* `{r.tipo}` | 👤 *Agente:* `{r.agente}` | 📡 *Canale:* `{r.canale}`\n"
                )

                if has_tg:
                    toggle_label = "⏸️ Disattiva" if r.enabled else "▶️ Attiva"
                    keyboard.append([
                        InlineKeyboardButton(f"▶️ Esegui {r.id}", callback_data=f"routine_run_{r.id}"),
                        InlineKeyboardButton(f"{toggle_label} {r.id}", callback_data=f"routine_toggle_{r.id}"),
                    ])

            lines.append("Comandi disponibili:\n- `/pianifica run <id>`\n- `/pianifica toggle <id>`")
            reply_markup = InlineKeyboardMarkup(keyboard) if (has_tg and keyboard) else None
            await self._send_output("\n".join(lines), reply_callback=reply_callback, markdown=True, reply_markup=reply_markup)
            return

        # 2. /pianifica run <id>
        if clean_args.lower().startswith("run"):
            parts = clean_args.split()
            if len(parts) < 2:
                await self._send_output("❌ Uso: `/pianifica run <id>`", reply_callback=reply_callback, markdown=True)
                return
            routine_id = parts[1].strip()
            routine = scheduler.get_routine(routine_id)
            if not routine:
                await self._send_output(f"❌ Routine `{routine_id}` non trovata.", reply_callback=reply_callback, markdown=True)
                return

            await self._send_output(f"⏳ Avvio forzato della routine `{routine_id}` in corso...", reply_callback=reply_callback, markdown=True)
            try:
                res = await scheduler.execute_routine(routine_id, manual_force=True)
                await self._send_output(f"✅ Routine `{routine_id}` completata con successo:\n\n{res}", reply_callback=reply_callback, markdown=True)
            except Exception as e:
                logger.error("Failed forced routine execution: %s", e)
                await self._send_output(f"❌ Errore esecuzione routine `{routine_id}`: {e}", reply_callback=reply_callback, markdown=True)
            return

        # 3. /pianifica toggle <id>
        if clean_args.lower().startswith("toggle"):
            parts = clean_args.split()
            if len(parts) < 2:
                await self._send_output("❌ Uso: `/pianifica toggle <id>`", reply_callback=reply_callback, markdown=True)
                return
            routine_id = parts[1].strip()
            try:
                new_state = scheduler.toggle_routine(routine_id)
                status_str = "🟢 abilitata" if new_state else "⏸️ disabilitata"
                await self._send_output(f"✅ Routine `{routine_id}` {status_str}.", reply_callback=reply_callback, markdown=True)
            except ValueError as e:
                await self._send_output(f"❌ {e}", reply_callback=reply_callback, markdown=True)
            return

        await self._send_output(
            "❌ Sintassi non valida.\n"
            "Uso corretto:\n"
            "- `/pianifica` (mostra l'elenco delle routine)\n"
            "- `/pianifica run <id>` (forza esecuzione immediata)\n"
            "- `/pianifica toggle <id>` (attiva o disattiva la routine)",
            reply_callback=reply_callback,
            markdown=True,
        )

    async def _cmd_heartbeat(self, args: str, dispatcher, memory_mgr, reply_callback=None) -> None:
        """Handle /heartbeat (or /hb) command: status, trigger/run, toggle."""
        from core.scheduler import BackgroundScheduler
        scheduler = getattr(self, "scheduler", None) or getattr(CommandRouter, "scheduler", None) or BackgroundScheduler.get_instance()
        if not scheduler:
            await self._send_output("⚠️ Scheduler non attivo o non disponibile.", reply_callback=reply_callback)
            return

        clean_args = args.strip().lower()

        # 1. /heartbeat trigger or /heartbeat run
        if clean_args in ("trigger", "run"):
            await self._send_output("⏳ Avvio manuale del battito cardiaco autonomo in corso...", reply_callback=reply_callback, markdown=True)
            try:
                res = await scheduler.trigger_heartbeat(manual_force=True)
                agents_res = res.get("agents", {})
                if not agents_res:
                    await self._send_output("ℹ️ Nessun agente abilitato o esecuzione terminata senza azioni.", reply_callback=reply_callback, markdown=True)
                    return

                lines = ["💓 **ESITO BATTITO CARDIACO:**\n"]
                for ag_name, ag_info in agents_res.items():
                    st = ag_info.get("status", "UNKNOWN")
                    if st == "SILENT_OK":
                        lines.append(f"- 👤 **{ag_name}**: 🤫 Nessuna anomalia (`SILENT_OK`)")
                    elif st == "NOTIFIED":
                        msg_preview = ag_info.get("message", "")
                        lines.append(f"- 👤 **{ag_name}**: 📢 Notifica inviata:\n> {msg_preview}")
                    else:
                        lines.append(f"- 👤 **{ag_name}**: `{st}`")
                await self._send_output("\n".join(lines), reply_callback=reply_callback, markdown=True)
            except Exception as e:
                logger.error("Failed manual heartbeat trigger: %s", e)
                await self._send_output(f"❌ Errore esecuzione battito cardiaco: {e}", reply_callback=reply_callback, markdown=True)
            return

        # 2. /heartbeat toggle
        if clean_args == "toggle":
            try:
                new_state = scheduler.toggle_heartbeat()
                status_str = "🟢 abilitato" if new_state else "⏸️ disabilitato"
                await self._send_output(f"✅ Heartbeat autonomo {status_str}.", reply_callback=reply_callback, markdown=True)
            except Exception as e:
                logger.error("Failed toggling heartbeat: %s", e)
                await self._send_output(f"❌ Errore modifica stato heartbeat: {e}", reply_callback=reply_callback, markdown=True)
            return

        # 3. /heartbeat or /heartbeat status (Default)
        if not clean_args or clean_args == "status":
            hb_stat = scheduler.get_heartbeat_status()
            is_enabled = hb_stat.get("enabled", False)
            state_icon = "🟢 Attivo" if is_enabled else "⏸️ Disattivato"
            interval = hb_stat.get("interval_minutes", 30)
            active_hours = hb_stat.get("active_hours", "08:00-22:00")

            next_str = "N/D"
            if hb_stat.get("next_heartbeat"):
                try:
                    next_dt = datetime.fromisoformat(hb_stat["next_heartbeat"])
                    next_str = next_dt.strftime("%d/%m %H:%M:%S")
                except Exception:
                    next_str = hb_stat["next_heartbeat"]

            last_state = hb_stat.get("last_state") or {}
            last_ts = "Mai"
            last_outcome = "N/D"
            if last_state.get("timestamp"):
                try:
                    l_dt = datetime.fromisoformat(last_state["timestamp"])
                    last_ts = l_dt.strftime("%d/%m %H:%M:%S")
                except Exception:
                    last_ts = last_state["timestamp"]
                last_outcome = last_state.get("status", "completed")

            agents_list = hb_stat.get("agents", [])
            lines = [
                "💓 **STATO HEARTBEAT AUTONOMO:**\n",
                f"- **Stato:** {state_icon}",
                f"- **Intervallo:** ogni `{interval}m` (sincronizzato all'orologio)",
                f"- **Finestra attiva:** `{active_hours}`",
                f"- **Prossimo battito:** `{next_str}`",
                f"- **Ultimo battito:** `{last_ts}` ({last_outcome})\n",
                "👥 **AGENTI CONFIGURATI:**",
            ]

            for a in agents_list:
                a_name = a.get("agente", "sconosciuto")
                a_en = "🟢" if a.get("enabled", True) else "⏸️"
                a_ch = a.get("canale") or hb_stat.get("default_channel") or "auto"
                lines.append(f"  {a_en} **{a_name}** (canale: `{a_ch}`)")

            lines.append("\nComandi disponibili:\n- `/heartbeat trigger` (forza battito manuale)\n- `/heartbeat toggle` (attiva/disattiva)")

            keyboard = []
            try:
                from telegram import InlineKeyboardButton, InlineKeyboardMarkup
                has_tg = True
            except ImportError:
                has_tg = False

            if has_tg:
                toggle_btn_label = "⏸️ Disattiva" if is_enabled else "▶️ Attiva"
                keyboard.append([
                    InlineKeyboardButton("💓 Forza Battito", callback_data="hb_trigger"),
                    InlineKeyboardButton(toggle_btn_label, callback_data="hb_toggle"),
                ])

            reply_markup = InlineKeyboardMarkup(keyboard) if (has_tg and keyboard) else None
            await self._send_output("\n".join(lines), reply_callback=reply_callback, markdown=True, reply_markup=reply_markup)
            return

        await self._send_output(
            "❌ Sintassi non valida.\n"
            "Uso corretto:\n"
            "- `/heartbeat` (mostra stato corrente)\n"
            "- `/heartbeat trigger` (forza battito immediato)\n"
            "- `/heartbeat toggle` (attiva o disattiva)",
            reply_callback=reply_callback,
            markdown=True,
        )

    async def _cmd_help(self, args: str, dispatcher, memory_mgr, reply_callback=None) -> None:
        """Handle /help — show available commands."""
        # Sezione Comandi di Sistema
        sys_cmds = self.get_system_commands()
        sys_help = "⚙️ **COMANDI DI SISTEMA**\n"
        is_telegram = self._engine.client_id != "cli" or getattr(self._engine, "fixed_agent", None)
        for cmd in sys_cmds:
            if is_telegram and cmd.name in ("agent", "exit"):
                continue
            sys_help += f"  {cmd.usage} - {cmd.description}\n"
            if cmd.aliases:
                sys_help += f"    (alias: {', '.join(['/'+a for a in cmd.aliases])})\n"

        # Sezione Tool
        tools_help = f"\n🛠️ **TOOL DISPONIBILI ({self._engine.current_agent})**\n"
        schemas = dispatcher.get_tools_schema(self._engine.current_agent)
        if schemas:
            for schema in schemas:
                func = schema.get("function", {})
                name = func.get("name", "")
                desc = func.get("description", "Esegue il tool")
                # Prendi solo la prima frase o riga per non sporcare troppo l'output
                desc_short = desc.split('.')[0].split('\n')[0].strip()
                tools_help += f"  /{name} - {desc_short}\n"
        else:
            tools_help += "  Nessun tool disponibile per questo agente.\n"

        msg = f"{sys_help}{tools_help}"
        await self._send_output(msg, reply_callback=reply_callback)

    async def _execute_direct_tool(self, cmd: str, args: str, dispatcher, reply_callback=None) -> bool:
        """Execute a tool directly from CLI via /tool_name."""
        actual_cmd = cmd.replace("-", "_")
        tool_config = dispatcher.get_tool_config(actual_cmd)
        
        if not tool_config:
            # Maybe it wasn't dashed
            actual_cmd = cmd
            tool_config = dispatcher.get_tool_config(actual_cmd)
            
        if not tool_config:
            return False

        allowed_tools = self._engine.config.get_dict(f"agents.{self._engine.current_agent}.tools") or {}
        canonical_cmd = tool_config.name
        is_system_tool = (
            canonical_cmd in ("summarize_session", "summarize")
            or getattr(tool_config.tool_instance, "system_only", False)
        )
        if not is_system_tool and actual_cmd not in allowed_tools and canonical_cmd not in allowed_tools:
            await self._send_output(f"⚠️ Tool '{actual_cmd}' non consentito per agente '{self._engine.current_agent}'.", reply_callback=reply_callback)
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

            if isinstance(parsed_args, dict) and canonical_cmd in ("summarize_session", "summarize"):
                parsed_args.setdefault("active_session_id", self._engine.session_id)
                parsed_args.setdefault("active_context_messages", self._engine.context_window)

            logger.info(f"Executing direct tool '{actual_cmd}' by USER (context: {self._engine.current_agent})")
            
            import inspect
            if "agent_name" in inspect.signature(tool_config.func).parameters:
                result = await tool_config.func(parsed_args, self._engine.current_agent)
            else:
                result = await tool_config.func(parsed_args)
                
            raw_input = f"/{cmd} {args}".strip()
            
            no_ctx = dispatcher.parse_no_ctx_flag(raw_input)
            if not no_ctx:
                await self._engine._append_session({"role": "user_tool", "content": raw_input, "output": str(result)})

            display_text = str(result)
            if out_chars > 0 and len(display_text) > out_chars:
                half = (out_chars - 5) // 2
                display_text = display_text[:half] + " ... " + display_text[-half:]

            await self._send_output(f"{display_text}", reply_callback=reply_callback, markdown=True)
            return True
        except Exception as e:
            logger.error(f"Direct tool execution failed: {e}")
            await self._send_output(f"❌ {e}", reply_callback=reply_callback)
            return True
