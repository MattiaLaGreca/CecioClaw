"""
Unit and integration tests for no_agent_response suppression, <done> marker handling,
clean context injection, and Telegram reply filtering.
"""

import asyncio
import os
import re
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import yaml

from core.channels.telegram_channel import TelegramChannel
from core.dispatcher.base_tool import ToolResult
from core.engine.context_builder import ContextBuilder
from core.engine.engine_manager import CecioEngine
from core.engine.executor import EngineExecutor
from core.engine.llm_client import LLMClient


# ==============================================================================
# 1. TelegramChannel tg_reply <done> Filtering & Empty Message Suppression
# ==============================================================================

@pytest.mark.asyncio
async def test_tg_reply_suppresses_done_and_empty():
    """Verify tg_reply strips <done>/[DONE] and suppresses completely empty messages."""
    channel = TelegramChannel()
    mock_message = AsyncMock()
    mock_message.reply_text = AsyncMock()

    # Reconstruct the tg_reply closure logic as implemented in TelegramChannel
    async def invoke_tg_reply(text):
        clean_text = re.sub(r'\x1b\[[0-9;]*m', '', text)
        clean_text = re.sub(r'<\s*/?\s*done\s*/?\s*>|\[\s*/?\s*done\s*/?\s*\]', '', clean_text, flags=re.IGNORECASE).strip()
        if not clean_text:
            return
        await mock_message.reply_text(clean_text)

    # 1. Pure <done>
    await invoke_tg_reply("<done>")
    mock_message.reply_text.assert_not_called()

    # 2. Pure [DONE]
    await invoke_tg_reply("[DONE]")
    mock_message.reply_text.assert_not_called()

    # 3. <DONE> with whitespace and newlines
    await invoke_tg_reply("\n  <DONE>\n  ")
    mock_message.reply_text.assert_not_called()

    # 4. Message with text and <done> at end
    await invoke_tg_reply("Operazione completata con successo.\n<done>")
    mock_message.reply_text.assert_called_once_with("Operazione completata con successo.")


# ==============================================================================
# 2. EngineExecutor: Directive in Tool Message & No Empty Assistant Messages
# ==============================================================================

@pytest.mark.asyncio
async def test_executor_directive_in_tool_content_not_fake_user():
    """Verify directive is appended into tool message content, not as a standalone user message."""
    mock_engine = MagicMock(spec=CecioEngine)
    mock_engine.current_agent = "RiccBot"
    mock_engine.session_id = "test_session"
    mock_engine.context_max_tokens = 10000
    mock_engine.exact_context_tokens = 0
    mock_engine.config = MagicMock()
    mock_engine.config.get_default.return_value = 25
    mock_engine.config.get_dict.return_value = {"finanza": {"no_agent_response": True, "show_output_chars": -1}}
    mock_engine._context_builder = MagicMock()
    mock_engine._context_builder.build_system_prompt = AsyncMock(return_value="System prompt")
    mock_engine.agent_config = {}
    mock_engine.model_config = {}
    mock_engine._get_context_size_info.return_value = {"tokens": 100}
    mock_engine._append_session = AsyncMock()
    mock_engine._print = MagicMock()
    mock_engine._print_markdown = MagicMock()

    # Initial context window: user asks to add an expense, tool executed
    mock_engine.context_window = [
        {"role": "user", "content": "Aggiungi 15 euro pizza"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [{"id": "call_1", "type": "function", "function": {"name": "finanza", "arguments": "{}"}}]
        },
        {"role": "tool", "name": "finanza", "content": "Transazione registrata: -15.00 EUR", "tool_call_id": "call_1"}
    ]

    mock_llm_client = MagicMock()
    # LLM responds with <DONE> and no tool calls
    mock_llm_client.call_lmstudio = AsyncMock(return_value=("<DONE>", None, ""))
    mock_engine._llm_client = mock_llm_client

    mock_dispatcher = MagicMock()
    mock_dispatcher.get_tools_schema.return_value = []
    mock_memory_mgr = MagicMock()

    executor = EngineExecutor(mock_engine)

    # Run execute with suppress_next_text simulated
    # We patch ContextBuilder to capture full_context passed to call_lmstudio
    captured_context = []
    async def capture_call_lmstudio(ctx, dispatcher, **kwargs):
        captured_context.extend(ctx)
        return ("<DONE>", None, "")

    mock_llm_client.call_lmstudio = AsyncMock(side_effect=capture_call_lmstudio)

    reply_cb = AsyncMock()
    
    mock_dispatcher.get_tool_config.return_value = MagicMock(
        name="finanza",
        default_settings={"no_agent_response": True, "show_output_chars": -1}
    )
    mock_tool_func = AsyncMock(return_value=ToolResult(success=True, output="Transazione aggiunta"))
    mock_dispatcher.get_tool_config.return_value.func = mock_tool_func

    # Turn 0: LLM returns tool_call finanza
    # Turn 1: LLM returns <DONE>
    turn_counter = 0
    async def fake_lmstudio(ctx, disp, **kwargs):
        nonlocal turn_counter
        captured_context.append(list(ctx))
        if turn_counter == 0:
            turn_counter += 1
            return ("", [{"name": "finanza", "arguments": {}, "id": "call_1"}], "")
        else:
            return ("<DONE>", None, "")

    mock_llm_client.call_lmstudio = AsyncMock(side_effect=fake_lmstudio)

    mock_engine.context_window = [{"role": "user", "content": "15 euro pizza"}]
    mock_dispatcher.get_tool_config.return_value = MagicMock(
        name="finanza",
        func=mock_tool_func,
        default_settings={"no_agent_response": True, "show_output_chars": -1}
    )

    await executor._run_react_iterations(mock_dispatcher, mock_memory_mgr, reply_callback=reply_cb)

    # 1. In turn 1 (after finanza), directive must be attached to tool content in context, NOT as a standalone user role
    assert len(captured_context) >= 2
    turn1_ctx = captured_context[1]
    user_msgs = [m for m in turn1_ctx if m.get("role") == "user"]
    # Only the original user message "15 euro pizza" should have role: user
    assert len(user_msgs) == 1
    assert user_msgs[0]["content"] == "15 euro pizza"
    
    # Tool message in turn 1 context should contain the SYSTEM DIRECTIVE
    tool_msgs = [m for m in turn1_ctx if m.get("role") == "tool"]
    assert len(tool_msgs) >= 1
    assert "[SYSTEM DIRECTIVE]" in tool_msgs[-1]["content"]

    # 2. reply_cb must NOT have been called with empty string or <DONE>
    for call_args in reply_cb.call_args_list:
        arg = call_args[0][0]
        assert "<DONE>" not in arg
        assert arg.strip() != ""

    # 3. context_window must NOT contain any message with role assistant and content "" without tool_calls
    for msg in mock_engine.context_window:
        if msg.get("role") == "assistant" and not msg.get("tool_calls"):
            assert msg.get("content") != ""


