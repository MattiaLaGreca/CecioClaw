"""Unit tests for BaseTool abstract class, ToolDispatcher, ToolLoader, and system tools."""

import asyncio
from typing import Any, Dict, Union
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from core.dispatcher.base_tool import BaseTool, ToolResult
from core.dispatcher.dispatcher import ToolDispatcher
from core.dispatcher.tool_config import ToolConfig
from core.dispatcher.tool_loader import load_all_tools
from core.engine.executor import EngineExecutor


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

    async def execute(self, args: Dict[str, Any], agent_name: str = "default", execution_context: Any = None) -> str:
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
# 3. Verifica parse_cli_args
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
        async def execute(self, args: Dict[str, Any], agent_name: str = "default", execution_context: Any = None) -> str:
            return ""

    cmd_tool = CommandTool()
    assert cmd_tool.parse_cli_args("exec test") == {"command": "exec test"}
    assert cmd_tool.parse_cli_args(["exec", "test"]) == {"command": "exec test"}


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
        async def execute(self, args: Dict[str, Any], agent_name: str = "default", execution_context: Any = None) -> str:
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
        async def execute(self, args: Dict[str, Any], agent_name: str = "default", execution_context: Any = None) -> str:
            return ""

    m_tool = MultiPropTool()
    assert m_tool.get_primary_parameter() == "bar"

    # 4. Tool with no properties or required
    class EmptyPropTool(BaseTool):
        parameters = {"type": "object", "properties": {}}
        async def execute(self, args: Dict[str, Any], agent_name: str = "default", execution_context: Any = None) -> str:
            return ""

    e_tool = EmptyPropTool()
    assert e_tool.get_primary_parameter() is None


# ---------------------------------------------------------------------------
# 4. Verifica Loader & Dispatcher Integration
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_loader_registers_basetool_instances():
    """Verify that load_all_tools discovers BaseTool subclasses and registers tool_instance."""
    dispatcher = ToolDispatcher()
    await load_all_tools(dispatcher)

    # Verify leggi_file
    rf_cfg = dispatcher.get_tool_config("leggi_file")
    assert rf_cfg is not None
    assert rf_cfg.tool_instance is not None
    assert isinstance(rf_cfg.tool_instance, BaseTool)

    # Verify scrivi_file
    wf_cfg = dispatcher.get_tool_config("scrivi_file")
    assert wf_cfg is not None
    assert wf_cfg.tool_instance is not None
    assert isinstance(wf_cfg.tool_instance, BaseTool)


@pytest.mark.asyncio
async def test_loader_wrapper_normalizes_inputs():
    """Verify that the tool wrapper created by loader normalizes strings and lists to dicts."""
    dispatcher = ToolDispatcher()
    await load_all_tools(dispatcher)

    rf_cfg = dispatcher.get_tool_config("leggi_file")
    assert rf_cfg is not None

    executed_args = []
    async def mock_execute(args, agent_name="default", execution_context=None):
        executed_args.append((args, agent_name))
        return "mocked result"

    with patch.object(rf_cfg.tool_instance, "execute", side_effect=mock_execute):
        # Call with dict
        res1 = await rf_cfg.func({"path": "notes.md"}, "Agent1")
        assert res1 == "mocked result"
        assert executed_args[-1][0]["path"] == "notes.md"
        assert executed_args[-1][1] == "Agent1"

        # Call with string
        res2 = await rf_cfg.func("notes.md", "Agent2")
        assert res2 == "mocked result"
        assert executed_args[-1][0]["path"] == "notes.md"
        assert executed_args[-1][1] == "Agent2"


@pytest.mark.asyncio
async def test_dispatcher_schema_generation():
    """Verify that dispatcher generates OpenAI function calling schemas correctly."""
    mock_store = MagicMock()
    mock_store.get_dict.return_value = {"leggi_file": {}, "scrivi_file": {}}
    dispatcher = ToolDispatcher(config=mock_store)
    await load_all_tools(dispatcher)

    schemas = dispatcher.get_tools_schema("TestAgent")
    names = [s["function"]["name"] for s in schemas]
    assert "leggi_file" in names

    rf_schema = next(s for s in schemas if s["function"]["name"] == "leggi_file")
    assert rf_schema["type"] == "function"
    assert "parameters" in rf_schema["function"]
    assert rf_schema["function"]["parameters"]["type"] == "object"


# ---------------------------------------------------------------------------
# 5. Verifica Invocazione Diretta CLI in CommandRouter
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_direct_tool_execution_in_commands():
    """Verify that CommandRouter._execute_direct_tool passes parsed dict to tool."""
    from core.engine.commands import CommandRouter

    mock_engine = MagicMock()
    mock_engine.current_agent = "TestAgent"
    mock_engine.config.get_dict.return_value = {"leggi_file": {}}
    mock_engine._append_session = AsyncMock()
    mock_engine._print = MagicMock()
    mock_engine._print_markdown = MagicMock()

    dispatcher = ToolDispatcher()
    await load_all_tools(dispatcher)

    router = CommandRouter(mock_engine)

    rf_cfg = dispatcher.get_tool_config("leggi_file")
    assert rf_cfg is not None

    received_args = []
    async def mock_rf_exec(args, agent_name="default", execution_context=None):
        received_args.append((args, agent_name))
        return "File content"

    with patch.object(rf_cfg.tool_instance, "execute", side_effect=mock_rf_exec):
        handled = await router._execute_direct_tool("leggi_file", "notes.md", dispatcher)
        assert handled is True
        assert len(received_args) == 1
        args_dict, agent = received_args[0]
        assert args_dict["path"] == "notes.md"
        assert agent == "TestAgent"


