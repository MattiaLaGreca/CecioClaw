"""Empirical Stress and Concurrency Tests for WebChannel and Broadcast Resilience.

Authored by Challenger 3 (Milestone 1, Iteration 2).
Covers:
1. WebChannel port collision resilience without patching sys.exit (binding external socket, verifying OSError,
   checking event loop responsiveness, and confirming recovery once port is freed).
2. ChannelManager error propagation and clean teardown during port collision.
3. Concurrent proactive broadcast under high load with mixed healthy and broken WebSocket & SSE clients.
4. Concurrent set/list mutation during active broadcast (subscribers joining/leaving while broadcast in flight).
5. Non-JSON-serializable payload resilience in proactive messaging.
6. Clean shutdown while broadcast is active.
7. Concurrent startup race condition on same port (TOCTOU analysis).
"""

from __future__ import annotations

import asyncio
import json
import socket
import sys
import time
from typing import Any, Dict, List
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from core.channels.base_channel import BaseChannel
from core.channels.channel_manager import ChannelManager
from core.channels.web_channel import WebChannel, _is_port_in_use
from core.inference_monitor.app import app, monitor_state, sse_broadcast, ws_broadcast


def get_free_port() -> int:
    """Find a dynamically free TCP port on localhost."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# ─── 1. Port Collision Resilience & Event Loop Health ────────────────────────

@pytest.mark.asyncio
async def test_port_collision_raises_oserror_cleanly_and_preserves_event_loop():
    """Verify that WebChannel.start() raises OSError cleanly when the port is already bound,
    does NOT crash or terminate the process, does NOT hang the event loop, and allows
    normal event loop execution and subsequent successful start once freed.
    """
    port = get_free_port()

    # Step 1: Bind socket externally to hold the port
    colliding_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    colliding_sock.bind(("127.0.0.1", port))
    colliding_sock.listen(1)

    channel = WebChannel(host="127.0.0.1", port=port, app=app)
    assert channel.is_running is False

    loop = asyncio.get_running_loop()

    try:
        # Step 2: Attempt start - must raise OSError directly WITHOUT patching sys.exit
        start_time = time.monotonic()
        with pytest.raises(OSError) as exc_info:
            await channel.start()
        elapsed = time.monotonic() - start_time

        # Probe should be fast (< 1.0s)
        assert elapsed < 1.0, f"Port collision probe took too long: {elapsed:.2f}s"
        assert f"Port {port} on host 127.0.0.1 is already in use" in str(exc_info.value)
        assert channel.is_running is False
        assert channel.server is None

        # Step 3: Assert event loop is healthy and responsive
        # Schedule an async timer and computation
        loop_check = False

        async def loop_heartbeat():
            nonlocal loop_check
            await asyncio.sleep(0.01)
            loop_check = True
            return 42

        result = await loop_heartbeat()
        assert loop_check is True
        assert result == 42

    finally:
        # Step 4: Free the external socket
        colliding_sock.close()

    # Step 5: Verify recovery - now start() should succeed on the freed port
    await channel.start()
    try:
        assert channel.is_running is True
        assert channel.server is not None

        # Verify it actually accepts HTTP traffic
        async with httpx.AsyncClient() as client:
            resp = await client.get(f"http://127.0.0.1:{port}/api/engine/status", timeout=2.0)
            assert resp.status_code == 200
    finally:
        await channel.stop()
        assert channel.is_running is False


@pytest.mark.asyncio
async def test_channel_manager_stop_all_on_port_collision():
    """Verify ChannelManager.start_all() cleanly stops other running channels
    if WebChannel fails during startup due to port collision.
    """
    port = get_free_port()
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", port))
    sock.listen(1)

    try:
        dummy_channel = MagicMock(spec=BaseChannel)
        dummy_channel.name = "dummy"
        dummy_channel.is_running = False

        async def dummy_start():
            dummy_channel.is_running = True

        async def dummy_stop():
            dummy_channel.is_running = False

        dummy_channel.start = AsyncMock(side_effect=dummy_start)
        dummy_channel.stop = AsyncMock(side_effect=dummy_stop)

        web_channel = WebChannel(host="127.0.0.1", port=port, app=app)
        mgr = ChannelManager([dummy_channel, web_channel])

        # start_all should raise OSError when web_channel fails
        with pytest.raises(OSError):
            await mgr.start_all()

        # ChannelManager must have invoked stop_all(), stopping dummy_channel
        assert dummy_channel.stop.awaited
        assert dummy_channel.is_running is False
        assert web_channel.is_running is False
    finally:
        sock.close()


@pytest.mark.asyncio
async def test_concurrent_channel_startup_race_isolation():
    """When two WebChannels concurrently race to claim the same unbound port,
    one claims it and the other has its collision trapped safely without crashing
    the running channel.
    """
    port = get_free_port()
    c1 = WebChannel(host="127.0.0.1", port=port, app=app)
    c2 = WebChannel(host="127.0.0.1", port=port, app=app)

    with patch("sys.exit"):
        res = await asyncio.gather(c1.start(), c2.start(), return_exceptions=True)

    running_count = sum(1 for c in (c1, c2) if c.is_running)
    stopped_count = sum(1 for c in (c1, c2) if not c.is_running)

    try:
        assert running_count == 1, f"Expected exactly 1 running channel, got {running_count}"
        assert stopped_count == 1, f"Expected exactly 1 stopped channel, got {stopped_count}"
    finally:
        await c1.stop()
        await c2.stop()


# ─── 2. Concurrent Proactive Broadcast with Broken Subscribers ───────────────

@pytest.mark.asyncio
async def test_massive_concurrent_proactive_broadcast_stress():
    """Stress test proactive broadcast with 40 total subscribers:
    - 15 healthy WebSocket clients
    - 10 broken WebSocket clients with varying failure modes
    - 10 healthy SSE queues
    - 5 broken SSE queues
    Dispatches 30 concurrent broadcast messages simultaneously via asyncio.gather.
    """
    num_healthy_ws = 15
    num_broken_ws = 10
    num_healthy_sse = 10
    num_broken_sse = 5
    num_broadcasts = 30

    healthy_ws_received: Dict[int, List[Dict[str, Any]]] = {i: [] for i in range(num_healthy_ws)}
    healthy_sse_received: Dict[int, List[str]] = {i: [] for i in range(num_healthy_sse)}

    registered_ws = []
    registered_sse = []

    # 1. Setup healthy WS
    for i in range(num_healthy_ws):
        idx = i
        mock_ws = AsyncMock()
        mock_ws.send_json = AsyncMock(side_effect=lambda data, k=idx: healthy_ws_received[k].append(data))
        monitor_state.active_websockets.add(mock_ws)
        registered_ws.append(mock_ws)

    # 2. Setup broken WS with various error types
    broken_errors = [
        ConnectionResetError("Peer reset connection"),
        RuntimeError("WS connection closed abnormally"),
        BrokenPipeError("Pipe broken"),
        TimeoutError("WS send timed out"),
        ValueError("Malformed payload framing"),
        Exception("Generic transport error"),
    ]
    for i in range(num_broken_ws):
        err = broken_errors[i % len(broken_errors)]
        mock_ws = AsyncMock()
        mock_ws.send_json = AsyncMock(side_effect=err)
        monitor_state.active_websockets.add(mock_ws)
        registered_ws.append(mock_ws)

    # 3. Setup healthy SSE queues
    for i in range(num_healthy_sse):
        q = asyncio.Queue()
        monitor_state.sse_queues.append(q)
        registered_sse.append(q)

    # 4. Setup broken SSE queues
    for i in range(num_broken_sse):
        mock_q = MagicMock()
        if i % 2 == 0:
            mock_q.put_nowait = MagicMock(side_effect=asyncio.QueueFull("Buffer saturated"))
        else:
            mock_q.put_nowait = MagicMock(side_effect=RuntimeError("Subscriber channel detached"))
        monitor_state.sse_queues.append(mock_q)
        registered_sse.append(mock_q)

    channel = WebChannel(app=app)

    try:
        # Dispatch 30 broadcasts concurrently
        broadcast_tasks = [
            channel.send_proactive_message(
                agent_name=f"Agent-{i}",
                text=f"High-priority alert #{i}",
                seq=i,
                timestamp=time.time(),
            )
            for i in range(num_broadcasts)
        ]

        results = await asyncio.gather(*broadcast_tasks, return_exceptions=True)

        # All 30 calls must return True without raising exceptions
        assert len(results) == num_broadcasts
        for idx, res in enumerate(results):
            assert res is True, f"Broadcast {idx} failed with {res}"

        # Verify all healthy WebSockets got all 30 messages
        for ws_idx, msgs in healthy_ws_received.items():
            assert len(msgs) == num_broadcasts, f"WS {ws_idx} expected {num_broadcasts} msgs, got {len(msgs)}"
            received_seqs = {m["seq"] for m in msgs}
            assert received_seqs == set(range(num_broadcasts))

        # Verify all healthy SSE queues got all 30 events
        for sse_idx, q in enumerate(registered_sse[:num_healthy_sse]):
            assert q.qsize() == num_broadcasts, f"SSE {sse_idx} expected {num_broadcasts} items, got {q.qsize()}"
            extracted_items = []
            while not q.empty():
                extracted_items.append(q.get_nowait())
            assert len(extracted_items) == num_broadcasts

    finally:
        # Cleanup state
        for ws in registered_ws:
            monitor_state.active_websockets.discard(ws)
        for sse_item in registered_sse:
            if sse_item in monitor_state.sse_queues:
                monitor_state.sse_queues.remove(sse_item)


@pytest.mark.asyncio
async def test_concurrent_subscriber_mutation_during_broadcast():
    """Verify that adding and removing subscribers concurrently while broadcasts are in-flight
    does not cause 'Set changed size during iteration' or race conditions.
    """
    stop_event = asyncio.Event()
    channel = WebChannel(app=app)
    broadcast_count = 0

    # Worker 1: Rapidly send proactive broadcasts
    async def broadcaster():
        nonlocal broadcast_count
        while not stop_event.is_set():
            await channel.send_proactive_message(
                agent_name="MutatorAgent",
                text=f"Mutation tick {broadcast_count}",
                count=broadcast_count,
            )
            broadcast_count += 1
            await asyncio.sleep(0.005)

    # Worker 2: Rapidly add and remove WebSocket subscribers
    async def ws_churn():
        while not stop_event.is_set():
            mock_ws = AsyncMock()
            mock_ws.send_json = AsyncMock()
            monitor_state.active_websockets.add(mock_ws)
            await asyncio.sleep(0.003)
            monitor_state.active_websockets.discard(mock_ws)

    # Worker 3: Rapidly add and remove SSE subscribers
    async def sse_churn():
        while not stop_event.is_set():
            q = asyncio.Queue()
            monitor_state.sse_queues.append(q)
            await asyncio.sleep(0.003)
            if q in monitor_state.sse_queues:
                monitor_state.sse_queues.remove(q)

    # Run all workers concurrently for 0.5 seconds
    churn_task = asyncio.gather(
        broadcaster(),
        ws_churn(),
        sse_churn(),
        return_exceptions=True,
    )

    await asyncio.sleep(0.5)
    stop_event.set()
    results = await churn_task

    for res in results:
        if isinstance(res, Exception):
            pytest.fail(f"Concurrent mutation during broadcast caused error: {res}")

    assert broadcast_count > 5, "Broadcaster should have completed several iterations"


@pytest.mark.asyncio
async def test_non_json_serializable_payload_resilience():
    """WebChannel.send_proactive_message must handle non-serializable objects gracefully
    by logging an error and returning False, without raising uncaught exceptions or crashing.
    """
    channel = WebChannel(app=app)

    class UnserializableObject:
        def __repr__(self):
            return "<UnserializableObject>"

    # Attempt broadcast with an un-serializable object in kwargs
    result = await channel.send_proactive_message(
        agent_name="AgentBadPayload",
        text="Testing serialization failure",
        bad_field=UnserializableObject(),
    )

    # Must return False gracefully without raising TypeError
    assert result is False


@pytest.mark.asyncio
async def test_rapid_stop_during_broadcast_activity():
    """Verify that stopping WebChannel while broadcast activity is happening
    cleans up cleanly without dangling tasks or uncaught exceptions.
    """
    port = get_free_port()
    channel = WebChannel(host="127.0.0.1", port=port, app=app)
    await channel.start()
    assert channel.is_running is True

    # Fire background broadcast task
    broadcast_task = asyncio.create_task(
        channel.send_proactive_message("AgentA", "Message right before shutdown")
    )

    # Immediately stop channel
    await channel.stop()
    assert channel.is_running is False
    assert channel.server is None or getattr(channel.server, "should_exit", False) is True

    # Broadcast task completes
    await broadcast_task
