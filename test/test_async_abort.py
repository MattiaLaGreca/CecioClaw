"""Tests for Milestone M3.2 — Asynchronous Abort (/stop & Ctrl+C).

Covers:
- CecioEngine abort_current_turn() on active turn and idle state
- Immediate _turn_lock release on cancellation
- Memory integrity (session .jsonl and context_window) with [Interrotto dall'utente]
- TelegramChannel /stop, /abort, /annulla and /stop@bot mentions
- CLIChannel Ctrl+C handling during turn execution and /stop at prompt
- CommandRouter stop/abort/annulla system commands and Telegram BotCommand registration
"""

import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from telegram.constants import ParseMode

from core.channels import CLIChannel, TelegramChannel
from core.config import ConfigStore
from core.engine import CecioEngine, CommandRouter, EngineExecutor
from core.engine.commands import SystemCommand


# =====================================================================
# 1. CecioEngine abort_current_turn Tests
# =====================================================================

@pytest.mark.asyncio
async def test_engine_abort_active_turn(tmp_path):
    """Verify that an active turn can be aborted promptly and releases _turn_lock."""
    engine = CecioEngine(sessions_dir=tmp_path)
    started_event = asyncio.Event()

    async def slow_process(*args, **kwargs):
        started_event.set()
        await asyncio.sleep(5.0)

    with patch.object(engine._executor, "process_input", side_effect=slow_process):
        turn_task = asyncio.create_task(engine.process_input("test message", MagicMock(), MagicMock()))

        # Wait for the turn to enter process_input and start running
        await started_event.wait()
        assert engine._current_task is not None
        assert not engine._current_task.done()
        assert engine._turn_lock.locked()

        # Abort the active turn
        was_aborted = await engine.abort_current_turn()
        assert was_aborted is True

        # Wait for turn_task to finish handling cancellation
        with pytest.raises(asyncio.CancelledError):
            await turn_task

        # Verify task is cleared and _turn_lock is immediately released
        assert engine._current_task is None
        assert not engine._turn_lock.locked()

        # Verify a subsequent turn can run immediately without deadlock
        quick_ran = False

        async def quick_process(*args, **kwargs):
            nonlocal quick_ran
            quick_ran = True

        with patch.object(engine._executor, "process_input", side_effect=quick_process):
            await engine.process_input("subsequent message", MagicMock(), MagicMock())
            assert quick_ran is True

    await engine.close()


@pytest.mark.asyncio
async def test_engine_abort_idle_returns_false(tmp_path):
    """Verify that abort_current_turn on an idle engine returns False without error."""
    engine = CecioEngine(sessions_dir=tmp_path)
    assert engine._current_task is None
    assert not engine._turn_lock.locked()

    was_aborted = await engine.abort_current_turn()
    assert was_aborted is False
    assert not engine._turn_lock.locked()

    await engine.close()


# =====================================================================
# 2. TelegramChannel /stop Interception Tests
# =====================================================================

@pytest.mark.asyncio
async def test_telegram_channel_stop_active_turn(tmp_path):
    """Verify TelegramChannel intercepts /stop before lock and aborts active turn."""
    mock_store = MagicMock(spec=ConfigStore)
    mock_store.get_dict.return_value = {
        "telegram_allowed_users": ["12345"],
        "telegram_allowed_chats": ["99999"],
    }

    tg_channel = TelegramChannel(config_store=mock_store)
    mock_engine = CecioEngine(config=mock_store, client_id="tg_99999", sessions_dir=tmp_path)
    bound_engines = {"99999": mock_engine}

    msg_handler, _ = tg_channel._create_handlers("BradiBot", bound_engines)

    started_event = asyncio.Event()

    async def slow_process(*args, **kwargs):
        started_event.set()
        await asyncio.sleep(5.0)

    # 1. Start a slow turn from Telegram
    active_msg = MagicMock()
    active_msg.effective_message.text = "Elabora richiesta lunga"
    active_msg.effective_message.chat.id = 99999
    active_msg.effective_message.chat.type = "private"
    active_msg.effective_user.id = 12345
    active_msg.effective_user.username = "tester"
    active_msg.effective_message.reply_text = AsyncMock()

    context = MagicMock()
    context.bot.username = "test_bot"

    with patch.object(mock_engine._executor, "process_input", side_effect=slow_process):
        turn_task = asyncio.create_task(msg_handler(active_msg, context))
        await started_event.wait()

        assert mock_engine._current_task is not None
        assert mock_engine._turn_lock.locked()

        # 2. Send /stop command
        stop_msg = MagicMock()
        stop_msg.effective_message.text = "/stop"
        stop_msg.effective_message.chat.id = 99999
        stop_msg.effective_message.chat.type = "group"
        stop_msg.effective_user.id = 12345
        stop_msg.effective_user.username = "tester"
        stop_msg.effective_message.reply_text = AsyncMock()

        await msg_handler(stop_msg, context)

        # Verify stop message replied immediately with interruption notice
        stop_msg.effective_message.reply_text.assert_called_once()
        reply_call = stop_msg.effective_message.reply_text.call_args
        assert "🛑 <b>Generazione o operazione interrotta.</b>" in reply_call[0][0]
        assert reply_call[1].get("parse_mode") == ParseMode.HTML

        # The active turn task completes cleanly without crash
        await turn_task

        # Verify engine lock is released
        assert not mock_engine._turn_lock.locked()

    await mock_engine.close()


