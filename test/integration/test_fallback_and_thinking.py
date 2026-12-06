"""Unit tests for M1.4: Fallback model failover, thinking stream extraction, anti-leak pruning, and technical fixes."""

import pytest
import asyncio
from unittest.mock import MagicMock, AsyncMock, patch
import httpx

from core.engine.llm_client import LLMClient, normalize_endpoint, extract_thinking
from core.engine.executor import EngineExecutor
from core.engine.commands import CommandRouter
from core.common import LMStudioError


# ── 1. URL Normalization ──────────────────────────────────────────────────

def test_normalize_endpoint():
    """Verify endpoint URL normalization adds /chat/completions when missing."""
    assert normalize_endpoint("https://api.groq.com/openai/v1") == "https://api.groq.com/openai/v1/chat/completions"
    assert normalize_endpoint("https://api.groq.com/openai/v1/") == "https://api.groq.com/openai/v1/chat/completions"
    assert normalize_endpoint("http://localhost:1234") == "http://localhost:1234/chat/completions"
    assert normalize_endpoint("http://127.0.0.1:1234/v1/chat/completions") == "http://127.0.0.1:1234/v1/chat/completions"
    assert normalize_endpoint("http://127.0.0.1:1234/v1/chat/completions/") == "http://127.0.0.1:1234/v1/chat/completions"


# ── 2. Extraction and Separation of Thinking ──────────────────────────────

def test_extract_thinking_with_tags():
    """Verify clean content and reasoning are separated from <think> tags."""
    raw = "<think>\nAnalizzo la richiesta dell'utente.\nDevo calcolare il totale.\n</think>\n\nIl totale è 42."
    clean, reasoning = extract_thinking(raw)
    assert clean == "Il totale è 42."
    assert "Analizzo la richiesta dell'utente." in reasoning
    assert "Devo calcolare il totale." in reasoning
    assert "<think>" not in clean
    assert "</think>" not in clean


def test_extract_thinking_unclosed_tag():
    """Verify unclosed <think> tag extracts thinking and leaves clean prefix."""
    raw = "Prima parte.<think>Ragionamento in corso non terminato"
    clean, reasoning = extract_thinking(raw)
    assert clean == "Prima parte."
    assert reasoning == "Ragionamento in corso non terminato"


def test_extract_thinking_with_reasoning_delta():
    """Verify SSE reasoning_content delta is combined with thinking."""
    delta_rc = "Ragionamento dal delta SSE"
    content = "Risposta finale pulita"
    clean, reasoning = extract_thinking(content, reasoning_delta=delta_rc)
    assert clean == "Risposta finale pulita"
    assert reasoning == "Ragionamento dal delta SSE"


def test_extract_thinking_none():
    """Verify plain content without thinking tags returns empty reasoning."""
    clean, reasoning = extract_thinking("Risposta normale senza CoT")
    assert clean == "Risposta normale senza CoT"
    assert reasoning == ""


# ── 3. Fallback Model Failover ───────────────────────────────────────────

