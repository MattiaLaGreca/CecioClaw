"""Unit tests for Milestone M3.3 — Telemetry & Speed Metrics."""

import asyncio
import json
import time
from unittest.mock import MagicMock, AsyncMock, patch
import pytest

from core.engine.telemetry import GenerationMetrics
from core.engine.commands import CommandRouter
from core.engine.llm_client import LLMClient
from core.engine.token_estimator import TokenEstimator
from core.config import ConfigStore
from core.common.path_resolver import Paths


# ─── 1. Tests on GenerationMetrics Dataclass ─────────────────────────────────

def test_generation_metrics_defaults():
    """Verify default fields and auto-derivations."""
    m = GenerationMetrics()
    assert m.ttft_seconds == 0.0
    assert m.total_duration_seconds == 0.0
    assert m.generation_duration_seconds == 0.0
    assert m.prompt_tokens == 0
    assert m.completion_tokens == 0
    assert m.total_tokens == 0
    assert m.tokens_per_second == 0.0
    assert m.model_name == ""


def test_generation_metrics_compute_normal():
    """Verify compute factory accurately calculates throughput and durations."""
    m = GenerationMetrics.compute(
        total_duration_seconds=5.0,
        ttft_seconds=1.0,
        prompt_tokens=1500,
        completion_tokens=200,
        model_name="qwen2.5-7b",
    )
    assert m.total_duration_seconds == 5.0
    assert m.ttft_seconds == 1.0
    assert m.generation_duration_seconds == 4.0
    assert m.prompt_tokens == 1500
    assert m.completion_tokens == 200
    assert m.total_tokens == 1700
    assert pytest.approx(m.tokens_per_second, 0.01) == 50.0  # 200 / 4.0
    assert m.model_name == "qwen2.5-7b"


def test_generation_metrics_compute_zero_division_guard():
    """Verify zero duration and zero tokens do not raise ZeroDivisionError."""
    m_zero_time = GenerationMetrics.compute(
        total_duration_seconds=0.0,
        ttft_seconds=0.0,
        prompt_tokens=100,
        completion_tokens=50,
        model_name="test-model",
    )
    assert m_zero_time.tokens_per_second == 0.0
    assert m_zero_time.generation_duration_seconds == 0.0

    m_zero_tokens = GenerationMetrics.compute(
        total_duration_seconds=3.0,
        ttft_seconds=0.5,
        prompt_tokens=100,
        completion_tokens=0,
        model_name="test-model",
    )
    assert m_zero_tokens.tokens_per_second == 0.0

    m_ttft_equals_total = GenerationMetrics.compute(
        total_duration_seconds=2.0,
        ttft_seconds=2.0,
        prompt_tokens=50,
        completion_tokens=10,
        model_name="test-model",
    )
    # gen_dur == 0.0, falls back to total_dur
    assert pytest.approx(m_ttft_equals_total.tokens_per_second, 0.01) == 5.0


def test_generation_metrics_formatting():
    """Verify format_cli, format_compact, and format_telegram formatting."""
    m = GenerationMetrics.compute(
        total_duration_seconds=3.35,
        ttft_seconds=0.42,
        prompt_tokens=1450,
        completion_tokens=128,
        model_name="qwen2.5-7b",
    )

    # CLI formatting (contains ANSI dim \033[90m and ⚡)
    cli_str = m.format_cli()
    assert "\033[90m" in cli_str
    assert "\033[0m" in cli_str
    assert "⚡" in cli_str
    assert "TTFT: 420ms" in cli_str
    assert "128 tok" in cli_str
    assert "prompt: 1,450" in cli_str
    assert "3.35s" in cli_str
    assert "qwen2.5-7b" in cli_str

    # Compact formatting (no ANSI)
    compact_str = m.format_compact()
    assert "\033[" not in compact_str
    assert "⚡" in compact_str
    assert "TTFT: 420ms" in compact_str
    assert "128 tok" in compact_str
    assert "3.35s" in compact_str
    assert "qwen2.5-7b" in compact_str

    # Telegram formatting (italic HTML tags)
    tg_str = m.format_telegram()
    assert tg_str.startswith("<i>")
    assert tg_str.endswith("</i>")
    assert "⚡" in tg_str
    assert "128 tok" in tg_str