@pytest.mark.asyncio
async def test_system_tools_discovery_and_class_aliases():
    """Verify tool_loader discovers core/system_tools and resolves class-defined aliases."""
    dispatcher = ToolDispatcher()
    await load_all_tools(dispatcher)

    # Check 8 system tools
    system_tools = [
        "delega", "automazione", "promemoria", "battito", "cerca_memoria",
        "leggi_file", "scrivi_file", "esplora_cartella"
    ]
    for st in system_tools:
        cfg = dispatcher.get_tool_config(st)
        assert cfg is not None, f"System tool {st} not found in registry"
        assert cfg.tool_instance is not None

    # Check class-defined aliases
    assert dispatcher.command_aliases.get("recall") == "cerca_memoria"
    assert dispatcher.command_aliases.get("memory_search") == "cerca_memoria"
    assert dispatcher.command_aliases.get("ls") == "esplora_cartella"
    assert dispatcher.command_aliases.get("dir") == "esplora_cartella"
    assert dispatcher.command_aliases.get("sveglia") == "promemoria"
    assert dispatcher.command_aliases.get("pianifica") == "automazione"
    assert dispatcher.command_aliases.get("hb") == "battito"


# ---------------------------------------------------------------------------
# 6. Consolidated Tests from Audit & Hardening Suites
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_all_system_tools_basetool_contracts():
    """Verify all 8 system tools fulfill the BaseTool contract."""
    dispatcher = ToolDispatcher()
    await dispatcher.load_tools()

    expected_system_primaries = {
        "leggi_file": "path",
        "scrivi_file": "path",
        "esplora_cartella": "path",
        "cerca_memoria": "query",
        "promemoria": "quando",
        "automazione": "id",
        "battito": "azione",
        "delega": "agente",
    }

    for name, expected_primary in expected_system_primaries.items():
        assert name in dispatcher.tools_registry, f"System tool '{name}' not found in registry"
        cfg = dispatcher.get_tool_config(name)
        assert cfg.tool_instance is not None
        assert isinstance(cfg.tool_instance, BaseTool)
        assert cfg.tool_instance.get_primary_parameter() == expected_primary
        assert len(cfg.tool_instance.get_reflex_criteria()) > 20

    # Verify system tools implementation classes
    import core.system_tools.leggi_file.tool as sys_rf
    import core.system_tools.scrivi_file.tool as sys_wf
    import core.system_tools.esplora_cartella.tool as sys_ls
    import core.system_tools.cerca_memoria.tool as sys_cm

    assert issubclass(sys_rf.LeggiFileTool, BaseTool)
    assert issubclass(sys_wf.ScriviFileTool, BaseTool)
    assert issubclass(sys_ls.EsploraCartellaTool, BaseTool)
    assert issubclass(sys_cm.CercaMemoriaTool, BaseTool)


def test_all_8_system_tools_import_contracts():
    """Verify all 8 system tools are importable from core.system_tools.<name>.tool with full compatibility."""
    tool_modules = [
        ("cerca_memoria", "CercaMemoriaTool"),
        ("delega", "DelegaTool"),
        ("battito", "BattitoTool"),
        ("esplora_cartella", "EsploraCartellaTool"),
        ("leggi_file", "LeggiFileTool"),
        ("automazione", "AutomazioneTool"),
        ("promemoria", "PromemoriaTool"),
        ("scrivi_file", "ScriviFileTool"),
    ]

    for mod_name, class_name in tool_modules:
        core_mod = __import__(f"core.system_tools.{mod_name}.tool", fromlist=[class_name])
        tool_cls = getattr(core_mod, class_name)
        assert issubclass(tool_cls, BaseTool)
        inst = tool_cls()
        assert isinstance(inst, BaseTool)


def test_all_8_system_tools_primary_parameters():
    """Verify get_primary_parameter() contract across all 8 system tools."""
    from core.system_tools.cerca_memoria.tool import CercaMemoriaTool
    from core.system_tools.delega.tool import DelegaTool
    from core.system_tools.battito.tool import BattitoTool
    from core.system_tools.esplora_cartella.tool import EsploraCartellaTool
    from core.system_tools.leggi_file.tool import LeggiFileTool
    from core.system_tools.automazione.tool import AutomazioneTool
    from core.system_tools.promemoria.tool import PromemoriaTool
    from core.system_tools.scrivi_file.tool import ScriviFileTool

    expected_params = {
        "cerca_memoria": "query",
        "delega": "agente",
        "battito": "azione",
        "esplora_cartella": "path",
        "leggi_file": "path",
        "automazione": "id",
        "promemoria": "quando",
        "scrivi_file": "path",
    }

    instances = [
        CercaMemoriaTool(), DelegaTool(), BattitoTool(),
        EsploraCartellaTool(), LeggiFileTool(), AutomazioneTool(),
        PromemoriaTool(), ScriviFileTool()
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
    await load_all_tools(dispatcher)

    assert len(dispatcher.tools_registry) > 0

    for tool_name in ["leggi_file", "scrivi_file", "esplora_cartella", "cerca_memoria", "promemoria", "automazione", "battito", "delega"]:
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
    mock_engine.current_agent = "TestAgent"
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

    async def mock_tool_func(args, agent_name="default", execution_context=None):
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

    async def mock_tool_func(args, agent_name="default", execution_context=None):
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
async def test_dispatcher_dynamic_loading_all_8_system_tools():
    """Verify tool_loader dynamically loads all 8 system tools."""
    d = ToolDispatcher()
    await d.load_tools()

    expected_tools = [
        "cerca_memoria", "delega", "battito",
        "esplora_cartella", "leggi_file", "automazione",
        "promemoria", "scrivi_file"
    ]
    for tool_name in expected_tools:
        assert tool_name in d.tools_registry, f"Tool '{tool_name}' missing from tools_registry"
    assert len(d.tools_registry) >= 8
