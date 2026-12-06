"""Unit tests for TokenEstimator and Pre-flight Saturation Guard (M1.3)."""

import pytest
import asyncio
from unittest.mock import MagicMock, AsyncMock, patch

from core.engine.token_estimator import TokenEstimator
from core.engine.engine_manager import CecioEngine
from core.engine.executor import EngineExecutor


def test_token_estimator_text_estimation():
    """Verify text estimation on empty, short, Italian and code snippets."""
    estimator = TokenEstimator(use_tiktoken=False)

    # Empty string
    assert estimator.estimate_text("") == 0
    assert estimator.estimate_text(None) == 0

    # Short string
    text = "Ciao mondo"
    # len("Ciao mondo") = 10 -> ceil(10 / 3.5) = 3
    assert estimator.estimate_text(text) == 3

    # Italian paragraph
    italian_text = (
        "CecioClaw è un assistente AI progettato per operare in locale. "
        "Questo testo serve per verificare la precisione della stima dei token per la lingua italiana."
    )
    # len = 177 -> ceil(177 / 3.5) = 51
    est = estimator.estimate_text(italian_text)
    assert est > 40 and est < 65

    # Code snippet
    code_text = "def calcola_totale(spese: list[float]) -> float:\n    return sum(spese)\n"
    code_est = estimator.estimate_text(code_text)
    assert code_est > 15


def test_token_estimator_message_estimation():
    """Verify estimation on structured messages with roles, names, and tool calls."""
    estimator = TokenEstimator(use_tiktoken=False)

    # Standard user message
    user_msg = {"role": "user", "content": "Registra 50 euro per la spesa"}
    user_tokens = estimator.estimate_message(user_msg)
    # Overhead (4) + role 'user' (2) + content (ceil(30/3.5)=9) = 15
    assert user_tokens >= 14

    # Message with tool_calls
    asst_msg = {
        "role": "assistant",
        "content": "Eseguo il comando richiesto",
        "tool_calls": [
            {
                "id": "call_123",
                "type": "function",
                "function": {
                    "name": "finanza",
                    "arguments": {"action": "add", "amount": 50, "category": "spesa"}
                }
            }
        ]
    }
    asst_tokens = estimator.estimate_message(asst_msg)
    # Must account for role, content, function name, and arguments
    assert asst_tokens > user_tokens
    assert asst_tokens > 25

    # Tool message with tool_call_id
    tool_msg = {
        "role": "tool",
        "name": "finanza",
        "content": "Spesa registrata con successo",
        "tool_call_id": "call_123"
    }
    tool_tokens = estimator.estimate_message(tool_msg)
    assert tool_tokens > 10


def test_token_estimator_context_with_tools_schemas():
    """Verify estimate_context aggregates messages and tool schemas with framing overhead."""
    estimator = TokenEstimator(use_tiktoken=False)

    messages = [
        {"role": "system", "content": "Sei un assistente utile."},
        {"role": "user", "content": "Ciao!"},
    ]
    tools_schemas = [
        {
            "type": "function",
            "function": {
                "name": "search",
                "description": "Cerca informazioni sul web",
                "parameters": {"type": "object", "properties": {"query": {"type": "string"}}}
            }
        }
    ]

    context_tokens = estimator.estimate_context(messages, tools_schemas=tools_schemas)
    msg_only_tokens = estimator.estimate_context(messages)

    assert context_tokens > msg_only_tokens
    # Overhead for tool schema + 3 system prompt primer tokens
    assert context_tokens >= msg_only_tokens + 20


def test_truncate_tool_output_logic():
    """Verify truncation of massive tool outputs preserving head, tail, and warning marker."""
    estimator = TokenEstimator(use_tiktoken=False)

    # Text within budget is not truncated
    short_content = "Tutto ok, operazione completata."
    res, was_truncated = estimator.truncate_tool_output(short_content, max_tokens=100)
    assert not was_truncated
    assert res == short_content

    # Massive text exceeding budget (e.g. 50,000 characters)
    huge_content = "INIZIO_DATI_" + ("A" * 50000) + "_FINE_DATI"
    max_tokens = 200  # Budget ~ 700 chars
    res, was_truncated = estimator.truncate_tool_output(huge_content, max_tokens=max_tokens)

    assert was_truncated
    assert "[OUTPUT TRONCATO PER ECCESSO TOKEN:" in res
    assert "INIZIO_DATI_" in res
    assert "_FINE_DATI" in res
    # Estimated tokens of truncated output must be close to or within the budget
    assert estimator.estimate_text(res) <= max_tokens + 20


