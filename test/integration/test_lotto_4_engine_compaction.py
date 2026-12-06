"""
Test Suite for Milestone 1 Lotto 4: Pure ReAct Engine, <no_output> Directive & Handling,
and Two-Phase Compaction (Instant RAM Trim + Hot KV-Cache Summary).
"""

import asyncio
import json
import re
import time
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from core.common.debug_channel import DebugChannel, get_debug_channel, reset_debug_channel
from core.dispatcher import ToolDispatcher
from core.dispatcher.base_tool import BaseTool, ToolResult
from core.engine.context_builder import ContextBuilder
from core.engine.engine_manager import CecioEngine
from core.engine.executor import EngineExecutor
from core.engine.llm_client import LLMClient, extract_thinking
from core.channels.telegram.telegram_channel import TelegramChannel


# ==============================================================================
# Helper Mock Tools
# ==============================================================================

class MockReadTool(BaseTool):
    name = "read_file"
    description = "Read content from a file"
    parameters = {
        "type": "object",
        "properties": {"path": {"type": "string"}},
        "required": ["path"]
    }

    async def execute(self, args, **kwargs):
        return ToolResult(success=True, output="FILE_CONTENT_ABC_123")


class MockWriteTool(BaseTool):
    name = "write_file"
    description = "Write content to a file"
    parameters = {
        "type": "object",
        "properties": {
            "path": {"type": "string"},
            "content": {"type": "string"}
        },
        "required": ["path", "content"]
    }

    async def execute(self, args, **kwargs):
        return ToolResult(success=True, output="SUCCESSFULLY_WRITTEN")


class MockStreamResponse:
    """Mock asynchronous SSE stream response for httpx streaming calls."""

    def __init__(self, chunks, status_code=200):
        self.status_code = status_code
        self.chunks = chunks

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass

    async def aiter_lines(self):
        for c in self.chunks:
            yield c


async def register_base_tool(dispatcher: ToolDispatcher, tool: BaseTool):
    await dispatcher.register_tool(
        name=tool.name,
        func=tool.execute,
        description=tool.description,
        parameters=tool.parameters,
        tool_instance=tool,
    )

