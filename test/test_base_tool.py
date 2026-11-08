"""Unit tests for BaseTool abstract class, ToolDispatcher, ToolLoader, and standardized tools."""

import pytest
import asyncio
from typing import Dict, Any, Union
from unittest.mock import MagicMock, AsyncMock, patch

from core.dispatcher.base_tool import BaseTool, ToolResult
from core.dispatcher.tool_config import ToolConfig
from core.dispatcher.dispatcher import ToolDispatcher
from core.dispatcher.tool_loader import load_all_tools
from core.engine.executor import EngineExecutor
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


# ---------------------------------------------------------------------------
# 6. Consolidated Tests from Audit & Hardening Suites
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_all_system_and_external_tools_basetool_contracts():
    """Verify all 9 system tools and 4 external tools fulfill the BaseTool contract."""
    dispatcher = ToolDispatcher()
    await dispatcher.load_tools()

    expected_system_primaries = {
        "read_file": "path",
        "write_file": "path",
        "list_directory": "path",
        "cerca_memoria": "query",
        "summarize_session": "session_id",
        "timer": "quando",
        "routine": "id",
        "heartbeat": "azione",
        "delega": "agente",
    }

    for name, expected_primary in expected_system_primaries.items():
        assert name in dispatcher.tools_registry, f"System tool '{name}' not found in registry"
        cfg = dispatcher.get_tool_config(name)
        assert cfg.tool_instance is not None
        assert isinstance(cfg.tool_instance, BaseTool)
        assert cfg.tool_instance.get_primary_parameter() == expected_primary
        assert len(cfg.tool_instance.get_reflex_criteria()) > 20

    # Verify system tools implementation
    import core.system_tools.read_file.tool as sys_rf
    import core.system_tools.write_file.tool as sys_wf
    import core.system_tools.list_directory.tool as sys_ls
    import core.system_tools.cerca_memoria.tool as sys_cm

    assert issubclass(sys_rf.ReadFileTool, BaseTool)
    assert issubclass(sys_wf.WriteFileTool, BaseTool)
    assert issubclass(sys_ls.ListDirectoryTool, BaseTool)
    assert issubclass(sys_cm.CercaMemoriaTool, BaseTool)


def test_all_9_system_tools_backward_compatible_import_stubs():
    """Verify all 9 system tools are importable from core.system_tools.<name>.tool with full compatibility."""
    tool_modules = [
        ("cerca_memoria", "CercaMemoriaTool"),
        ("delega", "DelegaTool"),
        ("heartbeat", "HeartbeatTool"),
        ("list_directory", "ListDirectoryTool"),
        ("read_file", "ReadFileTool"),
        ("routine", "RoutineTool"),
        ("summarize_session", "SummarizeSessionTool"),
        ("timer", "TimerTool"),
        ("write_file", "WriteFileTool"),
    ]

    for mod_name, class_name in tool_modules:
        core_mod = __import__(f"core.system_tools.{mod_name}.tool", fromlist=[class_name])
        tool_cls = getattr(core_mod, class_name)
        assert issubclass(tool_cls, BaseTool)
        inst = tool_cls()
        assert isinstance(inst, BaseTool)


def test_all_9_system_tools_primary_parameters():
    """Verify get_primary_parameter() contract across all 9 system tools."""
    from core.system_tools.cerca_memoria.tool import CercaMemoriaTool
    from core.system_tools.delega.tool import DelegaTool
    from core.system_tools.heartbeat.tool import HeartbeatTool
    from core.system_tools.list_directory.tool import ListDirectoryTool
    from core.system_tools.read_file.tool import ReadFileTool
    from core.system_tools.routine.tool import RoutineTool
    from core.system_tools.summarize_session.tool import SummarizeSessionTool
    from core.system_tools.timer.tool import TimerTool
    from core.system_tools.write_file.tool import WriteFileTool

    expected_params = {
        "cerca_memoria": "query",
        "delega": "agente",
        "heartbeat": "azione",
        "list_directory": "path",
        "read_file": "path",
        "routine": "id",
        "summarize_session": "session_id",
        "timer": "quando",
        "write_file": "path",
    }

    instances = [
        CercaMemoriaTool(), DelegaTool(), HeartbeatTool(),
        ListDirectoryTool(), ReadFileTool(), RoutineTool(),
        SummarizeSessionTool(), TimerTool(), WriteFileTool()
    ]

    for tool in instances:
        expected = expected_params[tool.name]
        assert tool.get_primary_parameter() == expected, (
            f"Tool {tool.name} returned {tool.get_primary_parameter()!r}, expected {expected!r}"
        )


