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

    def __init__(self, engine):
        """
        Args:
            engine: Reference to the CecioEngine instance (for accessing current_agent, etc.)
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

    async def _send_output(self, text: str, reply_callback=None, markdown=False):
        if reply_callback:
            if asyncio.iscoroutinefunction(reply_callback):
                await reply_callback(text)
            else:
                res = reply_callback(text)
                if asyncio.iscoroutine(res):
                    await res
        elif markdown:
            self._engine._print_markdown(text)
        else:
            self._engine._print(text)

    async def route(self, raw_text: str, dispatcher, memory_mgr, reply_callback=None) -> bool:
        """Attempt to handle the input as a command or tool. Returns True if handled."""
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
            asyncio.create_task(CommandRouter.restart_callback())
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

    async def _cmd_stop(self, args: str, dispatcher, memory_mgr, reply_callback=None) -> None:
        """Handle /stop, /abort, /annulla."""
        await self._send_output("ℹ️ Nessuna operazione in corso da interrompere.", reply_callback=reply_callback)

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