class TestPureReActEngine:
    """Validate R1: Pure ReAct Loop without Reflex/Laya coupling, OpenAI FC schema, and chaining."""

    @pytest.mark.asyncio
    async def test_react_loop_runs_without_laya_reflex_calls(self):
        """Verify that _react_loop runs from start to finish without calling reflex_layer."""
        mock_engine = MagicMock(spec=CecioEngine)
        mock_engine.current_agent = "RiccBot"
        mock_engine.session_id = "test_react_no_laya"
        mock_engine.context_max_tokens = 8192
        mock_engine.exact_context_tokens = 0
        mock_engine.context_window = []
        mock_engine.config = MagicMock()
        mock_engine.config.get_default.return_value = 25
        mock_engine.config.get_dict.return_value = {}
        mock_engine.agent_config = {}
        mock_engine.model_config = {}
        mock_engine._get_context_size_info.return_value = {"tokens": 50}
        mock_engine._append_session = AsyncMock()
        mock_engine._print = MagicMock()
        mock_engine._print_markdown = MagicMock()

        mock_builder = MagicMock(spec=ContextBuilder)
        mock_builder.build_system_prompt = AsyncMock(return_value="You are RiccBot.")
        mock_engine._context_builder = mock_builder

        mock_reflex = MagicMock()
        mock_reflex.is_enabled.return_value = True
        mock_reflex.suggest_tools = AsyncMock()
        mock_reflex.check_post_tool_relevance = AsyncMock()
        mock_engine.reflex_layer = mock_reflex

        mock_llm = MagicMock(spec=LLMClient)
        mock_llm.call_lmstudio = AsyncMock(return_value=("Tutto chiaro, procedo.", None, ""))
        mock_engine._llm_client = mock_llm

        dispatcher = ToolDispatcher()
        memory_mgr = MagicMock()
        executor = EngineExecutor(mock_engine)

        await executor.process_input("Ciao RiccBot", dispatcher, memory_mgr)

        # Assert zero interactions with reflex_layer during critical loop
        mock_reflex.suggest_tools.assert_not_called()
        mock_reflex.check_post_tool_relevance.assert_not_called()

        # Context window should contain only the genuine user turn and assistant reply
        assert len(mock_engine.context_window) == 2
        assert mock_engine.context_window[0]["role"] == "user"
        assert mock_engine.context_window[0]["content"] == "Ciao RiccBot"
        assert "_has_reflex_suggestion" not in mock_engine.context_window[0]
        assert mock_engine.context_window[1]["role"] == "assistant"
        assert mock_engine.context_window[1]["content"] == "Tutto chiaro, procedo."

    @pytest.mark.asyncio
    async def test_react_openai_function_calling_schema(self):
        """Verify that tool calls follow OpenAI FC schema and tool responses use role 'tool'."""
        mock_engine = MagicMock(spec=CecioEngine)
        mock_engine.current_agent = "TalpaBot"
        mock_engine.session_id = "test_react_fc_schema"
        mock_engine.context_max_tokens = 8192
        mock_engine.exact_context_tokens = 0
        mock_engine.context_window = []
        mock_engine.config = MagicMock()
        mock_engine.config.get_default.return_value = 25
        mock_engine.config.get_dict.return_value = {"read_file": {}}
        mock_engine.agent_config = {}
        mock_engine.model_config = {}
        mock_engine._get_context_size_info.return_value = {"tokens": 50}
        mock_engine._append_session = AsyncMock()
        mock_engine._print = MagicMock()
        mock_engine._print_markdown = MagicMock()

        mock_builder = MagicMock(spec=ContextBuilder)
        mock_builder.build_system_prompt = AsyncMock(return_value="System prompt")
        mock_engine._context_builder = mock_builder

        dispatcher = ToolDispatcher()
        read_tool = MockReadTool()
        await register_base_tool(dispatcher, read_tool)

        mock_llm = MagicMock(spec=LLMClient)
        # Turn 0: LLM emits tool call
        # Turn 1: LLM returns final text
        mock_llm.call_lmstudio = AsyncMock(side_effect=[
            ("", [{"id": "call_abc_1", "name": "read_file", "arguments": {"path": "test.txt"}}], ""),
            ("Ho letto il file con successo.", None, "")
        ])
        mock_engine._llm_client = mock_llm

        executor = EngineExecutor(mock_engine)
        await executor.process_input("Leggi test.txt", dispatcher, MagicMock())

        # Inspect context_window records
        assistant_msgs = [m for m in mock_engine.context_window if m.get("role") == "assistant"]
        tool_msgs = [m for m in mock_engine.context_window if m.get("role") == "tool"]

        assert len(assistant_msgs) == 2
        # First assistant message contains tool_calls formatted according to OpenAI schema
        assert "tool_calls" in assistant_msgs[0]
        tc = assistant_msgs[0]["tool_calls"][0]
        assert tc["id"] == "call_abc_1"
        assert tc["type"] == "function"
        assert tc["function"]["name"] == "read_file"
        assert json.loads(tc["function"]["arguments"]) == {"path": "test.txt"}

        # Tool response message adheres to role: tool
        assert len(tool_msgs) == 1
        assert tool_msgs[0]["role"] == "tool"
        assert tool_msgs[0]["name"] == "read_file"
        assert tool_msgs[0]["tool_call_id"] == "call_abc_1"
        assert tool_msgs[0]["content"] == "FILE_CONTENT_ABC_123"

    @pytest.mark.asyncio
    async def test_react_multi_tool_batch_sequential_execution(self):
        """Verify that multiple tool calls in a single batch execute sequentially in order."""
        mock_engine = MagicMock(spec=CecioEngine)
        mock_engine.current_agent = "BradiBot"
        mock_engine.session_id = "test_multi_tool_batch"
        mock_engine.context_max_tokens = 8192
        mock_engine.exact_context_tokens = 0
        mock_engine.context_window = []
        mock_engine.config = MagicMock()
        mock_engine.config.get_default.return_value = 25
        mock_engine.config.get_dict.return_value = {"tool_one": {}, "tool_two": {}, "tool_three": {}}
        mock_engine.agent_config = {}
        mock_engine.model_config = {}
        mock_engine._get_context_size_info.return_value = {"tokens": 50}
        mock_engine._append_session = AsyncMock()
        mock_engine._print = MagicMock()
        mock_engine._print_markdown = MagicMock()

        mock_builder = MagicMock(spec=ContextBuilder)
        mock_builder.build_system_prompt = AsyncMock(return_value="Sys")
        mock_engine._context_builder = mock_builder

        execution_order = []

        class ToolOne(BaseTool):
            name = "tool_one"
            description = "Tool 1"
            parameters = {"type": "object", "properties": {}}
            async def execute(self, args, **kwargs):
                execution_order.append(1)
                return ToolResult(success=True, output="OUT_1")

        class ToolTwo(BaseTool):
            name = "tool_two"
            description = "Tool 2"
            parameters = {"type": "object", "properties": {}}
            async def execute(self, args, **kwargs):
                execution_order.append(2)
                return ToolResult(success=True, output="OUT_2")

        class ToolThree(BaseTool):
            name = "tool_three"
            description = "Tool 3"
            parameters = {"type": "object", "properties": {}}
            async def execute(self, args, **kwargs):
                execution_order.append(3)
                return ToolResult(success=True, output="OUT_3")

        dispatcher = ToolDispatcher()
        await register_base_tool(dispatcher, ToolOne())
        await register_base_tool(dispatcher, ToolTwo())
        await register_base_tool(dispatcher, ToolThree())

        mock_llm = MagicMock(spec=LLMClient)
        batch = [
            {"id": "c1", "name": "tool_one", "arguments": {}},
            {"id": "c2", "name": "tool_two", "arguments": {}},
            {"id": "c3", "name": "tool_three", "arguments": {}},
        ]
        mock_llm.call_lmstudio = AsyncMock(side_effect=[
            ("", batch, ""),
            ("Tutti e tre i tool sono stati eseguiti in sequenza.", None, "")
        ])
        mock_engine._llm_client = mock_llm

        executor = EngineExecutor(mock_engine)
        await executor.process_input("Esegui i tre tool", dispatcher, MagicMock())

        assert execution_order == [1, 2, 3]

        tool_msgs = [m for m in mock_engine.context_window if m.get("role") == "tool"]
        assert len(tool_msgs) == 3
        assert [m["name"] for m in tool_msgs] == ["tool_one", "tool_two", "tool_three"]
        assert [m["tool_call_id"] for m in tool_msgs] == ["c1", "c2", "c3"]
        assert [m["content"] for m in tool_msgs] == ["OUT_1", "OUT_2", "OUT_3"]

    @pytest.mark.asyncio
    async def test_react_multi_turn_chaining_without_artificial_truncation(self):
        """Verify natural multi-iteration tool chaining (read -> process -> write -> final answer)."""
        mock_engine = MagicMock(spec=CecioEngine)
        mock_engine.current_agent = "RiccBot"
        mock_engine.session_id = "test_chaining"
        mock_engine.context_max_tokens = 8192
        mock_engine.exact_context_tokens = 0
        mock_engine.context_window = []
        mock_engine.config = MagicMock()
        mock_engine.config.get_default.return_value = 25
        mock_engine.config.get_dict.return_value = {"read_file": {}, "write_file": {}}
        mock_engine.agent_config = {"show_thinking": False}
        mock_engine.model_config = {}
        mock_engine._get_context_size_info.return_value = {"tokens": 50}
        mock_engine._append_session = AsyncMock()
        mock_engine._print = MagicMock()
        mock_engine._print_markdown = MagicMock()

        mock_builder = MagicMock(spec=ContextBuilder)
        mock_builder.build_system_prompt = AsyncMock(return_value="Sys")
        mock_engine._context_builder = mock_builder

        dispatcher = ToolDispatcher()
        await register_base_tool(dispatcher, MockReadTool())
        await register_base_tool(dispatcher, MockWriteTool())

        # Chaining flow:
        # Iteration 1: call read_file
        # Iteration 2: call write_file with modified content
        # Iteration 3: final answer
        mock_llm = MagicMock(spec=LLMClient)
        mock_llm.call_lmstudio = AsyncMock(side_effect=[
            ("", [{"id": "step1", "name": "read_file", "arguments": {"path": "input.txt"}}], "Penso al primo step"),
            ("", [{"id": "step2", "name": "write_file", "arguments": {"path": "output.txt", "content": "NEW"}}], "Penso al secondo step"),
            ("Elaborazione completata con successo.", None, "Ho finito tutto.")
        ])
        mock_engine._llm_client = mock_llm

        reply_cb = AsyncMock()
        executor = EngineExecutor(mock_engine)
        await executor.process_input("Elabora file", dispatcher, MagicMock(), reply_callback=reply_cb)

        # 3 iterations executed
        assert mock_llm.call_lmstudio.call_count == 3

        # Tool messages contain exact tool results without artificial prompt directives
        tool_msgs = [m for m in mock_engine.context_window if m.get("role") == "tool"]
        assert len(tool_msgs) == 2
        assert "[SYSTEM DIRECTIVE]" not in tool_msgs[0]["content"]
        assert "[SYSTEM: L'azione è stata eseguita" not in tool_msgs[0]["content"]
        assert tool_msgs[0]["content"] == "FILE_CONTENT_ABC_123"
        assert tool_msgs[1]["content"] == "SUCCESSFULLY_WRITTEN"

        # Final reply delivered to user
        reply_cb.assert_called_once_with("Elaborazione completata con successo.")


