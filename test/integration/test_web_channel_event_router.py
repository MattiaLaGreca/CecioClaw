"""Integration tests for Web Station as a full third channel routed via EventRouter / daemon IPC."""

import asyncio
import json
import socket
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi.testclient import TestClient

from core.channels import CLIChannel, EventRouter, WebChannel
from core.channels.web.app import app, get_event_router, set_event_router
from core.common import Paths
from core.config import ConfigStore
from core.dispatcher import ToolDispatcher
from core.engine.concurrency import AgentConcurrencyQueue
from core.memory import MemoryManager


def _get_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def web_router_workspace(tmp_path):
    """Create an isolated two-agent workspace with restored Paths, router binding, and locks."""
    saved_root = Paths.root
    saved_sessions = Paths.sessions
    saved_config = Paths.config
    Paths.root = tmp_path
    Paths.sessions = tmp_path / "sessions"
    Paths.config = tmp_path / "config.yaml"
    AgentConcurrencyQueue.reset()
    set_event_router(None)

    cfg_file = tmp_path / "config.yaml"
    tmpl_file = tmp_path / "config.template.yaml"
    tmpl_file.write_text(
        "global:\n  default_agent: BradiBot\n  default_model: Local/Qwen\n",
        encoding="utf-8",
    )
    cfg_file.write_text(
        """
global:
  default_agent: BradiBot
  default_model: Local/Qwen
  max_tokens: 4096
providers:
  Local:
    base_url: "http://127.0.0.1:1234/v1"
    models:
      Qwen:
        id: "qwen-9b"
        max_context_tokens: 8192
      DeepSeek:
        id: "deepseek-r1"
        max_context_tokens: 16384
agents:
  BradiBot:
    description: "Assistente principale"
    model: "Local/Qwen"
    working_dir: "agents/BradiBot"
    new_session_on_startup: false
  RiccBot:
    description: "Assistente contabile"
    model: "Local/DeepSeek"
    working_dir: "agents/RiccBot"
    new_session_on_startup: false
""",
        encoding="utf-8",
    )
    (tmp_path / "agents" / "BradiBot").mkdir(parents=True, exist_ok=True)
    (tmp_path / "agents" / "RiccBot").mkdir(parents=True, exist_ok=True)
    (tmp_path / "sessions").mkdir(parents=True, exist_ok=True)

    store = ConfigStore(config_path=cfg_file, template_path=tmpl_file)
    yield tmp_path, store

    set_event_router(None)
    AgentConcurrencyQueue.reset()
    Paths.root = saved_root
    Paths.sessions = saved_sessions
    Paths.config = saved_config


@pytest.mark.asyncio
async def test_web_chat_rest_shares_context_and_session_with_telegram(web_router_workspace):
    """Telegram and Web Station POST /api/chat share the same CecioEngine, context, and .jsonl session."""
    tmp_path, store = web_router_workspace
    dispatcher = ToolDispatcher()
    mem_mgr = MemoryManager(store)
    router = EventRouter(
        config_store=store,
        dispatcher=dispatcher,
        memory_mgr=mem_mgr,
        sessions_dir=tmp_path / "sessions",
    )
    set_event_router(router)

    bradi = router.get_engine("BradiBot")
    seen_histories: list[list[str]] = []

    async def fake_llm(messages, *args, **kwargs):
        seen_histories.append([str(m.get("content", "")) for m in messages if m.get("role") == "user"])
        return ("Risposta condivisa BradiBot", None, "")

    bradi._llm_client.call_lmstudio = fake_llm

    try:
        # 1. Turn from Telegram
        await router.dispatch_input("BradiBot", "Messaggio da Telegram", channel="telegram")

        # 2. Turn from Web Station REST /api/chat
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            agents_resp = await client.get("/api/agents")
            assert agents_resp.status_code == 200
            agents_data = agents_resp.json()
            assert agents_data["daemon_connected"] is True
            assert agents_data["transport"] == "in_process"
            assert [a["name"] for a in agents_data["agents"]] == ["BradiBot", "RiccBot"]

            chat_resp = await client.post(
                "/api/chat",
                json={"agent": "BradiBot", "text": "Messaggio da Web Station"},
            )
            assert chat_resp.status_code == 200
            chat_data = chat_resp.json()
            assert chat_data["mode"] == "agent"
            assert chat_data["agent"] == "BradiBot"
            assert chat_data["channel"] == "web"
            assert "Risposta condivisa BradiBot" in chat_data["content"]

            hist_resp = await client.get("/api/agents/BradiBot/history")
            assert hist_resp.status_code == 200
            hist_msgs = hist_resp.json()["messages"]
            assert [m["content"] for m in hist_msgs if m["role"] == "user"] == [
                "Messaggio da Telegram",
                "Messaggio da Web Station",
            ]

        # Web turn saw Telegram's prior turn in BradiBot's context
        assert len(seen_histories) == 2
        assert seen_histories[1] == ["Messaggio da Telegram", "Messaggio da Web Station"]

        # Verify disk .jsonl preserves channel tags in ONE continuous session file
        sess_file = tmp_path / "sessions" / "BradiBot" / f"{bradi.session_id}.jsonl"
        assert sess_file.exists()
        entries = [json.loads(l) for l in sess_file.read_text(encoding="utf-8").splitlines() if l.strip()]
        user_entries = [(e["content"], e.get("channel")) for e in entries if e.get("role") == "user"]
        assert user_entries == [
            ("Messaggio da Telegram", "telegram"),
            ("Messaggio da Web Station", "web"),
        ]
    finally:
        await router.close()