# ─── 2. Tests on LLMClient Streaming & Telemetry ────────────────────────────

class MockAsyncResponse:
    def __init__(self, lines, status_code=200):
        self.lines = lines
        self.status_code = status_code

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        pass

    async def aiter_lines(self):
        for line in self.lines:
            yield line

    async def aread(self):
        return b""


@pytest.mark.asyncio
async def test_llm_client_stream_with_server_usage():
    """Verify LLMClient extracts usage and records accurate GenerationMetrics."""
    mock_engine = MagicMock()
    mock_engine.session_id = "sess-001"
    mock_engine.client_id = "cli"
    mock_engine.exact_context_tokens = 0
    mock_engine.model_key = "LMStudio/Qwen"
    mock_engine.model_name = "qwen-test"
    mock_engine.provider_config = {"name": "LMStudio", "base_url": "http://127.0.0.1:1234"}
    mock_engine.model_config = {"id": "qwen-id", "enable_thinking": False}
    mock_engine.agent_config = {"streaming": False}
    mock_engine.config.get_default.side_effect = lambda k, default=None: True if "show_in_cli" in k else default
    mock_engine._print = MagicMock()

    client = LLMClient(mock_engine)

    sse_lines = [
        'data: {"choices": [{"delta": {"content": "Ciao, "}}]}',
        'data: {"choices": [{"delta": {"content": "come stai?"}}]}',
        'data: {"choices": [], "usage": {"prompt_tokens": 120, "completion_tokens": 8, "total_tokens": 128}}',
        'data: [DONE]'
    ]

    mock_http_client = MagicMock()
    mock_http_client.is_closed = False
    mock_http_client.stream.return_value = MockAsyncResponse(sse_lines)
    client._client = mock_http_client

    clean_content, tool_calls, reasoning = await client._execute_stream(
        url="http://127.0.0.1:1234/chat/completions",
        payload={"messages": [{"role": "user", "content": "Ciao"}]},
        headers={},
        model_id="qwen-id",
        show_thinking=False,
        suppress_output=False,
        m_name="qwen-test",
    )

    assert clean_content == "Ciao, come stai?"
    assert mock_engine.last_generation_metrics is not None
    metrics = mock_engine.last_generation_metrics
    assert metrics.prompt_tokens == 120
    assert metrics.completion_tokens == 8
    assert metrics.total_tokens == 128
    assert metrics.model_name == "qwen-test"
    assert metrics.ttft_seconds >= 0.0
    assert metrics.tokens_per_second > 0.0

    # Verify CLI telemetry line was printed
    printed_lines = [call.args[0] for call in mock_engine._print.call_args_list if call.args]
    cli_telemetry = [l for l in printed_lines if "⚡" in l]
    assert len(cli_telemetry) >= 1


@pytest.mark.asyncio
async def test_llm_client_stream_without_usage_fallback():
    """Verify fallback estimation using TokenEstimator when server does not emit usage."""
    mock_engine = MagicMock()
    mock_engine.session_id = "sess-002"
    mock_engine.client_id = "cli"
    mock_engine.exact_context_tokens = 0
    mock_engine.model_key = "LMStudio/Qwen"
    mock_engine.model_name = "qwen-no-usage"
    mock_engine.provider_config = {"name": "LMStudio", "base_url": "http://127.0.0.1:1234"}
    mock_engine.model_config = {"id": "qwen-id", "enable_thinking": False}
    mock_engine.agent_config = {"streaming": False}
    mock_engine.token_estimator = TokenEstimator(use_tiktoken=False)
    mock_engine.config.get_default.side_effect = lambda k, default=None: True if "show_in_cli" in k else default
    mock_engine._print = MagicMock()

    client = LLMClient(mock_engine)

    sse_lines = [
        'data: {"choices": [{"delta": {"content": "Risposta senza usage blocco."}}]}',
        'data: [DONE]'
    ]

    mock_http_client = MagicMock()
    mock_http_client.is_closed = False
    mock_http_client.stream.return_value = MockAsyncResponse(sse_lines)
    client._client = mock_http_client

    clean_content, tool_calls, reasoning = await client._execute_stream(
        url="http://127.0.0.1:1234/chat/completions",
        payload={"messages": [{"role": "user", "content": "Domanda di test"}]},
        headers={},
        model_id="qwen-id",
        show_thinking=False,
        suppress_output=False,
        m_name="qwen-no-usage",
    )

    assert mock_engine.last_generation_metrics is not None
    metrics = mock_engine.last_generation_metrics
    # Completion tokens estimated from "Risposta senza usage blocco."
    assert metrics.completion_tokens > 0
    # Prompt tokens estimated from messages
    assert metrics.prompt_tokens > 0
    assert metrics.total_tokens == metrics.prompt_tokens + metrics.completion_tokens