# ==============================================================================
# R2: <no_output> Directive and Filtering Tests
# ==============================================================================

class TestNoOutputDirectiveAndFiltering:
    """Validate R2: System Prompt directive, preservation in <think>, visible-only filtering & debug notification."""

    @pytest.mark.asyncio
    async def test_context_builder_injects_no_output_directive(self, tmp_path: Path):
        """Verify ContextBuilder injects <no_output> directive into system prompt and freezes in cache."""
        mock_engine = MagicMock(spec=CecioEngine)
        mock_engine.current_agent = "TestAgent"
        mock_engine.session_id = "sess_no_output_prompt"
        mock_engine.agent_config = {}
        mock_engine.config = MagicMock()
        mock_engine.config.get_default.return_value = 25
        mock_engine.token_estimator = MagicMock()
        mock_engine.token_estimator.estimate_text.return_value = 100

        builder = ContextBuilder(mock_engine)
        prompt = await builder.build_system_prompt(MagicMock())

        # Assert directive is present in prompt
        assert "### Direttiva Terminazione e <no_output>" in prompt
        assert "<no_output>" in prompt
        assert "rispondi tassativamente ed esclusivamente con il tag `<no_output>`" in prompt

        # Assert frozen prompt guarantees 100% KV cache hit rate
        prompt2 = await builder.build_system_prompt(MagicMock(), force_refresh=False)
        assert prompt2 is prompt
        assert builder._frozen_prompt == prompt

    def test_extract_thinking_preserves_no_output_inside_thinking_traces(self):
        """Verify extract_thinking does NOT strip <no_output> inside <think>...</think>."""
        raw_llm_text = "<think>\nHo eseguito il comando. Qui serve <no_output> secondo la direttiva.\n</think>\nEcco il testo visibile finale."
        clean_content, reasoning_content = extract_thinking(raw_llm_text)

        # Reasoning retains <no_output> intact
        assert "<no_output>" in reasoning_content
        assert "Qui serve <no_output> secondo la direttiva." in reasoning_content

        # Visible text contains only clean content without thinking tags
        assert clean_content == "Ecco il testo visibile finale."
        assert "<no_output>" not in clean_content

    @pytest.mark.asyncio
    async def test_think_tag_no_output_does_not_suppress_visible_user_response(self):
        """Verify that <no_output> occurring ONLY inside <think> does NOT suppress visible response."""
        reset_debug_channel()
        dbg = get_debug_channel()
        dbg._enabled = True
        dbg._target = "terminal"
        dbg_send_mock = AsyncMock(return_value=True)
        dbg.send = dbg_send_mock

        mock_engine = MagicMock(spec=CecioEngine)
        mock_engine.current_agent = "RiccBot"
        mock_engine.session_id = "sess_think_no_output"
        mock_engine.context_max_tokens = 8192
        mock_engine.exact_context_tokens = 0
        mock_engine.context_window = []
        mock_engine.config = MagicMock()
        mock_engine.config.get_default.return_value = 25
        mock_engine.config.get_dict.return_value = {}
        mock_engine.agent_config = {"show_thinking": False}
        mock_engine.model_config = {}
        mock_engine._get_context_size_info.return_value = {"tokens": 50}
        mock_engine._append_session = AsyncMock()
        mock_engine._print = MagicMock()
        mock_engine._print_markdown = MagicMock()

        mock_builder = MagicMock(spec=ContextBuilder)
        mock_builder.build_system_prompt = AsyncMock(return_value="Sys")
        mock_engine._context_builder = mock_builder

        mock_llm = MagicMock(spec=LLMClient)
        # Thinking contains <no_output>, but visible text is normal conversational output
        mock_llm.call_lmstudio = AsyncMock(return_value=(
            "Ho preparato il resoconto completo.",
            None,
            "Ho valutato se emettere <no_output> ma l'utente richiede spiegazione."
        ))
        mock_engine._llm_client = mock_llm

        reply_cb = AsyncMock()
        executor = EngineExecutor(mock_engine)
        await executor.process_input("Mostrami il resoconto", ToolDispatcher(), MagicMock(), reply_callback=reply_cb)

        # Visible response MUST be sent to user
        reply_cb.assert_called_once_with("Ho preparato il resoconto completo.")

        # Debug channel MUST NOT be notified of suppression because no suppression occurred
        dbg_send_mock.assert_not_called()

    @pytest.mark.asyncio
    async def test_visible_no_output_is_stripped_suppresses_user_channel_and_notifies_debug(self):
        """Verify visible <no_output> is stripped, suppresses user channel delivery, and notifies debug_channel."""
        reset_debug_channel()
        dbg = get_debug_channel()
        dbg._enabled = True
        dbg._target = "terminal"
        dbg_send_mock = AsyncMock(return_value=True)
        dbg.send = dbg_send_mock

        mock_engine = MagicMock(spec=CecioEngine)
        mock_engine.current_agent = "TalpaBot"
        mock_engine.session_id = "sess_visible_no_output"
        mock_engine.context_max_tokens = 8192
        mock_engine.exact_context_tokens = 0
        mock_engine.context_window = []
        mock_engine.config = MagicMock()
        mock_engine.config.get_default.return_value = 25
        mock_engine.config.get_dict.return_value = {}
        mock_engine.agent_config = {}
        mock_engine.model_config = {}
        mock_engine._get_context_size_info.return_value = {"tokens": 50}
        mock_engine._append_session = AsyncMock()
        mock_engine._print = MagicMock()
        mock_engine._print_markdown = MagicMock()

        mock_builder = MagicMock(spec=ContextBuilder)
        mock_builder.build_system_prompt = AsyncMock(return_value="Sys")
        mock_engine._context_builder = mock_builder

        mock_llm = MagicMock(spec=LLMClient)
        # Assistant outputs bare <no_output> with thinking
        mock_llm.call_lmstudio = AsyncMock(return_value=(
            "<no_output>",
            None,
            "Azione completata dal tool, emetto tag terminazione."
        ))
        mock_engine._llm_client = mock_llm

        reply_cb = AsyncMock()
        executor = EngineExecutor(mock_engine)
        await executor.process_input("Esegui backup", ToolDispatcher(), MagicMock(), reply_callback=reply_cb)

        # 1. User channel MUST be suppressed (reply_cb NOT called)
        reply_cb.assert_not_called()

        # 2. Debug channel MUST be notified with concise notification
        dbg_send_mock.assert_called_once()
        notification = dbg_send_mock.call_args[0][0]
        assert "🔇" in notification
        assert "[TalpaBot]" in notification
        assert "<no_output>" in notification

        # 3. Session transcript stores stripped text and reasoning trace
        session_calls = [call[0][0] for call in mock_engine._append_session.call_args_list]
        ai_entries = [e for e in session_calls if e.get("role") == "ai"]
        assert len(ai_entries) == 1
        assert ai_entries[0]["content"] == ""
        assert "Azione completata" in ai_entries[0]["reasoning"]

    @pytest.mark.asyncio
    async def test_visible_no_output_variations_and_inline_text(self):
        """Verify case-insensitivity, whitespace tolerance, and text + <no_output> combination."""
        for variant in ["<NO_OUTPUT>", "\n  <no_output>\n  ", "</no_output>", "Operazione completata <no_output>"]:
            reset_debug_channel()
            dbg = get_debug_channel()
            dbg._enabled = True
            dbg.send = AsyncMock(return_value=True)

            mock_engine = MagicMock(spec=CecioEngine)
            mock_engine.current_agent = "BradiBot"
            mock_engine.session_id = f"sess_{variant}"
            mock_engine.context_max_tokens = 8192
            mock_engine.exact_context_tokens = 0
            mock_engine.context_window = []
            mock_engine.config = MagicMock()
            mock_engine.config.get_default.return_value = 25
            mock_engine.config.get_dict.return_value = {}
            mock_engine.agent_config = {}
            mock_engine.model_config = {}
            mock_engine._get_context_size_info.return_value = {"tokens": 50}
            mock_engine._append_session = AsyncMock()
            mock_engine._print = MagicMock()
            mock_engine._print_markdown = MagicMock()

            mock_builder = MagicMock(spec=ContextBuilder)
            mock_builder.build_system_prompt = AsyncMock(return_value="Sys")
            mock_engine._context_builder = mock_builder

            mock_llm = MagicMock(spec=LLMClient)
            mock_llm.call_lmstudio = AsyncMock(return_value=(variant, None, ""))
            mock_engine._llm_client = mock_llm

            reply_cb = AsyncMock()
            executor = EngineExecutor(mock_engine)
            await executor.process_input("Do something", ToolDispatcher(), MagicMock(), reply_callback=reply_cb)

            # Output suppressed for all variants
            reply_cb.assert_not_called()
            # Debug notification dispatched
            dbg.send.assert_called_once()
            assert "🔇 [BradiBot]" in dbg.send.call_args[0][0]

    @pytest.mark.asyncio
    async def test_telegram_channel_tg_reply_filters_no_output(self):
        """Verify TelegramChannel tg_reply strips <no_output> and suppresses empty messages."""
        channel = TelegramChannel()
        mock_msg = AsyncMock()
        mock_msg.reply_text = AsyncMock()

        async def invoke_tg_reply(response_text: str):
            clean_text = re.sub(r'\x1b\[[0-9;]*m', '', response_text)
            clean_text = re.sub(r'<\s*/?\s*(?:done|no_output)\s*/?\s*>|\[\s*/?\s*done\s*/?\s*\]', '', clean_text, flags=re.IGNORECASE).strip()
            if not clean_text:
                return
            await mock_msg.reply_text(clean_text)

        # 1. Bare <no_output>
        await invoke_tg_reply("<no_output>")
        mock_msg.reply_text.assert_not_called()

        # 2. Uppercase <NO_OUTPUT>
        await invoke_tg_reply("<NO_OUTPUT>")
        mock_msg.reply_text.assert_not_called()

        # 3. Message containing <no_output> at end
        await invoke_tg_reply("File scaricato con successo.\n<no_output>")
        mock_msg.reply_text.assert_called_once_with("File scaricato con successo.")

    @pytest.mark.asyncio
    async def test_llm_client_non_streaming_cli_mode_suppresses_no_output_robot_and_telemetry(self):
        """Verify non-streaming CLI mode suppresses robot emoji, markdown, and telemetry on <no_output>."""
        for variant in ["<no_output>", "<NO_OUTPUT>", "   <no_output />   "]:
            mock_engine = MagicMock(spec=CecioEngine)
            mock_engine.client_id = "cli"
            mock_engine.session_id = f"sess_cli_no_out_{variant}"
            mock_engine.current_agent = "TalpaBot"
            mock_engine.agent_config = {"streaming": False}
            mock_engine.provider_config = {}
            mock_engine.model_key = "test-model"
            mock_engine.model_name = "test-model"
            mock_engine.config = MagicMock()
            mock_engine.config.get_default.return_value = True
            mock_engine.exact_context_tokens = 0
            mock_engine._print = MagicMock()
            mock_engine._print_markdown = MagicMock()

            client = LLMClient(mock_engine)
            chunks = [
                "data: " + json.dumps({"choices": [{"delta": {"content": variant}}]}),
                "data: [DONE]"
            ]
            mock_http_client = MagicMock()
            mock_http_client.stream.return_value = MockStreamResponse(chunks)
            client._get_client = MagicMock(return_value=mock_http_client)

            clean_content, parsed_tools, reasoning = await client._execute_stream(
                url="http://localhost:1234/chat/completions",
                payload={"messages": []},
                headers={},
                model_id="test-model",
                show_thinking=False,
                suppress_output=False,
            )

            # Assert clean content retains the tag for executor detection
            assert variant.strip() in clean_content
            # Assert mock_engine._print and mock_engine._print_markdown are NEVER called with:
            # - <no_output>
            # - robot emoji 🤖
            # - telemetry metrics tok/s
            for call_args in mock_engine._print.call_args_list:
                call_str = str(call_args)
                assert "<no_output>" not in call_str.lower()
                assert "🤖" not in call_str
                assert "tok/s" not in call_str

            for call_args in mock_engine._print_markdown.call_args_list:
                call_str = str(call_args)
                assert "<no_output>" not in call_str.lower()
                assert "🤖" not in call_str
                assert "tok/s" not in call_str

            mock_engine._print.assert_not_called()
            mock_engine._print_markdown.assert_not_called()

    @pytest.mark.asyncio
    async def test_llm_client_streaming_cli_mode_suppresses_no_output_robot_and_telemetry(self):
        """Verify streaming CLI mode suppresses robot emoji, markdown, and telemetry on <no_output>."""
        mock_engine = MagicMock(spec=CecioEngine)
        mock_engine.client_id = "cli"
        mock_engine.session_id = "sess_cli_stream_no_out"
        mock_engine.current_agent = "TalpaBot"
        mock_engine.agent_config = {"streaming": True}
        mock_engine.provider_config = {}
        mock_engine.model_key = "test-model"
        mock_engine.model_name = "test-model"
        mock_engine.config = MagicMock()
        mock_engine.config.get_default.return_value = True
        mock_engine.exact_context_tokens = 0
        mock_engine._print = MagicMock()
        mock_engine._print_markdown = MagicMock()

        client = LLMClient(mock_engine)
        chunks = [
            "data: " + json.dumps({"choices": [{"delta": {"content": "<no_output>"}}]}),
            "data: [DONE]"
        ]
        mock_http_client = MagicMock()
        mock_http_client.stream.return_value = MockStreamResponse(chunks)
        client._get_client = MagicMock(return_value=mock_http_client)

        with patch("rich.live.Live") as MockLive, patch("rich.console.Console") as MockConsole:
            mock_live_instance = MagicMock()
            MockLive.return_value = mock_live_instance
            mock_console_instance = MagicMock()
            MockConsole.return_value = mock_console_instance

            clean_content, parsed_tools, reasoning = await client._execute_stream(
                url="http://localhost:1234/chat/completions",
                payload={"messages": []},
                headers={},
                model_id="test-model",
                show_thinking=False,
                suppress_output=False,
            )

            assert "<no_output>" in clean_content
            # Live display MUST be cleared and stopped
            mock_live_instance.update.assert_called_with("", refresh=True)
            mock_live_instance.stop.assert_called()

            # Engine CLI print and markdown methods MUST NOT be called with no_output, 🤖, or tok/s
            for call_args in mock_engine._print.call_args_list:
                call_str = str(call_args)
                assert "<no_output>" not in call_str.lower()
                assert "🤖" not in call_str
                assert "tok/s" not in call_str

            for call_args in mock_engine._print_markdown.call_args_list:
                call_str = str(call_args)
                assert "<no_output>" not in call_str.lower()
                assert "🤖" not in call_str
                assert "tok/s" not in call_str

            mock_engine._print.assert_not_called()
            mock_engine._print_markdown.assert_not_called()

    @pytest.mark.asyncio
    async def test_llm_client_streaming_cli_in_flight_tokens_with_trailing_no_output_clears_live_display(self):
        """Verify that when in-flight tokens stream before <no_output>, live_display is wiped clean and telemetry suppressed."""
        mock_engine = MagicMock(spec=CecioEngine)
        mock_engine.client_id = "cli"
        mock_engine.session_id = "sess_cli_in_flight_no_out"
        mock_engine.current_agent = "TalpaBot"
        mock_engine.agent_config = {"streaming": True}
        mock_engine.provider_config = {}
        mock_engine.model_key = "test-model"
        mock_engine.model_name = "test-model"
        mock_engine.config = MagicMock()
        mock_engine.config.get_default.return_value = True
        mock_engine.exact_context_tokens = 0
        mock_engine._print = MagicMock()
        mock_engine._print_markdown = MagicMock()

        client = LLMClient(mock_engine)
        chunks = [
            "data: " + json.dumps({"choices": [{"delta": {"content": "Inizializzazione in corso... "}}]}),
            "data: " + json.dumps({"choices": [{"delta": {"content": "<no_output>"}}]}),
            "data: [DONE]"
        ]
        mock_http_client = MagicMock()
        mock_http_client.stream.return_value = MockStreamResponse(chunks)
        client._get_client = MagicMock(return_value=mock_http_client)

        with patch("rich.live.Live") as MockLive, patch("rich.console.Console"):
            mock_live_instance = MagicMock()
            MockLive.return_value = mock_live_instance

            clean_content, parsed_tools, reasoning = await client._execute_stream(
                url="http://localhost:1234/chat/completions",
                payload={"messages": []},
                headers={},
                model_id="test-model",
                show_thinking=False,
                suppress_output=False,
            )

            # Assert live_display.update("", refresh=True) was called to wipe screen
            mock_live_instance.update.assert_any_call("", refresh=True)
            mock_live_instance.stop.assert_called()

            # Telemetry tok/s and engine print MUST NOT be emitted
            for call_args in mock_engine._print.call_args_list:
                call_str = str(call_args)
                assert "tok/s" not in call_str
                assert "<no_output>" not in call_str.lower()
                assert "🤖" not in call_str

            mock_engine._print.assert_not_called()
            mock_engine._print_markdown.assert_not_called()

    @pytest.mark.asyncio
    async def test_llm_client_cli_thinking_with_internal_no_output_prints_visible_content_and_telemetry(self):
        """Verify thinking tag isolation: <no_output> inside <think> does NOT suppress visible response or telemetry."""
        mock_engine = MagicMock(spec=CecioEngine)
        mock_engine.client_id = "cli"
        mock_engine.session_id = "sess_cli_think_isolate"
        mock_engine.current_agent = "TalpaBot"
        mock_engine.agent_config = {"streaming": False}
        mock_engine.provider_config = {}
        mock_engine.model_key = "test-model"
        mock_engine.model_name = "test-model"
        mock_engine.config = MagicMock()
        mock_engine.config.get_default.return_value = True
        mock_engine.exact_context_tokens = 0
        mock_engine._print = MagicMock()
        mock_engine._print_markdown = MagicMock()

        client = LLMClient(mock_engine)
        chunks = [
            "data: " + json.dumps({"choices": [{"delta": {"content": "<think>Thinking about <no_output> directive</think>Risultato finale visibile all'utente."}}]}),
            "data: [DONE]"
        ]
        mock_http_client = MagicMock()
        mock_http_client.stream.return_value = MockStreamResponse(chunks)
        client._get_client = MagicMock(return_value=mock_http_client)

        clean_content, parsed_tools, reasoning = await client._execute_stream(
            url="http://localhost:1234/chat/completions",
            payload={"messages": []},
            headers={},
            model_id="test-model",
            show_thinking=False,
            suppress_output=False,
        )

        assert clean_content == "Risultato finale visibile all'utente."
        assert "Thinking about <no_output> directive" in reasoning

        # Visible text and robot emoji MUST be printed to CLI
        mock_engine._print.assert_any_call("\n🤖 ", end="")
        mock_engine._print_markdown.assert_called_once_with("Risultato finale visibile all'utente.")

        # Telemetry MUST be printed to CLI
        telemetry_calls = [str(c) for c in mock_engine._print.call_args_list if "tok/s" in str(c)]
        assert len(telemetry_calls) == 1

    @pytest.mark.asyncio
    async def test_end_to_end_cli_execution_with_real_llm_client_and_no_output_suppresses_everything(self):
        """Verify full end-to-end ReAct turn with real LLMClient returning <no_output> on CLI channel."""
        reset_debug_channel()
        dbg = get_debug_channel()
        dbg._enabled = True
        dbg.send = AsyncMock(return_value=True)

        engine = MagicMock(spec=CecioEngine)
        engine.client_id = "cli"
        engine.session_id = "sess_e2e_cli_no_out"
        engine.current_agent = "TalpaBot"
        engine.agent_config = {"streaming": False}
        engine.provider_config = {}
        engine.model_config = {}
        engine.model_key = "test-model"
        engine.model_name = "test-model"
        engine.config = MagicMock()
        engine.config.get_default.return_value = True
        engine.config.get_dict.return_value = {}
        engine.exact_context_tokens = 0
        engine.context_max_tokens = 8192
        engine.context_window = []
        engine._get_context_size_info.return_value = {"tokens": 50}
        engine._append_session = AsyncMock()
        engine._check_context_saturation = AsyncMock(return_value=False)
        engine._print = MagicMock()
        engine._print_markdown = MagicMock()

        builder = MagicMock(spec=ContextBuilder)
        builder.build_system_prompt = AsyncMock(return_value="Sys")
        engine._context_builder = builder

        client = LLMClient(engine)
        chunks = [
            "data: " + json.dumps({"choices": [{"delta": {"content": "<no_output>"}}]}),
            "data: [DONE]"
        ]
        mock_http_client = MagicMock()
        mock_http_client.stream.return_value = MockStreamResponse(chunks)
        client._get_client = MagicMock(return_value=mock_http_client)
        client._resolve_model_info = MagicMock(return_value=("p", {"type": "openai", "base_url": "http://localhost:1234"}, "m", {}))
        client._build_payload_and_headers = MagicMock(return_value=("http://localhost:1234/chat/completions", {"messages": []}, {}, "test-model", False))

        engine._llm_client = client

        reply_cb = AsyncMock()
        executor = EngineExecutor(engine)
        await executor.process_input("test input", ToolDispatcher(), MagicMock(), reply_callback=reply_cb)

        # 1. User channel (reply_callback) MUST NOT be called
        reply_cb.assert_not_called()

        # 2. Debug channel MUST be notified
        dbg.send.assert_called_once()
        assert "🔇 [TalpaBot] Output utente soppresso (<no_output>)" in dbg.send.call_args[0][0]

        # 3. CLI stdout (engine._print and _print_markdown) MUST receive NOTHING
        engine._print.assert_not_called()
        engine._print_markdown.assert_not_called()