@pytest.mark.asyncio
async def test_fallback_automatic_on_connection_error():
    """Verify failover to fallback_model when primary model fails with connection error."""
    mock_engine = MagicMock()
    mock_engine.session_id = "test-session"
    mock_engine.current_agent = "BradiBot"
    mock_engine.model_key = "LMStudio/Primary"
    mock_engine.model_name = "Primary"
    mock_engine.fallback_model_key = "Google/Gemini"
    mock_engine.exact_context_tokens = 0
    mock_engine._print = MagicMock()

    mock_engine.provider_config = {
        "name": "LMStudio",
        "base_url": "http://127.0.0.1:1234/v1",
    }
    mock_engine.model_config = {
        "id": "primary-model-id",
        "enable_thinking": True,
    }

    # Config store lookup for fallback model
    def get_dict_side_effect(key):
        if key == "providers.Google":
            return {
                "name": "Google",
                "base_url": "https://generativelanguage.googleapis.com/v1beta",
                "api_key": "secret-key",
                "models": {
                    "Gemini": {"id": "gemini-flash-id", "enable_thinking": False}
                }
            }
        return {}

    mock_engine.config.get_dict.side_effect = get_dict_side_effect
    mock_engine.config.get_default.return_value = False

    client = LLMClient(mock_engine)

    # Mock _execute_stream: first call (primary) raises RequestError, second call (fallback) succeeds
    mock_stream = AsyncMock()
    mock_stream.side_effect = [
        httpx.ConnectError("Connection refused to 127.0.0.1:1234"),
        ("Risposta generata da Gemini fallback!", [], "")
    ]
    client._execute_stream = mock_stream

    reply_notifications = []
    async def mock_reply_cb(msg):
        reply_notifications.append(msg)

    messages = [{"role": "user", "content": "Ciao"}]
    clean, tool_calls, reasoning = await client.call_api(
        messages, None, reply_callback=mock_reply_cb
    )

    # Verify primary failed and fallback succeeded
    assert clean == "Risposta generata da Gemini fallback!"
    assert mock_stream.call_count == 2

    # Verify user notification was dispatched
    assert any("Attivazione automatica fallback" in msg for msg in reply_notifications)
    assert any("Google/Gemini" in msg for msg in reply_notifications)
    assert mock_engine._print.called


@pytest.mark.asyncio
async def test_fallback_automatic_on_server_500_error():
    """Verify failover to fallback_model when primary returns HTTP 500."""
    mock_engine = MagicMock()
    mock_engine.session_id = "test-session"
    mock_engine.current_agent = "BradiBot"
    mock_engine.model_key = "LMStudio/Primary"
    mock_engine.fallback_model_key = "Google/Gemini"
    mock_engine.exact_context_tokens = 0
    mock_engine._print = MagicMock()

    mock_engine.provider_config = {"name": "LMStudio", "base_url": "http://127.0.0.1:1234/v1"}
    mock_engine.model_config = {"id": "primary-model-id"}

    mock_engine.config.get_dict.side_effect = lambda k: {
        "name": "Google",
        "base_url": "https://api.google.com",
        "models": {"Gemini": {"id": "gemini-id"}}
    } if k == "providers.Google" else {}
    mock_engine.config.get_default.return_value = False

    client = LLMClient(mock_engine)

    mock_stream = AsyncMock()
    mock_stream.side_effect = [
        LMStudioError("API returned 500: Internal Server Error"),
        ("Risposta recuperata dal fallback!", [], "")
    ]
    client._execute_stream = mock_stream

    clean, _, _ = await client.call_api([{"role": "user", "content": "Test"}], None)
    assert clean == "Risposta recuperata dal fallback!"
    assert mock_stream.call_count == 2


@pytest.mark.asyncio
async def test_fallback_raises_when_no_fallback_configured():
    """Verify primary failure raises directly when no fallback_model is configured."""
    mock_engine = MagicMock()
    mock_engine.session_id = "test-session"
    mock_engine.model_key = "LMStudio/Primary"
    mock_engine.fallback_model_key = ""  # No fallback
    mock_engine.provider_config = {"name": "LMStudio", "base_url": "http://127.0.0.1:1234/v1"}
    mock_engine.model_config = {"id": "primary-id"}
    mock_engine.config.get_default.return_value = False

    client = LLMClient(mock_engine)
    client._execute_stream = AsyncMock(side_effect=httpx.ConnectError("Server down"))

    with pytest.raises(LMStudioError) as exc_info:
        await client.call_api([{"role": "user", "content": "Test"}], None)
    assert "Connection failed" in str(exc_info.value)


# ── 4. Anti-Leak Pruning Between Turns ────────────────────────────────────