@pytest.mark.asyncio
async def test_telegram_channel_stop_idle_chat(tmp_path):
    """Verify /stop on an idle chat returns informational message."""
    mock_store = MagicMock(spec=ConfigStore)
    mock_store.get_dict.return_value = {
        "telegram_allowed_users": ["12345"],
        "telegram_allowed_chats": ["99999"],
    }

    tg_channel = TelegramChannel(config_store=mock_store)
    mock_engine = CecioEngine(config=mock_store, client_id="tg_99999", sessions_dir=tmp_path)
    bound_engines = {"99999": mock_engine}

    msg_handler, _ = tg_channel._create_handlers("BradiBot", bound_engines)

    stop_msg = MagicMock()
    stop_msg.effective_message.text = "/stop"
    stop_msg.effective_message.chat.id = 99999
    stop_msg.effective_message.chat.type = "group"
    stop_msg.effective_user.id = 12345
    stop_msg.effective_user.username = "tester"
    stop_msg.effective_message.reply_text = AsyncMock()

    context = MagicMock()
    context.bot.username = "test_bot"

    await msg_handler(stop_msg, context)

    stop_msg.effective_message.reply_text.assert_called_once()
    reply_call = stop_msg.effective_message.reply_text.call_args
    assert "ℹ️ <i>Nessuna operazione in corso da interrompere.</i>" in reply_call[0][0]
    assert reply_call[1].get("parse_mode") == ParseMode.HTML

    await mock_engine.close()


@pytest.mark.asyncio
async def test_telegram_channel_stop_aliases_and_mentions(tmp_path):
    """Verify /abort, /annulla, and /stop@bot_username work equivalently."""
    mock_store = MagicMock(spec=ConfigStore)
    mock_store.get_dict.return_value = {
        "telegram_allowed_users": ["12345"],
        "telegram_allowed_chats": ["99999"],
    }

    tg_channel = TelegramChannel(config_store=mock_store)
    mock_engine = CecioEngine(config=mock_store, client_id="tg_99999", sessions_dir=tmp_path)
    bound_engines = {"99999": mock_engine}

    msg_handler, _ = tg_channel._create_handlers("BradiBot", bound_engines)

    context = MagicMock()
    context.bot.username = "cecio_bot"

    for cmd in ["/abort", "/annulla", "/stop@cecio_bot"]:
        stop_msg = MagicMock()
        stop_msg.effective_message.text = cmd
        stop_msg.effective_message.chat.id = 99999
        stop_msg.effective_message.chat.type = "group"
        stop_msg.effective_user.id = 12345
        stop_msg.effective_user.username = "tester"
        stop_msg.effective_message.reply_text = AsyncMock()

        await msg_handler(stop_msg, context)
        stop_msg.effective_message.reply_text.assert_called_once()
        reply_call = stop_msg.effective_message.reply_text.call_args
        assert "Nessuna operazione in corso" in reply_call[0][0]

    await mock_engine.close()


# =====================================================================
# 3. Memory Integrity and Partial Content Tests
# =====================================================================