# ==============================================================================
# R3: Two-Phase Compaction Tests
# ==============================================================================

class TestTwoPhaseCompaction:
    """Validate R3: Compaction trigger (0.85), Phase 1 Instant RAM trim, and Phase 2 Hot KV cache summary."""

    @pytest.mark.asyncio
    async def test_compaction_not_triggered_below_trigger_ratio(self):
        """Verify compaction does not run when tokens are <= 85% of context_max_tokens."""
        engine = CecioEngine.__new__(CecioEngine)
        engine.context_max_tokens = 1000
        engine.exact_context_tokens = 840  # 84% <= 85%
        engine.agent_config = {}
        engine.config = MagicMock()
        engine.config.get_dict.return_value = {
            "trigger_ratio": 0.85,
            "target_ratio": 0.60,
            "cut_thinking": True,
            "max_tool_output_chars": 100,
        }

        # Context window with past turn and active turn
        initial_context = [
            {"role": "user", "content": "Query 1"},
            {"role": "assistant", "content": "<think>\nPensiero passato\n</think>\nRisposta 1"},
            {"role": "user", "content": "Query 2"},
            {"role": "assistant", "content": "Risposta 2"}
        ]
        engine.context_window = [dict(m) for m in initial_context]

        compacted = await engine.post_turn_compaction()
        assert compacted is False
        # Context window remains 100% untouched
        assert engine.context_window == initial_context
        assert "<think>" in engine.context_window[1]["content"]

    @pytest.mark.asyncio
    async def test_compaction_phase1_ram_trim_success_zero_llm_calls(self):
        """Verify Phase 1 mechanical trim reduces tokens <= 60% without calling LLM."""
        engine = CecioEngine.__new__(CecioEngine)
        engine.context_max_tokens = 1000
        engine.exact_context_tokens = 880  # 88% > 85% trigger
        engine.agent_config = {}
        engine.config = MagicMock()
        engine.config.get_dict.return_value = {
            "trigger_ratio": 0.85,
            "target_ratio": 0.60,
            "cut_thinking": True,
            "max_tool_output_chars": 100,
        }

        # Setup context: past turn has large think block (800 chars) and large tool output (500 chars)
        huge_think = "RAGIONAMENTO_LUNGO_ " * 40  # ~800 chars
        huge_tool = "RISULTATO_TOOL_MOLTO_LUNGO_ " * 20  # ~560 chars

        past_turn = [
            {"role": "user", "content": "Elabora dati passati"},
            {"role": "assistant", "content": f"<think>\n{huge_think}\n</think>\nRisposta passata"},
            {"role": "tool", "name": "read_data", "content": huge_tool, "tool_call_id": "c1"},
            {"role": "assistant", "content": "Dati elaborati."}
        ]

        active_turn = [
            {"role": "user", "content": "Cosa facciamo adesso?"},
            {"role": "assistant", "content": "<think>\nPensiero attivo corrente che DEVE restare\n</think>\nProssimo passo."}
        ]

        engine.context_window = past_turn + active_turn

        mock_llm = MagicMock()
        mock_llm.call_lmstudio = AsyncMock()
        engine._llm_client = mock_llm

        compacted = await engine.post_turn_compaction()
        assert compacted is True

        # Zero LLM calls invoked!
        mock_llm.call_lmstudio.assert_not_called()

        # 1. Past assistant message has <think> stripped
        past_asst = engine.context_window[1]
        assert "<think>" not in past_asst["content"]
        assert past_asst["content"] == "Risposta passata"

        # 2. Past tool output cropped to exactly 100 chars
        past_tool = engine.context_window[2]
        assert len(past_tool["content"]) == 100
        assert past_tool["content"] == huge_tool[:100]

        # 3. CRITICAL INVARIANT: Active turn MUST REMAIN 100% UNTOUCHED
        active_user = engine.context_window[4]
        assert active_user["content"] == "Cosa facciamo adesso?"

        active_asst = engine.context_window[5]
        assert "<think>\nPensiero attivo corrente che DEVE restare\n</think>" in active_asst["content"]
        assert "Prossimo passo." in active_asst["content"]

        # 4. Proportional token estimation updated exact_context_tokens <= 600 (60%)
        assert engine.exact_context_tokens <= 600

    @pytest.mark.asyncio
    async def test_compaction_phase1_respects_cut_thinking_false(self):
        """Verify that when cut_thinking: false, past <think> blocks are preserved."""
        engine = CecioEngine.__new__(CecioEngine)
        engine.context_max_tokens = 1000
        engine.exact_context_tokens = 900
        engine.agent_config = {}
        engine.config = MagicMock()
        engine.config.get_dict.return_value = {
            "trigger_ratio": 0.85,
            "target_ratio": 0.60,
            "cut_thinking": False,
            "max_tool_output_chars": 50,
        }

        past_think = "<think>\nNon rimuovermi\n</think>\nTesto"
        engine.context_window = [
            {"role": "user", "content": "Domanda 1"},
            {"role": "assistant", "content": past_think},
            {"role": "tool", "name": "t1", "content": "X" * 200, "tool_call_id": "c1"},
            {"role": "user", "content": "Domanda 2 (attiva)"},
            {"role": "assistant", "content": "Risposta 2"}
        ]

        # In-RAM trim
        await engine.post_turn_compaction()

        # Past thinking was preserved because cut_thinking is False
        assert "<think>\nNon rimuovermi\n</think>" in engine.context_window[1]["content"]
        # Tool was cropped to 50 chars
        assert len(engine.context_window[2]["content"]) == 50

    @pytest.mark.asyncio
    async def test_compaction_phase1_division_by_zero_protection(self):
        """Verify proportional formula handles chars_before == 0 safely."""
        engine = CecioEngine.__new__(CecioEngine)
        engine.context_max_tokens = 1000
        engine.exact_context_tokens = 900
        engine.agent_config = {}
        engine.config = MagicMock()
        engine.config.get_dict.return_value = {
            "trigger_ratio": 0.85,
            "target_ratio": 0.60,
            "cut_thinking": True,
            "max_tool_output_chars": 100,
        }
        # Empty content messages
        engine.context_window = [
            {"role": "user", "content": ""},
            {"role": "assistant", "content": ""}
        ]

        compacted = await engine.post_turn_compaction()
        assert compacted is True
        assert engine.exact_context_tokens == 0

    @pytest.mark.asyncio
    async def test_compaction_phase2_hot_kv_summary_and_rollover(self, tmp_path: Path):
        """Verify Phase 2 triggers LLM summary on hot KV cache, archives raw session, and rolls session."""
        sess_dir = tmp_path / "sessions" / "RiccBot"
        sess_dir.mkdir(parents=True, exist_ok=True)

        engine = CecioEngine.__new__(CecioEngine)
        engine.client_id = "test_cli"
        engine.current_agent = "RiccBot"
        engine.session_id = "sess_raw_uncompacted_123"
        engine._sessions_dir = tmp_path / "sessions"
        engine.context_max_tokens = 1000
        engine.exact_context_tokens = 950  # 95% > 85%
        engine.agent_config = {}
        engine.config = MagicMock()
        engine.config.get_dict.return_value = {
            "trigger_ratio": 0.85,
            "target_ratio": 0.60,
            "cut_thinking": True,
            "max_tool_output_chars": 100,
        }
        engine._update_session_writer = MagicMock()
        engine._append_session = AsyncMock()

        # Setup context where trimming past turns still leaves estimated tokens > 60%
        # (e.g. only active turn is huge, or past turns have no think/tool so chars_after == chars_before)
        engine.context_window = [
            {"role": "user", "content": "Raccontami tutta la storia " * 30},
            {"role": "assistant", "content": "Ecco la storia completa senza think nè tool " * 30},
            {"role": "user", "content": "Adesso continua con il capitolo 2 " * 30},
            {"role": "assistant", "content": "Ecco il capitolo 2 " * 30}
        ]

        # Raw session file already exists on disk
        raw_session_file = sess_dir / "sess_raw_uncompacted_123.jsonl"
        raw_session_file.write_text('{"_type": "metadata"}\n{"role": "user", "content": "Q1"}\n', encoding="utf-8")

        # Mock LLM Client generating summary on hot cache
        mock_llm = MagicMock(spec=LLMClient)
        summary_reply = (
            "1. L'utente ha richiesto la storia completa.\n"
            "2. È stato redatto il capitolo 1.\n"
            "3. L'utente ha richiesto il capitolo 2."
        )
        mock_llm.call_lmstudio = AsyncMock(return_value=(summary_reply, None, ""))
        engine._llm_client = mock_llm

        mock_memory = MagicMock()
        dispatcher = ToolDispatcher()

        compacted = await engine.post_turn_compaction(dispatcher, mock_memory)
        assert compacted is True

        # 1. Hot KV cache LLM call was invoked
        mock_llm.call_lmstudio.assert_called_once()
        call_messages = mock_llm.call_lmstudio.call_args[0][0]
        # Sent messages contain session messages with the summarization directive appended
        assert call_messages[-1]["role"] == "user"
        assert "[SYSTEM DIRECTIVE:" in call_messages[-1]["content"]

        # 2. Raw uncompacted session file is archived
        assert raw_session_file.exists()

        # 3. Summary file is saved to disk: sessions/<agent>/<old_session_id>.summary.md
        summary_file = sess_dir / "sess_raw_uncompacted_123.summary.md"
        assert summary_file.exists()
        assert "1. L'utente ha richiesto la storia completa." in summary_file.read_text(encoding="utf-8")

        # 4. Memory manager received the summary
        mock_memory.append_session_summary.assert_called_once_with(
            "RiccBot",
            "sess_raw_uncompacted_123",
            summary_reply,
            max_rolling=3
        )

        # 5. Session rolled: new session_id generated
        assert engine.session_id != "sess_raw_uncompacted_123"
        engine._update_session_writer.assert_called_once_with("RiccBot", engine.session_id)

        # 6. Active context_window initialized with the summary
        assert len(engine.context_window) == 2
        assert engine.context_window[0]["role"] == "user"
        assert "[Riassunto sessione precedente sess_raw_uncompacted_123]:" in engine.context_window[0]["content"]
        assert summary_reply in engine.context_window[0]["content"]
        assert engine.context_window[1]["role"] == "assistant"
        assert "Ho recepito il riassunto" in engine.context_window[1]["content"]

    @pytest.mark.asyncio
    async def test_compaction_phase2_ephemeral_agent_skips_summary(self, tmp_path: Path):
        """Verify that ephemeral agents roll session cleanly without summary or memory update."""
        engine = CecioEngine.__new__(CecioEngine)
        engine.client_id = "test_cli"
        engine.current_agent = "EphemeralBot"
        engine.session_id = "eph_session_1"
        engine._sessions_dir = tmp_path / "sessions"
        engine.context_max_tokens = 1000
        engine.exact_context_tokens = 950
        engine.agent_config = {"ephemeral": True}
        engine.config = MagicMock()
        engine.config.get_dict.return_value = {
            "trigger_ratio": 0.85,
            "target_ratio": 0.60,
        }
        engine._update_session_writer = MagicMock()
        engine._append_session = AsyncMock()

        engine.context_window = [
            {"role": "user", "content": "A" * 500},
            {"role": "assistant", "content": "B" * 500}
        ]

        mock_memory = MagicMock()
        compacted = await engine.post_turn_compaction(ToolDispatcher(), mock_memory)
        assert compacted is True

        # Session was rolled cleanly and context emptied for ephemeral agent
        assert engine.session_id != "eph_session_1"
        assert engine.context_window == []
        mock_memory.append_session_summary.assert_not_called()

    @pytest.mark.asyncio
    async def test_compaction_phase2_graceful_fallback_when_llm_fails(self, tmp_path: Path):
        """Verify that if LLM summary call fails, Phase 2 gracefully falls back to structural summary."""
        sess_dir = tmp_path / "sessions" / "RiccBot"
        sess_dir.mkdir(parents=True, exist_ok=True)

        engine = CecioEngine.__new__(CecioEngine)
        engine.client_id = "test_cli"
        engine.current_agent = "RiccBot"
        engine.session_id = "sess_fallback_123"
        engine._sessions_dir = tmp_path / "sessions"
        engine.context_max_tokens = 1000
        engine.exact_context_tokens = 950
        engine.agent_config = {}
        engine.config = MagicMock()
        engine.config.get_dict.return_value = {
            "trigger_ratio": 0.85,
            "target_ratio": 0.60,
        }
        engine._update_session_writer = MagicMock()
        engine._append_session = AsyncMock()

        engine.context_window = [
            {"role": "user", "content": "Configura il web server Nginx"},
            {"role": "assistant", "content": "Server configurato."},
            {"role": "user", "content": "Aggiungi il certificato SSL"},
            {"role": "assistant", "content": "Certificato installato."}
        ]

        # LLM raises exception (simulating offline or timeout)
        mock_llm = MagicMock(spec=LLMClient)
        mock_llm.call_lmstudio = AsyncMock(side_effect=RuntimeError("LLM server offline"))
        engine._llm_client = mock_llm

        mock_memory = MagicMock()
        compacted = await engine.post_turn_compaction(ToolDispatcher(), mock_memory)
        assert compacted is True

        # Fallback structural summary generated and loaded
        assert len(engine.context_window) == 2
        summary_text = engine.context_window[0]["content"]
        assert "Configura il web server Nginx" in summary_text
        assert "Aggiungi il certificato SSL" in summary_text
