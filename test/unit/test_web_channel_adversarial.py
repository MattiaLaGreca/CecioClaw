"""Empirical Adversarial Stress-Tests for WebChannel, ChannelManager, and /ws/chat.

Covers:
1. Rapid start/stop cycles on WebChannel (checking socket cleanup, idempotency, dangling tasks).
2. Proactive messaging broadcast with concurrent WebSocket clients and SSE queues (plus broken client resilience).
3. Malformed WebSocket message handling on /ws/chat (invalid JSON, unknown actions, bad payloads, ping bursts).
4. ChannelManager proactive routing with WebChannel and auto-channel fallback.
5. Standalone runner imports, script verification, and subprocess startup/shutdown.
6. Supervisor active binary discovery and adversarial REST endpoints.
"""

from __future__ import annotations

import asyncio
import json
import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient

from core.channels.base_channel import BaseChannel
from core.channels.channel_manager import ChannelManager
from core.channels.web_channel import WebChannel, _run_standalone
from core.engine.supervisor import InferenceEngineSupervisor
from core.inference_monitor.app import app, monitor_state, ws_broadcast, sse_broadcast


def get_free_port() -> int:
    """Find a dynamically free TCP port on localhost."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# ─── 1. Rapid start() / stop() Lifecycle Stress Tests ─────────────────────────

@pytest.mark.asyncio
async def test_web_channel_rapid_start_stop_cycles():
    """Stress-test rapid start() and stop() cycles on WebChannel to verify socket cleanup."""
    port = get_free_port()
    channel = WebChannel(host="127.0.0.1", port=port, app=app)

    # 4 consecutive rapid start / stop cycles
    for cycle in range(4):
        await channel.start()
        assert channel.is_running is True, f"Cycle {cycle}: channel should be running"
        assert channel.server is not None

        # Verify HTTP server responds
        async with httpx.AsyncClient() as client:
            resp = await client.get(f"http://127.0.0.1:{port}/api/engine/status", timeout=2.0)
            assert resp.status_code == 200

        await channel.stop()
        assert channel.is_running is False, f"Cycle {cycle}: channel should be stopped"
        assert channel._server_task is None

    # Idempotent stop: calling stop again must not raise any exceptions
    await channel.stop()
    assert channel.is_running is False

    # Calling start twice while already running
    await channel.start()
    assert channel.is_running is True
    # Second start should be a no-op / warning
    await channel.start()
    assert channel.is_running is True
    await channel.stop()


@pytest.mark.asyncio
async def test_web_channel_port_collision_resilience():
    """WebChannel raises error and resets is_running=False when port is already bound."""
    port = get_free_port()

    # Bind the socket externally to simulate port collision
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.bind(("127.0.0.1", port))
    sock.listen(1)

    try:
        channel = WebChannel(host="127.0.0.1", port=port, app=app)
        # Patch sys.exit to prevent uvicorn aborting process, ensuring start() raises and cleans state
        with patch("sys.exit"):
            with pytest.raises(Exception):
                await channel.start()
        assert channel.is_running is False
    finally:
        sock.close()


# ─── 2. Proactive Messaging Broadcast Concurrency & Fault Tolerance ──────────

@pytest.mark.asyncio
async def test_proactive_broadcast_concurrency_and_broken_clients():
    """Verify proactive broadcast reaches multiple concurrent WS clients and SSE queues,
    and isolates faults from broken clients without crashing.
    """
    received_ws_messages: List[Dict[str, Any]] = []
    received_sse_messages: List[str] = []

    # Mock 5 healthy WS clients
    healthy_clients = []
    for i in range(5):
        mock_ws = AsyncMock()
        mock_ws.send_json = AsyncMock(side_effect=lambda data: received_ws_messages.append(data))
        healthy_clients.append(mock_ws)
        monitor_state.active_websockets.add(mock_ws)

    # Add 2 broken WS clients that raise exceptions
    broken_ws_1 = AsyncMock()
    broken_ws_1.send_json = AsyncMock(side_effect=ConnectionResetError("Socket reset by peer"))
    broken_ws_2 = AsyncMock()
    broken_ws_2.send_json = AsyncMock(side_effect=RuntimeError("Unexpected disconnect"))
    monitor_state.active_websockets.add(broken_ws_1)
    monitor_state.active_websockets.add(broken_ws_2)

    # Mock 3 SSE queues
    sse_queues = [asyncio.Queue() for _ in range(3)]
    for q in sse_queues:
        monitor_state.sse_queues.append(q)

    # Mock 1 broken SSE queue that raises on put_nowait
    broken_queue = MagicMock()
    broken_queue.put_nowait = MagicMock(side_effect=asyncio.QueueFull("Queue full"))
    monitor_state.sse_queues.append(broken_queue)

    channel = WebChannel(app=app)
    try:
        success = await channel.send_proactive_message(
            agent_name="SecurityAgent",
            text="Intrusion detected at perimeter",
            severity="critical",
            incident_id=999,
        )
        assert success is True

        # All 5 healthy clients received the broadcast
        assert len(received_ws_messages) == 5
        for msg in received_ws_messages:
            assert msg["type"] == "proactive_message"
            assert msg["agent"] == "SecurityAgent"
            assert msg["text"] == "Intrusion detected at perimeter"
            assert msg["severity"] == "critical"
            assert msg["incident_id"] == 999

        # All 3 healthy SSE queues received the broadcast
        for q in sse_queues:
            assert not q.empty()
            item = q.get_nowait()
            assert "event: proactive_message" in item
            assert "SecurityAgent" in item
            assert "Intrusion detected at perimeter" in item

    finally:
        # Cleanup
        for c in healthy_clients:
            monitor_state.active_websockets.discard(c)
        monitor_state.active_websockets.discard(broken_ws_1)
        monitor_state.active_websockets.discard(broken_ws_2)
        for q in sse_queues:
            if q in monitor_state.sse_queues:
                monitor_state.sse_queues.remove(q)
        if broken_queue in monitor_state.sse_queues:
            monitor_state.sse_queues.remove(broken_queue)


# ─── 3. Malformed WebSocket Message Handling (/ws/chat) ───────────────────────

def test_websocket_chat_malformed_messages():
    """Adversarial stress-testing of /ws/chat with malformed inputs."""
    client = TestClient(app)

    with client.websocket_connect("/ws/chat") as ws:
        # 1. Read initial connection banner
        welcome = ws.receive_json()
        assert welcome["type"] == "connected"

        # 2. Test ping / pong
        ws.send_json({"type": "ping"})
        reply = ws.receive_json()
        assert reply["type"] == "pong"

        ws.send_json({"action": "ping"})
        reply = ws.receive_json()
        assert reply["type"] == "pong"

        # 3. Non-JSON string payload -> must return error, NOT disconnect
        ws.send_text("NOT_VALID_JSON_{{[")
        err_reply = ws.receive_json()
        assert err_reply["type"] == "error"
        assert "Invalid JSON" in err_reply["message"]

        # 4. Unknown action -> must echo safely
        ws.send_json({"action": "strange_custom_action_123", "param": "val"})
        echo_reply = ws.receive_json()
        assert echo_reply["type"] == "echo"
        assert echo_reply["data"]["action"] == "strange_custom_action_123"

        # 5. Empty JSON object -> routes to chat/message
        # ProviderRouter without active engine should return error safely, not crash server
        ws.send_json({})
        turn_start = ws.receive_json()
        assert turn_start["type"] == "turn_start"
        turn_result = ws.receive_json()
        # Either turn_complete or error depending on mock/provider
        assert turn_result["type"] in ("turn_complete", "error")

        # 6. Rapid burst of 10 pings
        for i in range(10):
            ws.send_json({"type": "ping", "seq": i})
        for i in range(10):
            pong = ws.receive_json()
            assert pong["type"] == "pong"


# ─── 4. ChannelManager Routing & Auto-Fallback ────────────────────────────────

@pytest.mark.asyncio
async def test_channel_manager_web_routing_and_auto_fallback():
    """Verify ChannelManager forwards proactive messages correctly to WebChannel and auto-channel."""
    web_mock = MagicMock(spec=BaseChannel)
    web_mock.name = "web"
    web_mock.is_running = True
    web_mock.send_proactive_message = AsyncMock()

    mgr = ChannelManager([web_mock])
    assert mgr.get_channel("web") is web_mock

    # Test direct web routing
    await mgr.send_proactive_message(
        channel_name="web",
        agent_name="Analyst",
        text="Report ready",
        extra_key="test_val",
    )
    web_mock.send_proactive_message.assert_awaited_once_with(
        agent_name="Analyst",
        text="Report ready",
        chat_id=None,
        reply_markup=None,
        extra_key="test_val",
    )

    # Test auto routing when web is the only active running channel
    web_mock.send_proactive_message.reset_mock()
    await mgr.send_proactive_message(
        channel_name="auto",
        agent_name="Reporter",
        text="Auto message test",
    )
    web_mock.send_proactive_message.assert_awaited_once_with(
        agent_name="Reporter",
        text="Auto message test",
        chat_id=None,
        reply_markup=None,
    )

    # Type check validation on register_channel
    with pytest.raises(TypeError):
        mgr.register_channel("not_a_channel_object")  # type: ignore


# ─── 5. Standalone Runner & Scripts Integrity ─────────────────────────────────

def test_standalone_runner_scripts_integrity():
    """Verify run_web.bat and run_web.sh exist and target core.channels.web_channel."""
    bat_path = Path("run_web.bat")
    sh_path = Path("run_web.sh")

    assert bat_path.exists(), "run_web.bat must exist"
    assert sh_path.exists(), "run_web.sh must exist"

    bat_content = bat_path.read_text(encoding="utf-8")
    assert "core.channels.web_channel" in bat_content

    sh_content = sh_path.read_text(encoding="utf-8")
    assert "core.channels.web_channel" in sh_content


def test_standalone_runner_invocation():
    """Launch python -m core.channels.web_channel in a subprocess, verify startup and termination."""
    target_port = 8055

    # Start the standalone runner subprocess
    proc = subprocess.Popen(
        [sys.executable, "-m", "core.channels.web_channel"],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )

    try:
        # Wait up to 6 seconds for it to start listening on default port 8055
        started = False
        start_time = time.time()
        while time.time() - start_time < 6.0:
            try:
                with socket.create_connection(("127.0.0.1", target_port), timeout=0.5):
                    started = True
                    break
            except (ConnectionRefusedError, socket.timeout, OSError):
                time.sleep(0.1)

        assert started, f"Standalone runner failed to bind to port {target_port} within 6s"

        # Verify HTTP response from runner
        with httpx.Client(timeout=3.0) as client:
            resp = client.get(f"http://127.0.0.1:{target_port}/api/engine/status")
            assert resp.status_code == 200

    finally:
        # Terminate cleanly
        proc.terminate()
        try:
            proc.wait(timeout=5.0)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


# ─── 6. Supervisor Single Binary Discovery & Endpoints Stress ─────────────────

def test_supervisor_binary_endpoints_adversarial():
    """Test /api/engine/binaries and /api/engine/binaries/select endpoints with adversarial requests."""
    client = TestClient(app)

    # GET binaries must return 200 with list and active_binary
    resp = client.get("/api/engine/binaries")
    assert resp.status_code == 200
    data = resp.json()
    assert "binaries" in data
    assert "active_binary" in data

    # POST select with invalid JSON
    resp = client.post("/api/engine/binaries/select", content="INVALID JSON", headers={"Content-Type": "application/json"})
    assert resp.status_code == 400

    # POST select with empty body / missing path/binary/id
    resp = client.post("/api/engine/binaries/select", json={})
    assert resp.status_code == 400
    assert "Missing 'path', 'binary', or 'id'" in resp.json()["detail"]

    # POST select with non-existent binary ID
    resp = client.post("/api/engine/binaries/select", json={"id": "non_existent_fake_binary_id_999"})
    assert resp.status_code == 404