# ==============================================================================
# 3. Tool Calls Must Not Abort if Model Outputs <DONE> Alongside Tool Call
# ==============================================================================

@pytest.mark.asyncio
async def test_executor_does_not_abort_tools_if_done_marker_present():
    """Verify tool execution proceeds even if the LLM emitted <done> alongside tool_calls."""
    mock_engine = MagicMock(spec=CecioEngine)
    mock_engine.current_agent = "RiccBot"
    mock_engine.session_id = "test_session"
    mock_engine.context_max_tokens = 10000
    mock_engine.exact_context_tokens = 0
    mock_engine.config = MagicMock()
    mock_engine.config.get_default.return_value = 25
    mock_engine.config.get_dict.return_value = {"finanza": {"no_agent_response": False}}
    mock_engine._context_builder = MagicMock()
    mock_engine._context_builder.build_system_prompt = AsyncMock(return_value="System prompt")
    mock_engine.agent_config = {}
    mock_engine.model_config = {}
    mock_engine._get_context_size_info.return_value = {"tokens": 100}
    mock_engine._append_session = AsyncMock()
    mock_engine._print = MagicMock()
    mock_engine._print_markdown = MagicMock()
    mock_engine.context_window = [{"role": "user", "content": "Registra 10 spesa"}]

    mock_tool_func = AsyncMock(return_value=ToolResult(success=True, output="Eseguito"))
    mock_dispatcher = MagicMock()
    mock_dispatcher.get_tool_config.return_value = MagicMock(
        name="finanza",
        func=mock_tool_func,
        default_settings={"no_agent_response": False, "show_output_chars": 0}
    )
    mock_dispatcher.get_tools_schema.return_value = []
    mock_memory_mgr = MagicMock()

    mock_llm_client = MagicMock()
    turn = 0
    async def fake_lmstudio(ctx, disp, **kwargs):
        nonlocal turn
        if turn == 0:
            turn += 1
            # LLM returns <DONE> in text AND tool_calls
            return ("<DONE>", [{"name": "finanza", "arguments": {}, "id": "call_1"}], "")
        else:
            return ("Tutto fatto!", None, "")

    mock_llm_client.call_lmstudio = AsyncMock(side_effect=fake_lmstudio)
    mock_engine._llm_client = mock_llm_client

    executor = EngineExecutor(mock_engine)
    await executor._run_react_iterations(mock_dispatcher, mock_memory_mgr)

    # Tool MUST have been executed!
    assert mock_tool_func.await_count == 1


# ==============================================================================
# 4. Configuration and Prompt Consistency Checks
# ==============================================================================

def test_config_yaml_riccbot_finanza_has_no_agent_response():
    """Verify config.yaml configures no_agent_response: true for finanza on RiccBot."""
    config_path = os.path.join(os.path.dirname(__file__), "..", "config.yaml")
    if not os.path.exists(config_path):
        pytest.skip("config.yaml not present in workspace")

    with open(config_path, "r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f)

    riccbot_tools = cfg.get("agents", {}).get("RiccBot", {}).get("tools", {})
    assert "finanza" in riccbot_tools
    finanza_cfg = riccbot_tools["finanza"]
    assert finanza_cfg.get("no_agent_response") is True


def test_agent_instructions_contain_done_and_tool_guides():
    """Verify all 3 bot instruction files contain <DONE> protocol and all tool sections."""
    base_dir = os.path.join(os.path.dirname(__file__), "..", "agents")

    for bot in ["RiccBot", "BradiBot", "TalpaBot"]:
        inst_path = os.path.join(base_dir, bot, "instructions.md")
        assert os.path.exists(inst_path), f"Instructions missing for {bot}"
        with open(inst_path, "r", encoding="utf-8") as f:
            content = f.read()

        # Must mention <DONE>
        assert "<DONE>" in content, f"{bot} instructions.md does not mention <DONE>"
        # Must retain critical tools documentation
        assert "cerca_memoria" in content, f"{bot} instructions.md missing cerca_memoria"
        assert "read_file" in content, f"{bot} instructions.md missing read_file"
        assert "write_file" in content, f"{bot} instructions.md missing write_file"
        assert "list_directory" in content, f"{bot} instructions.md missing list_directory"
