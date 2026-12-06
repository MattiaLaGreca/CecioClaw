"""Tests for Telegram Interactive Buttons & Tool Approval Gating (Milestone M3.4).

Covers:
- EngineExecutor asynchronous gate_callback with True (approved) and False (denied)
- EngineExecutor CLI fallback input and non-cli default rejection
- TelegramChannel request_tool_approval inline keyboard generation
- TelegramChannel button click simulation (Approve -> True, Deny -> False)
- TelegramChannel timeout handling and message editing
- TelegramChannel /stop cancellation and cleanup while gate is pending
- End-to-end integration of gate_callback via TelegramChannel handlers
"""

import asyncio
import json
import pytest
from unittest.mock import AsyncMock, MagicMock, patch

from core.channels.telegram.telegram_channel import TelegramChannel
from core.config import ConfigStore
from core.engine import CecioEngine, EngineExecutor


# =====================================================================
# 1. EngineExecutor Asynchronous Gating Tests
# =====================================================================

@pytest.fixture
def mock_engine():
    """Create a minimal mock CecioEngine for executor testing."""
    engine = MagicMock(spec=CecioEngine)
    engine.client_id = "tg_user_123"
    engine.current_agent = "RiccBot"
    engine.context_max_tokens = 4096
    engine.context_window = []
    engine.agent_config = {"max_iterations": 2}
    engine.model_config = {"enable_thinking": False}
    engine.config = MagicMock()
    engine._print = MagicMock()
    engine._print_markdown = MagicMock()
    engine._check_context_saturation = AsyncMock()
    engine._auto_roll_session = AsyncMock()
    engine._append_session = AsyncMock()
    engine._get_context_size_info = MagicMock(return_value={"tokens": 100})
    engine.token_estimator = None

    context_builder = MagicMock()
    context_builder.build_system_prompt = AsyncMock(return_value="You are RiccBot.")
    engine._context_builder = context_builder

    return engine


@pytest.mark.asyncio
async def test_executor_gate_callback_approved(mock_engine):
    """Verify tool is executed when asynchronous gate_callback returns True."""
    executor = EngineExecutor(mock_engine)

    # Tool mock setup
    tool_func = AsyncMock(return_value="Tool executed successfully")
    tool_reg = MagicMock()
    tool_reg.name = "safe_write"
    tool_reg.func = tool_func
    tool_reg.default_settings = {"gate_before_use": True}

    dispatcher = MagicMock()
    dispatcher.get_tool_config.return_value = tool_reg
    dispatcher.get_tools_schema.return_value = []

    mock_engine.config.get_dict.return_value = {
        "safe_write": {"gate_before_use": True}
    }

    # First iteration calls tool, second iteration returns text to end loop
    llm_responses = [
        ("Calling tool", [{"name": "safe_write", "arguments": {"path": "test.txt"}}], ""),
        ("Tool output processed", None, "")
    ]
    mock_engine._llm_client = MagicMock()
    mock_engine._llm_client.call_lmstudio = AsyncMock(side_effect=llm_responses)

    gate_callback = AsyncMock(return_value=True)

    await executor.process_input(
        "Write to test.txt",
        dispatcher,
        memory_mgr=MagicMock(),
        gate_callback=gate_callback,
    )

    # Verify gate callback was invoked
    gate_callback.assert_called_once_with("safe_write", {"path": "test.txt"})
    # Verify tool function was executed
    tool_func.assert_called_once_with({"path": "test.txt"})
    # Verify tool output was recorded in context
    tool_msgs = [m for m in mock_engine.context_window if m.get("role") == "tool"]
    assert len(tool_msgs) == 1
    assert tool_msgs[0]["content"] == "Tool executed successfully"


