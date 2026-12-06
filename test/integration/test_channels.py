"""Tests for CecioClaw Channel Architecture (M3.1).

Covers:
- BaseChannel abstract interface
- ChannelManager lifecycle, concurrency, error handling, reload propagation
- CLIChannel interactive loop, command handling, clean cancellation
- TelegramChannel token skipping, HTML sanitization, command formatting, bot commands, restart notification
"""

import asyncio
from html.parser import HTMLParser
import json
import os
import re
import sys
import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from telegram.constants import ParseMode

from core.channels import BaseChannel, ChannelManager, CLIChannel, TelegramChannel
from core.common import Paths
from core.config import ConfigStore
from core.engine import CecioEngine, CommandRouter


# =====================================================================
# 1. BaseChannel & ChannelManager Tests
# =====================================================================

class DummyChannel(BaseChannel):
    """Test implementation of BaseChannel."""

    def __init__(self, ch_name: str = "dummy", fail_start: bool = False, fail_stop: bool = False):
        self._name = ch_name
        self._is_running = False
        self.fail_start = fail_start
        self.fail_stop = fail_stop
        self.reload_called = False
        self.start_called = False
        self.stop_called = False

    @property
    def name(self) -> str:
        return self._name

    @property
    def is_running(self) -> bool:
        return self._is_running

    async def start(self) -> None:
        self.start_called = True
        if self.fail_start:
            raise RuntimeError(f"Channel {self._name} failed to start")
        self._is_running = True

    async def stop(self) -> None:
        self.stop_called = True
        if self.fail_stop:
            raise RuntimeError(f"Channel {self._name} failed to stop")
        self._is_running = False

    async def on_config_reload(self) -> None:
        self.reload_called = True


def test_base_channel_cannot_be_instantiated():
    """Verify that BaseChannel cannot be instantiated directly."""
    with pytest.raises(TypeError):
        BaseChannel()  # pylint: disable=abstract-class-instantiated


@pytest.mark.asyncio
async def test_channel_manager_lifecycle():
    """Verify normal startup, status check, config reload and shutdown."""
    ch1 = DummyChannel("ch1")
    ch2 = DummyChannel("ch2")

    manager = ChannelManager([ch1])
    assert len(manager.channels) == 1
    assert manager.get_channel("ch1") is ch1
    assert manager.get_channel("nonexistent") is None

    manager.register_channel(ch2)
    assert len(manager.channels) == 2

    # Reject non-BaseChannel instances
    with pytest.raises(TypeError):
        manager.register_channel("not_a_channel")  # type: ignore

    assert not manager.is_running
    await manager.start_all()
    assert manager.is_running
    assert ch1.is_running and ch1.start_called
    assert ch2.is_running and ch2.start_called

    # Propagate reload
    await manager.on_config_reload()
    assert ch1.reload_called and ch2.reload_called

    # Stop all
    await manager.stop_all()
    assert not manager.is_running
    assert not ch1.is_running and ch1.stop_called
    assert not ch2.is_running and ch2.stop_called


@pytest.mark.asyncio
async def test_channel_manager_empty():
    """Verify ChannelManager behaves cleanly with no channels."""
    manager = ChannelManager()
    assert len(manager.channels) == 0
    assert not manager.is_running
    await manager.start_all()
    await manager.stop_all()
    await manager.on_config_reload()


@pytest.mark.asyncio
async def test_channel_manager_start_error_handling():
    """Verify that if one channel fails to start, already running channels are stopped."""
    ch1 = DummyChannel("ch1", fail_start=False)
    ch2 = DummyChannel("ch2", fail_start=True)

    manager = ChannelManager([ch1, ch2])
    with pytest.raises(RuntimeError, match="failed to start"):
        await manager.start_all()

    assert not manager.is_running
    assert not ch1.is_running
    assert ch1.stop_called


@pytest.mark.asyncio
async def test_channel_manager_stop_error_resilience():
    """Verify that an error in one channel's stop does not prevent stopping other channels."""
    ch1 = DummyChannel("ch1", fail_stop=True)
    ch2 = DummyChannel("ch2", fail_stop=False)

    manager = ChannelManager([ch1, ch2])
    await manager.start_all()

    # stop_all should log error and continue
    await manager.stop_all()
    assert not ch2.is_running
    assert ch2.stop_called


@pytest.mark.asyncio
async def test_channel_manager_reload_error_resilience():
    """Verify that an error in one channel's on_config_reload does not prevent reloading others."""
    ch1 = DummyChannel("ch1")
    ch2 = DummyChannel("ch2")

    async def broken_reload():
        raise ValueError("Boom")

    ch1.on_config_reload = broken_reload

    manager = ChannelManager([ch1, ch2])
    await manager.on_config_reload()
    assert ch2.reload_called


# =====================================================================
# 2. CLIChannel Tests
# =====================================================================

@pytest.mark.asyncio
async def test_cli_channel_properties():
    """Verify CLIChannel properties and defaults."""
    cli = CLIChannel(print_banner=False)
    assert cli.name == "cli"
    assert not cli.is_running
    assert cli.engine is None


