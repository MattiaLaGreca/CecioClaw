"""Unit tests for BaseTool abstract class, ToolDispatcher, ToolLoader, and standardized tools."""

import pytest
import asyncio
from typing import Dict, Any, Union
from unittest.mock import MagicMock, AsyncMock, patch

from core.dispatcher.base_tool import BaseTool
from core.dispatcher.tool_config import ToolConfig
from core.dispatcher.dispatcher import ToolDispatcher
from core.dispatcher.tool_loader import load_all_tools
from tools.web_search.tool import WebSearchTool
from tools.finanza.tool import FinanzaTool, FinanceTrackerTool


# ---------------------------------------------------------------------------
# 1. Verifica Astrattezza BaseTool
# ---------------------------------------------------------------------------

def test_base_tool_cannot_be_instantiated_directly():
    """Verify that instantiating BaseTool directly raises TypeError."""
    with pytest.raises(TypeError, match="Can't instantiate abstract class BaseTool"):
        BaseTool()


def test_base_tool_subclass_without_execute_raises():
    """Verify that a subclass lacking execute() cannot be instantiated."""
    class IncompleteTool(BaseTool):
        pass

    with pytest.raises(TypeError, match="Can't instantiate abstract class IncompleteTool"):
        IncompleteTool()


# ---------------------------------------------------------------------------
# 2. Verifica Implementazione Corretta con DummyTool
# ---------------------------------------------------------------------------

class DummyTool(BaseTool):
    """A concrete dummy tool for testing BaseTool contracts."""
    name = "dummy"
    description = "A dummy tool for testing."
    parameters = {
        "type": "object",
        "properties": {
            "msg": {
                "type": "string",
                "description": "The message to echo"
            }
        },
        "required": ["msg"]
    }

    async def execute(self, args: Dict[str, Any], agent_name: str) -> str:
        return f"Echo from {agent_name}: {args.get('msg', '')}"


@pytest.mark.asyncio
async def test_dummy_tool_execution():
    """Verify that a valid BaseTool subclass executes correctly."""
    tool = DummyTool()
    assert tool.name == "dummy"
    assert tool.description == "A dummy tool for testing."
    
    result = await tool.execute({"msg": "hello world"}, "TestAgent")
    assert result == "Echo from TestAgent: hello world"


# ---------------------------------------------------------------------------
# 3. Verifica parse_cli_args (Default, WebSearchTool, FinanceTrackerTool)
# ---------------------------------------------------------------------------

def test_base_tool_default_parse_cli_args():
    """Verify BaseTool default parse_cli_args mapping rules."""
    # 3a. Single property tool
    dummy = DummyTool()
    assert dummy.parse_cli_args("ciao a tutti") == {"msg": "ciao a tutti"}
    assert dummy.parse_cli_args(["ciao", "a", "tutti"]) == {"msg": "ciao a tutti"}
    assert dummy.parse_cli_args({"msg": "custom"}) == {"msg": "custom"}

    # 3b. Tool with explicit 'command' property
    class CommandTool(BaseTool):
        parameters = {
            "type": "object",
            "properties": {
                "command": {"type": "string"},
                "other": {"type": "string"}
            }
        }
        async def execute(self, args: Dict[str, Any], agent_name: str) -> str:
            return ""

    cmd_tool = CommandTool()
    assert cmd_tool.parse_cli_args("exec test") == {"command": "exec test"}
    assert cmd_tool.parse_cli_args(["exec", "test"]) == {"command": "exec test"}


def test_web_search_parse_cli_args():
    """Verify WebSearchTool CLI argument normalization."""
    tool = WebSearchTool()
    assert tool.parse_cli_args("meteo roma") == {"query": "meteo roma"}
    assert tool.parse_cli_args(["meteo", "roma"]) == {"query": "meteo roma"}
    assert tool.parse_cli_args({"query": "roma"}) == {"query": "roma"}
    assert tool.parse_cli_args("") == {"query": ""}


