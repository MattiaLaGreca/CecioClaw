import pytest
import asyncio
from unittest.mock import MagicMock, AsyncMock

from core.engine.llm_client import LLMClient
from core.engine.executor import EngineExecutor

@pytest.mark.asyncio
async def test_multiple_tool_calls_execution():
    """Verify that multiple tool calls returned by LLM in a single turn are executed sequentially."""
    
    # Mock engine
    mock_engine = MagicMock()
    mock_engine.context_window = []
    mock_engine.model_config = {}
    mock_engine.provider_config = {"base_url": "http://localhost:1234/v1/chat/completions", "name": "mock"}
    mock_engine.agent_config = {"streaming": False}
    mock_engine.current_agent = "RiccBot"
    mock_engine.config.get_dict.return_value = {
        "finance_tracker": {"keep_to_context": True}
    }
    mock_engine.config.get_default.return_value = 25
    mock_engine._check_context_saturation = AsyncMock()
    mock_engine._append_session = AsyncMock()
    mock_engine._print = MagicMock()
    mock_engine._print_markdown = MagicMock()
    mock_engine._get_context_size_info.return_value = {"tokens": 100}
    mock_engine.context_max_tokens = 4096

    mock_builder = MagicMock()
    mock_builder.build_system_prompt = AsyncMock(return_value="System Prompt")
    mock_engine._context_builder = mock_builder

    # Return 2 tool calls on turn 1, and no tool calls on turn 2
    tool_calls_turn1 = [
        {
            "id": "call_101",
            "name": "finance_tracker",
            "arguments": {"action": "add", "date": "2026-07-31", "type": "income", "category": "Stipendio", "amount": 1000}
        },
        {
            "id": "call_102",
            "name": "finance_tracker",
            "arguments": {"action": "add", "date": "2026-07-31", "type": "income", "category": "Bonus", "amount": 200}
        }
    ]

    mock_llm = MagicMock()
    mock_llm.call_lmstudio = AsyncMock(side_effect=[
        ("Sto registrando i due movimenti...", tool_calls_turn1),
        ("Entrambe le entrate registrate con successo!", [])
    ])
    mock_engine._llm_client = mock_llm

    # Mock dispatcher and registered tool
    executed_tool_args = []

    async def mock_finance_tool(args):
        executed_tool_args.append(args)
        return f"OK: Aggiunta transazione {args.get('category')} di {args.get('amount')}€"

    mock_tool_cfg = MagicMock()
    mock_tool_cfg.default_settings = {}
    mock_tool_cfg.func = mock_finance_tool

    mock_dispatcher = MagicMock()
    mock_dispatcher.get_tool_config.return_value = mock_tool_cfg

    executor = EngineExecutor(mock_engine)
    
    reply_outputs = []
    async def reply_cb(msg):
        reply_outputs.append(msg)

    await executor.process_input("Registra 1000€ stipendio e 200€ bonus", mock_dispatcher, MagicMock(), reply_callback=reply_cb)

    # 1. Verify both tool calls were executed
    assert len(executed_tool_args) == 2
    assert executed_tool_args[0]["category"] == "Stipendio"
    assert executed_tool_args[0]["amount"] == 1000
    assert executed_tool_args[1]["category"] == "Bonus"
    assert executed_tool_args[1]["amount"] == 200

    # 2. Verify context window contains assistant msg with tool_calls and tool msgs with tool_call_id
    ctx = mock_engine.context_window
    assert ctx[0]["role"] == "user"
    assert "Registra 1000€ stipendio e 200€ bonus" in ctx[0]["content"]
    
    asst_msg = ctx[1]
    assert asst_msg["role"] == "assistant"
    assert len(asst_msg["tool_calls"]) == 2
    assert asst_msg["tool_calls"][0]["id"] == "call_101"
    assert asst_msg["tool_calls"][1]["id"] == "call_102"

    tool_msg_1 = ctx[2]
    assert tool_msg_1["role"] == "tool"
    assert tool_msg_1["tool_call_id"] == "call_101"
    assert "Stipendio" in tool_msg_1["content"]

    tool_msg_2 = ctx[3]
    assert tool_msg_2["role"] == "tool"
    assert tool_msg_2["tool_call_id"] == "call_102"
    assert "Bonus" in tool_msg_2["content"]

    final_asst_msg = ctx[4]
    assert final_asst_msg["role"] == "assistant"
    assert final_asst_msg["content"] == "Entrambe le entrate registrate con successo!"

    print("\n✅ MULTIPLE TOOL CALLS TEST PASSED SUCCESSFULLY!")

if __name__ == "__main__":
    asyncio.run(test_multiple_tool_calls_execution())