@pytest.mark.asyncio
async def test_get_context_size_info_hybrid():
    """Verify _get_context_size_info returns max(exact, estimated) and retains all statistics."""
    def fake_apply(engine_self, agent_name):
        engine_self.agent_config = {"new_session_on_startup": True}
        engine_self.model_key = "local/test-model"
        engine_self.model_name = "test-model"
        engine_self.provider_config = {"name": "local", "base_url": "http://localhost:1234"}
        engine_self.model_config = {"id": "test-model", "max_context_tokens": 4096}
        engine_self.context_max_tokens = 4096

    with patch.object(CecioEngine, "_apply_agent_config", new=fake_apply):
        mock_config = MagicMock()
        mock_config.get.return_value = "TestAgent"
        mock_config.get_default.return_value = "TestAgent"
        mock_config.get_dict.return_value = {
            "working_directory": "main_workspace",
            "new_session_on_startup": True,
        }
        engine = CecioEngine(config=mock_config, client_id="cli", agent_name="TestAgent")
        engine.token_estimator = TokenEstimator(use_tiktoken=False)

        # Initial state
        stats = engine._get_context_size_info()
        assert stats["exact_tokens"] == 0
        assert stats["messages"] == 0

        # Add messages
        engine.context_window = [
            {"role": "user", "content": "A" * 350},  # ~100 tokens
        ]
        stats = engine._get_context_size_info()
        est = stats["estimated_tokens"]
        assert est >= 100
        # Exact is 0, so tokens should be estimated
        assert stats["tokens"] == est

        # Exact reported by LM Studio API is higher
        engine.exact_context_tokens = 250
        stats = engine._get_context_size_info()
        assert stats["tokens"] == 250
        assert stats["exact_tokens"] == 250

        # If estimated grows higher than exact (e.g. fresh tool output added before API call)
        engine.context_window.append({"role": "tool", "content": "B" * 1500})
        stats = engine._get_context_size_info()
        assert stats["tokens"] > 250
        assert stats["tokens"] == stats["estimated_tokens"]


@pytest.mark.asyncio
async def test_engine_check_context_saturation():
    """Verify _check_context_saturation triggers rollover at 95% threshold."""
    def fake_apply(engine_self, agent_name):
        engine_self.agent_config = {"new_session_on_startup": True}
        engine_self.model_key = "local/test-model"
        engine_self.model_name = "test-model"
        engine_self.provider_config = {"name": "local", "base_url": "http://localhost:1234"}
        engine_self.model_config = {"id": "test-model", "max_context_tokens": 1000}
        engine_self.context_max_tokens = 1000

    with patch.object(CecioEngine, "_apply_agent_config", new=fake_apply):
        mock_config = MagicMock()
        mock_config.get.return_value = "TestAgent"
        mock_config.get_default.return_value = "TestAgent"
        mock_config.get_dict.return_value = {}
        engine = CecioEngine(config=mock_config, client_id="cli", agent_name="TestAgent")
        engine._auto_roll_session = AsyncMock()

        # Context below 95% (e.g. 500 tokens < 950)
        rolled = await engine._check_context_saturation(MagicMock(), MagicMock(), estimated_tokens=500)
        assert not rolled
        assert not engine._auto_roll_session.called

        # Context at or above 95% (e.g. 960 >= 950)
        rolled_saturated = await engine._check_context_saturation(MagicMock(), MagicMock(), estimated_tokens=960)
        assert rolled_saturated
        assert engine._auto_roll_session.called