@pytest.mark.asyncio
async def test_cli_channel_interactive_input_and_exit():
    """Verify processing commands and disconnecting cleanly upon /disconnetti."""
    mock_engine = MagicMock(spec=CecioEngine)
    mock_engine.current_agent = "TestAgent"
    mock_engine.startup_tasks = AsyncMock()
    mock_engine.process_input = AsyncMock()
    mock_engine.close = AsyncMock()

    inputs = iter(["ciao mondo", "/disconnetti"])
    exit_called = False

    def on_exit():
        nonlocal exit_called
        exit_called = True

    cli = CLIChannel(
        engine=mock_engine,
        input_func=lambda _: next(inputs),
        on_exit_callback=on_exit,
        print_banner=False,
    )

    await cli.start()

    assert not cli.is_running
    assert exit_called
    mock_engine.process_input.assert_called_once()
    assert mock_engine.process_input.call_args[0][0] == "ciao mondo"


@pytest.mark.asyncio
async def test_cli_channel_quit_command():
    """Verify that /disconnetti cleanly terminates the CLI loop without calling process_input."""
    mock_engine = MagicMock(spec=CecioEngine)
    mock_engine.current_agent = "TestAgent"
    mock_engine.startup_tasks = AsyncMock()
    mock_engine.process_input = AsyncMock()
    mock_engine.close = AsyncMock()

    inputs = iter(["/disconnetti"])
    cli = CLIChannel(
        engine=mock_engine,
        input_func=lambda _: next(inputs),
        print_banner=False,
    )

    await cli.start()
    assert not cli.is_running
    mock_engine.process_input.assert_not_called()


@pytest.mark.asyncio
async def test_cli_channel_restart_command():
    """Verify /riavvia invokes CommandRouter.restart_callback."""
    mock_engine = MagicMock(spec=CecioEngine)
    mock_engine.current_agent = "TestAgent"
    mock_engine.startup_tasks = AsyncMock()
    mock_engine.process_input = AsyncMock()
    mock_engine.close = AsyncMock()

    restart_called = False

    async def mock_restart():
        nonlocal restart_called
        restart_called = True

    original_cb = CommandRouter.restart_callback
    CommandRouter.restart_callback = mock_restart

    try:
        inputs = iter(["/riavvia", "/disconnetti"])
        cli = CLIChannel(
            engine=mock_engine,
            input_func=lambda _: next(inputs),
            print_banner=False,
        )

        await cli.start()
        assert restart_called
    finally:
        CommandRouter.restart_callback = original_cb


@pytest.mark.asyncio
async def test_cli_channel_clean_stop_cancellation():
    """Verify stopping CLIChannel while waiting for input cancels cleanly without orphan tasks."""
    mock_engine = MagicMock(spec=CecioEngine)
    mock_engine.current_agent = "TestAgent"
    mock_engine.startup_tasks = AsyncMock()
    mock_engine.close = AsyncMock()

    hang_event = asyncio.Event()

    async def hanging_input(_):
        await hang_event.wait()
        return "never"

    cli = CLIChannel(
        engine=mock_engine,
        input_func=hanging_input,
        print_banner=False,
    )

    task = asyncio.create_task(cli.start())
    # Allow task to enter input wait
    await asyncio.sleep(0.05)
    assert cli.is_running

    await cli.stop()
    await task

    assert not cli.is_running
    mock_engine.close.assert_called_once()


@pytest.mark.asyncio
async def test_cli_channel_on_config_reload():
    """Verify config reload refreshes the engine."""
    mock_engine = MagicMock(spec=CecioEngine)
    mock_engine.current_agent = "Agent1"
    mock_engine.async_refresh_config = AsyncMock(return_value=True)

    cli = CLIChannel(engine=mock_engine, print_banner=False)
    await cli.on_config_reload()
    mock_engine.async_refresh_config.assert_called_once()


# =====================================================================
# 3. TelegramChannel Tests
# =====================================================================

def test_telegram_channel_html_sanitization():
    """Verify markdown-to-HTML conversion and escaping rules for Telegram."""
    fmt = TelegramChannel.format_html_message

    # Raw HTML escaping
    assert fmt("<script>alert('xss')</script>") == "&lt;script&gt;alert(&#x27;xss&#x27;)&lt;/script&gt;"
    assert fmt("a & b") == "a &amp; b"

    # Bold
    assert fmt("**grassetto**") == "<b>grassetto</b>"

    # Markdown Headers to Bold
    assert fmt("# Titolo Principale") == "<b>Titolo Principale</b>"
    assert fmt("### Sottotitolo") == "<b>Sottotitolo</b>"

    # Italic
    assert fmt("*corsivo*") == "<i>corsivo</i>"

    # Inline Code
    assert fmt("`codice_inline`") == "<code>codice_inline</code>"

    # Code Block
    assert fmt("```python\nx = 1\n```") == "<pre>python\nx = 1\n</pre>"

    # Links
    assert fmt("[CecioClaw](https://github.com)") == '<a href="https://github.com">CecioClaw</a>'

    # Quotes / Thinking Blocks
    quote_md = "> riga uno\n> riga due"
    formatted_quote = fmt(quote_md)
    assert "<blockquote>" in formatted_quote
    assert "riga uno" in formatted_quote
    assert "riga due" in formatted_quote

    # Strip ANSI colors
    ansi_text = "\x1b[31mErrore Rosso\x1b[0m"
    assert fmt(ansi_text) == "Errore Rosso"