@pytest.mark.asyncio
async def test_executor_gate_callback_denied(mock_engine):
    """Verify tool is blocked when asynchronous gate_callback returns False."""
    executor = EngineExecutor(mock_engine)

    tool_func = AsyncMock(return_value="Tool output")
    tool_reg = MagicMock()
    tool_reg.name = "risky_delete"
    tool_reg.func = tool_func
    tool_reg.default_settings = {"gate_before_use": True}

    dispatcher = MagicMock()
    dispatcher.get_tool_config.return_value = tool_reg
    dispatcher.get_tools_schema.return_value = []

    mock_engine.config.get_dict.return_value = {
        "risky_delete": {"gate_before_use": True}
    }

    llm_responses = [
        ("Calling risky tool", [{"name": "risky_delete", "arguments": {"target": "all"}}], ""),
        ("Done", None, "")
    ]
    mock_engine._llm_client = MagicMock()
    mock_engine._llm_client.call_lmstudio = AsyncMock(side_effect=llm_responses)

    gate_callback = AsyncMock(return_value=False)

    await executor.process_input(
        "Delete all",
        dispatcher,
        memory_mgr=MagicMock(),
        gate_callback=gate_callback,
    )

    # Verify gate callback was invoked
    gate_callback.assert_called_once_with("risky_delete", {"target": "all"})
    # Tool function must NOT have been called
    tool_func.assert_not_called()

    # Context window and session must contain the denial message
    tool_msgs = [m for m in mock_engine.context_window if m.get("role") == "tool"]
    assert len(tool_msgs) == 1
    assert tool_msgs[0]["content"] == "User denied execution of tool 'risky_delete'."
    assert any(
        call.args[0].get("content") == "User denied execution of tool 'risky_delete'."
        for call in mock_engine._append_session.call_args_list
    )


@pytest.mark.asyncio
async def test_executor_gate_callback_exception_treated_as_denied(mock_engine):
    """Verify exceptions in gate_callback are handled gracefully and treated as denial."""
    executor = EngineExecutor(mock_engine)

    tool_func = AsyncMock(return_value="OK")
    tool_reg = MagicMock()
    tool_reg.name = "sensitive_op"
    tool_reg.func = tool_func
    tool_reg.default_settings = {"gate_before_use": True}

    dispatcher = MagicMock()
    dispatcher.get_tool_config.return_value = tool_reg

    mock_engine.config.get_dict.return_value = {"sensitive_op": {}}

    mock_engine._llm_client = MagicMock()
    mock_engine._llm_client.call_lmstudio = AsyncMock(side_effect=[
        ("Call", [{"name": "sensitive_op", "arguments": {}}], ""),
        ("Done", None, "")
    ])

    gate_callback = AsyncMock(side_effect=RuntimeError("Network failure"))

    await executor.process_input(
        "Execute sensitive op",
        dispatcher,
        memory_mgr=MagicMock(),
        gate_callback=gate_callback,
    )

    tool_func.assert_not_called()
    tool_msgs = [m for m in mock_engine.context_window if m.get("role") == "tool"]
    assert len(tool_msgs) == 1
    assert "User denied execution" in tool_msgs[0]["content"]