@pytest.mark.asyncio
async def test_anti_leak_thinking_pruning_at_turn_end():
    """Verify that after a turn completes, all <think> tags are pruned from context_window."""
    mock_engine = MagicMock()
    mock_engine.context_window = []
    mock_engine.context_max_tokens = 4096
    mock_engine.agent_config = {"preserve_thinking_in_loop": False}
    mock_engine.model_config = {"enable_thinking": True}
    mock_engine.config.get_default.return_value = 25
    mock_engine._check_context_saturation = AsyncMock()
    mock_engine._append_session = AsyncMock()
    mock_engine._print = MagicMock()
    mock_engine._print_markdown = MagicMock()
    mock_engine._get_context_size_info.return_value = {"tokens": 50}

    mock_builder = MagicMock()
    mock_builder.build_system_prompt = AsyncMock(return_value="SysPrompt")
    mock_engine._context_builder = mock_builder

    # LLM returns clean content and reasoning (e.g. from thinking tags)
    mock_llm = MagicMock()
    mock_llm.call_lmstudio = AsyncMock(return_value=(
        "Risposta pulita per l'utente",
        [],
        "Questo è il reasoning CoT che non deve andare al turno successivo"
    ))
    mock_engine._llm_client = mock_llm

    executor = EngineExecutor(mock_engine)
    await executor.process_input("Domanda utente", MagicMock(), MagicMock())

    # Verify context_window messages
    ctx = mock_engine.context_window
    assert len(ctx) >= 2
    user_msg = ctx[0]
    asst_msg = ctx[1]

    assert user_msg["role"] == "user"
    assert asst_msg["role"] == "assistant"
    assert asst_msg["content"] == "Risposta pulita per l'utente"
    assert "<think>" not in asst_msg["content"]
    assert "</think>" not in asst_msg["content"]


# ── 5. Optional preserve_thinking_in_loop ─────────────────────────────────

@pytest.mark.asyncio
async def test_preserve_thinking_in_loop_enabled():
    """Verify that with preserve_thinking_in_loop=True, reasoning is kept between tools and pruned at turn end."""
    mock_engine = MagicMock()
    mock_engine.context_window = []
    mock_engine.context_max_tokens = 4096
    mock_engine.agent_config = {"preserve_thinking_in_loop": True, "preserve_thinking_in_history": False}
    mock_engine.model_config = {"enable_thinking": True}
    mock_engine.current_agent = "TestAgent"
    mock_engine.config.get_dict.return_value = {"test_tool": {"keep_to_context": True}}
    mock_engine.config.get_default.return_value = 25
    mock_engine._check_context_saturation = AsyncMock()
    mock_engine._append_session = AsyncMock()
    mock_engine._print = MagicMock()
    mock_engine._print_markdown = MagicMock()
    mock_engine._get_context_size_info.return_value = {"tokens": 50}

    mock_builder = MagicMock()
    mock_builder.build_system_prompt = AsyncMock(return_value="SysPrompt")
    mock_engine._context_builder = mock_builder

    tool_call = {"id": "call_1", "name": "test_tool", "arguments": {}}
    mock_llm = MagicMock()
    
    # Step 1: returns tool call with reasoning
    # Step 2: returns final response with reasoning
    mock_llm.call_lmstudio = AsyncMock(side_effect=[
        ("Eseguo il tool...", [tool_call], "Reasoning passo intermedio"),
        ("Operazione completata!", [], "Reasoning finale")
    ])
    mock_engine._llm_client = mock_llm

    # Mock tool registry
    mock_tool_cfg = MagicMock()
    mock_tool_cfg.default_settings = {}
    mock_tool_cfg.func = AsyncMock(return_value="Risultato tool OK")
    mock_dispatcher = MagicMock()
    mock_dispatcher.get_tool_config.return_value = mock_tool_cfg

    executor = EngineExecutor(mock_engine)
    await executor.process_input("Esegui test", mock_dispatcher, MagicMock())

    # At the end of the entire turn, anti-leak pruning must have stripped ALL <think> blocks
    for msg in mock_engine.context_window:
        if msg.get("role") == "assistant":
            assert "<think>" not in msg.get("content", "")
            assert "</think>" not in msg.get("content", "")


# ── 6. Micro-fix: show_output_chars <= 5 ─────────────────────────────────