@pytest.mark.asyncio
async def test_llm_client_stream_ttft_on_reasoning_content():
    """Verify TTFT is triggered when reasoning_content arrives before text content."""
    mock_engine = MagicMock()
    mock_engine.session_id = "sess-003"
    mock_engine.client_id = "cli"
    mock_engine.exact_context_tokens = 0
    mock_engine.model_key = "LMStudio/DeepSeek"
    mock_engine.model_name = "deepseek-r1"
    mock_engine.provider_config = {"name": "LMStudio", "base_url": "http://127.0.0.1:1234"}
    mock_engine.model_config = {"id": "deepseek-id", "enable_thinking": True}
    mock_engine.agent_config = {"streaming": False}
    mock_engine.token_estimator = TokenEstimator(use_tiktoken=False)
    mock_engine.config.get_default.side_effect = lambda k, default=None: True if "show_in_cli" in k else default
    mock_engine._print = MagicMock()

    client = LLMClient(mock_engine)

    sse_lines = [
        'data: {"choices": [{"delta": {"reasoning_content": "Sto pensando al problema..."}}]}',
        'data: {"choices": [{"delta": {"content": "Ecco la soluzione."}}]}',
        'data: {"choices": [], "usage": {"prompt_tokens": 50, "completion_tokens": 15, "total_tokens": 65}}',
        'data: [DONE]'
    ]

    mock_http_client = MagicMock()
    mock_http_client.is_closed = False
    mock_http_client.stream.return_value = MockAsyncResponse(sse_lines)
    client._client = mock_http_client

    clean_content, tool_calls, reasoning = await client._execute_stream(
        url="http://127.0.0.1:1234/chat/completions",
        payload={"messages": [{"role": "user", "content": "Problema"}]},
        headers={},
        model_id="deepseek-id",
        show_thinking=True,
        suppress_output=False,
        m_name="deepseek-r1",
    )

    assert "Sto pensando" in reasoning
    assert "Ecco la soluzione" in clean_content
    metrics = mock_engine.last_generation_metrics
    assert metrics is not None
    assert metrics.ttft_seconds >= 0.0
    assert metrics.completion_tokens == 15


@pytest.mark.asyncio
async def test_llm_client_telemetry_cli_disabled_when_show_in_cli_false():
    """Verify CLI telemetry is suppressed when show_in_cli is false in config."""
    mock_engine = MagicMock()
    mock_engine.session_id = "sess-004"
    mock_engine.client_id = "cli"
    mock_engine.exact_context_tokens = 0
    mock_engine.model_key = "LMStudio/Qwen"
    mock_engine.model_name = "qwen-test"
    mock_engine.provider_config = {"name": "LMStudio", "base_url": "http://127.0.0.1:1234"}
    mock_engine.model_config = {"id": "qwen-id"}
    mock_engine.agent_config = {"streaming": False}
    mock_engine.token_estimator = TokenEstimator(use_tiktoken=False)
    # show_in_cli = False
    mock_engine.config.get_default.side_effect = lambda k, default=None: False if "show_in_cli" in k else default
    mock_engine._print = MagicMock()

    client = LLMClient(mock_engine)

    sse_lines = [
        'data: {"choices": [{"delta": {"content": "Hello world"}}]}',
        'data: [DONE]'
    ]
    mock_http_client = MagicMock()
    mock_http_client.is_closed = False
    mock_http_client.stream.return_value = MockAsyncResponse(sse_lines)
    client._client = mock_http_client

    await client._execute_stream(
        url="http://127.0.0.1:1234/chat/completions",
        payload={"messages": []},
        headers={},
        model_id="qwen-id",
        show_thinking=False,
        suppress_output=False,
    )

    # Telemetry should still be stored on engine
    assert mock_engine.last_generation_metrics is not None

    # But not printed to CLI
    printed_lines = [call.args[0] for call in mock_engine._print.call_args_list if call.args]
    cli_telemetry = [l for l in printed_lines if "⚡" in l]
    assert len(cli_telemetry) == 0