@pytest.mark.asyncio
async def test_executor_cli_fallback_input_prompt(mock_engine):
    """Verify CLI client falls back to interactive input when gate_callback is None."""
    mock_engine.client_id = "cli"
    executor = EngineExecutor(mock_engine)

    tool_func = AsyncMock(return_value="CLI tool result")
    tool_reg = MagicMock()
    tool_reg.name = "cli_tool"
    tool_reg.func = tool_func
    tool_reg.default_settings = {"gate_before_use": True}

    dispatcher = MagicMock()
    dispatcher.get_tool_config.return_value = tool_reg

    mock_engine.config.get_dict.return_value = {"cli_tool": {}}
    mock_engine._llm_client = MagicMock()
    mock_engine._llm_client.call_lmstudio = AsyncMock(side_effect=[
        ("Run", [{"name": "cli_tool", "arguments": {}}], ""),
        ("Finish", None, "")
    ])

    # 1. User says "y" -> approved
    with patch("asyncio.BaseEventLoop.run_in_executor", new=AsyncMock(return_value="y")):
        await executor.process_input("Run cli tool", dispatcher, memory_mgr=MagicMock(), gate_callback=None)
        tool_func.assert_called_once()

    # 2. User says "n" -> denied
    tool_func.reset_mock()
    mock_engine.context_window.clear()
    mock_engine._llm_client.call_lmstudio = AsyncMock(side_effect=[
        ("Run", [{"name": "cli_tool", "arguments": {}}], ""),
        ("Finish", None, "")
    ])

    with patch("asyncio.BaseEventLoop.run_in_executor", new=AsyncMock(return_value="n")):
        await executor.process_input("Run cli tool", dispatcher, memory_mgr=MagicMock(), gate_callback=None)
        tool_func.assert_not_called()
        tool_msgs = [m for m in mock_engine.context_window if m.get("role") == "tool"]
        assert tool_msgs[0]["content"] == "User denied execution of tool 'cli_tool'."


@pytest.mark.asyncio
async def test_executor_non_cli_without_callback_denies_by_default(mock_engine):
    """Verify non-CLI engine without gate_callback rejects gated tools without prompt."""
    mock_engine.client_id = "headless_worker"
    executor = EngineExecutor(mock_engine)

    tool_func = AsyncMock(return_value="OK")
    tool_reg = MagicMock()
    tool_reg.name = "headless_tool"
    tool_reg.func = tool_func
    tool_reg.default_settings = {"gate_before_use": True}

    dispatcher = MagicMock()
    dispatcher.get_tool_config.return_value = tool_reg

    mock_engine.config.get_dict.return_value = {"headless_tool": {}}
    mock_engine._llm_client = MagicMock()
    mock_engine._llm_client.call_lmstudio = AsyncMock(side_effect=[
        ("Call", [{"name": "headless_tool", "arguments": {}}], ""),
        ("Done", None, "")
    ])

    await executor.process_input("Run", dispatcher, memory_mgr=MagicMock(), gate_callback=None)

    tool_func.assert_not_called()
    tool_msgs = [m for m in mock_engine.context_window if m.get("role") == "tool"]
    assert len(tool_msgs) == 1
    assert "User denied execution of tool 'headless_tool'." in tool_msgs[0]["content"]


# =====================================================================
# 2. TelegramChannel Interactive Buttons & Callbacks Tests
# =====================================================================

@pytest.fixture
def telegram_channel():
    """Create a TelegramChannel instance with a mock config store."""
    mock_store = MagicMock(spec=ConfigStore)
    mock_store.get_dict.return_value = {
        "telegram_allowed_users": ["12345"],
        "telegram_allowed_chats": ["-100987"],
    }
    channel = TelegramChannel(config_store=mock_store)
    return channel


