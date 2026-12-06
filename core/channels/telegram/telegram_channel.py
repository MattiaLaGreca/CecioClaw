import asyncio
import html
import inspect
import json
import logging
import re
import time
import uuid
from typing import Any, Dict, List, Optional, Set, Tuple

from core.channels.base_channel import BaseChannel
from core.channels.event_router import EventRouter
from core.common import Paths, TaskTracker
from core.common.actions import normalize_actions
from core.common.file_io import atomic_write_json, safe_read_text
from core.engine import CecioEngine, CommandRouter

try:
    from telegram.constants import ParseMode
except ImportError:
    ParseMode = None

logger = logging.getLogger(__name__)


class TelegramChannel(BaseChannel):
    """Encapsulates multi-agent Telegram bots lifecycle, routing, and message sanitization."""

    def __init__(
        self,
        config_store: Optional[Any] = None,
        dispatcher: Optional[Any] = None,
        memory_mgr: Optional[Any] = None,
        debug_chat_id: Optional[str] = None,
        event_router: Optional[Any] = None,
    ) -> None:
        """Initialize the TelegramChannel manager.

        Args:
            config_store: Optional ConfigStore or dictionary containing application configuration.
            dispatcher: Optional ToolDispatcher for tool execution.
            memory_mgr: Optional MemoryManager for session persistence.
            debug_chat_id: Optional Telegram chat ID for system and debug notifications.
            event_router: Optional EventRouter providing continuous per-agent engine instances.
        """
        self._config_store = config_store
        self._config = config_store
        self._debug_chat_id = str(debug_chat_id) if debug_chat_id is not None else None
        self._owns_event_router = event_router is None
        self._event_router = (
            event_router
            if event_router is not None
            else EventRouter(config_store=config_store, dispatcher=dispatcher, memory_mgr=memory_mgr)
        )
        self._dispatcher = dispatcher
        self._memory_mgr = memory_mgr

        self._telegram_apps: List[Any] = []
        self._telegram_apps_dict: Dict[str, Any] = {}
        self._telegram_engines_registry: List[CecioEngine] = []
        self._bound_engines_by_agent: Dict[str, Dict[str, CecioEngine]] = {}
        self._startup_completed_agents: Set[str] = set()
        self._startup_tasks_in_progress: Set[str] = set()
        self._task_tracker = TaskTracker()

        self.pending_approvals: Dict[str, asyncio.Future[bool]] = {}
        self._pending_approval_meta: Dict[str, Dict[str, Any]] = {}
        self._registered_actions: Dict[str, str] = {}

        self._scheduler: Optional[Any] = None
        self._is_running = False

    @property
    def _dispatcher(self) -> Optional[Any]:
        return self.__dispatcher

    @_dispatcher.setter
    def _dispatcher(self, value: Optional[Any]) -> None:
        self.__dispatcher = value
        if getattr(self, "_owns_event_router", False) and getattr(self, "_event_router", None) is not None:
            self._event_router._dispatcher = value

    @property
    def _memory_mgr(self) -> Optional[Any]:
        return self.__memory_mgr

    @_memory_mgr.setter
    def _memory_mgr(self, value: Optional[Any]) -> None:
        self.__memory_mgr = value
        if getattr(self, "_owns_event_router", False) and getattr(self, "_event_router", None) is not None:
            self._event_router._memory_mgr = value

    def build_markup_from_actions(self, actions: Optional[List[Any]]) -> Optional[Any]:
        """Convert channel-agnostic InteractiveAction items into Telegram InlineKeyboardMarkup."""
        norm = normalize_actions(actions)
        if not norm:
            return None
        try:
            from telegram import InlineKeyboardButton, InlineKeyboardMarkup
        except ImportError:
            return None

        rows_map: Dict[int, List[Any]] = {}
        for act in norm:
            cb_data = act.callback_data
            if not cb_data or len(cb_data.encode("utf-8")) > 64:
                import hashlib
                digest = hashlib.sha1(f"{act.id}|{act.command}".encode("utf-8")).hexdigest()[:12]
                cb_data = f"act_{digest}"
            if cb_data.startswith("act_"):
                if len(self._registered_actions) >= 500:
                    oldest = next(iter(self._registered_actions))
                    self._registered_actions.pop(oldest, None)
                self._registered_actions[cb_data] = act.command

            rows_map.setdefault(act.row, []).append(
                InlineKeyboardButton(act.label, callback_data=cb_data)
            )

        keyboard = [rows_map[r] for r in sorted(rows_map.keys())]
        return InlineKeyboardMarkup(keyboard) if keyboard else None

    @property
    def _background_tasks(self) -> Set[asyncio.Task]:
        """Backward compatibility property proxying active tasks from task tracker."""
        return self._task_tracker.active_tasks

    def get_debug_chat_id(self) -> Optional[str]:
        """Retrieve configured debug_chat_id from explicit setting or config."""
        if self._debug_chat_id:
            return self._debug_chat_id
        if not self._config_store:
            return None
        try:
            # 1. Check channels.telegram.debug_chat_id / telegram_debug_chat_id / global
            get_fn = getattr(self._config_store, "get_default", self._config_store.get)
            cid = (
                get_fn("channels.telegram.debug_chat_id", None)
                or get_fn("channels.telegram.telegram_debug_chat_id", None)
                or get_fn("global.debug_chat_id", None)
                or get_fn("global.telegram_debug_chat_id", None)
                or get_fn("debug_channel.chat_id", None)
            )
            if cid:
                return str(cid)
            # 2. Check each agent in config
            get_dict_fn = getattr(self._config_store, "get_dict", None)
            agents_cfg = get_dict_fn("agents") if get_dict_fn else {}
            if isinstance(agents_cfg, dict):
                for agent_name, agent_cfg in agents_cfg.items():
                    if isinstance(agent_cfg, dict):
                        cid = agent_cfg.get("debug_chat_id") or agent_cfg.get("telegram_debug_chat_id")
                        if cid:
                            return str(cid)
        except Exception as e:
            logger.debug("Error retrieving debug_chat_id from config: %s", e)
        return None

    async def send_debug_notification(self, text: str, parse_mode: Any = None) -> bool:
        """Send a system/debug notification message to the configured debug_chat_id."""
        debug_chat_id = self.get_debug_chat_id()
        if not debug_chat_id:
            logger.debug("No debug_chat_id configured, skipping debug notification.")
            return False

        if not self._telegram_apps:
            logger.debug("No active Telegram apps available to send debug notification.")
            return False

        if parse_mode is None and ParseMode is not None:
            parse_mode = ParseMode.HTML

        app = self._telegram_apps[0]
        try:
            kwargs = {"chat_id": debug_chat_id, "text": text}
            if parse_mode is not None:
                kwargs["parse_mode"] = parse_mode
            await app.bot.send_message(**kwargs)
            return True
        except Exception as e:
            logger.error("Failed to send debug notification to %s: %s", debug_chat_id, e)
            return False

    async def _run_startup_tasks_for_agent(self, agent_name: str, engine: CecioEngine) -> None:
        """Run startup tasks for an agent in background with debug notifications."""
        try:
            if not (self._dispatcher and self._memory_mgr):
                self._startup_completed_agents.add(agent_name)
                return

            do_summarize = engine.agent_config.get("summarize_sessions_on_startup", False)
            if isinstance(do_summarize, str):
                do_summarize = do_summarize.lower() == "true"
            else:
                do_summarize = bool(do_summarize)

            if do_summarize:
                await self.send_debug_notification(
                    f"⏳ <b>Avvio riassunto sessioni pregresse</b> per l'agente <code>{html.escape(agent_name)}</code>..."
                )

            count = await engine.startup_tasks(self._dispatcher, self._memory_mgr)
            self._startup_completed_agents.add(agent_name)

            if do_summarize:
                await self.send_debug_notification(
                    f"✅ <b>Riassunto sessioni completato</b> per <code>{html.escape(agent_name)}</code>.\n"
                    f"Sessioni compattate: <b>{count}</b>"
                )
        except Exception as e:
            logger.error("Error running background startup tasks for %s: %s", agent_name, e)
            await self.send_debug_notification(
                f"⚠️ <b>Errore nei task di avvio</b> per <code>{html.escape(agent_name)}</code>: {html.escape(str(e))}"
            )
        finally:
            self._startup_tasks_in_progress.discard(agent_name)

    def set_scheduler(self, scheduler: Any) -> None:
        """Set the scheduler instance for timer callbacks and register as event listener."""
        self._scheduler = scheduler
        if hasattr(scheduler, "add_event_listener"):
            scheduler.add_event_listener(self.on_scheduler_event)

    def format_timer_notification(self, timer: Any) -> Tuple[str, Any]:
        """Format timer notification with HTML tags and Telegram InlineKeyboardMarkup."""
        from telegram import InlineKeyboardButton, InlineKeyboardMarkup
        msg = getattr(timer, "messaggio", str(timer))
        timer_id = getattr(timer, "id", "")
        formatted_text = f"⏰ <b>Promemoria:</b> {html.escape(msg)}"
        keyboard = [
            [
                InlineKeyboardButton("💤 +5m", callback_data=f"timer_snooze_{timer_id}_5"),
                InlineKeyboardButton("💤 +15m", callback_data=f"timer_snooze_{timer_id}_15"),
                InlineKeyboardButton("💤 +1h", callback_data=f"timer_snooze_{timer_id}_60"),
                InlineKeyboardButton("✅ Fatto", callback_data=f"timer_done_{timer_id}"),
            ]
        ]
        return formatted_text, InlineKeyboardMarkup(keyboard)

    def format_routine_approval(self, routine: Any) -> Tuple[str, Any]:
        """Format routine approval request with HTML tags and confirmation buttons."""
        from telegram import InlineKeyboardButton, InlineKeyboardMarkup
        r_id = getattr(routine, "id", "")
        r_name = getattr(routine, "nome", r_id)
        r_tipo = getattr(routine, "tipo", "tool")
        r_agent = getattr(routine, "agente", "default")
        formatted_text = (
            f"🔔 <b>Richiesta Approvazione Routine:</b>\n"
            f"📌 <b>Nome:</b> {html.escape(r_name)}\n"
            f"🆔 <code>{r_id}</code> (Tipo: <i>{r_tipo}</i>, Agente: <i>{r_agent}</i>)\n\n"
            f"Confermi l'esecuzione immediata?"
        )
        keyboard = [
            [
                InlineKeyboardButton("✅ Esegui ora", callback_data=f"routine_approve_{r_id}"),
                InlineKeyboardButton("❌ Salta", callback_data=f"routine_skip_{r_id}"),
            ]
        ]
        return formatted_text, InlineKeyboardMarkup(keyboard)

    def format_routine_result(self, routine: Any, raw_output: str) -> str:
        """Format routine execution output with HTML tags, escaping dynamic content."""
        r_name = getattr(routine, "nome", getattr(routine, "id", ""))
        r_tipo = getattr(routine, "tipo", "tool")
        icon = "⚙️" if r_tipo == "tool" else ("⛓️" if r_tipo == "pipeline" else ("🤖" if r_tipo == "agentico" else "⚡"))
        return (
            f"{icon} <b>Routine Eseguita:</b> <i>{html.escape(r_name)}</i>\n\n"
            f"{html.escape(raw_output)}"
        )

    async def on_scheduler_event(self, event: Any) -> None:
        """Handle incoming temporal events emitted by BackgroundScheduler."""
        try:
            ev_channel = getattr(event, "channel", "auto")
            if ev_channel and ev_channel not in ("auto", "telegram", "all"):
                return

            ev_type = getattr(event, "event_type", None)
            if hasattr(ev_type, "value"):
                ev_type = ev_type.value
            data = getattr(event, "data", {})
            agent_name = getattr(event, "agent", "default")
            chat_id = getattr(event, "chat_id", None)

            if ev_type == "timer_triggered":
                timer_id = data.get("timer_id", "")
                raw_msg = data.get("raw_message") or data.get("message", "")
                is_catchup = data.get("is_catchup", False)
                dummy_timer = type("DummyTimer", (), {"id": timer_id, "messaggio": raw_msg})()
                text, markup = self.format_timer_notification(dummy_timer)
                if is_catchup:
                    text = f"⚠️ [Recupero]\n{text}"
                await self.send_proactive_message(
                    agent_name=agent_name,
                    text=text,
                    chat_id=chat_id,
                    reply_markup=markup,
                    is_html=True,
                )
            elif ev_type == "routine_approval_request":
                r_id = data.get("routine_id", "")
                r_name = data.get("nome", r_id)
                r_tipo = data.get("tipo", "tool")
                dummy_routine = type("DummyRoutine", (), {"id": r_id, "nome": r_name, "tipo": r_tipo, "agente": agent_name})()
                text, markup = self.format_routine_approval(dummy_routine)
                await self.send_proactive_message(
                    agent_name=agent_name,
                    text=text,
                    chat_id=chat_id,
                    reply_markup=markup,
                    is_html=True,
                )
            elif ev_type in ("routine_completed", "routine_failed"):
                r_id = data.get("routine_id", "")
                r_name = data.get("nome", r_id)
                r_tipo = data.get("tipo", "tool")
                output = data.get("output", data.get("error", ""))
                dummy_routine = type("DummyRoutine", (), {"id": r_id, "nome": r_name, "tipo": r_tipo})()
                text = self.format_routine_result(dummy_routine, output)
                await self.send_proactive_message(
                    agent_name=agent_name,
                    text=text,
                    chat_id=chat_id,
                    is_html=True,
                )
        except Exception as e:
            logger.error("Error handling scheduler event in TelegramChannel: %s", e)

    @property
    def name(self) -> str:
        """Channel identifier."""
        return "telegram"

    @property
    def is_running(self) -> bool:
        """True if any telegram bot is running."""
        return self._is_running

    @property
    def telegram_apps(self) -> List[Any]:
        """List of active telegram applications."""
        return self._telegram_apps

    @property
    def engines(self) -> List[CecioEngine]:
        """List of registered Telegram engine instances."""
        return self._telegram_engines_registry

    @staticmethod
    def format_html_message(response_text: str) -> str:
        """
        Sanitize and convert markdown text to Telegram-supported HTML tags.
        Strips ANSI terminal escape sequences and escapes HTML characters.
        """
        # Strip terminal color codes for Telegram
        clean_text = re.sub(r'\x1b\[[0-9;]*m', '', response_text)

        # Escape first so that user-provided < > & don't break the HTML
        html_text = html.escape(clean_text)

        # Code blocks (already escaped, match triple backticks)
        html_text = re.sub(r'```(.*?)```', r'<pre>\1</pre>', html_text, flags=re.DOTALL)

        # Inline code
        html_text = re.sub(r'`([^`]+)`', r'<code>\1</code>', html_text)

        # Bold (**text**)
        html_text = re.sub(r'\*\*(.+?)\*\*', r'<b>\1</b>', html_text)

        # Markdown Headers to Bold
        html_text = re.sub(r'^#+\s+(.+)$', r'<b>\1</b>', html_text, flags=re.MULTILINE)

        # Italic (*text*)
        html_text = re.sub(r'(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)', r'<i>\1</i>', html_text)

        # Markdown Links [text](url)
        html_text = re.sub(r'\[([^\]]+)\]\(([^)]+)\)', r'<a href="\2">\1</a>', html_text)

        # Blockquotes for Telegram (including thinking blocks)
        html_text = re.sub(
            r'(?:^&gt;\s*.*(?:\n|$))+',
            lambda m: f"<blockquote>{re.sub(r'^&gt;\s*', '', m.group(0), flags=re.MULTILINE).strip()}</blockquote>\n",
            html_text,
            flags=re.MULTILINE,
        )

        return html_text

    @classmethod
    def smart_chunk_text(cls, text: str, max_chars: int = 4000) -> List[str]:
        """Semantically chunk text for Telegram preserving markdown blocks, HTML, and quotes.

        Splits on paragraph breaks (\n\n), line breaks (\n), and words/sentences.
        Preserves HTML tag integrity and properly closes/reopens code blocks and quote blocks across chunks.
        """
        if not text:
            return []
        if len(text) <= max_chars:
            return [text]

        chunk_step = max(50, max_chars - 100)
        raw_paragraphs = text.split("\n\n")
        units: List[tuple[str, str]] = []

        for i, para in enumerate(raw_paragraphs):
            sep = "\n\n" if i < len(raw_paragraphs) - 1 else ""
            if len(para) + len(sep) <= max_chars:
                units.append((para, sep))
            else:
                lines = para.split("\n")
                for j, line in enumerate(lines):
                    line_sep = "\n" if j < len(lines) - 1 else sep
                    if len(line) + len(line_sep) <= max_chars:
                        units.append((line, line_sep))
                    else:
                        sentences = re.split(r'(?<=[.!?])\s+', line)
                        for k, sent in enumerate(sentences):
                            sent_sep = " " if k < len(sentences) - 1 else line_sep
                            if len(sent) + len(sent_sep) <= max_chars:
                                units.append((sent, sent_sep))
                            else:
                                words = sent.split(" ")
                                sub_accum = ""
                                for w in words:
                                    if len(sub_accum) + len(w) + 1 <= chunk_step:
                                        sub_accum = f"{sub_accum} {w}" if sub_accum else w
                                    else:
                                        if sub_accum:
                                            units.append((sub_accum, " "))
                                        if len(w) > chunk_step:
                                            for start_idx in range(0, len(w), chunk_step):
                                                units.append((w[start_idx : start_idx + chunk_step], " "))
                                            sub_accum = ""
                                        else:
                                            sub_accum = w
                                if sub_accum:
                                    units.append((sub_accum, sent_sep))

        chunks: List[str] = []
        current_chunk = ""
        in_code_block = False
        code_block_lang = ""
        in_quote = False
        open_html_tags: List[tuple[str, str]] = []
        tag_pattern = re.compile(r"<(/?)([a-zA-Z0-9_\-]+)(?:\s+[^>]*)?>")

        for unit_text, sep in units:
            addition = unit_text + sep

            closing_tags_len = sum(len(f"</{t[0]}>") for t in open_html_tags)
            tentative_len = len(current_chunk) + len(addition) + (4 if in_code_block else 0) + closing_tags_len

            if tentative_len > max_chars and current_chunk:
                chunk_to_emit = current_chunk
                if in_code_block:
                    chunk_to_emit += "\n```"
                if open_html_tags:
                    chunk_to_emit += "".join(f"</{t[0]}>" for t in reversed(open_html_tags))

                chunks.append(chunk_to_emit.strip())

                current_chunk = ""
                if in_code_block:
                    current_chunk += f"```{code_block_lang}\n"
                if open_html_tags:
                    current_chunk += "".join(t[1] for t in open_html_tags)
                if in_quote and not unit_text.startswith(">"):
                    unit_text = "\n".join(
                        f"> {l}" if not l.startswith(">") and l.strip() else l
                        for l in unit_text.splitlines()
                    )
                    addition = unit_text + sep

            for match in re.finditer(r"```([a-zA-Z0-9_\-]*)", addition):
                if not in_code_block:
                    in_code_block = True
                    code_block_lang = match.group(1).strip()
                else:
                    in_code_block = False
                    code_block_lang = ""

            for m in tag_pattern.finditer(addition):
                is_close, tname = m.group(1) == "/", m.group(2).lower()
                if m.group(0).endswith("/>") or tname in ("br", "hr", "img"):
                    continue
                if is_close:
                    for idx in range(len(open_html_tags) - 1, -1, -1):
                        if open_html_tags[idx][0] == tname:
                            open_html_tags.pop(idx)
                            break
                else:
                    open_html_tags.append((tname, m.group(0)))

            current_chunk += addition
            if "\n" in sep:
                in_quote = False
            else:
                last_line = current_chunk.rsplit("\n", 1)[-1]
                in_quote = last_line.startswith(">")

        if current_chunk.strip():
            if in_code_block and not current_chunk.rstrip().endswith("```"):
                current_chunk += "\n```"
            if open_html_tags:
                current_chunk += "".join(f"</{t[0]}>" for t in reversed(open_html_tags))
            chunks.append(current_chunk.strip())

        return [c for c in chunks if c]

    @staticmethod
    def sanitize_command_name(name: str) -> str:
        """
        Sanitize command name according to Telegram rules:
        1-32 characters, lowercase alphanumeric and underscores only.
        """
        safe_name = re.sub(r'[^a-z0-9_]', '_', name.lower())[:32]
        return safe_name

    @staticmethod
    def sanitize_command_desc(raw_desc: str, default_name: str = "") -> str:
        """Sanitize command description: first non-empty line, max 256 characters."""
        first_line = raw_desc.strip().split('\n')[0].strip() if raw_desc else ""
        safe_desc = re.sub(r'\s+', ' ', first_line).strip()
        if not safe_desc:
            safe_desc = f"Esegue il tool {default_name}" if default_name else "Comando CecioClaw"
        return safe_desc[:256]

    def build_bot_commands(self, engine: CecioEngine, agent_name: str) -> List[Any]:
        """Build list of BotCommand objects for system commands and agent tools."""
        try:
            from telegram import BotCommand
        except ImportError:
            return []

        commands: List[BotCommand] = []

        # 1. System Commands
        if hasattr(engine, "_router") and engine._router:
            get_cmds = engine._router.get_system_commands
            try:
                sig = inspect.signature(get_cmds)
                sys_cmds = get_cmds(channel="telegram") if "channel" in sig.parameters else get_cmds()
            except Exception:
                sys_cmds = get_cmds()
            for sys_cmd in sys_cmds:
                if sys_cmd.name in ("agent", "exit", "agente", "chiudi", "disconnetti"):
                    continue
                safe_desc = self.sanitize_command_desc(sys_cmd.description, sys_cmd.name)
                safe_name = self.sanitize_command_name(sys_cmd.name)
                if safe_name:
                    commands.append(BotCommand(command=safe_name, description=safe_desc))

        # 2. Agent Tools
        if self._dispatcher:
            schemas = self._dispatcher.get_tools_schema(agent_name)
            for schema in schemas:
                func = schema.get("function", {})
                name = func.get("name", "")
                cfg = self._dispatcher.get_tool_config(name)
                if cfg and not getattr(cfg, "user_command", True):
                    continue
                if cfg and hasattr(cfg, "tool_instance") and cfg.tool_instance is not None:
                    if getattr(cfg.tool_instance, "user_command", True) is False:
                        continue
                raw_desc = func.get("description", "")
                safe_desc = self.sanitize_command_desc(raw_desc, name)
                safe_name = self.sanitize_command_name(name)
                if safe_name:
                    commands.append(BotCommand(command=safe_name, description=safe_desc))

        return commands

    async def request_tool_approval(
        self,
        message: Any,
        chat_id: str,
        tool_name: str,
        tool_args: dict,
        timeout: float = 120.0,
        user_id: Optional[str] = None,
    ) -> bool:
        """Send inline approval request and await user decision or timeout."""
        from telegram import InlineKeyboardButton, InlineKeyboardMarkup
        from telegram.constants import ParseMode

        if user_id is None:
            raw_uid = None
            if hasattr(message, "from_user") and message.from_user:
                raw_uid = getattr(message.from_user, "id", None)
            elif hasattr(message, "effective_user") and message.effective_user:
                raw_uid = getattr(message.effective_user, "id", None)
            if isinstance(raw_uid, (int, str)):
                user_id = str(raw_uid)

        approval_id = uuid.uuid4().hex[:8]
        loop = asyncio.get_running_loop()
        future: asyncio.Future[bool] = loop.create_future()
        self.pending_approvals[approval_id] = future

        try:
            formatted_args = json.dumps(tool_args, indent=2, ensure_ascii=False) if tool_args else "{}"
        except Exception:
            formatted_args = str(tool_args) if tool_args is not None else "{}"

        if len(formatted_args) > 1000:
            formatted_args = formatted_args[:1000] + "\n... [TRUNCATED] ..."

        safe_tool = html.escape(tool_name)
        safe_args = html.escape(formatted_args)

        keyboard = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("✅ Approva", callback_data=f"gate_approve_{approval_id}"),
                InlineKeyboardButton("❌ Rifiuta", callback_data=f"gate_deny_{approval_id}"),
            ]
        ])

        gate_prompt = (
            f"⏸️ <b>Richiesta Approvazione Tool</b>\n"
            f"<b>Tool:</b> <code>{safe_tool}</code>\n"
            f"<b>Parametri:</b>\n"
            f"<pre>{safe_args}</pre>"
        )

        sent_msg = None
        try:
            sent_msg = await message.reply_text(
                gate_prompt,
                reply_markup=keyboard,
                parse_mode=ParseMode.HTML,
            )
        except Exception as e:
            logger.warning("Failed to send gate prompt with HTML, retrying plain text: %s", e)
            plain_prompt = (
                f"⏸️ Richiesta Approvazione Tool\n"
                f"Tool: {tool_name}\n"
                f"Parametri:\n{formatted_args}"
            )
            try:
                sent_msg = await message.reply_text(plain_prompt, reply_markup=keyboard)
            except Exception as e_plain:
                logger.error("Failed to send plain gate prompt: %s", e_plain)

        self._pending_approval_meta[approval_id] = {
            "tool_name": tool_name,
            "chat_id": str(chat_id),
            "user_id": str(user_id) if user_id is not None else None,
            "timestamp": time.time(),
            "sent_msg": sent_msg,
        }

        try:
            approved = await asyncio.wait_for(future, timeout=timeout)
            return bool(approved)
        except asyncio.TimeoutError:
            if not future.done():
                future.cancel()
            timeout_text = "⏰ Richiesta scaduta (timeout). Tool non eseguito."
            if sent_msg:
                try:
                    await sent_msg.edit_text(timeout_text)
                except Exception as e:
                    logger.debug("Failed to edit timed out gate message: %s", e)
            return False
        except asyncio.CancelledError:
            if not future.done():
                future.cancel()
            cancel_text = "🛑 Richiesta annullata (/ferma). Tool non eseguito."
            if sent_msg:
                try:
                    await sent_msg.edit_text(cancel_text)
                except Exception as e:
                    logger.debug("Failed to edit cancelled gate message: %s", e)
            raise
        finally:
            self.pending_approvals.pop(approval_id, None)
            self._pending_approval_meta.pop(approval_id, None)

    async def cancel_pending_approvals(self, chat_id: Optional[str] = None) -> int:
        """Cancel any pending tool approvals, optionally filtered by chat_id."""
        cancelled_count = 0
        for app_id, meta in list(self._pending_approval_meta.items()):
            if chat_id is None or meta.get("chat_id") == str(chat_id):
                fut = self.pending_approvals.get(app_id)
                if fut and not fut.done():
                    fut.cancel()
                sent_msg = meta.get("sent_msg")
                if sent_msg:
                    try:
                        await sent_msg.edit_text("🛑 Richiesta annullata (/ferma). Tool non eseguito.")
                    except Exception as e:
                        logger.debug("Failed to edit gate message on cancel: %s", e)
                self.pending_approvals.pop(app_id, None)
                self._pending_approval_meta.pop(app_id, None)
                cancelled_count += 1
        return cancelled_count

    def _get_shared_engine(self, agent_name: str) -> CecioEngine:
        """Retrieve the single shared engine instance for the agent via EventRouter."""
        return self._event_router.get_engine(agent_name)

    def _create_handlers(self, bound_agent_name: str, bound_engines: Dict[str, CecioEngine]):
        """Create message and callback query handlers for an agent's Telegram bot."""
        from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
        from telegram.constants import ParseMode
        from telegram.ext import ContextTypes

        if bound_engines and bound_agent_name not in self._event_router.engines:
            prebound_eng = next(iter(bound_engines.values()), None)
            if prebound_eng is not None:
                self._event_router.register_engine(bound_agent_name, prebound_eng)

        async def tg_message_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
            message = update.effective_message
            if not message or not message.text:
                return

            bot_username = context.bot.username
            is_group = message.chat.type in ["group", "supergroup"]
            text = message.text

            if is_group:
                is_reply_to_bot = bool(
                    message.reply_to_message
                    and message.reply_to_message.from_user
                    and message.reply_to_message.from_user.id == context.bot.id
                )
                is_mention = bool(bot_username and f"@{bot_username}" in text)
                is_command = text.startswith("/")

                if not (is_reply_to_bot or is_mention or is_command):
                    return

                if is_mention and bot_username:
                    text = text.replace(f"@{bot_username}", "").strip()

            user_id = str(update.effective_user.id) if update.effective_user else ""
            username = update.effective_user.username if update.effective_user else None
            chat_id = str(message.chat.id)

            current_config = (
                self._config_store.get_dict(f"agents.{bound_agent_name}")
                if self._config_store
                else {}
            ) or {}
            allowed_users = current_config.get("telegram_allowed_users", [])
            allowed_chats = current_config.get("telegram_allowed_chats", [])

            allowed_users_str = [str(u) for u in allowed_users]
            allowed_chats_str = [str(c) for c in allowed_chats]

            is_user_allowed = user_id in allowed_users_str or (username and username in allowed_users)
            is_chat_allowed = chat_id in allowed_chats_str

            if not is_user_allowed and not is_chat_allowed:
                logger.warning(
                    "Unauthorized Telegram access from %s (%s) in chat %s",
                    user_id,
                    username,
                    chat_id,
                )
                await message.reply_text("⛔ Non sei autorizzato a usare questo agente.")
                return

            primary_id = chat_id if is_chat_allowed else user_id
            engine_key = (
                primary_id
                if primary_id in bound_engines
                else username
                if username and username in bound_engines
                else None
            )

            if not engine_key:
                engine_key = primary_id
                logger.info(
                    "[Telegram] Resolving shared continuous engine instance for user/chat %s on %s",
                    primary_id,
                    bound_agent_name,
                )
                tg_eng = self._get_shared_engine(bound_agent_name)
                if bound_agent_name not in self._startup_completed_agents and bound_agent_name not in self._startup_tasks_in_progress:
                    self._startup_tasks_in_progress.add(bound_agent_name)
                    self._task_tracker.track(asyncio.create_task(
                        self._run_startup_tasks_for_agent(bound_agent_name, tg_eng)
                    ))
                bound_engines[primary_id] = tg_eng
                if tg_eng not in self._telegram_engines_registry:
                    self._telegram_engines_registry.append(tg_eng)

            tg_eng = bound_engines[engine_key]

            async def tg_reply(
                response_text: str,
                reply_markup: Optional[Any] = None,
                actions: Optional[List[Any]] = None,
            ):
                try:
                    if reply_markup is None and actions:
                        reply_markup = self.build_markup_from_actions(actions)
                    clean_text = re.sub(r'\x1b\[[0-9;]*m', '', response_text)
                    clean_text = re.sub(r'<\s*/?\s*(?:done|no_output)\s*/?\s*>|\[\s*/?\s*done\s*/?\s*\]', '', clean_text, flags=re.IGNORECASE).strip()
                    if not clean_text and not reply_markup:
                        logger.debug("Suppressed empty Telegram reply after stripping <done>/<no_output> markers")
                        return

                    async def safe_send(text_chunk: str, markup=None):
                        try:
                            html_text = self.format_html_message(text_chunk)
                            await message.reply_text(html_text, parse_mode=ParseMode.HTML, reply_markup=markup)
                        except Exception as e:
                            logger.debug("Failed to send with HTML, retrying plain text: %s", e)
                            await message.reply_text(text_chunk, reply_markup=markup)

                    show_tg_telemetry = self._config_store.get_default("channels.telegram.show_telemetry", False) if self._config_store else False
                    if show_tg_telemetry and getattr(tg_eng, "last_generation_metrics", None):
                        if not clean_text.startswith("🔧") and not clean_text.startswith("❌"):
                            clean_text += f"\n\n{tg_eng.last_generation_metrics.format_telegram()}"

                    chunks = self.smart_chunk_text(clean_text, max_chars=4000)
                    if not chunks and reply_markup:
                        await safe_send("", markup=reply_markup)
                    else:
                        for idx, chunk in enumerate(chunks):
                            m = reply_markup if idx == len(chunks) - 1 else None
                            await safe_send(chunk, markup=m)
                except Exception as e:
                    logger.error("Failed to send Telegram reply: %s", e)

            async def tg_gate_callback(tool_name: str, tool_args: dict) -> bool:
                return await self.request_tool_approval(message, chat_id, tool_name, tool_args, user_id=user_id)

            cmd_word = text.strip().split()[0].split("@")[0].lower()
            if cmd_word == "/ferma":
                await self.cancel_pending_approvals(chat_id)
                was_aborted = await tg_eng.abort_current_turn()
                reply_text = (
                    "🛑 <b>Generazione o operazione interrotta.</b>"
                    if was_aborted
                    else "ℹ️ <i>Nessuna operazione in corso da interrompere.</i>"
                )
                try:
                    await message.reply_text(reply_text, parse_mode=ParseMode.HTML)
                except Exception as e:
                    logger.debug("Failed to send HTML stop reply, retrying plain text: %s", e)
                    plain_text = (
                        "🛑 Generazione o operazione interrotta."
                        if was_aborted
                        else "ℹ️ Nessuna operazione in corso da interrompere."
                    )
                    await message.reply_text(plain_text)
                return

            if cmd_word == "/riavvia":
                keyboard = InlineKeyboardMarkup([
                    [
                        InlineKeyboardButton("✅ Sì, riavvia", callback_data=f"restart_confirm_{chat_id}"),
                        InlineKeyboardButton("❌ Annulla", callback_data="restart_cancel"),
                    ]
                ])
                await message.reply_text(
                    "❓ <b>Sei sicuro di voler riavviare CecioClaw?</b>",
                    reply_markup=keyboard,
                    parse_mode=ParseMode.HTML,
                )
                return

            try:
                await self._event_router.dispatch_input(
                    agent_name=bound_agent_name,
                    text=text,
                    channel="telegram",
                    reply_callback=tg_reply,
                    gate_callback=tg_gate_callback,
                )
            except asyncio.CancelledError:
                logger.info("Telegram message processing cancelled for chat %s", chat_id)
            except Exception as e:
                logger.error("Telegram process error: %s", e)
                await message.reply_text(f"❌ Error: {e}")

        async def button_callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
            query = update.callback_query
            if not query or not query.data:
                return

            if query.data.startswith("gate_approve_") or query.data.startswith("gate_deny_"):
                is_approve = query.data.startswith("gate_approve_")
                approval_id = query.data.split("gate_approve_" if is_approve else "gate_deny_")[1]

                fut = self.pending_approvals.get(approval_id)
                if approval_id not in self.pending_approvals or fut is None or fut.done():
                    await query.answer("⚠️ Richiesta scaduta o non più valida.", show_alert=True)
                    try:
                        await query.edit_message_text(
                            "⚠️ <b>Richiesta scaduta o annullata dal riavvio.</b>",
                            parse_mode=ParseMode.HTML,
                        )
                    except Exception as e:
                        logger.debug("Failed to edit expired approval message: %s", e)
                    return

                meta = self._pending_approval_meta.get(approval_id, {})
                requester_id = meta.get("user_id")

                raw_from_uid = getattr(query.from_user, "id", None) if query.from_user else None
                from_user_id = str(raw_from_uid) if isinstance(raw_from_uid, (int, str)) else None
                raw_username = getattr(query.from_user, "username", None) if query.from_user else None
                from_username = str(raw_username) if isinstance(raw_username, str) else None

                current_config = (
                    self._config_store.get_dict(f"agents.{bound_agent_name}")
                    if self._config_store
                    else {}
                ) or {}
                allowed_users = [str(u) for u in current_config.get("telegram_allowed_users", [])]
                is_allowed_user = (from_user_id in allowed_users) or (from_username and from_username in allowed_users)

                if requester_id is not None and from_user_id is not None:
                    if str(from_user_id) != str(requester_id) and not is_allowed_user:
                        await query.answer("⛔ Non sei autorizzato ad interagire con questa richiesta.", show_alert=True)
                        return

                tool_name = meta.get("tool_name", "tool")
                fut.set_result(is_approve)
                await query.answer()

                safe_name = html.escape(tool_name)
                action_text = "approvato" if is_approve else "rifiutato"
                icon = "✅" if is_approve else "❌"
                try:
                    await query.edit_message_text(
                        f"{icon} <b>Tool '{safe_name}' {action_text} dall'utente.</b>",
                        parse_mode=ParseMode.HTML,
                    )
                except Exception as e:
                    logger.debug("Failed to edit gate message with HTML: %s", e)
                    try:
                        await query.edit_message_text(f"{icon} Tool '{tool_name}' {action_text} dall'utente.")
                    except Exception as fallback_e:
                        logger.debug("Failed editing fallback gate message: %s", fallback_e)
                return

            await query.answer()

            if query.data.startswith("restart_confirm_"):
                target_chat_id = query.data.split("restart_confirm_")[1]
                try:
                    await query.edit_message_text(
                        "🔄 <b>Riavvio CecioClaw in corso...</b>",
                        parse_mode=ParseMode.HTML,
                    )
                except Exception as e:
                    logger.error("Error editing message: %s", e)

                notify_file = Paths.logs / "restart_notify.json"
                try:
                    await atomic_write_json(
                        notify_file,
                        {
                            "chat_id": target_chat_id,
                            "agent_name": bound_agent_name,
                        }
                    )
                    logger.info(
                        "Saved restart notify target: chat=%s, agent=%s",
                        target_chat_id,
                        bound_agent_name,
                    )
                except Exception as e:
                    logger.error("Failed to write restart notify file: %s", e)

                if CommandRouter.restart_callback:
                    res = CommandRouter.restart_callback()
                    if asyncio.iscoroutine(res):
                        asyncio.create_task(res)

            elif query.data == "restart_cancel":
                try:
                    await query.edit_message_text(
                        "🚫 <b>Riavvio annullato.</b>",
                        parse_mode=ParseMode.HTML,
                    )
                except Exception as e:
                    logger.error("Error editing message: %s", e)

            elif query.data.startswith("timer_snooze_"):
                from core.scheduler import BackgroundScheduler
                scheduler = self._scheduler or BackgroundScheduler.get_instance()
                remainder = query.data.split("timer_snooze_")[1]
                if "_" in remainder and scheduler:
                    timer_id, minutes_str = remainder.rsplit("_", 1)
                    try:
                        minutes = int(minutes_str)
                    except ValueError:
                        minutes = 5
                    snoozed = scheduler.snooze_timer(timer_id, minutes)
                    if snoozed:
                        try:
                            from datetime import datetime
                            due_dt = datetime.fromisoformat(snoozed.due_at)
                            due_str = due_dt.strftime("%H:%M")
                            safe_msg = html.escape(snoozed.messaggio)
                            new_text = (
                                f"💤 <b>Promemoria posticipato di {minutes}m!</b>\n"
                                f"⏰ Nuova scadenza: {due_str}\n\n"
                                f"<i>{safe_msg}</i>"
                            )
                            await query.edit_message_text(
                                new_text,
                                parse_mode=ParseMode.HTML,
                            )
                        except Exception as e:
                            logger.error("Error editing snoozed timer message: %s", e)

            elif query.data.startswith("timer_done_"):
                from core.scheduler import BackgroundScheduler
                scheduler = self._scheduler or BackgroundScheduler.get_instance()
                timer_id = query.data.split("timer_done_")[1]
                msg_text = "Promemoria"
                if scheduler:
                    t = scheduler.get_timer(timer_id)
                    if t:
                        msg_text = t.messaggio
                    scheduler.cancel_timer(timer_id)
                safe_msg = html.escape(msg_text)
                try:
                    await query.edit_message_text(
                        f"✅ <b>Promemoria completato!</b>\n<s>{safe_msg}</s>",
                        parse_mode=ParseMode.HTML,
                    )
                except Exception as e:
                    logger.error("Error editing completed timer message: %s", e)

            elif query.data.startswith("routine_approve_"):
                from core.scheduler import BackgroundScheduler
                scheduler = self._scheduler or BackgroundScheduler.get_instance()
                routine_id = query.data.split("routine_approve_")[1]
                routine_name = routine_id
                if scheduler:
                    r = scheduler.get_routine(routine_id)
                    if r:
                        routine_name = r.nome
                    self._task_tracker.track(asyncio.create_task(scheduler.execute_routine(routine_id, manual_force=True)))
                safe_name = html.escape(routine_name)
                try:
                    await query.edit_message_text(
                        f"✅ <b>Routine '{safe_name}' approvata ed avviata!</b>",
                        parse_mode=ParseMode.HTML,
                    )
                except Exception as e:
                    logger.error("Error editing approved routine message: %s", e)

            elif query.data.startswith("routine_skip_"):
                from core.scheduler import BackgroundScheduler
                scheduler = self._scheduler or BackgroundScheduler.get_instance()
                routine_id = query.data.split("routine_skip_")[1]
                routine_name = routine_id
                if scheduler:
                    r = scheduler.get_routine(routine_id)
                    if r:
                        routine_name = r.nome
                    scheduler.skip_routine(routine_id)
                safe_name = html.escape(routine_name)
                try:
                    await query.edit_message_text(
                        f"🚫 <b>Esecuzione routine '{safe_name}' saltata.</b>",
                        parse_mode=ParseMode.HTML,
                    )
                except Exception as e:
                    logger.error("Error editing skipped routine message: %s", e)

            elif query.data.startswith("routine_run_"):
                from core.scheduler import BackgroundScheduler
                scheduler = self._scheduler or BackgroundScheduler.get_instance()
                routine_id = query.data.split("routine_run_")[1]
                routine_name = routine_id
                if scheduler:
                    r = scheduler.get_routine(routine_id)
                    if r:
                        routine_name = r.nome
                    self._task_tracker.track(asyncio.create_task(scheduler.execute_routine(routine_id, manual_force=True)))
                safe_name = html.escape(routine_name)
                try:
                    await query.answer(f"▶️ Avvio routine '{safe_name}'...")
                except Exception as e:
                    logger.debug("Failed answering routine query: %s", e)

            elif query.data.startswith("routine_toggle_"):
                from core.scheduler import BackgroundScheduler
                scheduler = self._scheduler or BackgroundScheduler.get_instance()
                routine_id = query.data.split("routine_toggle_")[1]
                routine_name = routine_id
                new_state = False
                if scheduler:
                    r = scheduler.get_routine(routine_id)
                    if r:
                        routine_name = r.nome
                    try:
                        new_state = scheduler.toggle_routine(routine_id)
                    except Exception as e:
                        logger.error("Error toggling routine %s: %s", routine_id, e)
                safe_name = html.escape(routine_name)
                state_desc = "🟢 Abilitata" if new_state else "⏸️ Disabilitata"
                try:
                    await query.answer(f"Routine '{safe_name}': {state_desc}")
                except Exception as e:
                    logger.debug("Failed answering routine toggle query: %s", e)

            elif query.data == "hb_trigger":
                from core.scheduler import BackgroundScheduler
                scheduler = self._scheduler or BackgroundScheduler.get_instance()
                if scheduler:
                    self._task_tracker.track(asyncio.create_task(scheduler.trigger_heartbeat(manual_force=True)))
                    try:
                        await query.answer("💓 Battito cardiaco avviato!")
                    except Exception as e:
                        logger.debug("Failed answering hb_trigger query: %s", e)
                else:
                    try:
                        await query.answer("⚠️ Scheduler non disponibile.")
                    except Exception as e:
                        logger.debug("Failed answering unavailable scheduler query: %s", e)

            elif query.data.startswith("act_"):
                cmd_text = self._registered_actions.get(query.data)
                if not cmd_text:
                    await query.answer("⚠️ Azione non più registrata in sessione.", show_alert=False)
                    return
                async def _cb_reply(resp_text: str, reply_markup: Optional[Any] = None, actions: Optional[List[Any]] = None):
                    m = reply_markup if reply_markup is not None else self.build_markup_from_actions(actions)
                    if query.message:
                        try:
                            await query.message.reply_text(self.format_html_message(resp_text), parse_mode=ParseMode.HTML, reply_markup=m)
                        except Exception:
                            await query.message.reply_text(resp_text, reply_markup=m)
                self._task_tracker.track(
                    asyncio.create_task(
                        self._event_router.dispatch_input(
                            agent_name=bound_agent_name,
                            text=cmd_text,
                            channel="telegram",
                            reply_callback=_cb_reply,
                        )
                    )
                )

            elif query.data == "hb_toggle":
                from core.scheduler import BackgroundScheduler
                scheduler = self._scheduler or BackgroundScheduler.get_instance()
                if scheduler:
                    new_state = scheduler.toggle_heartbeat()
                    state_desc = "🟢 Abilitato" if new_state else "⏸️ Disabilitato"
                    try:
                        await query.answer(f"Heartbeat: {state_desc}")
                    except Exception as e:
                        logger.debug("Failed answering hb_toggle query: %s", e)
                else:
                    try:
                        await query.answer("⚠️ Scheduler non disponibile.")
                    except Exception as e:
                        logger.debug("Failed answering unavailable scheduler query: %s", e)

        return tg_message_handler, button_callback_handler

    async def _send_restart_notification_if_needed(self) -> None:
        """Check for post-restart notification file and notify the requesting chat."""
        notify_file = Paths.logs / "restart_notify.json"
        if not notify_file.exists():
            return
        try:
            from telegram.constants import ParseMode

            content = await safe_read_text(notify_file)
            if not content.strip():
                return
            data = json.loads(content)
            target_chat_id = data.get("chat_id")
            target_agent = data.get("agent_name")
            if target_chat_id and target_agent:
                target_app = self._telegram_apps_dict.get(target_agent)
                if target_app:
                    notify_file.unlink(missing_ok=True)
                    await target_app.bot.send_message(
                        chat_id=target_chat_id,
                        text="✅ <b>CecioClaw è stato riavviato ed è nuovamente online!</b>",
                        parse_mode=ParseMode.HTML,
                    )
                    logger.info("Sent restart notification to chat %s via agent %s", target_chat_id, target_agent)
        except Exception as e:
            logger.error("Failed to send restart notification: %s", e)

    async def start(self) -> None:
        """Initialize and start Telegram bots for all configured agents."""
        try:
            from telegram.ext import (
                ApplicationBuilder,
                CallbackQueryHandler,
                MessageHandler,
                filters,
            )
            from telegram import (
                BotCommandScopeAllGroupChats,
                BotCommandScopeAllPrivateChats,
                BotCommandScopeDefault,
            )
        except ImportError:
            logger.error("python-telegram-bot is not installed. Telegram integration disabled.")
            return

        if not self._config_store:
            logger.warning("TelegramChannel: No ConfigStore provided, skipping Telegram bots.")
            return

        agents_cfg = self._config_store.get_dict("agents") or {}
        active_tokens = False

        for agent_name, agent_cfg in agents_cfg.items():
            telegram_token = agent_cfg.get("telegram_token")
            if not telegram_token or telegram_token == "IL_TUO_TOKEN_TELEGRAM":
                continue

            active_tokens = True
            logger.info("Configuring Telegram bot for agent: %s", agent_name)
            telegram_app = (
                ApplicationBuilder()
                .token(telegram_token)
                .concurrent_updates(True)
                .read_timeout(30)
                .write_timeout(30)
                .connect_timeout(30)
                .pool_timeout(30)
                .build()
            )
            self._telegram_apps.append(telegram_app)
            self._telegram_apps_dict[agent_name] = telegram_app

            tg_engines: Dict[str, CecioEngine] = {}
            allowed_users = agent_cfg.get("telegram_allowed_users", [])
            allowed_chats = agent_cfg.get("telegram_allowed_chats", [])
            all_allowed_entities = set([str(u) for u in allowed_users] + [str(c) for c in allowed_chats])

            if all_allowed_entities:
                logger.info("Pre-initializing %d Telegram engine(s) for agent: %s...", len(all_allowed_entities), agent_name)

            for u_str in all_allowed_entities:
                logger.debug("Pre-initializing engine instance for Telegram entity %s on %s", u_str, agent_name)
                tg_eng = self._get_shared_engine(agent_name)
                tg_engines[u_str] = tg_eng
                if tg_eng not in self._telegram_engines_registry:
                    self._telegram_engines_registry.append(tg_eng)

            self._bound_engines_by_agent[agent_name] = tg_engines

            msg_handler, btn_handler = self._create_handlers(agent_name, tg_engines)
            base_filter = filters.UpdateType.MESSAGE | filters.UpdateType.EDITED_MESSAGE
            telegram_app.add_handler(MessageHandler(filters.TEXT & (~filters.COMMAND) & base_filter, msg_handler))
            telegram_app.add_handler(MessageHandler(filters.COMMAND & base_filter, msg_handler))
            telegram_app.add_handler(CallbackQueryHandler(btn_handler))

            await telegram_app.initialize()

            # Register commands with Telegram UI
            commands = []
            primary_eng = next(iter(tg_engines.values()), None)
            if not primary_eng:
                primary_eng = self._get_shared_engine(agent_name)
                if primary_eng not in self._telegram_engines_registry:
                    self._telegram_engines_registry.append(primary_eng)

            commands = self.build_bot_commands(primary_eng, agent_name)
            if commands:
                try:
                    await telegram_app.bot.set_my_commands(commands, scope=BotCommandScopeDefault())
                    await telegram_app.bot.set_my_commands(commands, scope=BotCommandScopeAllPrivateChats())
                    await telegram_app.bot.set_my_commands(commands, scope=BotCommandScopeAllGroupChats())
                except Exception as e:
                    logger.error("Failed to set commands for %s: %s", agent_name, e)

            await telegram_app.start()
            await telegram_app.updater.start_polling()
            logger.info("Telegram Bot started for agent: %s with %d commands", agent_name, len(commands))

            # Spawn non-blocking background task for agent startup tasks
            if agent_name not in self._startup_completed_agents and agent_name not in self._startup_tasks_in_progress:
                self._startup_tasks_in_progress.add(agent_name)
                self._task_tracker.track(asyncio.create_task(
                    self._run_startup_tasks_for_agent(agent_name, primary_eng)
                ))

        if active_tokens:
            self._is_running = True
            await self._send_restart_notification_if_needed()
            active_agents = list(self._telegram_apps_dict.keys())
            names_str = ", ".join(active_agents) if active_agents else "Nessuno"
            await self.send_debug_notification(
                f"🚀 <b>CecioClaw Online</b>\n"
                f"Tutti i bot Telegram sono avviati e pronti.\n"
                f"<b>Agenti attivi:</b> {html.escape(names_str)}"
            )
        else:
            logger.info("No active Telegram bots configured")

    async def stop(self) -> None:
        """Stop all Telegram bot applications and clean up engine instances."""
        self._is_running = False
        logger.info("Stopping Telegram channel...")

        await self._task_tracker.cancel_all(timeout=2.0)
        self._startup_tasks_in_progress.clear()

        await self.cancel_pending_approvals()

        for app in self._telegram_apps:
            try:
                if hasattr(app, "updater") and app.updater and getattr(app.updater, "running", False):
                    await app.updater.stop()
                if getattr(app, "running", False):
                    await app.stop()
                await app.shutdown()
            except Exception as e:
                logger.debug("Error stopping Telegram app: %s", e)

        self._telegram_apps.clear()
        self._telegram_apps_dict.clear()

        if self._owns_event_router:
            closed_ids = {id(eng) for eng in self._event_router.engines.values()}
            try:
                await self._event_router.close()
            except Exception as e:
                logger.debug("Error closing owned EventRouter: %s", e)
            for eng in self._telegram_engines_registry:
                if id(eng) not in closed_ids:
                    try:
                        await eng.close()
                    except Exception as e:
                        logger.debug("Error closing Telegram engine %s: %s", getattr(eng, "client_id", "unknown"), e)
        else:
            shared_ids = {id(eng) for eng in self._event_router.engines.values()}
            for eng in self._telegram_engines_registry:
                if id(eng) not in shared_ids:
                    try:
                        await eng.close()
                    except Exception as e:
                        logger.debug("Error closing Telegram engine %s: %s", getattr(eng, "client_id", "unknown"), e)

        self._telegram_engines_registry.clear()
        self._bound_engines_by_agent.clear()
        logger.info("Telegram channel stopped")

    async def on_config_reload(self) -> None:
        """Propagate configuration reload to all active Telegram engines."""
        logger.info("Refreshing Telegram engines config-bound state...")
        for tg_eng in list(self._telegram_engines_registry):
            try:
                await tg_eng.async_refresh_config()
            except Exception as e:
                logger.error("Failed to refresh telegram engine %s: %s", getattr(tg_eng, "client_id", "unknown"), e)

    async def send_proactive_message(
        self,
        agent_name: str,
        text: str,
        chat_id: Optional[str] = None,
        reply_markup: Optional[Any] = None,
        is_html: bool = False,
        actions: Optional[List[Any]] = None,
        **kwargs: Any,
    ) -> None:
        """Send a spontaneous proactive message via the agent's bot."""
        try:
            from telegram.constants import ParseMode
        except ImportError:
            logger.error("python-telegram-bot is not installed. Proactive message failed.")
            return

        target_app = self._telegram_apps_dict.get(agent_name)
        if not target_app:
            if self._telegram_apps:
                target_app = self._telegram_apps[0]
            else:
                logger.warning("No active Telegram application found for agent '%s'", agent_name)
                return

        target_chats: Set[str] = set()
        if chat_id:
            target_chats.add(str(chat_id))
        else:
            agent_cfg = (
                self._config_store.get_dict(f"agents.{agent_name}")
                if self._config_store
                else {}
            ) or {}
            allowed_chats = agent_cfg.get("telegram_allowed_chats", [])
            allowed_users = agent_cfg.get("telegram_allowed_users", [])
            for c in allowed_chats:
                target_chats.add(str(c))
            for u in allowed_users:
                target_chats.add(str(u))

        if not target_chats:
            logger.warning("No target chats configured for agent '%s' proactive delivery", agent_name)
            return

        if actions and (reply_markup is None or isinstance(reply_markup, dict)):
            built_markup = self.build_markup_from_actions(actions)
            if built_markup is not None:
                reply_markup = built_markup

        if isinstance(reply_markup, dict):
            try:
                from telegram import InlineKeyboardButton, InlineKeyboardMarkup
                action = reply_markup.get("action") or reply_markup.get("type")
                if action in ("approval", "routine_approval"):
                    r_id = reply_markup.get("routine_id", "")
                    reply_markup = InlineKeyboardMarkup([
                        [
                            InlineKeyboardButton("✅ Esegui ora", callback_data=f"routine_approve_{r_id}"),
                            InlineKeyboardButton("❌ Salta", callback_data=f"routine_skip_{r_id}"),
                        ]
                    ])
                elif action in ("timer", "timer_triggered"):
                    t_id = reply_markup.get("timer_id", "")
                    reply_markup = InlineKeyboardMarkup([
                        [
                            InlineKeyboardButton("💤 +5m", callback_data=f"timer_snooze_{t_id}_5"),
                            InlineKeyboardButton("💤 +15m", callback_data=f"timer_snooze_{t_id}_15"),
                            InlineKeyboardButton("💤 +1h", callback_data=f"timer_snooze_{t_id}_60"),
                            InlineKeyboardButton("✅ Fatto", callback_data=f"timer_done_{t_id}"),
                        ]
                    ])
            except Exception:
                pass

        html_text = text if is_html else self.format_html_message(text)

        for cid in target_chats:
            try:
                await target_app.bot.send_message(
                    chat_id=cid,
                    text=html_text,
                    parse_mode=ParseMode.HTML,
                    reply_markup=reply_markup,
                )
                logger.info("Sent proactive message to chat %s via agent %s", cid, agent_name)
            except Exception as e:
                logger.debug("Failed sending HTML proactive message to %s, retrying plain text: %s", cid, e)
                try:
                    clean_text = re.sub(r'<[^>]+>', '', text)
                    await target_app.bot.send_message(
                        chat_id=cid,
                        text=clean_text,
                        reply_markup=reply_markup,
                    )
                except Exception as e_plain:
                    logger.error("Failed to send proactive message to chat %s: %s", cid, e_plain)