# ─── 3. Tests on /status Command Output ──────────────────────────────────────

@pytest.mark.asyncio
async def test_status_command_without_metrics():
    """Verify /status output when no generation has occurred yet (last_generation_metrics is None)."""
    mock_engine = MagicMock()
    mock_engine.current_agent = "BradiBot"
    mock_engine.session_id = "session-test"
    mock_engine.model_key = "LMStudio/Qwen"
    mock_engine.model_config = {"id": "qwen-id"}
    mock_engine.provider_config = {"name": "LMStudio", "base_url": "http://127.0.0.1:1234"}
    mock_engine.context_max_tokens = 8192
    mock_engine.last_generation_metrics = None
    mock_engine._get_context_size_info.return_value = {
        "tokens": 250,
        "exact_tokens": 0,
        "estimated_tokens": 250,
        "messages": 1,
    }

    router = CommandRouter(mock_engine)
    outputs = []
    await router._cmd_status("", None, None, reply_callback=lambda text: outputs.append(text))

    assert len(outputs) == 1
    assert "BradiBot" in outputs[0]
    assert "LMStudio/Qwen" in outputs[0]
    # No speed metrics section
    assert "⚡ Ultima Inferenza:" not in outputs[0]


@pytest.mark.asyncio
async def test_status_command_with_metrics():
    """Verify /status output includes speed metrics when last_generation_metrics is populated."""
    mock_engine = MagicMock()
    mock_engine.current_agent = "BradiBot"
    mock_engine.session_id = "session-test"
    mock_engine.model_key = "LMStudio/Qwen"
    mock_engine.model_config = {"id": "qwen-id"}
    mock_engine.provider_config = {"name": "LMStudio", "base_url": "http://127.0.0.1:1234"}
    mock_engine.context_max_tokens = 8192
    mock_engine._get_context_size_info.return_value = {
        "tokens": 1200,
        "exact_tokens": 1200,
        "estimated_tokens": 0,
        "messages": 4,
    }

    mock_engine.last_generation_metrics = GenerationMetrics.compute(
        total_duration_seconds=3.5,
        ttft_seconds=0.5,
        prompt_tokens=1000,
        completion_tokens=150,
        model_name="Qwen3.6-35b-general",
    )

    router = CommandRouter(mock_engine)
    outputs = []
    await router._cmd_status("", None, None, reply_callback=lambda text: outputs.append(text))

    assert len(outputs) == 1
    status_text = outputs[0]
    assert "⚡ Ultima Inferenza:" in status_text
    assert "50.0 tok/s" in status_text  # 150 / 3.0 = 50.0 tok/s
    assert "TTFT: 500 ms" in status_text
    assert "150 completamento / 1000 prompt" in status_text
    assert "Qwen3.6-35b-general (3.50s)" in status_text


# ─── 4. Tests on Configuration ───────────────────────────────────────────────

def test_telemetry_config_defaults_from_template():
    """Verify ConfigStore reads telemetry config defaults from config_template.yaml."""
    store = ConfigStore(Paths.config, Paths.config_template)
    show_cli = store.get("global.telemetry.show_in_cli")
    show_tg = store.get("global.telemetry.show_in_telegram")
    assert show_cli is True
    assert show_tg is False