@pytest.mark.asyncio
async def test_telegram_request_tool_approval_approve_flow(telegram_channel):
    """Verify button creation and approval flow resolution via CallbackQuery."""
    mock_message = MagicMock()
    mock_sent_msg = MagicMock()
    mock_sent_msg.edit_text = AsyncMock()
    mock_message.reply_text = AsyncMock(return_value=mock_sent_msg)

    # Start approval request task
    task = asyncio.create_task(
        telegram_channel.request_tool_approval(
            message=mock_message,
            chat_id="12345",
            tool_name="write_file",
            tool_args={"path": "note.txt", "content": "hello"},
            timeout=5.0,
        )
    )

    # Yield control so request_tool_approval sends message and registers future
    await asyncio.sleep(0.01)

    mock_message.reply_text.assert_called_once()
    call_args = mock_message.reply_text.call_args
    prompt_text = call_args[0][0]
    reply_markup = call_args[1]["reply_markup"]

    # Verify message formatting
    assert "⏸️ <b>Richiesta Approvazione Tool</b>" in prompt_text
    assert "<code>write_file</code>" in prompt_text
    assert "note.txt" in prompt_text

    # Verify inline keyboard layout
    assert len(reply_markup.inline_keyboard) == 1
    buttons = reply_markup.inline_keyboard[0]
    assert len(buttons) == 2
    btn_approve, btn_deny = buttons[0], buttons[1]

    assert btn_approve.text == "✅ Approva"
    assert btn_approve.callback_data.startswith("gate_approve_")
    assert btn_deny.text == "❌ Rifiuta"
    assert btn_deny.callback_data.startswith("gate_deny_")

    approval_id = btn_approve.callback_data.split("gate_approve_")[1]
    assert approval_id in telegram_channel.pending_approvals

    # Simulate button callback via handler
    _, btn_handler = telegram_channel._create_handlers("RiccBot", {})

    query_update = MagicMock()
    query_update.callback_query.data = f"gate_approve_{approval_id}"
    query_update.callback_query.answer = AsyncMock()
    query_update.callback_query.edit_message_text = AsyncMock()

    context = MagicMock()
    await btn_handler(query_update, context)

    # Verify callback was acknowledged and message updated
    query_update.callback_query.answer.assert_called_once()
    query_update.callback_query.edit_message_text.assert_called_once()
    assert "approvato dall'utente" in query_update.callback_query.edit_message_text.call_args[0][0]

    # Await approval task result
    result = await task
    assert result is True
    # Future must be cleaned up from pending_approvals
    assert approval_id not in telegram_channel.pending_approvals


@pytest.mark.asyncio
async def test_telegram_request_tool_approval_deny_flow(telegram_channel):
    """Verify denial flow via CallbackQuery button click."""
    mock_message = MagicMock()
    mock_sent_msg = MagicMock()
    mock_message.reply_text = AsyncMock(return_value=mock_sent_msg)

    task = asyncio.create_task(
        telegram_channel.request_tool_approval(
            message=mock_message,
            chat_id="12345",
            tool_name="delete_database",
            tool_args={"all": True},
            timeout=5.0,
        )
    )

    await asyncio.sleep(0.01)

    assert len(telegram_channel.pending_approvals) == 1
    approval_id = next(iter(telegram_channel.pending_approvals.keys()))

    _, btn_handler = telegram_channel._create_handlers("RiccBot", {})
    query_update = MagicMock()
    query_update.callback_query.data = f"gate_deny_{approval_id}"
    query_update.callback_query.answer = AsyncMock()
    query_update.callback_query.edit_message_text = AsyncMock()

    await btn_handler(query_update, MagicMock())

    query_update.callback_query.answer.assert_called_once()
    assert "rifiutato dall'utente" in query_update.callback_query.edit_message_text.call_args[0][0]

    result = await task
    assert result is False
    assert approval_id not in telegram_channel.pending_approvals


@pytest.mark.asyncio
async def test_telegram_request_tool_approval_timeout(telegram_channel):
    """Verify timeout cancels approval, edits message and returns False."""
    mock_message = MagicMock()
    mock_sent_msg = MagicMock()
    mock_sent_msg.edit_text = AsyncMock()
    mock_message.reply_text = AsyncMock(return_value=mock_sent_msg)

    # Run with short timeout
    result = await telegram_channel.request_tool_approval(
        message=mock_message,
        chat_id="12345",
        tool_name="timeout_tool",
        tool_args={},
        timeout=0.05,
    )

    assert result is False
    mock_sent_msg.edit_text.assert_called_once_with("⏰ Richiesta scaduta (timeout). Tool non eseguito.")
    assert len(telegram_channel.pending_approvals) == 0


# =====================================================================
# 3. Interruption with /ferma & Clean Cancellation Tests
# =====================================================================