def test_finance_tracker_parse_cli_args():
    """Verify FinanceTrackerTool CLI argument normalization for all actions."""
    tool = FinanceTrackerTool()

    # Empty / help
    assert tool.parse_cli_args("") == {"action": "help"}
    assert tool.parse_cli_args([]) == {"action": "help"}
    assert tool.parse_cli_args("help") == {"action": "help"}

    # Balance, Report, Categories
    assert tool.parse_cli_args("balance") == {"action": "balance"}
    assert tool.parse_cli_args(["report"]) == {"action": "report"}
    assert tool.parse_cli_args("categories") == {"action": "categories"}

    # Add transaction
    parsed_add = tool.parse_cli_args("add 2026-07-21 expense Spesa 15.50")
    assert parsed_add == {
        "action": "add",
        "date": "2026-07-21",
        "type": "expense",
        "category": "Spesa",
        "amount": 15.5
    }

    parsed_add_desc = tool.parse_cli_args("add 2026-07-21 expense Spesa 15.50 Pranzo di lavoro")
    assert parsed_add_desc["description"] == "Pranzo di lavoro"

    # Edit transaction
    parsed_edit = tool.parse_cli_args("edit 42 2026-07-22 Spesa 20.00 Correzione")
    assert parsed_edit == {
        "action": "edit",
        "id": 42,
        "date": "2026-07-22",
        "category": "Spesa",
        "amount": 20.0,
        "description": "Correzione"
    }

    # Confirm expected
    parsed_confirm = tool.parse_cli_args("confirm 42 2026-07-22 25.00 Stipendio arrivato")
    assert parsed_confirm == {
        "action": "confirm",
        "id": 42,
        "date": "2026-07-22",
        "amount": 25.0,
        "description": "Stipendio arrivato"
    }

    # Remove transaction
    assert tool.parse_cli_args("remove 42") == {"action": "remove", "id": 42}

    # Last transactions
    assert tool.parse_cli_args("last 5 expense") == {"action": "last", "limit": 5, "type": "expense"}

    # Add category
    assert tool.parse_cli_args("add-category expense Viaggi") == {
        "action": "add-category",
        "type": "expense",
        "category": "Viaggi"
    }

    # Update portfolio
    parsed_portfolio = tool.parse_cli_args("update-portfolio moneyfarm 15000.50 Quota trimestrale")
    assert parsed_portfolio == {
        "action": "update-portfolio",
        "platform": "moneyfarm",
        "value": 15000.5,
        "description": "Quota trimestrale"
    }


# ---------------------------------------------------------------------------
# 4. Verifica Loader & Dispatcher Integration
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_loader_registers_basetool_instances():
    """Verify that load_all_tools discovers BaseTool subclasses and registers tool_instance."""
    dispatcher = ToolDispatcher()
    await load_all_tools(dispatcher)

    # Verify web_search
    ws_cfg = dispatcher.get_tool_config("web_search")
    assert ws_cfg is not None
    assert ws_cfg.tool_instance is not None
    assert isinstance(ws_cfg.tool_instance, BaseTool)
    assert isinstance(ws_cfg.tool_instance, WebSearchTool)

    # Verify finanza
    ft_cfg = dispatcher.get_tool_config("finanza")
    assert ft_cfg is not None
    assert ft_cfg.tool_instance is not None
    assert isinstance(ft_cfg.tool_instance, BaseTool)
    assert isinstance(ft_cfg.tool_instance, FinanzaTool)

    # Verify finance_tracker alias
    alias_cfg = dispatcher.get_tool_config("finance_tracker")
    assert alias_cfg is not None
    assert alias_cfg is ft_cfg
    assert isinstance(alias_cfg.tool_instance, FinanceTrackerTool)


@pytest.mark.asyncio
async def test_loader_wrapper_normalizes_inputs():
    """Verify that the tool wrapper created by loader normalizes strings and lists to dicts."""
    dispatcher = ToolDispatcher()
    await load_all_tools(dispatcher)

    ws_cfg = dispatcher.get_tool_config("web_search")
    assert ws_cfg is not None

    # Mock execute on tool_instance to verify dict reaches execute()
    executed_args = []
    async def mock_execute(args, agent_name):
        executed_args.append((args, agent_name))
        return "mocked result"

    with patch.object(ws_cfg.tool_instance, "execute", side_effect=mock_execute):
        # Call with dict
        res1 = await ws_cfg.func({"query": "python"}, "Agent1")
        assert res1 == "mocked result"
        assert executed_args[-1] == ({"query": "python"}, "Agent1")

        # Call with string
        res2 = await ws_cfg.func("meteo milano", "Agent2")
        assert res2 == "mocked result"
        assert executed_args[-1] == ({"query": "meteo milano"}, "Agent2")

        # Call with list
        res3 = await ws_cfg.func(["meteo", "napoli"], "Agent3")
        assert res3 == "mocked result"
        assert executed_args[-1] == ({"query": "meteo napoli"}, "Agent3")


@pytest.mark.asyncio
async def test_dispatcher_schema_generation():
    """Verify that dispatcher generates OpenAI function calling schemas correctly."""
    dispatcher = ToolDispatcher()
    await load_all_tools(dispatcher)

    # RiccBot typically has finanza in config
    schemas = dispatcher.get_tools_schema("RiccBot")
    names = [s["function"]["name"] for s in schemas]
    assert "finanza" in names

    ft_schema = next(s for s in schemas if s["function"]["name"] == "finanza")
    assert ft_schema["type"] == "function"
    assert "parameters" in ft_schema["function"]
    assert ft_schema["function"]["parameters"]["type"] == "object"


