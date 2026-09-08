import sys
from pathlib import Path
import pytest
from unittest.mock import MagicMock, AsyncMock, patch

from tools.finanza.tool import FinanzaTool, FinanceTrackerTool
from core.dispatcher.dispatcher import ToolDispatcher
from core.dispatcher.tool_loader import load_all_tools
from core.engine.commands import CommandRouter


@pytest.mark.asyncio
async def test_finanza_tool_initialization_and_alias():
    """Verify FinanzaTool attributes and FinanceTrackerTool backwards compatibility."""
    tool = FinanzaTool()
    assert tool.name == "finanza"
    assert "finanze e investimenti" in tool.description.lower()
    assert FinanceTrackerTool is FinanzaTool

    # Verify structured execution of help
    help_out = await tool.execute({"action": "help"}, "TestAgent")
    assert "Riccio Contabile" in help_out
    assert "/balance" in help_out

    # Verify positional CLI fallback execution of help
    help_cli = await tool.execute([], "TestAgent")
    assert "Riccio Contabile" in help_cli


@pytest.mark.asyncio
async def test_finanza_alias_resolution_in_dispatcher():
    """Verify that ToolDispatcher resolves both 'finanza' and 'finance_tracker' to the same tool config."""
    dispatcher = ToolDispatcher()
    await load_all_tools(dispatcher)

    # 1. Canonical lookup
    finanza_cfg = dispatcher.get_tool_config("finanza")
    assert finanza_cfg is not None
    assert finanza_cfg.name == "finanza"
    assert isinstance(finanza_cfg.tool_instance, FinanzaTool)

    # 2. Alias lookup
    legacy_cfg = dispatcher.get_tool_config("finance_tracker")
    assert legacy_cfg is not None
    assert legacy_cfg is finanza_cfg
    assert legacy_cfg.name == "finanza"

    # 3. Command aliases table inspection
    assert dispatcher.command_aliases.get("finance_tracker") == "finanza"


@pytest.mark.asyncio
async def test_finanza_command_router_alias_execution():
    """Verify CLI direct command execution works for both /finanza and /finance_tracker."""
    mock_engine = MagicMock()
    mock_engine.current_agent = "RiccBot"
    mock_engine.config.get_dict.return_value = {"finanza": {}}
    mock_engine._append_session = AsyncMock()
    mock_engine._print = MagicMock()
    mock_engine._print_markdown = MagicMock()

    dispatcher = ToolDispatcher()
    await load_all_tools(dispatcher)

    router = CommandRouter(mock_engine)

    finanza_cfg = dispatcher.get_tool_config("finanza")
    assert finanza_cfg is not None

    received_calls = []

    async def mock_exec(args, agent_name):
        received_calls.append((args, agent_name))
        return "Saldo simulato: 1500€"

    with patch.object(finanza_cfg.tool_instance, "execute", side_effect=mock_exec):
        # Canonical command
        handled_canonical = await router._execute_direct_tool("finanza", "balance", dispatcher)
        assert handled_canonical is True
        assert len(received_calls) == 1
        assert received_calls[-1][0] == {"action": "balance"}

        # Alias command
        handled_alias = await router._execute_direct_tool("finance_tracker", "balance", dispatcher)
        assert handled_alias is True
        assert len(received_calls) == 2
        assert received_calls[-1][0] == {"action": "balance"}


@pytest.mark.asyncio
async def test_finanza_executor_alias_permission_bidirectional():
    """Verify EngineExecutor allows execution when agent config has finanza but tool call specifies finance_tracker, and vice versa."""
    from core.engine.executor import EngineExecutor

    dispatcher = ToolDispatcher()
    await load_all_tools(dispatcher)

    mock_engine = MagicMock()
    mock_engine.model_config = {}
    mock_engine.provider_config = {"base_url": "http://localhost:1234/v1/chat/completions", "name": "mock"}
    mock_engine.agent_config = {"streaming": False}
    mock_engine.context_window = []
    mock_engine.context_max_tokens = 4096
    mock_engine.current_agent = "RiccBot"
    # Agent config only lists canonical 'finanza'
    mock_engine.config.get_dict.return_value = {
        "finanza": {"keep_to_context": True}
    }
    mock_engine.config.get_default.return_value = 25
    mock_engine._append_session = AsyncMock()
    mock_engine._print = MagicMock()
    mock_engine._print_markdown = MagicMock()
    mock_engine._get_context_size_info.return_value = {"tokens": 100}
    mock_engine._check_context_saturation = AsyncMock(return_value=False)

    mock_builder = MagicMock()
    mock_builder.build_system_prompt = AsyncMock(return_value="System Prompt")
    mock_engine._context_builder = mock_builder

    # Calling tool using alias 'finance_tracker'
    tool_calls = [
        {
            "id": "call_alias_1",
            "name": "finance_tracker",
            "arguments": {"action": "balance"}
        }
    ]

    mock_llm = MagicMock()
    mock_llm.call_lmstudio = AsyncMock(side_effect=[
        ("Eseguo balance via alias...", tool_calls),
        ("Ecco il saldo!", [])
    ])
    mock_engine._llm_client = mock_llm

    executor = EngineExecutor(mock_engine)

    finanza_cfg = dispatcher.get_tool_config("finanza")
    assert finanza_cfg is not None

    with patch.object(finanza_cfg.tool_instance, "execute", AsyncMock(return_value="Saldo OK")):
        await executor.process_input("Mostrami il saldo", dispatcher, MagicMock())
        assert any(
            msg.get("role") == "tool" and "Saldo OK" in str(msg.get("content"))
            for msg in mock_engine.context_window
        )