@pytest.mark.asyncio
async def test_telegram_stop_command_cancels_pending_approval(telegram_channel):
    """Verify /ferma immediately cancels pending approval futures and edits message."""
    mock_message = MagicMock()
    mock_sent_msg = MagicMock()
    mock_sent_msg.edit_text = AsyncMock()
    mock_message.reply_text = AsyncMock(return_value=mock_sent_msg)

    task = asyncio.create_task(
        telegram_channel.request_tool_approval(
            message=mock_message,
            chat_id="12345",
            tool_name="long_running_tool",
            tool_args={},
            timeout=30.0,
        )
    )

    await asyncio.sleep(0.01)
    assert len(telegram_channel.pending_approvals) == 1

    # Simulate /ferma message from user
    stop_update = MagicMock()
    stop_update.effective_message.text = "/ferma"
    stop_update.effective_message.chat.id = 12345
    stop_update.effective_message.chat.type = "private"
    stop_update.effective_user.id = 12345
    stop_update.effective_user.username = "tester"
    stop_update.effective_message.reply_text = AsyncMock()

    mock_engine = MagicMock(spec=CecioEngine)
    mock_engine.abort_current_turn = AsyncMock(return_value=True)

    bound_engines = {"12345": mock_engine}
    msg_handler, _ = telegram_channel._create_handlers("RiccBot", bound_engines)

    await msg_handler(stop_update, MagicMock())

    # Pending approvals must be cleaned up
    assert len(telegram_channel.pending_approvals) == 0
    mock_sent_msg.edit_text.assert_called_once_with("🛑 Richiesta annullata (/ferma). Tool non eseguito.")

    # The waiting task should complete (with False or CancelledError)
    with pytest.raises(asyncio.CancelledError):
        await task


@pytest.mark.asyncio
async def test_telegram_channel_stop_cleans_all_pending(telegram_channel):
    """Verify TelegramChannel.stop() cancels all pending approvals across chats."""
    mock_sent_1 = MagicMock()
    mock_sent_1.edit_text = AsyncMock()
    mock_msg_1 = MagicMock()
    mock_msg_1.reply_text = AsyncMock(return_value=mock_sent_1)

    mock_sent_2 = MagicMock()
    mock_sent_2.edit_text = AsyncMock()
    mock_msg_2 = MagicMock()
    mock_msg_2.reply_text = AsyncMock(return_value=mock_sent_2)

    task1 = asyncio.create_task(
        telegram_channel.request_tool_approval(mock_msg_1, "111", "tool1", {}, timeout=10.0)
    )
    task2 = asyncio.create_task(
        telegram_channel.request_tool_approval(mock_msg_2, "222", "tool2", {}, timeout=10.0)
    )

    await asyncio.sleep(0.01)
    assert len(telegram_channel.pending_approvals) == 2

    await telegram_channel.stop()

    assert len(telegram_channel.pending_approvals) == 0
    mock_sent_1.edit_text.assert_called_once_with("🛑 Richiesta annullata (/ferma). Tool non eseguito.")
    mock_sent_2.edit_text.assert_called_once_with("🛑 Richiesta annullata (/ferma). Tool non eseguito.")

    for t in (task1, task2):
        with pytest.raises(asyncio.CancelledError):
            await t


# =====================================================================
# 4. End-to-End Handlers Integration Tests
# =====================================================================

@pytest.mark.asyncio
async def test_telegram_message_handler_passes_gate_callback(telegram_channel):
    """Verify tg_message_handler passes gate_callback to engine.process_input."""
    mock_engine = MagicMock(spec=CecioEngine)
    mock_engine.process_input = AsyncMock()

    bound_engines = {"12345": mock_engine}
    msg_handler, _ = telegram_channel._create_handlers("RiccBot", bound_engines)

    user_update = MagicMock()
    user_update.effective_message.text = "Hello bot"
    user_update.effective_message.chat.id = 12345
    user_update.effective_message.chat.type = "private"
    user_update.effective_user.id = 12345
    user_update.effective_user.username = "alice"
    user_update.effective_message.reply_text = AsyncMock()

    await msg_handler(user_update, MagicMock())

    mock_engine.process_input.assert_called_once()
    kwargs = mock_engine.process_input.call_args[1]
    assert "gate_callback" in kwargs
    assert callable(kwargs["gate_callback"])