@pytest.mark.asyncio
async def test_web_and_telegram_same_agent_serialize_while_different_agents_parallel(web_router_workspace):
    """Concurrent Telegram + Web on BradiBot serialize; Telegram (BradiBot) + Web (RiccBot) run in parallel."""
    tmp_path, store = web_router_workspace
    dispatcher = ToolDispatcher()
    mem_mgr = MemoryManager(store)
    router = EventRouter(
        config_store=store,
        dispatcher=dispatcher,
        memory_mgr=mem_mgr,
        sessions_dir=tmp_path / "sessions",
    )
    set_event_router(router)

    bradi = router.get_engine("BradiBot")
    ricc = router.get_engine("RiccBot")

    same_in_flight = 0
    same_max_in_flight = 0

    async def tracked_bradi(*args, **kwargs):
        nonlocal same_in_flight, same_max_in_flight
        same_in_flight += 1
        same_max_in_flight = max(same_max_in_flight, same_in_flight)
        try:
            await asyncio.sleep(0.06)
            return ("Bradi OK", None, "")
        finally:
            same_in_flight -= 1

    bradi._llm_client.call_lmstudio = tracked_bradi

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            await asyncio.gather(
                router.dispatch_input("BradiBot", "TG simultaneo", channel="telegram"),
                client.post("/api/chat", json={"agent": "BradiBot", "text": "Web simultaneo"}),
            )
            assert same_max_in_flight == 1

            diff_in_flight = 0
            diff_max_in_flight = 0

            async def tracked_parallel(*args, **kwargs):
                nonlocal diff_in_flight, diff_max_in_flight
                diff_in_flight += 1
                diff_max_in_flight = max(diff_max_in_flight, diff_in_flight)
                try:
                    await asyncio.sleep(0.06)
                    return ("Parallel OK", None, "")
                finally:
                    diff_in_flight -= 1

            bradi._llm_client.call_lmstudio = tracked_parallel
            ricc._llm_client.call_lmstudio = tracked_parallel

            await asyncio.gather(
                router.dispatch_input("BradiBot", "TG Bradi", channel="telegram"),
                client.post("/api/chat", json={"agent": "RiccBot", "text": "Web Ricc"}),
            )
            assert diff_max_in_flight == 2
    finally:
        await router.close()


def test_websocket_chat_select_agent_and_route_through_event_router(web_router_workspace):
    """WebSocket `/ws/chat` select_agent binds per-connection focus and routes turns via EventRouter."""
    tmp_path, store = web_router_workspace
    dispatcher = ToolDispatcher()
    mem_mgr = MemoryManager(store)
    router = EventRouter(
        config_store=store,
        dispatcher=dispatcher,
        memory_mgr=mem_mgr,
        sessions_dir=tmp_path / "sessions",
    )
    set_event_router(router)

    bradi = router.get_engine("BradiBot")
    ricc = router.get_engine("RiccBot")
    bradi._llm_client.call_lmstudio = AsyncMock(return_value=("Bradi WS", None, ""))
    ricc._llm_client.call_lmstudio = AsyncMock(return_value=("Ricc WS", None, ""))

    client = TestClient(app)
    try:
        with client.websocket_connect("/ws/chat") as ws:
            welcome = ws.receive_json()
            assert welcome["type"] == "connected"

            ws.send_json({"action": "select_agent", "agent": "RiccBot"})
            sel = ws.receive_json()
            assert sel == {"type": "agent_selected", "agent": "RiccBot"}

            ws.send_json({"action": "chat", "text": "Domanda via WebSocket"})
            start_msg = ws.receive_json()
            assert start_msg["type"] == "turn_start"
            assert start_msg["agent"] == "RiccBot"

            frames = []
            while True:
                frame = ws.receive_json()
                frames.append(frame)
                if frame["type"] == "turn_complete":
                    break

            assert any(f["type"] == "reply" and "Ricc WS" in f["content"] for f in frames)
            done_frame = frames[-1]
            assert done_frame["agent"] == "RiccBot"
            assert done_frame["channel"] == "web"
            assert "Ricc WS" in done_frame["content"]

        assert [m["content"] for m in ricc.context_window if m.get("role") == "user"] == [
            "Domanda via WebSocket"
        ]
        assert [m["content"] for m in bradi.context_window if m.get("role") == "user"] == []
    finally:
        asyncio.run(router.close())