@pytest.mark.asyncio
async def test_preflight_saturation_guard_rolls_session():
    """Verify executor pre-flight guard prevents API call and rolls session when context >= 95%."""
    mock_engine = MagicMock()
    mock_engine.context_max_tokens = 1000
    # 95% threshold is 950 tokens
    mock_engine.context_window = []
    mock_engine.token_estimator = TokenEstimator(use_tiktoken=False)
    mock_engine._check_context_saturation = AsyncMock(return_value=False)
    mock_engine._append_session = AsyncMock()
    mock_engine._auto_roll_session = AsyncMock()
    mock_engine._print = MagicMock()
    mock_engine._print_markdown = MagicMock()

    # Pre-populate context with huge content (> 950 tokens)
    huge_prompt = "X" * 4000  # ~1142 tokens
    mock_engine.context_window = [{"role": "user", "content": huge_prompt}]

    mock_builder = MagicMock()
    mock_builder.build_system_prompt = AsyncMock(return_value="System prompt base")
    mock_engine._context_builder = mock_builder
    mock_engine.model_config = {}
    mock_engine.agent_config = {}
    mock_engine.config.get_default.return_value = 25

    mock_llm = MagicMock()
    mock_llm.call_lmstudio = AsyncMock()
    mock_engine._llm_client = mock_llm

    mock_dispatcher = MagicMock()
    mock_dispatcher.get_tools_schema.return_value = []

    executor = EngineExecutor(mock_engine)

    # Process a simple input
    await executor.process_input("Continua elaborazione", mock_dispatcher, MagicMock())

    # Pre-flight check must have detected >= 95% saturation and triggered _auto_roll_session
    assert mock_engine._auto_roll_session.called
    # call_lmstudio must NOT have been called with the overflowing payload
    assert not mock_llm.call_lmstudio.called


@pytest.mark.asyncio
async def test_tool_output_truncation_in_executor():
    """Verify that a tool producing an output > 50% of context window is truncated in executor."""
    mock_engine = MagicMock()
    mock_engine.context_max_tokens = 1000  # 50% = 500 tokens ~ 1750 chars
    mock_engine.context_window = []
    mock_engine.token_estimator = TokenEstimator(use_tiktoken=False)
    mock_engine._check_context_saturation = AsyncMock(return_value=False)
    mock_engine._append_session = AsyncMock()
    mock_engine._auto_roll_session = AsyncMock()
    mock_engine._print = MagicMock()
    mock_engine._print_markdown = MagicMock()
    mock_engine.model_config = {}
    mock_engine.agent_config = {"streaming": False}
    mock_engine.current_agent = "TestAgent"
    mock_engine.config.get_dict.return_value = {
        "read_big_file": {"keep_to_context": True}
    }
    mock_engine.config.get_default.return_value = 25

    mock_builder = MagicMock()
    mock_builder.build_system_prompt = AsyncMock(return_value="System prompt")
    mock_engine._context_builder = mock_builder

    # LLM requests tool execution
    tool_call = {
        "id": "call_big_1",
        "name": "read_big_file",
        "arguments": {}
    }
    mock_llm = MagicMock()
    mock_llm.call_lmstudio = AsyncMock(side_effect=[
        ("Eseguo lettura file...", [tool_call]),
        ("File letto!", [])
    ])
    mock_engine._llm_client = mock_llm

    # Massive tool result (10,000 characters > 1750 chars limit)
    huge_tool_data = "INIZIO_LOG_" + ("W" * 10000) + "_FINE_LOG"
    async def mock_big_tool(args):
        return huge_tool_data

    mock_tool_cfg = MagicMock()
    mock_tool_cfg.default_settings = {}
    mock_tool_cfg.func = mock_big_tool

    mock_dispatcher = MagicMock()
    mock_dispatcher.get_tool_config.return_value = mock_tool_cfg
    mock_dispatcher.get_tools_schema.return_value = []

    executor = EngineExecutor(mock_engine)
    await executor.process_input("Leggi file", mock_dispatcher, MagicMock())

    # Find the tool message in context_window
    tool_msgs = [m for m in mock_engine.context_window if m.get("role") == "tool"]
    assert len(tool_msgs) == 1
    stored_tool_content = tool_msgs[0]["content"]

    # Verify tool content was truncated
    assert len(stored_tool_content) < len(huge_tool_data)
    assert "[OUTPUT TRONCATO PER ECCESSO TOKEN:" in stored_tool_content
    assert "INIZIO_LOG_" in stored_tool_content
    assert "_FINE_LOG" in stored_tool_content

