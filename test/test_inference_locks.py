"""Unit tests for Inference Slot Pinning & Concurrency Locks subsystem.

Consolidated domain test module covering:
- core.engine.llm_client.LLMClient slot locking registry and per-slot serialization.
- Slot ID injection in _build_payload_and_headers for local vs remote endpoints.
- Background inference task synchronization, semaphore leak prevention on cancellation.
- CecioEngine._normalize_agent_config working_dir / working_directory synchronization.
"""

import asyncio
from unittest.mock import MagicMock, patch

import pytest

from core.engine.engine_manager import CecioEngine
from core.engine.llm_client import LLMClient


# ─── 1. Slot Lock Registry & Serialization ───────────────────────────────────


def test_slot_lock_registry():
    """Verify that get_slot_lock returns dedicated, persistent locks per slot_id."""
    LLMClient.reset_inference_state()
    lock_0 = LLMClient.get_slot_lock(0)
    lock_0_again = LLMClient.get_slot_lock(0)
    lock_1 = LLMClient.get_slot_lock(1)

    assert lock_0 is lock_0_again
    assert lock_0 is not lock_1
    assert isinstance(lock_0, asyncio.Lock)


@pytest.mark.asyncio
async def test_slot_lock_serialization():
    """Verify that inference_lock on the same slot serializes concurrent calls."""
    LLMClient.reset_inference_state()
    mock_engine = MagicMock()
    mock_engine.current_agent = "BradiBot"
    client = LLMClient(mock_engine)

    call_order = []

    async def worker(worker_id: int, delay: float):
        async with client.inference_lock("http://127.0.0.1:1234", slot_id=0):
            call_order.append(f"start_{worker_id}")
            await asyncio.sleep(delay)
            call_order.append(f"end_{worker_id}")

    # Launch two workers concurrently on slot 0
    t1 = asyncio.create_task(worker(1, 0.05))
    await asyncio.sleep(0.01)
    t2 = asyncio.create_task(worker(2, 0.02))

    await asyncio.gather(t1, t2)

    # Worker 1 must start and finish before Worker 2 starts
    assert call_order == ["start_1", "end_1", "start_2", "end_2"]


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


# ─── 3. Background Inference & Semaphore Synchronization ────────────────────


@pytest.mark.asyncio
async def test_inference_lock_background_cancellation_no_semaphore_leak():
    """Verify that cancelling a background task while waiting for user turns doesn't leak semaphore."""
    mock_engine = MagicMock()
    client = LLMClient(mock_engine)
    # Reset semaphore and turn count for a clean test
    LLMClient._local_semaphore = asyncio.Semaphore(1)
    LLMClient._user_turns_active = 1  # Simulate active user turn

    cancelled_raised = False

    async def background_turn():
        nonlocal cancelled_raised
        try:
            async with client.inference_lock("http://localhost:1234", is_background=True):
                await asyncio.sleep(0.1)
        except asyncio.CancelledError:
            cancelled_raised = True
            raise

    task = asyncio.create_task(background_turn())
    await asyncio.sleep(0.02)  # Give time to enter loop and wait

    # Cancel the waiting background task
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert cancelled_raised is True
    # Clean up user turn
    LLMClient._user_turns_active = 0

    # Ensure semaphore is fully available (value is 1, can be acquired immediately)
    assert LLMClient._local_semaphore._value == 1
    # Verify another task can acquire the lock
    acquired = False
    async with client.inference_lock("http://localhost:1234", is_background=False):
        acquired = True
    assert acquired is True


@pytest.mark.asyncio
async def test_inference_lock_background_proceeds_after_user_turn():
    """Verify background task waits until user turn completes, then proceeds safely."""
    mock_engine = MagicMock()
    client = LLMClient(mock_engine)
    LLMClient._local_semaphore = asyncio.Semaphore(1)
    LLMClient._user_turns_active = 1

    completed = False

    async def background_turn():
        nonlocal completed
        async with client.inference_lock("http://localhost:1234", is_background=True):
            completed = True

    task = asyncio.create_task(background_turn())
    await asyncio.sleep(0.02)
    assert completed is False  # Still waiting

    # Simulate user turn finishing
    LLMClient._user_turns_active = 0
    await asyncio.sleep(0.1)  # Allow loop to acquire and complete
    await task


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