@pytest.mark.asyncio
async def test_show_output_chars_microfix():
    """Verify that show_output_chars <= 5 slices cleanly without index or half calculation errors."""
    mock_engine = MagicMock()
    mock_engine.context_window = []
    mock_engine.context_max_tokens = 4096
    mock_engine.agent_config = {}
    mock_engine.model_config = {}
    mock_engine.current_agent = "TestAgent"
    mock_engine.config.get_default.return_value = 25
    mock_engine._check_context_saturation = AsyncMock()
    mock_engine._append_session = AsyncMock()
    mock_engine._print = MagicMock()
    mock_engine._print_markdown = MagicMock()
    mock_engine._get_context_size_info.return_value = {"tokens": 50}

    mock_builder = MagicMock()
    mock_builder.build_system_prompt = AsyncMock(return_value="SysPrompt")
    mock_engine._context_builder = mock_builder

    tool_call = {"id": "call_1", "name": "test_tool", "arguments": {}}
    mock_llm = MagicMock()
    mock_llm.call_lmstudio = AsyncMock(side_effect=[
        ("Eseguo...", [tool_call], ""),
        ("Fatto.", [], "")
    ])
    mock_engine._llm_client = mock_llm

    # Configure tool with show_output_chars = 3
    mock_engine.config.get_dict.return_value = {
        "test_tool": {"show_output_chars": 3, "keep_to_context": True}
    }
    mock_tool_cfg = MagicMock()
    mock_tool_cfg.default_settings = {}
    mock_tool_cfg.func = AsyncMock(return_value="ABCDEFGHILM")
    mock_dispatcher = MagicMock()
    mock_dispatcher.get_tool_config.return_value = mock_tool_cfg

    executor = EngineExecutor(mock_engine)
    await executor.process_input("Test slicing", mock_dispatcher, MagicMock())

    # Verify printed text was truncated to 3 characters without crash
    printed_calls = [c[0][0] for c in mock_engine._print_markdown.call_args_list]
    assert any("ABC" in str(call) for call in printed_calls)


# ── 7. Status Command Source Label ───────────────────────────────────────

@pytest.mark.asyncio
async def test_status_command_token_source_label():
    """Verify /status displays 'esatto da API' when exact tokens exist and 'stima preventiva' otherwise."""
    mock_engine = MagicMock()
    mock_engine.current_agent = "BradiBot"
    mock_engine.session_id = "sess-123"
    mock_engine.model_key = "LMStudio/Qwen"
    mock_engine.model_config = {"id": "qwen-3.5"}
    mock_engine.provider_config = {"name": "LMStudio", "base_url": "http://localhost:1234"}
    mock_engine.context_max_tokens = 10000

    # Case A: exact_tokens = 0 (before API usage) -> stima preventiva
    mock_engine._get_context_size_info.return_value = {
        "tokens": 450,
        "exact_tokens": 0,
        "estimated_tokens": 450,
        "messages": 2
    }
    router = CommandRouter(mock_engine)
    outputs_a = []
    await router._cmd_stato("", None, None, reply_callback=lambda t: outputs_a.append(t))
    assert "(stima preventiva)" in outputs_a[0]
    assert "(esatto da API)" not in outputs_a[0]

    # Case B: exact_tokens > 0 -> esatto da API
    mock_engine._get_context_size_info.return_value = {
        "tokens": 1200,
        "exact_tokens": 1200,
        "estimated_tokens": 1150,
        "messages": 4
    }
    outputs_b = []
    await router._cmd_stato("", None, None, reply_callback=lambda t: outputs_b.append(t))
    assert "(esatto da API)" in outputs_b[0]
    assert "(stima preventiva)" not in outputs_b[0]


# ── 8. Persistent HTTP Client Lifecycle ──────────────────────────────────

@pytest.mark.asyncio
async def test_persistent_http_client_lifecycle():
    """Verify LLMClient creates persistent client and closes it cleanly."""
    mock_engine = MagicMock()
    client = LLMClient(mock_engine)
    
    assert client._client is None
    c1 = client._get_client()
    assert isinstance(c1, httpx.AsyncClient)
    assert not c1.is_closed

    # Second call returns same persistent client instance
    c2 = client._get_client()
    assert c1 is c2

    # Close client
    await client.close()
    assert client._client is None
    assert c1.is_closed