def test_telegram_command_sanitization():
    """Verify sanitization of command names and descriptions for Telegram."""
    san_name = TelegramChannel.sanitize_command_name
    san_desc = TelegramChannel.sanitize_command_desc

    # Valid name
    assert san_name("cerca_memoria") == "cerca_memoria"

    # Characters replaced and lowercased
    assert san_name("Cerca-Memoria!Tool") == "cerca_memoria_tool"

    # Truncated to 32 characters
    long_name = "tool_with_an_excessively_long_name_exceeding_thirty_two_chars"
    res_name = san_name(long_name)
    assert len(res_name) <= 32
    assert res_name == long_name[:32]

    # Descriptions
    multi_line = "Prima riga della descrizione.\nSeconda riga con dettagli interni."
    assert san_desc(multi_line) == "Prima riga della descrizione."

    # Empty description fallback
    assert san_desc("", default_name="cerca") == "Esegue il tool cerca"

    # Length limit 256
    long_desc = "d" * 300
    assert len(san_desc(long_desc)) == 256


@pytest.mark.asyncio
async def test_telegram_channel_skip_when_no_token():
    """Verify TelegramChannel starts and skips cleanly when no valid tokens are configured."""
    mock_store = MagicMock(spec=ConfigStore)
    mock_store.get_dict.return_value = {
        "BradiBot": {"telegram_token": "IL_TUO_TOKEN_TELEGRAM"},
        "RiccBot": {"telegram_token": ""},
    }

    tg = TelegramChannel(config_store=mock_store)
    assert tg.name == "telegram"
    assert not tg.is_running

    await tg.start()
    assert not tg.is_running
    assert len(tg.telegram_apps) == 0

    await tg.stop()
    assert not tg.is_running


@pytest.mark.asyncio
async def test_telegram_channel_skip_when_no_config_store():
    """Verify TelegramChannel starts cleanly if config_store is None."""
    tg = TelegramChannel(config_store=None)
    await tg.start()
    assert not tg.is_running


@pytest.mark.asyncio
async def test_telegram_channel_build_bot_commands():
    """Verify BotCommand generation from system commands and dispatcher schemas."""
    mock_engine = MagicMock()
    sys_cmd1 = MagicMock(name="help", description="Mostra aiuto")
    sys_cmd1.name = "help"
    sys_cmd1.description = "Mostra aiuto"
    sys_cmd_agent = MagicMock(name="agent", description="Switch agent")
    sys_cmd_agent.name = "agent"
    mock_engine._router.get_system_commands.return_value = [sys_cmd1, sys_cmd_agent]

    mock_dispatcher = MagicMock()
    mock_dispatcher.get_tools_schema.return_value = [
        {
            "function": {
                "name": "cerca_web",
                "description": "Esegue una ricerca su DuckDuckGo\nParametri aggiuntivi...",
            }
        }
    ]

    tg = TelegramChannel(dispatcher=mock_dispatcher)
    commands = tg.build_bot_commands(mock_engine, "BradiBot")

    cmd_names = [cmd.command for cmd in commands]
    assert "help" in cmd_names
    assert "cerca_web" in cmd_names
    # "agent" and "exit" should be excluded
    assert "agent" not in cmd_names
    assert "exit" not in cmd_names


@pytest.mark.asyncio
async def test_telegram_channel_restart_notify(tmp_path, monkeypatch):
    """Verify post-restart notification logic sends message and unlinks restart_notify.json."""
    notify_file = tmp_path / "restart_notify.json"
    notify_file.write_text(json.dumps({"chat_id": "12345", "agent_name": "BradiBot"}))
    monkeypatch.setattr(Paths, "logs", tmp_path)

    tg = TelegramChannel()
    mock_app = MagicMock()
    mock_app.bot.send_message = AsyncMock()
    tg._telegram_apps_dict["BradiBot"] = mock_app

    await tg._send_restart_notification_if_needed()

    mock_app.bot.send_message.assert_called_once()
    call_kwargs = mock_app.bot.send_message.call_args[1]
    assert call_kwargs["chat_id"] == "12345"
    assert "riavviato" in call_kwargs["text"]
    assert not notify_file.exists()


@pytest.mark.asyncio
async def test_telegram_channel_authorization_and_handlers():
    """Verify Telegram handlers reject unauthorized users and handle /restart."""
    mock_store = MagicMock(spec=ConfigStore)
    mock_store.get_dict.return_value = {
        "telegram_allowed_users": ["99999"],
        "telegram_allowed_chats": ["-100123"],
    }

    tg = TelegramChannel(config_store=mock_store)
    bound_engines = {}
    msg_handler, btn_handler = tg._create_handlers("BradiBot", bound_engines)

    # 1. Unauthorized user
    unauth_update = MagicMock()
    unauth_update.effective_message.text = "ciao"
    unauth_update.effective_message.chat.id = 11111
    unauth_update.effective_message.chat.type = "private"
    unauth_update.effective_user.id = 11111
    unauth_update.effective_user.username = "intruder"
    unauth_update.effective_message.reply_text = AsyncMock()

    context = MagicMock()
    await msg_handler(unauth_update, context)
    unauth_update.effective_message.reply_text.assert_called_once_with("⛔ Non sei autorizzato a usare questo agente.")

    # 2. Authorized user sending /riavvia
    auth_update = MagicMock()
    auth_update.effective_message.text = "/riavvia"
    auth_update.effective_message.chat.id = -100123
    auth_update.effective_message.chat.type = "group"
    auth_update.effective_user.id = 99999
    auth_update.effective_user.username = "owner"
    auth_update.effective_message.reply_text = AsyncMock()

    await msg_handler(auth_update, context)
    auth_update.effective_message.reply_text.assert_called_once()
    assert "Sei sicuro di voler riavviare" in auth_update.effective_message.reply_text.call_args[0][0]

    # 3. Cancel button callback
    query_update = MagicMock()
    query_update.callback_query.data = "restart_cancel"
    query_update.callback_query.answer = AsyncMock()
    query_update.callback_query.edit_message_text = AsyncMock()

    await btn_handler(query_update, context)
    query_update.callback_query.edit_message_text.assert_called_once()
    assert "annullato" in query_update.callback_query.edit_message_text.call_args[0][0]