@pytest.mark.asyncio
async def test_tool_loader_no_duplicates_and_system_tools_precedence():
    """Verify tool_loader discovers tools without duplicate registrations and system_tools take precedence."""
    dispatcher = ToolDispatcher()
    await dispatcher.load_tools()

    assert len(dispatcher.tools_registry) > 0

    for tool_name in ["read_file", "write_file", "list_directory", "cerca_memoria", "timer", "routine", "heartbeat", "delega", "summarize_session"]:
        assert tool_name in dispatcher.tools_registry
        t_conf = dispatcher.tools_registry[tool_name]
        assert t_conf.is_native is True
        mod_name = type(t_conf.tool_instance).__module__
        assert "core.system_tools" in mod_name, f"Expected core.system_tools in {mod_name}"


def test_tool_result_contains_and_equality():
    """Verify ToolResult supports 'in', '==', and string attribute delegations."""
    res_ok = ToolResult(success=True, output="Operazione completata con successo", error=None)
    res_fail = ToolResult(success=False, output="Errore irreversibile nel caricamento", error="Errore 500")

    assert "completata" in res_ok
    assert "irreversibile" in res_fail
    assert "inesistente" not in res_ok

    assert res_ok == "Operazione completata con successo"
    assert res_fail == "Errore irreversibile nel caricamento"
    assert res_ok == ToolResult(success=True, output="Operazione completata con successo", error=None)

    assert res_ok.startswith("Operazione")
    assert res_ok.lower().endswith("successo")
    assert len(res_ok.splitlines()) == 1


def test_executor_string_false_negative_fix():
    """Verify Executor does not mark as failure outputs mentioning 'nessun errore' or '0 errori'."""
    assert EngineExecutor._evaluate_legacy_tool_success("Esecuzione terminata con successo: nessun errore riscontrato.") is True
    assert EngineExecutor._evaluate_legacy_tool_success("Test passati: 42, 0 errori.") is True
    assert EngineExecutor._evaluate_legacy_tool_success("Operazione completata senza errore.") is True
    assert EngineExecutor._evaluate_legacy_tool_success("0 error found in processing.") is True

    assert EngineExecutor._evaluate_legacy_tool_success("Errore: impossibile trovare il file specificato.") is False
    assert EngineExecutor._evaluate_legacy_tool_success("❌ Command failed.") is False


def test_tool_result_dataclass():
    """Verify ToolResult dataclass fields and string conversion."""
    res_ok = ToolResult(success=True, output="Operazione riuscita con successo")
    assert res_ok.success is True
    assert str(res_ok) == "Operazione riuscita con successo"
    assert res_ok.error is None
    assert res_ok.data is None

    res_err = ToolResult(
        success=False,
        output="Fallimento critico",
        error="Dettaglio errore interno",
        data={"code": 500}
    )
    assert res_err.success is False
    assert str(res_err) == "Fallimento critico"
    assert res_err.error == "Dettaglio errore interno"
    assert res_err.data == {"code": 500}