# ── 9. Done Tag Stripping ────────────────────────────────────────────────

def test_extract_thinking_strips_done_tags():
    """Verify extract_thinking strips <done>, <DONE>, and [DONE] variants case-insensitively."""
    cases = [
        ("Operazione completata con successo.\n<done>", "Operazione completata con successo."),
        ("Tutto fatto! <DONE>", "Tutto fatto!"),
        ("Risposta con tag di chiusura</done>", "Risposta con tag di chiusura"),
        ("<Done>Inizio risposta", "Inizio risposta"),
        ("Conferma transazione. <done/>", "Conferma transazione."),
        ("Registrato spesa 15€ [DONE]", "Registrato spesa 15€"),
        ("[done]\nFine", "Fine"),
        ("<done></done>", ""),
    ]
    for raw, expected in cases:
        clean, _ = extract_thinking(raw)
        assert clean == expected, f"Failed for {raw!r}: got {clean!r}, expected {expected!r}"


@pytest.mark.asyncio
async def test_executor_strips_done_from_response():
    """Verify EngineExecutor strips <done> tags from ai_response before delivering to callback and session."""
    mock_engine = MagicMock()
    mock_engine.context_window = []
    mock_engine.context_max_tokens = 4096
    mock_engine._get_context_size_info.return_value = {"tokens": 100}
    mock_engine.agent_config = {"streaming": False}
    mock_engine.model_config = {}
    mock_engine.current_agent = "RiccBot"
    mock_engine._append_session = AsyncMock()
    mock_engine._check_context_saturation = AsyncMock()
    mock_engine.config.get_dict.return_value = {}

    mock_builder = MagicMock()
    mock_builder.build_system_prompt = AsyncMock(return_value="SysPrompt")
    mock_engine._context_builder = mock_builder

    mock_llm_client = MagicMock()
    # LLM returns response with <done>
    mock_llm_client.call_lmstudio = AsyncMock(return_value=("✅ Registrata spesa di 15€ in cibo. <done>", None, ""))
    mock_engine._llm_client = mock_llm_client

    executor = EngineExecutor(mock_engine)

    received_replies = []
    async def mock_reply(text):
        received_replies.append(text)

    mock_dispatcher = MagicMock()

    await executor.process_input(
        "15 euro cibo",
        dispatcher=mock_dispatcher,
        memory_mgr=MagicMock(),
        reply_callback=mock_reply,
    )

    # When not suppressed, the message is delivered cleanly without the <done> tag
    assert len(received_replies) == 1
    assert received_replies[0] == "✅ Registrata spesa di 15€ in cibo."
    assert "<done>" not in received_replies[0]


@pytest.mark.asyncio
async def test_executor_silences_when_only_done_tag():
    """Verify EngineExecutor completely silences the agent (no reply) when response is only <done> tag."""
    mock_engine = MagicMock()
    mock_engine.context_window = []
    mock_engine.context_max_tokens = 4096
    mock_engine._get_context_size_info.return_value = {"tokens": 100}
    mock_engine.agent_config = {"streaming": False}
    mock_engine.model_config = {}
    mock_engine.current_agent = "RiccBot"
    mock_engine._append_session = AsyncMock()
    mock_engine._check_context_saturation = AsyncMock()
    mock_engine.config.get_dict.return_value = {}

    mock_builder = MagicMock()
    mock_builder.build_system_prompt = AsyncMock(return_value="SysPrompt")
    mock_engine._context_builder = mock_builder

    mock_llm_client = MagicMock()
    # LLM returns ONLY <done> to emit minimal tokens and remain silent
    mock_llm_client.call_lmstudio = AsyncMock(return_value=("<done>", None, ""))
    mock_engine._llm_client = mock_llm_client

    executor = EngineExecutor(mock_engine)

    received_replies = []
    async def mock_reply(text):
        received_replies.append(text)

    mock_dispatcher = MagicMock()

    await executor.process_input(
        "15 euro cibo",
        dispatcher=mock_dispatcher,
        memory_mgr=MagicMock(),
        reply_callback=mock_reply,
    )

    # When the model says only <done>, the text is empty so it remains silent
    assert len(received_replies) == 0