@pytest.mark.asyncio
async def test_telegram_end_to_end_gated_tool_execution(telegram_channel):
    """Verify full end-to-end flow: user prompt -> engine calls gated tool -> telegram buttons -> approve -> tool runs."""
    mock_sent_msg = MagicMock()
    mock_sent_msg.edit_text = AsyncMock()

    user_message = MagicMock()
    user_message.text = "Perform dangerous action"
    user_message.chat.id = 12345
    user_message.chat.type = "private"
    user_message.reply_text = AsyncMock(return_value=mock_sent_msg)

    user_update = MagicMock()
    user_update.effective_message = user_message
    user_update.effective_user.id = 12345
    user_update.effective_user.username = "alice"

    # Setup a real CecioEngine with mock config/llm
    mock_engine = MagicMock(spec=CecioEngine)
    mock_engine.client_id = "tg_12345"
    mock_engine.current_agent = "RiccBot"
    mock_engine.context_max_tokens = 4096
    mock_engine.context_window = []
    mock_engine.agent_config = {"max_iterations": 2}
    mock_engine.model_config = {"enable_thinking": False}
    mock_engine.config = MagicMock()
    mock_engine._print = MagicMock()
    mock_engine._print_markdown = MagicMock()
    mock_engine._check_context_saturation = AsyncMock()
    mock_engine._auto_roll_session = AsyncMock()
    mock_engine._append_session = AsyncMock()
    mock_engine._get_context_size_info = MagicMock(return_value={"tokens": 100})
    mock_engine.token_estimator = None

    context_builder = MagicMock()
    context_builder.build_system_prompt = AsyncMock(return_value="You are RiccBot.")
    mock_engine._context_builder = context_builder

    executor = EngineExecutor(mock_engine)

    tool_executed = False
    async def sensitive_func(args):
        nonlocal tool_executed
        tool_executed = True
        return "Sensitive action done!"

    tool_reg = MagicMock()
    tool_reg.name = "execute_trade"
    tool_reg.func = sensitive_func
    tool_reg.default_settings = {"gate_before_use": True}

    dispatcher = MagicMock()
    dispatcher.get_tool_config.return_value = tool_reg
    dispatcher.get_tools_schema.return_value = []
    telegram_channel._dispatcher = dispatcher
    mock_engine.config.get_dict.return_value = {"execute_trade": {"gate_before_use": True}}

    llm_responses = [
        ("Calling execute_trade", [{"name": "execute_trade", "arguments": {"amount": 100}}], ""),
        ("Trade finished", None, "")
    ]
    mock_engine._llm_client = MagicMock()
    mock_engine._llm_client.call_lmstudio = AsyncMock(side_effect=llm_responses)

    # Bridge engine process_input to real executor
    async def fake_engine_process_input(raw_text, disp, mem, reply_callback=None, gate_callback=None):
        await executor.process_input(raw_text, disp, mem, reply_callback=reply_callback, gate_callback=gate_callback)

    mock_engine.process_input = AsyncMock(side_effect=fake_engine_process_input)

    bound_engines = {"12345": mock_engine}
    msg_handler, btn_handler = telegram_channel._create_handlers("RiccBot", bound_engines)

    # Launch user message handling
    process_task = asyncio.create_task(msg_handler(user_update, MagicMock()))

    # Wait for the gate message to be posted
    await asyncio.sleep(0.02)
    assert len(telegram_channel.pending_approvals) == 1
    approval_id = next(iter(telegram_channel.pending_approvals.keys()))

    # User clicks Approve
    query_update = MagicMock()
    query_update.callback_query.data = f"gate_approve_{approval_id}"
    query_update.callback_query.answer = AsyncMock()
    query_update.callback_query.edit_message_text = AsyncMock()

    await btn_handler(query_update, MagicMock())

    # Wait for turn completion
    await process_task

    # Tool must have been executed successfully
    assert tool_executed is True
    tool_msgs = [m for m in mock_engine.context_window if m.get("role") == "tool"]
    assert len(tool_msgs) == 1
    assert tool_msgs[0]["content"] == "Sensitive action done!"