def _create_mock_engine_for_executor():
    mock_engine = MagicMock()
    mock_engine.current_agent = "RiccBot"
    mock_engine.session_id = "test_sess"
    mock_engine.context_max_tokens = 4000
    mock_engine.context_window = []
    mock_engine._append_session = AsyncMock()
    mock_engine._print_markdown = MagicMock()
    mock_engine._print = MagicMock()
    mock_engine._check_context_saturation = AsyncMock()
    mock_engine.agent_config = {"streaming": False}
    mock_engine.model_config = {}
    mock_engine.config.get_default.return_value = 25
    mock_engine.config.get_dict.return_value = {"test_tool": {}}

    mock_builder = MagicMock()
    mock_builder.build_system_prompt = AsyncMock(return_value="System Prompt")
    mock_engine._context_builder = mock_builder

    mock_llm = MagicMock()
    mock_llm.call_lmstudio = AsyncMock()
    mock_llm.call_api = AsyncMock()
    mock_engine._llm_client = mock_llm
    return mock_engine


@pytest.mark.asyncio
async def test_executor_tool_result_failure_without_colon():
    """Verify executor handles ToolResult(success=False) even without colon 'errore:'."""
    mock_engine = _create_mock_engine_for_executor()

    async def mock_tool_func(args, agent_name="default"):
        return ToolResult(
            success=False,
            output="Execution failed because file is missing",
            error="FileNotFound"
        )

    mock_dispatcher = MagicMock()
    tool_cfg = MagicMock()
    tool_cfg.name = "test_tool"
    tool_cfg.func = mock_tool_func
    tool_cfg.default_settings = {"keep_to_context": "on_failure", "show_output_chars": -1}
    mock_dispatcher.get_tool_config.return_value = tool_cfg

    executor = EngineExecutor(mock_engine)

    tool_calls = [{
        "id": "call_fail_01",
        "name": "test_tool",
        "arguments": {}
    }]

    mock_engine._llm_client.call_lmstudio = AsyncMock(side_effect=[
        ("", tool_calls, ""),
        ("Final answer after tool", [], "")
    ])

    await executor.process_input("Trigger tool", mock_dispatcher, MagicMock())

    tool_msgs = [m for m in mock_engine.context_window if m.get("role") == "tool"]
    assert len(tool_msgs) == 1
    assert "Execution failed because file is missing" in tool_msgs[0]["content"]


@pytest.mark.asyncio
async def test_executor_tool_result_success_with_colon():
    """Verify executor handles ToolResult(success=True) even if output contains a colon."""
    mock_engine = _create_mock_engine_for_executor()

    async def mock_tool_func(args, agent_name="default"):
        return ToolResult(
            success=True,
            output="Status: Completed successfully without errors: 100% done"
        )

    mock_dispatcher = MagicMock()
    tool_cfg = MagicMock()
    tool_cfg.name = "test_tool"
    tool_cfg.func = mock_tool_func
    tool_cfg.default_settings = {"keep_to_context": "on_failure", "show_output_chars": -1}
    mock_dispatcher.get_tool_config.return_value = tool_cfg

    executor = EngineExecutor(mock_engine)

    tool_calls = [{
        "id": "call_succ_01",
        "name": "test_tool",
        "arguments": {}
    }]

    mock_engine._llm_client.call_lmstudio = AsyncMock(side_effect=[
        ("", tool_calls, ""),
        ("Final answer", [], "")
    ])

    await executor.process_input("Trigger tool", mock_dispatcher, MagicMock())

    tool_msgs = [m for m in mock_engine.context_window if m.get("role") == "tool"]
    assert len(tool_msgs) == 1
    assert "Output omitted to save context" in tool_msgs[0]["content"]
    assert "Action completed successfully" in tool_msgs[0]["content"]
    assert "Status: Completed successfully" not in tool_msgs[0]["content"]


@pytest.mark.asyncio
async def test_dispatcher_dynamic_loading_all_12_tools_including_finanza():
    """Verify tool_loader dynamically loads all 12 tools without circular import errors."""
    d = ToolDispatcher()
    await d.load_tools()

    expected_tools = [
        "cerca_memoria", "delega", "fetch_web_page", "finanza", "heartbeat",
        "list_directory", "read_file", "routine", "summarize_session",
        "timer", "web_search", "write_file"
    ]
    for tool_name in expected_tools:
        assert tool_name in d.tools_registry, f"Tool '{tool_name}' missing from tools_registry"
    assert len(d.tools_registry) >= 12