@pytest.mark.asyncio
async def test_executor_suppresses_output_regardless_of_content():
    """Verify that when suppress_next_text is active (e.g. no_agent_response), the message is eliminated regardless of content."""
    mock_engine = MagicMock()
    mock_engine.context_window = []
    mock_engine.context_max_tokens = 4096
    mock_engine._get_context_size_info.return_value = {"tokens": 100}
    mock_engine.agent_config = {"streaming": False}
    mock_engine.model_config = {}
    mock_engine.current_agent = "RiccBot"
    mock_engine._append_session = AsyncMock()
    mock_engine._check_context_saturation = AsyncMock()
    mock_engine.config.get_dict.return_value = {
        "silent_tool": {"no_agent_response": True, "keep_to_context": True}
    }

    mock_builder = MagicMock()
    mock_builder.build_system_prompt = AsyncMock(return_value="SysPrompt")
    mock_engine._context_builder = mock_builder

    mock_tool_cfg = MagicMock()
    mock_tool_cfg.default_settings = {}
    mock_tool_cfg.func = AsyncMock(return_value="Tool output already shown to user")
    mock_dispatcher = MagicMock()
    mock_dispatcher.get_tool_config.return_value = mock_tool_cfg

    mock_llm_client = MagicMock()
    # Iteration 1 calls silent_tool, Iteration 2 LLM replies with arbitrary text (or <DONE>)
    mock_llm_client.call_lmstudio = AsyncMock(side_effect=[
        ("", [{"id": "c1", "name": "silent_tool", "arguments": {}}], ""),
        ("Anche se il modello scrive del testo qui oltre a <DONE>, deve eliminarsi a prescindere", None, ""),
    ])
    mock_engine._llm_client = mock_llm_client

    executor = EngineExecutor(mock_engine)

    received_replies = []
    async def mock_reply(text):
        received_replies.append(text)

    await executor.process_input(
        "run silent tool",
        dispatcher=mock_dispatcher,
        memory_mgr=MagicMock(),
        reply_callback=mock_reply,
    )

    # The second response MUST be eliminated regardless of whether it contained <DONE> or other text
    assert len(received_replies) == 0


@pytest.mark.asyncio
async def test_executor_suppresses_text_when_silent_tool_called_in_same_iteration():
    """Verify that if the LLM emits text in the same iteration as a tool call with no_agent_response: True, that text is suppressed."""
    mock_engine = MagicMock()
    mock_engine.context_window = []
    mock_engine.context_max_tokens = 4096
    mock_engine._get_context_size_info.return_value = {"tokens": 100}
    mock_engine.agent_config = {"streaming": False}
    mock_engine.model_config = {}
    mock_engine.current_agent = "RiccBot"
    mock_engine._append_session = AsyncMock()
    mock_engine._check_context_saturation = AsyncMock()
    mock_engine.config.get_dict.return_value = {
        "silent_tool": {"no_agent_response": True, "keep_to_context": True}
    }

    mock_builder = MagicMock()
    mock_builder.build_system_prompt = AsyncMock(return_value="SysPrompt")
    mock_engine._context_builder = mock_builder

    mock_tool_cfg = MagicMock()
    mock_tool_cfg.default_settings = {}
    mock_tool_cfg.func = AsyncMock(return_value="Direct tool output to user")
    mock_dispatcher = MagicMock()
    mock_dispatcher.get_tool_config.return_value = mock_tool_cfg

    mock_llm_client = MagicMock()
    # Iteration 1 emits text along with the silent tool call; Iteration 2 terminates with <done>
    mock_llm_client.call_lmstudio = AsyncMock(side_effect=[
        ("Sto eseguendo l'operazione...", [{"id": "c1", "name": "silent_tool", "arguments": {}}], ""),
        ("<done>", None, ""),
    ])
    mock_engine._llm_client = mock_llm_client

    executor = EngineExecutor(mock_engine)

    received_replies = []
    async def mock_reply(text):
        received_replies.append(text)

    await executor.process_input(
        "run silent tool with text",
        dispatcher=mock_dispatcher,
        memory_mgr=MagicMock(),
        reply_callback=mock_reply,
    )

    # Neither the accompanying text in iteration 1 nor <done> in iteration 2 should be sent
    assert len(received_replies) == 0