@pytest.mark.asyncio
async def test_standalone_web_station_forwards_agent_chat_over_daemon_ipc(web_router_workspace):
    """Standalone Web Station (no in-process router) forwards agent chat to headless daemon via IPC."""
    tmp_path, store = web_router_workspace
    dispatcher = ToolDispatcher()
    mem_mgr = MemoryManager(store)
    router = EventRouter(
        config_store=store,
        dispatcher=dispatcher,
        memory_mgr=mem_mgr,
        sessions_dir=tmp_path / "sessions",
    )

    bradi = router.get_engine("BradiBot")
    bradi._llm_client.call_lmstudio = AsyncMock(return_value=("Risposta da IPC", None, ""))

    ipc_server = CLIChannel(
        config_store=store,
        dispatcher=dispatcher,
        memory_mgr=mem_mgr,
        event_router=router,
        enable_ipc=True,
        headless=True,
        print_banner=False,
    )
    await ipc_server.start()
    set_event_router(None)

    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            agents_resp = await client.get("/api/agents")
            assert agents_resp.status_code == 200
            agents_data = agents_resp.json()
            assert agents_data["daemon_connected"] is True
            assert agents_data["transport"] == "ipc"
            assert [a["name"] for a in agents_data["agents"]] == ["BradiBot", "RiccBot"]

            chat_resp = await client.post(
                "/api/chat",
                json={"agent": "BradiBot", "text": "Ciao standalone IPC"},
            )
            assert chat_resp.status_code == 200
            chat_data = chat_resp.json()
            assert chat_data["agent"] == "BradiBot"
            assert "Risposta da IPC" in chat_data["content"]

            hist_resp = await client.get("/api/agents/BradiBot/history")
            assert hist_resp.status_code == 200
            assert [m["content"] for m in hist_resp.json()["messages"] if m["role"] == "user"] == [
                "Ciao standalone IPC"
            ]

        sess_file = tmp_path / "sessions" / "BradiBot" / f"{bradi.session_id}.jsonl"
        entries = [json.loads(l) for l in sess_file.read_text(encoding="utf-8").splitlines() if l.strip()]
        assert [(e["content"], e.get("channel")) for e in entries if e.get("role") == "user"] == [
            ("Ciao standalone IPC", "web")
        ]
    finally:
        await ipc_server.stop()
        await router.close()


@pytest.mark.asyncio
async def test_web_channel_binds_and_unbinds_event_router_on_lifecycle(web_router_workspace):
    """WebChannel binds its EventRouter to the FastAPI app on start() and unbinds on stop()."""
    tmp_path, store = web_router_workspace
    router = EventRouter(config_store=store, sessions_dir=tmp_path / "sessions")
    port = _get_free_port()
    channel = WebChannel(host="127.0.0.1", port=port, app=app, event_router=router)

    assert get_event_router() is None
    await channel.start()
    try:
        assert get_event_router() is router
        assert app.state.event_router is router
    finally:
        await channel.stop()
        assert get_event_router() is None
        assert getattr(app.state, "event_router", None) is None
        await router.close()


@pytest.mark.asyncio
async def test_web_agent_chat_returns_503_when_no_daemon_connected(web_router_workspace):
    """Agent chat on POST /api/chat returns 503 when neither EventRouter nor daemon IPC is available."""
    set_event_router(None)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        resp = await client.post("/api/chat", json={"agent": "BradiBot", "text": "ciao"})
        assert resp.status_code == 503
        assert "Demone CecioClaw non connesso" in resp.json()["detail"]