@pytest.mark.asyncio
async def test_memory_integrity_with_partial_content(tmp_path):
    """Verify that cancellation during streaming preserves partial output marked with [Interrotto dall'utente]."""
    engine = CecioEngine(sessions_dir=tmp_path)
    engine.session_id = f"test_abort_{int(asyncio.get_running_loop().time() * 1000)}"
    sess_dir = tmp_path / engine.current_agent
    sess_dir.mkdir(parents=True, exist_ok=True)
    engine._update_session_writer(engine.current_agent, engine.session_id)

    # Simulate streaming with partial text
    async def mock_streaming_abort(*args, **kwargs):
        engine._llm_client.partial_text = "Ecco la prima parte della risposta generata..."
        await asyncio.sleep(0.01)
        raise asyncio.CancelledError("Stream aborted by user")

    with patch.object(engine._llm_client, "call_lmstudio", side_effect=mock_streaming_abort):
        task = asyncio.create_task(engine.process_input("Genera testo lungo", MagicMock(), MagicMock()))
        with pytest.raises(asyncio.CancelledError):
            await task

    # 1. Verify context_window
    assert len(engine.context_window) >= 2
    user_msg = engine.context_window[-2]
    asst_msg = engine.context_window[-1]

    assert user_msg["role"] == "user"
    assert asst_msg["role"] == "assistant"
    assert "Ecco la prima parte della risposta generata..." in asst_msg["content"]
    assert "[Interrotto dall'utente]" in asst_msg["content"]

    # 2. Verify .jsonl session file integrity
    sess_file = sess_dir / f"{engine.session_id}.jsonl"
    assert sess_file.exists()
    lines = [json.loads(line) for line in sess_file.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(lines) >= 2
    last_line = lines[-1]
    assert last_line["role"] == "ai"
    assert "Ecco la prima parte della risposta generata..." in last_line["content"]
    assert "[Interrotto dall'utente]" in last_line["content"]

    await engine.close()


@pytest.mark.asyncio
async def test_memory_integrity_without_partial_content(tmp_path):
    """Verify that cancellation before any streaming tokens records [Interrotto dall'utente]."""
    engine = CecioEngine(sessions_dir=tmp_path)

    async def mock_instant_abort(*args, **kwargs):
        engine._llm_client.partial_text = ""
        raise asyncio.CancelledError("Immediate abort")

    with patch.object(engine._llm_client, "call_lmstudio", side_effect=mock_instant_abort):
        task = asyncio.create_task(engine.process_input("Messaggio immediato", MagicMock(), MagicMock()))
        with pytest.raises(asyncio.CancelledError):
            await task

    asst_msg = engine.context_window[-1]
    assert asst_msg["role"] == "assistant"
    assert asst_msg["content"] == "[Interrotto dall'utente]"

    await engine.close()


@pytest.mark.asyncio
async def test_tool_cancellation_preserves_context_structure():
    """Verify cancellation during tool execution records tool interruption message."""
    mock_engine = MagicMock(spec=CecioEngine)
    mock_engine.config = MagicMock()
    mock_engine.context_window = []
    mock_engine.context_max_tokens = 4096
    mock_engine.model_config = {}
    mock_engine.agent_config = {"max_iterations": 25}
    mock_engine.current_agent = "TestAgent"
    mock_engine.config.get_dict.return_value = {"my_tool": {"keep_to_context": True}}
    mock_engine.config.get_default.return_value = 25
    mock_engine._abort_requested = False
    mock_engine._check_context_saturation = AsyncMock()
    mock_engine._append_session = AsyncMock()
    mock_engine._print = MagicMock()
    mock_engine._print_markdown = MagicMock()

    mock_builder = MagicMock()
    mock_builder.build_system_prompt = AsyncMock(return_value="System prompt")
    mock_engine._context_builder = mock_builder

    # LLM issues tool call
    tool_call = {"id": "call_123", "name": "my_tool", "arguments": {}}
    mock_llm = MagicMock()
    mock_llm.call_lmstudio = AsyncMock(return_value=("Pensiero...", [tool_call]))
    mock_llm.partial_text = ""
    mock_engine._llm_client = mock_llm

    # Tool execution raises CancelledError
    async def cancelling_tool(args):
        raise asyncio.CancelledError("Tool cancelled by user abort")

    mock_tool_cfg = MagicMock()
    mock_tool_cfg.name = "my_tool"
    mock_tool_cfg.default_settings = {}
    mock_tool_cfg.func = cancelling_tool

    mock_dispatcher = MagicMock()
    mock_dispatcher.get_tool_config.return_value = mock_tool_cfg
    mock_dispatcher.get_tools_schema.return_value = []

    executor = EngineExecutor(mock_engine)

    with pytest.raises(asyncio.CancelledError):
        await executor.process_input("Esegui tool", mock_dispatcher, MagicMock())

    # Check that tool cancellation was appended to context_window
    tool_msgs = [m for m in mock_engine.context_window if m.get("role") == "tool"]
    assert len(tool_msgs) == 1
    assert "Interrotto dall'utente" in tool_msgs[0]["content"]
    assert tool_msgs[0]["tool_call_id"] == "call_123"


# =====================================================================
# 4. CLIChannel Ctrl+C & Stop Tests
# =====================================================================

@pytest.mark.asyncio
async def test_cli_channel_ctrl_c_during_turn():
    """Verify CLIChannel catches Ctrl+C during turn, aborts the turn, and returns to prompt."""
    mock_engine = MagicMock(spec=CecioEngine)
    mock_engine.current_agent = "TestAgent"
    mock_engine.startup_tasks = AsyncMock()
    mock_engine.close = AsyncMock()
    mock_engine.abort_current_turn = AsyncMock(return_value=True)

    turn_count = 0

    async def mock_process(cmd, dispatcher, memory_mgr):
        nonlocal turn_count
        turn_count += 1
        if turn_count == 1:
            # First turn raises CancelledError (simulating turn cancellation on Ctrl+C)
            raise asyncio.CancelledError("Turn interrupted by Ctrl+C")

    mock_engine.process_input = mock_process

    # Inputs: 1st command causes Ctrl+C, 2nd exits cleanly
    inputs = ["domanda lunga", "/exit"]
    input_iter = iter(inputs)

    def mock_input(_):
        try:
            return next(input_iter)
        except StopIteration:
            return None

    cli = CLIChannel(
        engine=mock_engine,
        input_func=mock_input,
        print_banner=False,
    )

    with patch("builtins.print") as mock_print:
        await cli.start()

        # Verify abort_current_turn was called
        mock_engine.abort_current_turn.assert_called_once()
        # Verify message was printed
        mock_print.assert_any_call("\n🛑 Elaborazione interrotta.")


@pytest.mark.asyncio
async def test_cli_channel_stop_between_turns():
    """Verify typing /stop at the CLI prompt outputs idle message without error."""
    mock_engine = MagicMock(spec=CecioEngine)
    mock_engine.current_agent = "TestAgent"
    mock_engine.startup_tasks = AsyncMock()
    mock_engine.close = AsyncMock()
    mock_engine.abort_current_turn = AsyncMock(return_value=False)

    inputs = ["/stop", "/exit"]
    input_iter = iter(inputs)

    def mock_input(_):
        try:
            return next(input_iter)
        except StopIteration:
            return None

    cli = CLIChannel(
        engine=mock_engine,
        input_func=mock_input,
        print_banner=False,
    )

    with patch("builtins.print") as mock_print:
        await cli.start()
        mock_engine.abort_current_turn.assert_called_once()
        mock_print.assert_any_call("ℹ️ Nessuna operazione in corso da interrompere.")


# =====================================================================
# 5. CommandRouter System Command Tests
# =====================================================================

@pytest.mark.asyncio
async def test_command_router_stop_registered(tmp_path):
    """Verify /stop, /abort, and /annulla are registered system commands."""
    engine = CecioEngine(sessions_dir=tmp_path)
    router = engine._router

    sys_cmds = {cmd.name: cmd for cmd in router.get_system_commands()}
    assert "stop" in sys_cmds

    stop_cmd = sys_cmds["stop"]
    assert "abort" in stop_cmd.aliases
    assert "annulla" in stop_cmd.aliases
    assert stop_cmd.usage == "/stop"

    # Test execution via route
    replies = []
    async def mock_reply(text):
        replies.append(text)

    handled = await router.route("/stop", MagicMock(), MagicMock(), reply_callback=mock_reply)
    assert handled is True
    assert len(replies) == 1
    assert "Nessuna operazione in corso da interrompere" in replies[0]

    await engine.close()


def test_telegram_channel_build_bot_commands_includes_stop(tmp_path):
    """Verify TelegramChannel.build_bot_commands includes /stop command."""
    engine = CecioEngine(sessions_dir=tmp_path)
    tg_channel = TelegramChannel()

    commands = tg_channel.build_bot_commands(engine, engine.current_agent)
    cmd_names = [cmd.command for cmd in commands]

    assert "stop" in cmd_names