# ---------------------------------------------------------------------------
# 5. Verifica Invocazione Diretta CLI in CommandRouter
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_direct_tool_execution_in_commands():
    """Verify that CommandRouter._execute_direct_tool passes parsed dict to tool."""
    from core.engine.commands import CommandRouter

    mock_engine = MagicMock()
    mock_engine.current_agent = "RiccBot"
    mock_engine.config.get_dict.return_value = {"finanza": {}}
    mock_engine._append_session = AsyncMock()
    mock_engine._print = MagicMock()
    mock_engine._print_markdown = MagicMock()

    dispatcher = ToolDispatcher()
    await load_all_tools(dispatcher)

    router = CommandRouter(mock_engine)

    # Mock tool_instance.execute
    ft_cfg = dispatcher.get_tool_config("finanza")
    assert ft_cfg is not None

    received_args = []
    async def mock_ft_exec(args, agent_name):
        received_args.append((args, agent_name))
        return "Saldo simulato: 1000€"

    with patch.object(ft_cfg.tool_instance, "execute", side_effect=mock_ft_exec):
        handled = await router._execute_direct_tool("finanza", "balance", dispatcher)
        assert handled is True
        assert len(received_args) == 1
        args_dict, agent = received_args[0]
        assert args_dict == {"action": "balance"}
        assert agent == "RiccBot"


def test_base_tool_get_primary_parameter_and_reflex_criteria():
    """Verify get_primary_parameter and get_reflex_criteria implementations."""
    # 1. Dummy tool with single property
    dummy = DummyTool()
    assert dummy.get_primary_parameter() == "msg"
    assert dummy.get_reflex_criteria() == dummy.description

    # 2. Tool with explicit command property
    class CommandExplicitTool(BaseTool):
        description = "Runs shell command."
        parameters = {
            "type": "object",
            "properties": {"other": {"type": "string"}, "command": {"type": "string"}},
            "required": ["other"]
        }
        async def execute(self, args: Dict[str, Any], agent_name: str) -> str:
            return ""

    c_tool = CommandExplicitTool()
    assert c_tool.get_primary_parameter() == "command"
    assert c_tool.get_reflex_criteria() == "Runs shell command."

    # 3. Tool with multiple properties and required list
    class MultiPropTool(BaseTool):
        parameters = {
            "type": "object",
            "properties": {"foo": {"type": "string"}, "bar": {"type": "string"}},
            "required": ["bar", "foo"]
        }
        async def execute(self, args: Dict[str, Any], agent_name: str) -> str:
            return ""

    m_tool = MultiPropTool()
    assert m_tool.get_primary_parameter() == "bar"

    # 4. Tool with no properties or required
    class EmptyPropTool(BaseTool):
        parameters = {"type": "object", "properties": {}}
        async def execute(self, args: Dict[str, Any], agent_name: str) -> str:
            return ""

    e_tool = EmptyPropTool()
    assert e_tool.get_primary_parameter() is None


@pytest.mark.asyncio
async def test_system_tools_discovery_and_class_aliases():
    """Verify tool_loader discovers both core/system_tools and tools/ and resolves class-defined aliases."""
    dispatcher = ToolDispatcher()
    await load_all_tools(dispatcher)

    # Check 9 system tools
    system_tools = [
        "delega", "routine", "timer", "heartbeat", "cerca_memoria",
        "summarize_session", "read_file", "write_file", "list_directory"
    ]
    for st in system_tools:
        cfg = dispatcher.get_tool_config(st)
        assert cfg is not None, f"System tool {st} not found in registry"
        assert cfg.tool_instance is not None

    # Check remaining standard tools in tools/
    standard_tools = ["finanza", "web_search", "fetch_web_page", "chiedi_oracolo"]
    for ut in standard_tools:
        cfg = dispatcher.get_tool_config(ut)
        assert cfg is not None, f"Standard tool {ut} not found in registry"

    # Check class-defined aliases
    assert dispatcher.command_aliases.get("search") == "web_search"
    assert dispatcher.command_aliases.get("duckduckgo") == "web_search"
    assert dispatcher.command_aliases.get("cerca_web") == "web_search"
    assert dispatcher.command_aliases.get("read_web_page") == "fetch_web_page"
    assert dispatcher.command_aliases.get("web_fetch") == "fetch_web_page"
    assert dispatcher.command_aliases.get("summarize") == "summarize_session"
    assert dispatcher.command_aliases.get("finance_tracker") == "finanza"
    assert dispatcher.command_aliases.get("recall") == "cerca_memoria"
    assert dispatcher.command_aliases.get("memory_search") == "cerca_memoria"
    assert dispatcher.command_aliases.get("ls") == "list_directory"
    assert dispatcher.command_aliases.get("dir") == "list_directory"