@pytest.mark.asyncio
async def test_telegram_channel_restart_confirm_callback(tmp_path, monkeypatch):
    """Verify restart_confirm callback saves notify file, invokes restart_callback, and does not deadlock during channel stop."""
    monkeypatch.setattr(Paths, "logs", tmp_path)
    mock_store = MagicMock(spec=ConfigStore)
    mock_store.get_dict.return_value = {
        "telegram_allowed_users": ["99999"],
        "telegram_allowed_chats": ["-100123"],
    }
    tg = TelegramChannel(config_store=mock_store)
    bound_engines = {}
    _, btn_handler = tg._create_handlers("BradiBot", bound_engines)

    restart_called = False

    async def mock_restart():
        nonlocal restart_called
        restart_called = True

    monkeypatch.setattr(CommandRouter, "restart_callback", mock_restart)

    query_update = MagicMock()
    query_update.callback_query.data = "restart_confirm_-100123"
    query_update.callback_query.answer = AsyncMock()
    query_update.callback_query.edit_message_text = AsyncMock()
    context = MagicMock()

    await btn_handler(query_update, context)

    # Allow event loop to run scheduled task
    await asyncio.sleep(0.01)

    assert restart_called
    notify_file = tmp_path / "restart_notify.json"
    assert notify_file.exists()
    content = json.loads(notify_file.read_text(encoding="utf-8"))
    assert content["chat_id"] == "-100123"
    assert content["agent_name"] == "BradiBot"

    # Verify that stopping tg channel executes cleanly without error
    await tg.stop()


# =====================================================================
# 4. main.py Orchestrator Tests
# =====================================================================