# =====================================================================
# 5. Consolidated RBAC & Orphaned Buttons Tests
# =====================================================================

@pytest.mark.asyncio
async def test_button_callback_orphaned_or_expired_button():
    """Verify clicking an expired or orphaned button shows alert and edits message without error."""
    mock_store = MagicMock(spec=ConfigStore)
    mock_store.get_dict.return_value = {"telegram_allowed_users": ["12345"]}
    tg = TelegramChannel(config_store=mock_store)

    _, btn_handler = tg._create_handlers("BradiBot", {})

    query_update = MagicMock()
    query_update.callback_query.data = "gate_approve_unknown99"
    query_update.callback_query.answer = AsyncMock()
    query_update.callback_query.edit_message_text = AsyncMock()

    await btn_handler(query_update, MagicMock())

    query_update.callback_query.answer.assert_called_once_with(
        "⚠️ Richiesta scaduta o non più valida.", show_alert=True
    )
    query_update.callback_query.edit_message_text.assert_called_once()
    assert "Richiesta scaduta o annullata dal riavvio" in query_update.callback_query.edit_message_text.call_args[0][0]


@pytest.mark.asyncio
async def test_button_callback_rbac_unauthorized_user_blocked():
    """Verify unauthorized user clicking an approval button is blocked with native alert."""
    mock_store = MagicMock(spec=ConfigStore)
    mock_store.get_dict.return_value = {
        "telegram_allowed_users": ["12345"],  # User 12345 is allowed/admin
    }
    tg = TelegramChannel(config_store=mock_store)

    # Setup pending approval requested by user 12345
    loop = asyncio.get_running_loop()
    future = loop.create_future()
    approval_id = "testappr1"
    tg.pending_approvals[approval_id] = future
    tg._pending_approval_meta[approval_id] = {
        "tool_name": "delete_file",
        "chat_id": "99999",
        "user_id": "12345",
        "timestamp": 123456789.0,
    }

    _, btn_handler = tg._create_handlers("BradiBot", {})

    # Attacker 77777 clicks the button
    attacker_update = MagicMock()
    attacker_update.callback_query.data = f"gate_approve_{approval_id}"
    attacker_update.callback_query.from_user.id = 77777
    attacker_update.callback_query.from_user.username = "intruder"
    attacker_update.callback_query.answer = AsyncMock()
    attacker_update.callback_query.edit_message_text = AsyncMock()

    await btn_handler(attacker_update, MagicMock())

    attacker_update.callback_query.answer.assert_called_once_with(
        "⛔ Non sei autorizzato ad interagire con questa richiesta.", show_alert=True
    )
    attacker_update.callback_query.edit_message_text.assert_not_called()
    assert not future.done()

    # Now authorized user 12345 clicks the button
    auth_update = MagicMock()
    auth_update.callback_query.data = f"gate_approve_{approval_id}"
    auth_update.callback_query.from_user.id = 12345
    auth_update.callback_query.from_user.username = "owner"
    auth_update.callback_query.answer = AsyncMock()
    auth_update.callback_query.edit_message_text = AsyncMock()

    await btn_handler(auth_update, MagicMock())

    assert future.done()
    assert future.result() is True
    auth_update.callback_query.answer.assert_called_once_with()
    auth_update.callback_query.edit_message_text.assert_called_once()