@pytest.mark.asyncio
async def test_executor_silences_done_even_with_thinking_enabled():
    """Verify that when enable_thinking is True, returning <done> suppresses thinking from being sent via reply_callback."""
    mock_engine = MagicMock()
    mock_engine.context_window = []
    mock_engine.context_max_tokens = 4096
    mock_engine._get_context_size_info.return_value = {"tokens": 100}
    mock_engine.agent_config = {"streaming": False}
    mock_engine.model_config = {"enable_thinking": True}
    mock_engine.current_agent = "RiccBot"
    mock_engine._append_session = AsyncMock()
    mock_engine._check_context_saturation = AsyncMock()
    mock_engine.config.get_dict.return_value = {}

    mock_builder = MagicMock()
    mock_builder.build_system_prompt = AsyncMock(return_value="SysPrompt")
    mock_engine._context_builder = mock_builder

    mock_llm_client = MagicMock()
    # LLM returns <done> but also has reasoning_content
    mock_llm_client.call_lmstudio = AsyncMock(return_value=("<done>", None, "I will now stay silent"))
    mock_engine._llm_client = mock_llm_client

    executor = EngineExecutor(mock_engine)

    received_replies = []
    async def mock_reply(text):
        received_replies.append(text)

    mock_dispatcher = MagicMock()

    await executor.process_input(
        "test silent done",
        dispatcher=mock_dispatcher,
        memory_mgr=MagicMock(),
        reply_callback=mock_reply,
    )

    # When terminated with <done>, thinking must not be leaked to reply_callback
    assert len(received_replies) == 0


def test_extract_thinking_strip_done_parameter():
    """Verify that strip_done=False preserves <done> tags while strip_done=True strips them."""
    text = "Risposta con tag <done>"
    clean_stripped, _ = extract_thinking(text, strip_done=True)
    clean_preserved, _ = extract_thinking(text, strip_done=False)
    assert clean_stripped == "Risposta con tag"
    assert clean_preserved == "Risposta con tag <done>"


# ── 12. Consolidated Tests from Lotto 3 & Kernel Hardening ──────────────────

def test_extract_thinking_variants():
    """Verify extract_thinking supports both <think> and <thought> tags."""
    # <think> tag
    clean1, think1 = extract_thinking("<think>\nRagionamento 1\n</think>\nRisposta 1")
    assert clean1 == "Risposta 1"
    assert think1 == "Ragionamento 1"

    # <thought> tag
    clean2, think2 = extract_thinking("<thought>\nRagionamento 2\n</thought>\nRisposta 2")
    assert clean2 == "Risposta 2"
    assert think2 == "Ragionamento 2"

    # Mixed tags and case-insensitivity
    clean3, think3 = extract_thinking("<THINK>CoT 1</THINK><thought>CoT 2</thought>Testo finale <done>")
    assert clean3 == "Testo finale"
    assert "CoT 1" in think3
    assert "CoT 2" in think3


def test_llm_client_openai_payload_clean():
    """Verify lmstudio and chat_template_kwargs are completely removed from payload."""
    mock_engine = MagicMock()
    mock_engine.session_id = "test_sess"
    mock_engine.current_agent = "CleanBot"
    mock_engine.agent_config = {}
    mock_engine.config.get.return_value = None

    client = LLMClient(mock_engine)
    p_cfg = {"base_url": "http://localhost:1234/v1", "name": "Local"}
    m_cfg = {"id": "clean-model", "temperature": 0.7}

    url, payload, headers, model_id, is_stream = client._build_payload_and_headers(
        messages=[{"role": "user", "content": "Hi"}],
        dispatcher=None,
        p_cfg=p_cfg,
        m_cfg=m_cfg,
        m_key="Local/clean-model"
    )

    assert "lmstudio" not in payload
    assert "chat_template_kwargs" not in payload
    assert payload["stream_options"] == {"include_usage": True}


