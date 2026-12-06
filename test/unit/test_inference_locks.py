"""Unit tests for Inference Slot Pinning & Concurrent Local Execution.

Consolidated domain test module covering:
- Slot ID injection in _build_payload_and_headers for local vs remote endpoints.
- Parallel local endpoint API execution with no global GPU lock bottleneck.
- CecioEngine._normalize_agent_config working_dir / working_directory synchronization.
"""

import asyncio
from unittest.mock import MagicMock, patch

import pytest

from core.engine.engine_manager import CecioEngine
from core.engine.llm_client import LLMClient


def _make_local_mock_engine(agent_name: str = "BradiBot") -> MagicMock:
    eng = MagicMock()
    eng.current_agent = agent_name
    eng.provider_config = {"base_url": "http://127.0.0.1:1234/v1"}
    eng.model_config = {"id": "test-model"}
    eng.model_key = "Local/test-model"
    eng.model_name = "test-model"
    eng.agent_config = {}
    eng.fallback_model_key = None
    eng.config = MagicMock()
    eng.config.get_default.return_value = None
    return eng


# ─── 1. Concurrent Local API Execution (No Global GPU Lock) ──────────────────


def test_llm_client_has_no_global_gpu_lock():
    """Verify LLMClient no longer carries global semaphore/slot lock state."""
    assert not hasattr(LLMClient, "_local_semaphore")
    assert not hasattr(LLMClient, "_user_turns_active")
    assert not hasattr(LLMClient, "_slot_locks")
    assert not hasattr(LLMClient, "inference_lock")


@pytest.mark.asyncio
async def test_local_endpoint_calls_run_concurrently_across_engines():
    """Verify concurrent call_api invocations against local endpoints overlap in parallel."""
    client_a = LLMClient(_make_local_mock_engine("BradiBot"))
    client_b = LLMClient(_make_local_mock_engine("RiccBot"))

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

    client_a._execute_stream = fake_stream
    client_b._execute_stream = fake_stream

    msgs = [{"role": "user", "content": "ciao"}]
    res_a, res_b = await asyncio.gather(
        client_a.call_api(msgs, dispatcher=None, suppress_output=True),
        client_b.call_api(msgs, dispatcher=None, suppress_output=True),
    )

    assert res_a[0] == "ok"
    assert res_b[0] == "ok"
    assert max_in_flight == 2


# ─── 2. Slot ID Payload Injection ────────────────────────────────────────────


def test_build_payload_injects_slot_id_for_local_endpoint():
    """Verify that _build_payload_and_headers injects id_slot and slot_id for local models."""
    mock_engine = MagicMock()
    mock_engine.current_agent = "BradiBot"
    mock_engine.agent_config = {}
    client = LLMClient(mock_engine)

    with patch.object(client, "get_agent_slot_id", return_value=0):
        p_cfg = {"base_url": "http://127.0.0.1:1234/v1"}
        m_cfg = {"id": "test-model"}
        url, payload, headers, _, _ = client._build_payload_and_headers(
            messages=[{"role": "user", "content": "ciao"}],
            dispatcher=None,
            p_cfg=p_cfg,
            m_cfg=m_cfg,
            m_key="test-model"
        )
        assert payload.get("id_slot") == 0
        assert payload.get("slot_id") == 0


def test_build_payload_skips_slot_id_for_remote_endpoint():
    """Verify that remote endpoints (e.g. Google Cloud) do not receive id_slot."""
    mock_engine = MagicMock()
    mock_engine.current_agent = "BradiBot"
    client = LLMClient(mock_engine)

    with patch.object(client, "get_agent_slot_id", return_value=0):
        p_cfg = {"base_url": "https://generativelanguage.googleapis.com/v1beta/openai"}
        m_cfg = {"id": "gemini-flash"}
        url, payload, headers, _, _ = client._build_payload_and_headers(
            messages=[{"role": "user", "content": "ciao"}],
            dispatcher=None,
            p_cfg=p_cfg,
            m_cfg=m_cfg,
            m_key="gemini-flash"
        )
        assert "id_slot" not in payload
        assert "slot_id" not in payload


# ─── 3. Parallel Interactive & Background Local Calls ────────────────────────


@pytest.mark.asyncio
async def test_local_endpoint_interactive_and_background_run_concurrently():
    """Verify interactive and background local calls execute concurrently without blocking."""
    client_user = LLMClient(_make_local_mock_engine("BradiBot"))
    client_bg = LLMClient(_make_local_mock_engine("RiccBot"))

    in_flight = 0
    max_in_flight = 0

    async def fake_stream(*args, **kwargs):
        nonlocal in_flight, max_in_flight
        in_flight += 1
        max_in_flight = max(max_in_flight, in_flight)
        try:
            await asyncio.sleep(0.06)
            return ("done", [], "")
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


def test_engine_manager_normalize_agent_config():
    """Verify CecioEngine normalizes and synchronizes working_dir and working_directory without dropping either."""
    # 1. Config with working_dir sets working_directory too
    cfg1 = {"working_dir": "agents/dir1"}
    norm1 = CecioEngine._normalize_agent_config(cfg1)
    assert norm1["working_dir"] == "agents/dir1"
    assert norm1["working_directory"] == "agents/dir1"

    # 2. Config with working_directory sets working_dir too
    cfg2 = {"working_directory": "agents/dir2"}
    norm2 = CecioEngine._normalize_agent_config(cfg2)
    assert norm2["working_dir"] == "agents/dir2"
    assert norm2["working_directory"] == "agents/dir2"
