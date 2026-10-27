"""Tests for CecioClaw Channel Architecture (M3.1).

Covers:
- BaseChannel abstract interface
- ChannelManager lifecycle, concurrency, error handling, reload propagation
- CLIChannel interactive loop, command handling, clean cancellation
- TelegramChannel token skipping, HTML sanitization, command formatting, bot commands, restart notification
"""

import asyncio
import json
import os
import sys
import pytest
from unittest.mock import AsyncMock, MagicMock, patch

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
    """Verify processing commands and exiting cleanly upon /exit."""
    mock_engine = MagicMock(spec=CecioEngine)
    mock_engine.current_agent = "TestAgent"
    mock_engine.startup_tasks = AsyncMock()
    mock_engine.process_input = AsyncMock()
    mock_engine.close = AsyncMock()

    inputs = iter(["ciao mondo", "/exit"])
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
    """Verify that /quit also cleanly terminates the loop."""
    mock_engine = MagicMock(spec=CecioEngine)
    mock_engine.current_agent = "TestAgent"
    mock_engine.startup_tasks = AsyncMock()
    mock_engine.process_input = AsyncMock()
    mock_engine.close = AsyncMock()

    inputs = iter(["/quit"])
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
    """Verify /restart invokes CommandRouter.restart_callback."""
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
        inputs = iter(["/restart", "/exit"])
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

    # 2. Authorized user sending /restart
    auth_update = MagicMock()
    auth_update.effective_message.text = "/restart"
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
    main_path = Paths.root / "main.py"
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
    """Verify main() properly detects restart_requested and invokes os.execv with [sys.executable] + sys.argv."""
    import inspect
    root_main = _load_root_main()

    execv_called_with = None

    def mock_execv(executable, args):
        nonlocal execv_called_with
        execv_called_with = (executable, args)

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

        await root_main.main()

        assert execv_called_with is not None
        assert execv_called_with[0] == sys.executable
        assert execv_called_with[1][0] == sys.executable

