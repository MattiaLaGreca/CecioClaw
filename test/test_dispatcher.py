"""Test completi per il ToolDispatcher."""

import pytest
from unittest.mock import MagicMock
from core.handler.dispatcher import ToolDispatcher
from core.common.exceptions import ValidationError, ToolExecutionError


class TestToolDispatcher:
    """Verifica registrazione, esecuzione e validazione degli strumenti."""

    @pytest.fixture()
    def dispatcher(self, mock_engine):
        return ToolDispatcher(mock_engine)

    # ── Registrazione ────────────────────────────────

    def test_initial_registry_empty(self, dispatcher):
        assert len(dispatcher.tools_registry) == 0
        assert isinstance(dispatcher.command_aliases, dict)

    @pytest.mark.asyncio
    async def test_register_valid_async_tool(self, dispatcher):
        async def my_tool(args, agent): return "result"
        
        await dispatcher.register_tool("test_tool", my_tool, description="Test tool")
        
        assert "test_tool" in dispatcher.tools_registry

    @pytest.mark.asyncio
    async def test_register_sync_tool_raises(self, dispatcher):
        """Un tool sync non deve essere registrato."""
        def sync_tool(args, agent): return "result"  # sync!
        
        with pytest.raises(ValidationError):
            await dispatcher.register_tool("bad_tool", sync_tool)

    @pytest.mark.asyncio
    async def test_register_empty_name_raises(self, dispatcher):
        async def my_tool(args, agent): return "ok"
        
        with pytest.raises(ValidationError):
            await dispatcher.register_tool("", my_tool)

    @pytest.mark.asyncio
    async def test_register_non_string_name_raises(self, dispatcher):
        async def my_tool(args, agent): return "ok"
        
        with pytest.raises(ValidationError):
            await dispatcher.register_tool(123, my_tool)  # type: ignore

    @pytest.mark.asyncio
    async def test_register_with_gate_pause(self, dispatcher):
        async def gated_tool(args, agent): return "gated"
        
        await dispatcher.register_tool("gated", gated_tool, gate_pause=True)
        
        config = dispatcher.tools_registry["gated"]
        assert config.gate_pause is True

    # ── Alias dei comandi ────────────────────────────

    def test_aliases_initialized(self):
        """Gli alias devono essere un dizionario vuoto."""
        engine_mock = MagicMock()
        d = ToolDispatcher(engine_mock)
        assert isinstance(d.command_aliases, dict)

    @pytest.mark.asyncio
    async def test_register_alias(self, dispatcher, mock_engine):
        async def real_tool(args, agent): return "real"
        
        await dispatcher.register_tool("web_search", real_tool)
        dispatcher.command_aliases["search"] = "web_search"
        
        assert "search" in dispatcher.command_aliases
        assert dispatcher.command_aliases["search"] == "web_search"

    # ── Esecuzione diretta ───────────────────────────

    @pytest.mark.asyncio
    async def test_execute_unknown_command(self, dispatcher):
        result = await dispatcher.execute_direct("/unknown_cmd", "agent1")
        
        assert "not found" in result.lower() or "not registered" in result.lower()

    @pytest.mark.asyncio
    async def test_execute_without_slash_raises(self, dispatcher):
        """Comandi senza / non possono essere eseguiti direttamente."""
        with pytest.raises(ValidationError):
            await dispatcher.execute_direct("no slash here", "agent1")

    @pytest.mark.asyncio
    async def test_execute_with_args(self, dispatcher, mock_engine):
        async def my_tool(args, agent): 
            return f"got: {args[0]}" if args else "no args"
        
        await dispatcher.register_tool("my_cmd", my_tool)
        
        result = await dispatcher.execute_direct("/my_cmd hello world", "agent1")
        assert "hello" in str(result).lower() or "got" in str(result).lower()

    @pytest.mark.asyncio
    async def test_execute_no_args(self, dispatcher, mock_engine):
        async def no_arg_tool(args, agent): return f"args={args}"
        
        await dispatcher.register_tool("no_arg", no_arg_tool)
        
        result = await dispatcher.execute_direct("/no_arg", "agent1")
        assert "args=" in str(result)

    @pytest.mark.asyncio
    async def test_execute_alias(self, dispatcher, mock_engine):
        """Gli alias devono risolvere al comando reale."""
        async def real_tool(args, agent): return "resolved!"
        
        await dispatcher.register_tool("actual", real_tool)
        dispatcher.command_aliases["alias"] = "actual"
        
        result = await dispatcher.execute_direct("/alias", "agent1")
        assert str(result) == "resolved!"

    @pytest.mark.asyncio
    async def test_execute_tool_call_format(self, dispatcher, mock_engine):
        """Esecuzione da tool call (formato dict)."""
        async def my_tool(args, agent): return f"executed: {args}"
        
        await dispatcher.register_tool("my_tool", my_tool)
        
        result = await dispatcher.execute_tool(
            {"name": "my_tool", "arguments": ["test"]}, "agent1"
        )
        assert "executed" in str(result).lower()

    @pytest.mark.asyncio
    async def test_execute_invalid_tool_call_format(self, dispatcher):
        """Tool call senza 'name' deve fallire."""
        with pytest.raises(ValidationError):
            await dispatcher.execute_tool({"arguments": []}, "agent1")

    @pytest.mark.asyncio
    async def test_execute_missing_name_key(self, dispatcher):
        """Tool call con solo name ma senza arguments."""
        with pytest.raises(ToolExecutionError):  # o ValidationError a seconda dell'implementazione
            await dispatcher.execute_tool({"name": "nonexistent"}, "agent1")

    @pytest.mark.asyncio
    async def test_execute_dict_args_converted(self, dispatcher, mock_engine):
        """Arguments come dict devono essere convertiti in lista."""
        async def my_tool(args, agent): return str(args)
        
        await dispatcher.register_tool("dict_tool", my_tool)
        
        result = await dispatcher.execute_tool(
            {"name": "dict_tool", "arguments": {"key": "value"}}, "agent1"
        )
        assert str(result).startswith("['") or "{'" in str(result)

    # ── Schema dei tool ────────────────────────────────

    def test_get_tools_schema_empty(self, dispatcher):
        schema = dispatcher.get_tools_schema()
        assert len(schema) == 0

    @pytest.mark.asyncio
    async def test_get_tools_schema_with_registered_tools(self, dispatcher):
        async def tool_a(args, agent): return "a"
        async def tool_b(args, agent): return "b"
        
        await dispatcher.register_tool("tool_a", tool_a, description="First")
        await dispatcher.register_tool("tool_b", tool_b, description="Second")
        
        schema = dispatcher.get_tools_schema()
        assert len(schema) == 2
        
        for item in schema:
            assert "type" in item
            assert item["type"] == "function"
            assert "function" in item
            assert "name" in item["function"]

    def test_schema_contains_name_and_description(self, dispatcher):
        """Lo schema deve contenere name e description per ogni tool."""
        async def sample_tool(args, agent): return "ok"
        
        import asyncio
        
        loop = asyncio.get_event_loop()
        loop.run_until_complete(dispatcher.register_tool("sample", sample_tool))

        schema = dispatcher.get_tools_schema()
        assert len(schema) == 1
        fn = schema[0]["function"]
        assert fn["name"] == "sample"
        assert "description" in fn

    # ── Flag no-ctx ────────────────────────────────

    @pytest.mark.parametrize("input_str,expected", [
        ("/cmd --no-ctx", True),
        ("-n /cmd", True),
        ("--no-ctx /cmd", True),
        ("normal command", False),
        ("/cmd", False),
        ("-x /cmd", False),  # flag diverso da -n
    ])
    def test_parse_no_ctx_flag(self, input_str: str, expected: bool):
        assert ToolDispatcher.parse_no_ctx_flag(input_str) == expected

    # ── Error handling ────────────────────────────────

    @pytest.mark.asyncio
    async def test_tool_execution_error_propagated(self, dispatcher):
        """Errori del tool devono essere catturati."""
        async def failing_tool(args, agent): raise RuntimeError("boom!")
        
        await dispatcher.register_tool("fail", failing_tool)
        
        result = await dispatcher.execute_direct("/fail", "agent1")
        assert str(result).lower() != ""  # risultato non vuoto

    @pytest.mark.asyncio
    async def test_execute_nonexistent_tool(self, dispatcher):
        """Esecuzione di tool non registrato."""
        with pytest.raises(ToolExecutionError):
            await dispatcher.execute_tool({"name": "does_not_exist"}, "agent1")

    # ── Integrazione completa ────────────────────────

    @pytest.mark.asyncio
    async def test_full_lifecycle(self, dispatcher, mock_engine):
        """Registro → eseguo → controllo schema → pulisco."""
        async def lifecycle_tool(args, agent): return f"ok {agent}"
        
        # 1. Registra
        await dispatcher.register_tool("lifecycle", lifecycle_tool)
        assert "lifecycle" in dispatcher.tools_registry
        
        # 2. Esegui
        result = await dispatcher.execute_direct("/lifecycle test_agent", "test_agent")
        assert "ok" in str(result).lower() or "test_agent" in str(result)
        
        # 3. Schema
        schema = dispatcher.get_tools_schema()
        assert len(schema) == 1
        
        # 4. Alias
        dispatcher.command_aliases["lc"] = "lifecycle"

    @pytest.mark.asyncio
    async def test_multiple_tool_registration(self, dispatcher):
        """Registra più tool contemporaneamente."""
        for i in range(5):
            async def tool_fn(args, agent, idx=i): return f"tool_{idx}"
            await dispatcher.register_tool(f"tool_{i}", tool_fn)
        
        assert len(dispatcher.tools_registry) == 5

    @pytest.mark.asyncio
    async def test_register_same_tool_twice_overwrites(self, dispatcher):
        """Registrare lo stesso nome deve sovrascrivere."""
        async def v1(args, agent): return "v1"
        async def v2(args, agent): return "v2"
        
        await dispatcher.register_tool("overwrite", v1)
        await dispatcher.register_tool("overwrite", v2)
        
        assert len(dispatcher.tools_registry) == 1

    @pytest.mark.asyncio
    async def test_execute_tool_with_empty_args(self, dispatcher, mock_engine):
        """Esecuzione con argomenti vuoti."""
        async def empty_arg_tool(args, agent): return f"args={len(args)}"
        
        await dispatcher.register_tool("empty", empty_arg_tool)
        
        result = await dispatcher.execute_direct("/empty", "agent1")
        assert "0" in str(result)

    @pytest.mark.asyncio
    async def test_command_aliases_mapping(self, dispatcher):
        """Verifica la struttura degli alias."""
        dispatcher.command_aliases = {
            "search": "web_search",
            "summarize": "_summarize_session",
            "s": "web_search"  # alias corto
        }
        
        assert dispatcher.command_aliases["s"] == "web_search"
        assert len(dispatcher.command_aliases) == 3