def _load_root_main():
    import importlib.util
    main_path = Paths.root / "core" / "main.py"
    spec = importlib.util.spec_from_file_location("root_main", str(main_path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.asyncio
async def test_main_orchestrator_execution():
    """Verify main() bootstraps dependencies, config, channels and shuts down cleanly."""
    root_main = _load_root_main()

    with patch.object(root_main, "check_dependencies", return_value=True), \
         patch.object(root_main, "get_store") as mock_get_store, \
         patch.object(root_main, "ToolDispatcher") as mock_dispatcher_cls, \
         patch.object(root_main, "MemoryManager") as mock_mem_cls, \
         patch.object(root_main, "ChannelManager") as mock_chan_mgr_cls:

        mock_store = MagicMock()
        mock_store.get_default.return_value = "INFO"
        mock_get_store.return_value = mock_store

        mock_disp = MagicMock()
        mock_disp.load_tools = AsyncMock()
        mock_dispatcher_cls.return_value = mock_disp

        mock_chan_mgr = MagicMock()
        mock_chan_mgr.start_all = AsyncMock()
        mock_chan_mgr.stop_all = AsyncMock()
        mock_chan_mgr_cls.return_value = mock_chan_mgr

        exit_code = await root_main.main()
        assert exit_code == 0
        mock_disp.load_tools.assert_called_once()
        mock_store.validate.assert_called_once()
        mock_store.start_watching.assert_called_once()
        mock_chan_mgr.start_all.assert_called_once()
        mock_chan_mgr.stop_all.assert_called_once()
        mock_store.stop_watching.assert_called_once()


@pytest.mark.asyncio
async def test_main_orchestrator_keyboard_interrupt():
    """Verify main() handles KeyboardInterrupt with graceful channel stop."""
    root_main = _load_root_main()

    with patch.object(root_main, "check_dependencies", return_value=True), \
         patch.object(root_main, "get_store") as mock_get_store, \
         patch.object(root_main, "ToolDispatcher") as mock_dispatcher_cls, \
         patch.object(root_main, "MemoryManager"), \
         patch.object(root_main, "ChannelManager") as mock_chan_mgr_cls:

        mock_store = MagicMock()
        mock_store.get_default.return_value = "INFO"
        mock_get_store.return_value = mock_store

        mock_disp = MagicMock()
        mock_disp.load_tools = AsyncMock()
        mock_dispatcher_cls.return_value = mock_disp

        mock_chan_mgr = MagicMock()
        mock_chan_mgr.start_all = AsyncMock(side_effect=KeyboardInterrupt)
        mock_chan_mgr.stop_all = AsyncMock()
        mock_chan_mgr_cls.return_value = mock_chan_mgr

        exit_code = await root_main.main()
        assert exit_code == 0
        mock_chan_mgr.stop_all.assert_called_once()
        mock_store.stop_watching.assert_called_once()


@pytest.mark.asyncio
async def test_main_orchestrator_restart_flow(monkeypatch):
    """Verify main() on POSIX relaunches via os.execv as -m core.main with a single teardown."""
    import inspect
    root_main = _load_root_main()

    execv_called_with = None

    def mock_execv(executable, args):
        nonlocal execv_called_with
        execv_called_with = (executable, args)

    monkeypatch.delenv("CECIOCLAW_NO_AUTO_LAUNCH", raising=False)
    monkeypatch.setattr(root_main.sys, "platform", "linux")
    monkeypatch.setattr(root_main.sys, "argv", ["core/main.py", "--interactive"])
    monkeypatch.setattr(root_main.os, "execv", mock_execv)

    with patch.object(root_main, "check_dependencies", return_value=True), \
         patch.object(root_main, "get_store") as mock_get_store, \
         patch.object(root_main, "ToolDispatcher") as mock_dispatcher_cls, \
         patch.object(root_main, "MemoryManager"), \
         patch.object(root_main, "BackgroundScheduler") as mock_sched_cls, \
         patch.object(root_main, "ChannelManager") as mock_chan_mgr_cls:

        mock_store = MagicMock()
        mock_store.get_default.return_value = "INFO"
        mock_get_store.return_value = mock_store

        mock_disp = MagicMock()
        mock_disp.load_tools = AsyncMock()
        mock_dispatcher_cls.return_value = mock_disp

        mock_sched = MagicMock()
        mock_sched.start = AsyncMock()
        mock_sched.stop = AsyncMock()
        mock_sched_cls.return_value = mock_sched

        mock_chan_mgr = MagicMock()

        async def mock_start_all():
            if CommandRouter.restart_callback:
                res = CommandRouter.restart_callback()
                if inspect.isawaitable(res):
                    await res

        mock_chan_mgr.start_all = AsyncMock(side_effect=mock_start_all)
        mock_chan_mgr.stop_all = AsyncMock()
        mock_chan_mgr_cls.return_value = mock_chan_mgr

        exit_code = await root_main.main()

        assert exit_code == 0
        assert os.environ.get("CECIOCLAW_NO_AUTO_LAUNCH") == "1"
        assert execv_called_with == (
            sys.executable,
            [sys.executable, "-m", "core.main", "--interactive"],
        )
        mock_sched.stop.assert_called_once()
        mock_chan_mgr.stop_all.assert_called_once()
        mock_store.stop_watching.assert_called_once()


@pytest.mark.asyncio
async def test_main_orchestrator_restart_flow_windows(monkeypatch):
    """Verify main() on Windows relaunches via subprocess.call as -m core.main and propagates exit code."""
    import inspect
    root_main = _load_root_main()

    call_args = None

    def mock_subprocess_call(args, cwd=None):
        nonlocal call_args
        call_args = (args, cwd)
        return 42

    monkeypatch.delenv("CECIOCLAW_NO_AUTO_LAUNCH", raising=False)
    monkeypatch.setattr(root_main.sys, "platform", "win32")
    monkeypatch.setattr(root_main.sys, "argv", ["core/main.py", "--no-auto-launch"])
    monkeypatch.setattr(root_main.subprocess, "call", mock_subprocess_call)

    with patch.object(root_main, "check_dependencies", return_value=True), \
         patch.object(root_main, "get_store") as mock_get_store, \
         patch.object(root_main, "ToolDispatcher") as mock_dispatcher_cls, \
         patch.object(root_main, "MemoryManager"), \
         patch.object(root_main, "BackgroundScheduler") as mock_sched_cls, \
         patch.object(root_main, "ChannelManager") as mock_chan_mgr_cls:

        mock_store = MagicMock()
        mock_store.get_default.return_value = "INFO"
        mock_get_store.return_value = mock_store

        mock_disp = MagicMock()
        mock_disp.load_tools = AsyncMock()
        mock_dispatcher_cls.return_value = mock_disp

        mock_sched = MagicMock()
        mock_sched.start = AsyncMock()
        mock_sched.stop = AsyncMock()
        mock_sched_cls.return_value = mock_sched

        mock_chan_mgr = MagicMock()

        async def mock_start_all():
            if CommandRouter.restart_callback:
                res = CommandRouter.restart_callback()
                if inspect.isawaitable(res):
                    await res

        mock_chan_mgr.start_all = AsyncMock(side_effect=mock_start_all)
        mock_chan_mgr.stop_all = AsyncMock()
        mock_chan_mgr_cls.return_value = mock_chan_mgr

        exit_code = await root_main.main()

        assert exit_code == 42
        assert os.environ.get("CECIOCLAW_NO_AUTO_LAUNCH") == "1"
        assert call_args == (
            [sys.executable, "-m", "core.main", "--no-auto-launch"],
            str(root_main.Paths.root),
        )
        mock_sched.stop.assert_called_once()
        mock_chan_mgr.stop_all.assert_called_once()


def test_build_restart_args_preserves_flags_and_uses_module(monkeypatch):
    """Verify _build_restart_args drops sys.argv[0] script path and preserves extra CLI flags."""
    root_main = _load_root_main()
    monkeypatch.setattr(
        root_main.sys,
        "argv",
        [r"C:\Users\matti\Desktop\CecioClaw\core\main.py", "--interactive", "--no-auto-launch"],
    )

    args = root_main._build_restart_args()

    assert args == [sys.executable, "-m", "core.main", "--interactive", "--no-auto-launch"]
    assert all("main.py" not in arg for arg in args)


# =====================================================================
# 5. Consolidated Telegram Smart Chunking & Debug Notifications
# =====================================================================

def test_telegram_smart_chunking_semantic_split():
    """Verify Telegram Smart Chunking splits on paragraphs and preserves quotes and code blocks."""
    p1 = "Paragrafo 1. " + ("Testo lungo " * 150)
    p2 = "Paragrafo 2. " + ("Altro testo " * 150)
    text = f"{p1}\n\n{p2}"

    chunks = TelegramChannel.smart_chunk_text(text, max_chars=1200)
    assert len(chunks) >= 2
    for c in chunks:
        assert len(c) <= 1200

    quote_text = "> 💭 *Thinking...*\n" + "\n".join(f"> Riga citazione {i}" for i in range(100))
    q_chunks = TelegramChannel.smart_chunk_text(quote_text, max_chars=400)
    assert len(q_chunks) >= 2
    for c in q_chunks:
        assert len(c) <= 400
        lines = [l for l in c.splitlines() if l.strip()]
        assert all(l.startswith(">") for l in lines)

    code_text = "```python\ndef test():\n" + "\n".join(f"    print('Line {i}')" for i in range(100)) + "\n```"
    code_chunks = TelegramChannel.smart_chunk_text(code_text, max_chars=400)
    assert len(code_chunks) >= 2
    for i, c in enumerate(code_chunks):
        assert len(c) <= 400
        if i == 0:
            assert c.endswith("```")
        elif i == len(code_chunks) - 1:
            assert c.startswith("```python")
            assert c.endswith("```")
        else:
            assert c.startswith("```python")
            assert c.endswith("```")


def test_telegram_smart_chunk_text_pathological_html_and_fences():
    """Verify smart_chunk_text handles pathological HTML, unclosed tags across 4096 boundaries, pre/code blocks, and quotes."""
    class StrictTagValidator(HTMLParser):
        def __init__(self):
            super().__init__()
            self.stack = []
            self.errors = []

        def handle_starttag(self, tag, attrs):
            if tag not in ("br", "hr", "img"):
                self.stack.append(tag.lower())

        def handle_endtag(self, tag):
            t = tag.lower()
            if t in ("br", "hr", "img"):
                return
            if not self.stack:
                self.errors.append(f"Unexpected closing tag </{t}> with empty stack")
            elif self.stack[-1] != t:
                self.errors.append(f"Mismatched closing tag </{t}>, expected </{self.stack[-1]}>")
                if t in self.stack:
                    self.stack.remove(t)
            else:
                self.stack.pop()

    def check_chunk_html(c_str: str) -> list[str]:
        val = StrictTagValidator()
        val.feed(c_str)
        if val.stack:
            val.errors.append(f"Unclosed tags at end of chunk: {val.stack}")
        return val.errors

    # 1. Pathological deeply nested HTML tags
    nested_html = "<b><i><u><s><code>" + ("Testo nidificato complesso " * 250) + "</code></s></u></i></b>"
    chunks1 = TelegramChannel.smart_chunk_text(nested_html, max_chars=400)
    assert len(chunks1) > 1
    for i, chunk in enumerate(chunks1):
        errs = check_chunk_html(chunk)
        assert not errs, f"Chunk {i} has HTML validation errors: {errs} in:\n{chunk}"

    # 2. Long pre code block across 4096-boundary simulation (max_chars=500)
    code_body = "def calculate_matrix():\n    matrix = [[1]*10 for _ in range(10)]\n    return matrix\n" * 40
    pre_html = f'<pre><code class="language-python">\n{code_body}</code></pre>'
    chunks2 = TelegramChannel.smart_chunk_text(pre_html, max_chars=500)
    assert len(chunks2) > 1
    for i, chunk in enumerate(chunks2):
        errs = check_chunk_html(chunk)
        assert not errs, f"Pre code chunk {i} failed HTML balance: {errs}"
        assert chunk.startswith("<pre>")
        assert chunk.endswith("</code></pre>")

    # 3. Markdown code fence with language tag across boundaries
    fence_text = "```python\n" + ("x = 42\ny = x * 2\nprint(y)\n" * 50) + "```"
    chunks3 = TelegramChannel.smart_chunk_text(fence_text, max_chars=300)
    assert len(chunks3) > 1
    for i, chunk in enumerate(chunks3):
        assert chunk.startswith("```")
        assert chunk.endswith("```")

    # 4. Multi-line Markdown quotes (> )
    quotes_text = "\n".join(f"> Riga citata numero {idx}: testo di approfondimento" for idx in range(60))
    chunks4 = TelegramChannel.smart_chunk_text(quotes_text, max_chars=400)
    assert len(chunks4) > 1
    for chunk in chunks4:
        for line in chunk.splitlines():
            if line.strip():
                assert line.startswith("> ")


def test_telegram_smart_chunking_nested_html_balancing():
    """Verify smart_chunk_text properly balances nested HTML tags across chunk boundaries."""
    inner_body = "Paragrafo informativo importante con dettagli specifici. " * 30
    html_text = f"<b><i><u>{inner_body}</u></i></b>"

    chunks = TelegramChannel.smart_chunk_text(html_text, max_chars=300)
    assert len(chunks) >= 3

    for i, chunk in enumerate(chunks):
        assert len(chunk) <= 300
        for tag in ["b", "i", "u"]:
            open_count = len(re.findall(rf"<{tag}>", chunk, re.IGNORECASE))
            close_count = len(re.findall(rf"</{tag}>", chunk, re.IGNORECASE))
            assert open_count == close_count, (
                f"Chunk {i} has unbalanced tag <{tag}>: {open_count} open vs {close_count} close in: {chunk!r}"
            )


def test_telegram_smart_chunking_multi_line_quote_continuation():
    """Verify smart_chunk_text maintains the '> ' quote prefix across all continuation lines and chunks."""
    quote_text = "> Prima riga di citazione\n> Seconda riga di citazione\n" + "\n".join(
        f"> Blocco pensiero esteso riga {i} con dettagli" for i in range(50)
    )

    chunks = TelegramChannel.smart_chunk_text(quote_text, max_chars=350)
    assert len(chunks) >= 2

    for i, chunk in enumerate(chunks):
        assert len(chunk) <= 350
        lines = [l for l in chunk.splitlines() if l.strip()]
        for line in lines:
            assert line.startswith(">"), f"Chunk {i} has non-quoted line in blockquote: {line!r}"


def test_telegram_smart_chunking_thinking_followed_by_normal_reply():
    """Verify normal reply after a thinking blockquote does NOT inherit '>' prefixes when split across chunks."""
    thinking = "> 💭 *Thinking...*\n> Analisi breve del problema.\n> Secondo passaggio."
    normal_body = "\n\n".join(
        f"Paragrafo normale numero {i} con risposta estesa per superare il limite di chunk."
        for i in range(12)
    )
    full_text = f"{thinking}\n\n{normal_body}"

    chunks = TelegramChannel.smart_chunk_text(full_text, max_chars=250)
    assert len(chunks) >= 2

    for idx, chunk in enumerate(chunks):
        assert len(chunk) <= 250
        html_out = TelegramChannel.format_html_message(chunk)
        for i in range(12):
            marker = f"Paragrafo normale numero {i}"
            if marker in chunk:
                for line in chunk.splitlines():
                    if marker in line:
                        assert not line.lstrip().startswith(">"), f"Chunk {idx} leaked '>' onto normal line: {line!r}"
                assert f"<blockquote>{marker}" not in html_out


def test_telegram_smart_chunking_single_long_quote_line_then_normal_reply():
    """Verify a single long quoted line split mid-line keeps '>' continuation while following normal text does not."""
    long_quote = "> " + ("pensiero lungo continuo " * 25).strip()
    full_text = f"{long_quote}\n\nRisposta normale finale."

    chunks = TelegramChannel.smart_chunk_text(full_text, max_chars=220)
    assert len(chunks) >= 3

    for line in chunks[-1].splitlines():
        if "Risposta normale finale." in line:
            assert not line.startswith(">")
    assert "<blockquote>Risposta normale finale." not in TelegramChannel.format_html_message(chunks[-1])


def test_telegram_smart_chunking_code_block_fences():
    """Verify smart_chunk_text closes and reopens code blocks with language identifiers."""
    code_text = "```typescript\nconst values: number[] = [];\n" + "\n".join(
        f"values.push({i}); // statement {i}" for i in range(60)
    ) + "\n```"

    chunks = TelegramChannel.smart_chunk_text(code_text, max_chars=300)
    assert len(chunks) >= 3

    for i, chunk in enumerate(chunks):
        assert len(chunk) <= 300
        if i == 0:
            assert chunk.startswith("```typescript")
            assert chunk.endswith("```")
        elif i == len(chunks) - 1:
            assert chunk.startswith("```typescript")
            assert chunk.endswith("```")
        else:
            assert chunk.startswith("```typescript")
            assert chunk.endswith("```")


def test_telegram_smart_chunking_boundary_low_max_chars_no_zero_division():
    """Verify smart_chunk_text does not raise ValueError when max_chars <= 100."""
    long_sent = "Questo è un testo estremamente lungo e articolato che deve essere suddiviso anche con limiti bassi. " * 5

    for max_c in (50, 75, 100):
        chunks = TelegramChannel.smart_chunk_text(long_sent, max_chars=max_c)
        assert len(chunks) > 0
        for c in chunks:
            assert len(c) <= max_c + 10


def test_telegram_smart_chunking_multibyte_unicode_and_emojis():
    """Verify smart_chunk_text safely handles multibyte emojis and international unicode."""
    text = "🚀 Intestazione con emoji speciali ⚡\n\n" + ("🌍 Testo internazionale: 漢字, русский, العربية, 🎯. " * 30)

    chunks = TelegramChannel.smart_chunk_text(text, max_chars=250)
    assert len(chunks) >= 2
    for c in chunks:
        assert len(c) <= 250
        c.encode("utf-8")


@pytest.mark.asyncio
async def test_telegram_immediate_start_and_background_startup_tasks():
    """Verify TelegramChannel starts polling immediately and runs startup_tasks in background."""
    agent_cfg = {
        "telegram_token": "TEST_TOKEN_123",
        "telegram_allowed_users": ["12345"],
        "summarize_sessions_on_startup": True,
        "working_directory": "agents/BradiBot",
    }
    mock_store = MagicMock(spec=ConfigStore)
    mock_store.get_dict.side_effect = lambda k: {"BradiBot": agent_cfg} if k == "agents" else (agent_cfg if k == "agents.BradiBot" else {})
    mock_store.get.return_value = None

    mock_disp = MagicMock()
    mock_mem = MagicMock()
    tg_channel = TelegramChannel(config_store=mock_store, dispatcher=mock_disp, memory_mgr=mock_mem)

    startup_started = asyncio.Event()
    startup_finished = asyncio.Event()

    async def mock_startup(disp, mem):
        startup_started.set()
        await asyncio.sleep(0.05)
        startup_finished.set()
        return 2

    mock_app = MagicMock()
    mock_app.initialize = AsyncMock()
    mock_app.start = AsyncMock()
    mock_app.updater.start_polling = AsyncMock()
    mock_app.updater.stop = AsyncMock()
    mock_app.stop = AsyncMock()
    mock_app.shutdown = AsyncMock()
    mock_app.bot.set_my_commands = AsyncMock()

    with patch("telegram.ext.ApplicationBuilder.build", return_value=mock_app):
        with patch.object(CecioEngine, "startup_tasks", side_effect=mock_startup):
            await tg_channel.start()

            mock_app.start.assert_called_once()
            mock_app.updater.start_polling.assert_called_once()
            assert tg_channel.is_running is True
            assert len(tg_channel._background_tasks) >= 1

            await asyncio.wait_for(startup_finished.wait(), timeout=1.0)
            assert "BradiBot" in tg_channel._startup_completed_agents

            await tg_channel.stop()
            assert tg_channel.is_running is False
            assert len(tg_channel._background_tasks) == 0


def test_debug_chat_id_resolution():
    """Verify get_debug_chat_id resolves from channel config, global config, and agent config."""
    # 1. Channel level
    mock_store1 = MagicMock(spec=ConfigStore)
    mock_store1.get_default.side_effect = lambda k, d=None: "-100200300" if k == "channels.telegram.debug_chat_id" else d
    mock_store1.get.side_effect = lambda k: "-100200300" if k == "channels.telegram.debug_chat_id" else None
    mock_store1.get_dict.return_value = {}
    tg1 = TelegramChannel(config_store=mock_store1)
    assert tg1.get_debug_chat_id() == "-100200300"

    # 2. Global level
    mock_store2 = MagicMock(spec=ConfigStore)
    mock_store2.get_default.side_effect = lambda k, d=None: "-100999" if k == "global.debug_chat_id" else d
    mock_store2.get.side_effect = lambda k: "-100999" if k == "global.debug_chat_id" else None
    mock_store2.get_dict.return_value = {}
    tg2 = TelegramChannel(config_store=mock_store2)
    assert tg2.get_debug_chat_id() == "-100999"

    # 3. Agent level
    mock_store3 = MagicMock(spec=ConfigStore)
    mock_store3.get_default.return_value = None
    mock_store3.get.return_value = None
    mock_store3.get_dict.return_value = {
        "BradiBot": {"debug_chat_id": "-100888"}
    }
    tg3 = TelegramChannel(config_store=mock_store3)
    assert tg3.get_debug_chat_id() == "-100888"

    # 4. Explicit parameter
    tg4 = TelegramChannel(debug_chat_id="-100777")
    assert tg4.get_debug_chat_id() == "-100777"


@pytest.mark.asyncio
async def test_send_debug_notification_success_and_resilience():
    """Verify send_debug_notification sends message via primary bot and gracefully handles failures."""
    tg = TelegramChannel(debug_chat_id="-100555")

    res_no_app = await tg.send_debug_notification("Test msg")
    assert res_no_app is False

    mock_app = MagicMock()
    mock_app.bot.send_message = AsyncMock()
    tg._telegram_apps.append(mock_app)

    res_success = await tg.send_debug_notification("🚀 System test online")
    assert res_success is True
    mock_app.bot.send_message.assert_called_once_with(
        chat_id="-100555",
        text="🚀 System test online",
        parse_mode=ParseMode.HTML,
    )

    mock_app.bot.send_message.side_effect = Exception("Telegram API error")
    res_fail = await tg.send_debug_notification("Another test")
    assert res_fail is False


@pytest.mark.asyncio
async def test_debug_notifications_lifecycle_flow():
    """Verify 🚀 startup, ⏳ progress, and ✅ completion notifications are sent to debug_chat_id."""
    sent_notifications = []

    agent_cfg = {
        "telegram_token": "TEST_TOKEN_DEBUG",
        "telegram_allowed_users": ["12345"],
        "summarize_sessions_on_startup": True,
        "debug_chat_id": "-100123",
        "working_directory": "agents/BradiBot",
    }
    mock_store = MagicMock(spec=ConfigStore)
    mock_store.get_dict.side_effect = lambda k: {"BradiBot": agent_cfg} if k == "agents" else (agent_cfg if k == "agents.BradiBot" else {})
    mock_store.get.return_value = None

    mock_disp = MagicMock()
    mock_mem = MagicMock()
    tg_channel = TelegramChannel(config_store=mock_store, dispatcher=mock_disp, memory_mgr=mock_mem)

    mock_app = MagicMock()
    mock_app.initialize = AsyncMock()
    mock_app.start = AsyncMock()
    mock_app.updater.start_polling = AsyncMock()
    mock_app.updater.stop = AsyncMock()
    mock_app.stop = AsyncMock()
    mock_app.shutdown = AsyncMock()
    mock_app.bot.set_my_commands = AsyncMock()

    async def mock_send_message(**kwargs):
        sent_notifications.append(kwargs["text"])

    mock_app.bot.send_message = AsyncMock(side_effect=mock_send_message)

    async def mock_startup(disp, mem):
        await asyncio.sleep(0.01)
        return 3

    with patch("telegram.ext.ApplicationBuilder.build", return_value=mock_app):
        with patch.object(CecioEngine, "startup_tasks", side_effect=mock_startup):
            tg_channel._dispatcher = MagicMock()
            tg_channel._memory_mgr = MagicMock()
            await tg_channel.start()

            await asyncio.sleep(0.05)
            await tg_channel.stop()

    assert any("🚀 <b>CecioClaw Online</b>" in n for n in sent_notifications)
    assert any("⏳ <b>Avvio riassunto sessioni pregresse</b>" in n for n in sent_notifications)
    assert any("✅ <b>Riassunto sessioni completato</b>" in n and "3" in n for n in sent_notifications)