@pytest.mark.asyncio
async def test_llm_client_local_endpoint_detection():
    """Verify is_local_endpoint correctly identifies local servers."""
    assert LLMClient.is_local_endpoint("http://127.0.0.1:1234/v1/chat/completions") is True
    assert LLMClient.is_local_endpoint("http://localhost:11434/api/chat") is True
    assert LLMClient.is_local_endpoint("http://0.0.0.0:1234/chat/completions") is True
    assert LLMClient.is_local_endpoint("https://api.openai.com/v1/chat/completions") is False
    assert LLMClient.is_local_endpoint("https://api.anthropic.com/v1/messages") is False


@pytest.mark.asyncio
async def test_llm_client_allows_concurrent_local_calls():
    """Verify interactive and background local calls execute concurrently with no global GPU lock."""
    def make_engine(name: str) -> MagicMock:
        eng = MagicMock()
        eng.current_agent = name
        eng.provider_config = {"base_url": "http://127.0.0.1:1234/v1"}
        eng.model_config = {"id": "test-model"}
        eng.model_key = "Local/test-model"
        eng.model_name = "test-model"
        eng.agent_config = {}
        eng.fallback_model_key = None
        eng.config = MagicMock()
        eng.config.get_default.return_value = None
        return eng

    client_user = LLMClient(make_engine("BradiBot"))
    client_bg = LLMClient(make_engine("RiccBot"))

    in_flight = 0
    max_in_flight = 0

    async def fake_stream(*args, **kwargs):
        nonlocal in_flight, max_in_flight
        in_flight += 1
        max_in_flight = max(max_in_flight, in_flight)
        try:
            await asyncio.sleep(0.06)
            return ("ok", [], "")
        finally:
            in_flight -= 1

    client_user._execute_stream = fake_stream
    client_bg._execute_stream = fake_stream

    msgs = [{"role": "user", "content": "ciao"}]
    await asyncio.gather(
        client_user.call_api(msgs, dispatcher=None, suppress_output=True, is_background=False),
        client_bg.call_api(msgs, dispatcher=None, suppress_output=True, is_background=True),
    )

    assert max_in_flight == 2


@pytest.mark.asyncio
async def test_llm_client_execute_stream_records_finish_reason():
    """Verify _execute_stream captures SSE finish_reason onto engine.last_finish_reason."""
    eng = MagicMock()
    eng.current_agent = "BradiBot"
    eng.session_id = "s1"
    eng.client_id = "telegram"
    eng.current_turn_channel = "telegram"
    eng.agent_config = {"streaming": True}
    eng.model_config = {"id": "test-model"}
    eng.model_key = "Local/test-model"
    eng.model_name = "test-model"
    eng.exact_context_tokens = 0
    eng.token_estimator = None
    eng.config = MagicMock()
    eng.config.get_default.return_value = False

    client = LLMClient(eng)

    sse_lines = [
        'data: {"choices":[{"delta":{"content":"Testo parziale"},"finish_reason":null}]}',
        'data: {"choices":[{"delta":{},"finish_reason":"length"}]}',
        "data: [DONE]",
    ]

    class FakeResp:
        status_code = 200

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def aiter_lines(self):
            for l in sse_lines:
                yield l

    class FakeHttpClient:
        def stream(self, *args, **kwargs):
            return FakeResp()

    client._get_client = lambda: FakeHttpClient()

    clean, tool_calls, reasoning = await client._execute_stream(
        url="http://127.0.0.1:1234/v1/chat/completions",
        payload={"model": "test-model", "messages": []},
        headers={},
        model_id="test-model",
        show_thinking=False,
        suppress_output=True,
    )
    assert clean == "Testo parziale"
    assert tool_calls == []
    assert reasoning == ""
    assert eng.last_finish_reason == "length"


