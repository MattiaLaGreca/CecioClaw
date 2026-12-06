"""Cross-channel agent focus and concurrency isolation tests.

Verifies that switching agents via `/agente` lives strictly inside CLIChannel
without mutating shared CecioEngine instances or blocking on a busy previous agent,
that core CommandRouter/EventRouter are channel-agnostic, and that distinct agents
and isolated subagents execute concurrently without global GPU locking.
"""

import asyncio
import json
from unittest.mock import AsyncMock

import pytest

from core.channels import CLIChannel, EventRouter
from core.common import Paths
from core.config import ConfigStore
from core.dispatcher import ToolDispatcher
from core.engine import CecioEngine, CommandRouter
from core.engine.concurrency import AgentConcurrencyQueue
from core.memory import MemoryManager


@pytest.fixture
def cross_channel_workspace(tmp_path):
    """Create an isolated two-agent workspace with restored Paths and concurrency locks."""
    saved_root = Paths.root
    saved_sessions = Paths.sessions
    Paths.root = tmp_path
    Paths.sessions = tmp_path / "sessions"
    AgentConcurrencyQueue.reset()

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

    AgentConcurrencyQueue.reset()
    Paths.root = saved_root
    Paths.sessions = saved_sessions


async def _send_ipc_input(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, text: str) -> list[str]:
    writer.write(json.dumps({"action": "input", "text": text}).encode("utf-8") + b"\n")
    await writer.drain()
    replies: list[str] = []
    while True:
        line = await asyncio.wait_for(reader.readline(), timeout=2.0)
        assert line, "IPC connection closed unexpectedly"
        msg = json.loads(line.decode("utf-8"))
        if msg.get("type") == "reply":
            replies.append(msg.get("content", ""))
        elif msg.get("type") == "done":
            return replies
        elif msg.get("type") == "error":
            raise AssertionError(f"IPC error reply: {msg.get('message')}")


@pytest.mark.asyncio
async def test_cli_agent_switch_does_not_corrupt_telegram_shared_engine(cross_channel_workspace):
    """CLI `/agente RiccBot` must move CLI focus without mutating Telegram's shared BradiBot engine."""
    tmp_path, store = cross_channel_workspace
    dispatcher = ToolDispatcher()
    mem_mgr = MemoryManager(store)
    router = EventRouter(
        config_store=store,
        dispatcher=dispatcher,
        memory_mgr=mem_mgr,
        sessions_dir=tmp_path / "sessions",
    )

    tg_bradi = router.get_engine("BradiBot")
    tg_ricc = router.get_engine("RiccBot")
    tg_bradi._llm_client.call_lmstudio = AsyncMock(return_value=("Risposta BradiBot", None, ""))
    tg_ricc._llm_client.call_lmstudio = AsyncMock(return_value=("Risposta RiccBot", None, ""))

    # 1. Telegram turn on BradiBot
    await router.dispatch_input("BradiBot", "Ciao Telegram BradiBot", channel="telegram")

    # 2. Interactive CLI starts on BradiBot, switches to RiccBot, sends a message, then disconnects
    inputs = iter(["/agente RiccBot", "Ciao CLI RiccBot", "/disconnetti"])
    cli = CLIChannel(
        config_store=store,
        dispatcher=dispatcher,
        memory_mgr=mem_mgr,
        event_router=router,
        input_func=lambda _: next(inputs),
        print_banner=False,
    )
    await cli.start()

    assert cli.active_agent == "RiccBot"
    assert cli.engine is tg_ricc
    assert tg_bradi.current_agent == "BradiBot"
    assert router.get_engine("BradiBot") is tg_bradi
    assert router.get_engine("RiccBot") is tg_ricc

    bradi_users = [m["content"] for m in tg_bradi.context_window if m.get("role") == "user"]
    ricc_users = [m["content"] for m in tg_ricc.context_window if m.get("role") == "user"]
    assert bradi_users == ["Ciao Telegram BradiBot"]
    assert ricc_users == ["Ciao CLI RiccBot"]

    # 3. Subsequent Telegram turns on BradiBot and RiccBot stay isolated and continuous
    await router.dispatch_input("BradiBot", "Secondo Telegram BradiBot", channel="telegram")
    await router.dispatch_input("RiccBot", "Ciao Telegram RiccBot", channel="telegram")

    bradi_sess = tmp_path / "sessions" / "BradiBot" / f"{tg_bradi.session_id}.jsonl"
    ricc_sess = tmp_path / "sessions" / "RiccBot" / f"{tg_ricc.session_id}.jsonl"
    assert bradi_sess.exists()
    assert ricc_sess.exists()

    bradi_entries = [
        json.loads(line)
        for line in bradi_sess.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    ricc_entries = [
        json.loads(line)
        for line in ricc_sess.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    bradi_disk_users = [(e["content"], e.get("channel")) for e in bradi_entries if e.get("role") == "user"]
    ricc_disk_users = [(e["content"], e.get("channel")) for e in ricc_entries if e.get("role") == "user"]
    assert bradi_disk_users == [
        ("Ciao Telegram BradiBot", "telegram"),
        ("Secondo Telegram BradiBot", "telegram"),
    ]
    assert ricc_disk_users == [
        ("Ciao CLI RiccBot", "cli"),
        ("Ciao Telegram RiccBot", "telegram"),
    ]

    await router.close()


@pytest.mark.asyncio
async def test_ipc_clients_have_independent_agent_focus_and_preserve_engines(cross_channel_workspace):
    """Two concurrent IPC CLI clients keep independent active agents without mutating shared engines."""
    tmp_path, store = cross_channel_workspace
    dispatcher = ToolDispatcher()
    mem_mgr = MemoryManager(store)
    router = EventRouter(
        config_store=store,
        dispatcher=dispatcher,
        memory_mgr=mem_mgr,
        sessions_dir=tmp_path / "sessions",
    )

    bradi = router.get_engine("BradiBot")
    ricc = router.get_engine("RiccBot")
    bradi._llm_client.call_lmstudio = AsyncMock(return_value=("Risposta BradiBot", None, ""))
    ricc._llm_client.call_lmstudio = AsyncMock(return_value=("Risposta RiccBot", None, ""))

    cli = CLIChannel(
        config_store=store,
        dispatcher=dispatcher,
        memory_mgr=mem_mgr,
        event_router=router,
        enable_ipc=True,
        headless=True,
        print_banner=False,
    )
    await cli.start()
    assert cli.ipc_port is not None

    r1, w1 = await asyncio.open_connection("127.0.0.1", cli.ipc_port)
    r2, w2 = await asyncio.open_connection("127.0.0.1", cli.ipc_port)
    try:
        switch_replies = await _send_ipc_input(r1, w1, "/agente RiccBot")
        assert any("RiccBot" in r for r in switch_replies)

        await _send_ipc_input(r1, w1, "Messaggio client1")
        await _send_ipc_input(r2, w2, "Messaggio client2")

        list_c1 = "\n".join(await _send_ipc_input(r1, w1, "/agente"))
        list_c2 = "\n".join(await _send_ipc_input(r2, w2, "/agente"))

        assert "🟢 `RiccBot`" in list_c1
        assert "⚪ `BradiBot`" in list_c1
        assert "🟢 `BradiBot`" in list_c2
        assert "⚪ `RiccBot`" in list_c2

        assert [m["content"] for m in ricc.context_window if m.get("role") == "user"] == ["Messaggio client1"]
        assert [m["content"] for m in bradi.context_window if m.get("role") == "user"] == ["Messaggio client2"]
        assert bradi.current_agent == "BradiBot"
        assert ricc.current_agent == "RiccBot"
    finally:
        for w in (w1, w2):
            w.close()
            await w.wait_closed()
        await cli.stop()
        await router.close()


@pytest.mark.asyncio
async def test_agent_switch_does_not_block_on_busy_previous_agent(cross_channel_workspace):
    """Switching `/agente RiccBot` via CLIChannel returns and talks to RiccBot even while BradiBot is busy."""
    tmp_path, store = cross_channel_workspace
    dispatcher = ToolDispatcher()
    mem_mgr = MemoryManager(store)
    router = EventRouter(
        config_store=store,
        dispatcher=dispatcher,
        memory_mgr=mem_mgr,
        sessions_dir=tmp_path / "sessions",
    )

    bradi = router.get_engine("BradiBot")
    ricc = router.get_engine("RiccBot")
    started = asyncio.Event()
    release = asyncio.Event()

    async def slow_bradi(*args, **kwargs):
        started.set()
        await release.wait()
        return ("Risposta lenta BradiBot", None, "")

    bradi._llm_client.call_lmstudio = slow_bradi
    ricc._llm_client.call_lmstudio = AsyncMock(return_value=("Risposta rapida RiccBot", None, ""))

    busy_task = asyncio.create_task(
        router.dispatch_input("BradiBot", "Task lungo su Telegram", channel="telegram")
    )
    await asyncio.wait_for(started.wait(), timeout=2.0)

    cli = CLIChannel(
        config_store=store,
        dispatcher=dispatcher,
        memory_mgr=mem_mgr,
        event_router=router,
        enable_ipc=True,
        headless=True,
        print_banner=False,
    )
    await cli.start()
    assert cli.ipc_port is not None

    reader, writer = await asyncio.open_connection("127.0.0.1", cli.ipc_port)
    try:
        switch_replies = await asyncio.wait_for(
            _send_ipc_input(reader, writer, "/agente RiccBot"),
            timeout=1.0,
        )
        assert any("RiccBot" in r for r in switch_replies)

        await asyncio.wait_for(
            _send_ipc_input(reader, writer, "Messaggio veloce per RiccBot"),
            timeout=1.0,
        )
        assert [m["content"] for m in ricc.context_window if m.get("role") == "user"] == [
            "Messaggio veloce per RiccBot"
        ]
    finally:
        writer.close()
        await writer.wait_closed()
        release.set()
        await asyncio.wait_for(busy_task, timeout=2.0)
        assert bradi.current_agent == "BradiBot"
        await cli.stop()
        await router.close()


@pytest.mark.asyncio
async def test_core_router_is_channel_agnostic_for_cli_only_commands(cross_channel_workspace):
    """Core CommandRouter/EventRouter do not register `/agente`, `/disconnetti`, or `/chiudi`."""
    tmp_path, store = cross_channel_workspace
    dispatcher = ToolDispatcher()
    mem_mgr = MemoryManager(store)
    router = EventRouter(
        config_store=store,
        dispatcher=dispatcher,
        memory_mgr=mem_mgr,
        sessions_dir=tmp_path / "sessions",
    )

    bradi = router.get_engine("BradiBot")
    core_cmds = {cmd.name for cmd in CommandRouter(bradi).get_system_commands()}
    assert "agente" not in core_cmds
    assert "disconnetti" not in core_cmds
    assert "chiudi" not in core_cmds

    replies: list[str] = []

    async def capture(text: str, **kwargs):
        replies.append(text)

    await router.dispatch_input(
        "BradiBot",
        "/agente RiccBot",
        channel="telegram",
        reply_callback=capture,
    )

    assert any("Comando o Tool non riconosciuto" in r for r in replies)
    assert bradi.current_agent == "BradiBot"
    await router.close()


@pytest.mark.asyncio
async def test_same_agent_concurrent_cli_and_telegram_serialize_via_agent_queue(cross_channel_workspace):
    """Concurrent turns targeting the same agent across CLI and Telegram serialize cleanly."""
    tmp_path, store = cross_channel_workspace
    dispatcher = ToolDispatcher()
    mem_mgr = MemoryManager(store)
    router = EventRouter(
        config_store=store,
        dispatcher=dispatcher,
        memory_mgr=mem_mgr,
        sessions_dir=tmp_path / "sessions",
    )

    ricc = router.get_engine("RiccBot")
    in_flight = 0
    max_in_flight = 0

    async def tracked_llm(*args, **kwargs):
        nonlocal in_flight, max_in_flight
        in_flight += 1
        max_in_flight = max(max_in_flight, in_flight)
        try:
            await asyncio.sleep(0.05)
            return ("OK", None, "")
        finally:
            in_flight -= 1

    ricc._llm_client.call_lmstudio = tracked_llm

    await asyncio.gather(
        router.dispatch_input("RiccBot", "Da CLI", channel="cli"),
        router.dispatch_input("RiccBot", "Da Telegram", channel="telegram"),
    )

    assert max_in_flight == 1
    user_contents = {m["content"] for m in ricc.context_window if m.get("role") == "user"}
    assert user_contents == {"Da CLI", "Da Telegram"}
    await router.close()


@pytest.mark.asyncio
async def test_different_agents_execute_concurrently_on_local_endpoint(cross_channel_workspace):
    """Distinct agents targeting the local endpoint run in parallel with no global GPU lock."""
    tmp_path, store = cross_channel_workspace
    dispatcher = ToolDispatcher()
    mem_mgr = MemoryManager(store)
    router = EventRouter(
        config_store=store,
        dispatcher=dispatcher,
        memory_mgr=mem_mgr,
        sessions_dir=tmp_path / "sessions",
    )

    bradi = router.get_engine("BradiBot")
    ricc = router.get_engine("RiccBot")

    in_flight = 0
    max_in_flight = 0

    async def tracked_stream(*args, **kwargs):
        nonlocal in_flight, max_in_flight
        in_flight += 1
        max_in_flight = max(max_in_flight, in_flight)
        try:
            await asyncio.sleep(0.06)
            return ("OK", [], "")
        finally:
            in_flight -= 1

    bradi._llm_client._execute_stream = tracked_stream
    ricc._llm_client._execute_stream = tracked_stream

    await asyncio.gather(
        router.dispatch_input("BradiBot", "Turno A", channel="telegram"),
        router.dispatch_input("RiccBot", "Turno B", channel="cli"),
    )

    assert max_in_flight == 2
    await router.close()


@pytest.mark.asyncio
async def test_subagent_runs_concurrently_while_target_agent_is_busy(cross_channel_workspace):
    """An isolated subagent targeting RiccBot runs immediately even while main RiccBot is busy."""
    tmp_path, store = cross_channel_workspace
    dispatcher = ToolDispatcher()
    mem_mgr = MemoryManager(store)
    router = EventRouter(
        config_store=store,
        dispatcher=dispatcher,
        memory_mgr=mem_mgr,
        sessions_dir=tmp_path / "sessions",
    )

    ricc = router.get_engine("RiccBot")
    started = asyncio.Event()
    release = asyncio.Event()

    async def slow_ricc(*args, **kwargs):
        started.set()
        await release.wait()
        return ("Risposta principale", None, "")

    ricc._llm_client.call_lmstudio = slow_ricc

    main_task = asyncio.create_task(
        router.dispatch_input("RiccBot", "Richiesta principale", channel="telegram")
    )
    await asyncio.wait_for(started.wait(), timeout=2.0)

    sub_engine = CecioEngine(
        config=store,
        client_id="sub_RiccBot_deadbeef",
        agent_name="RiccBot",
        sessions_dir=tmp_path / "sub_sessions",
        use_agent_queue=False,
    )
    sub_engine._llm_client.call_lmstudio = AsyncMock(return_value=("Esito subagente", None, ""))

    try:
        await asyncio.wait_for(
            sub_engine.process_input("Compito delegato", dispatcher=dispatcher, memory_mgr=mem_mgr),
            timeout=1.0,
        )
        assert [m["content"] for m in sub_engine.context_window if m.get("role") == "user"] == [
            "Compito delegato"
        ]
    finally:
        await sub_engine.close()
        release.set()
        await asyncio.wait_for(main_task, timeout=2.0)

    assert [m["content"] for m in ricc.context_window if m.get("role") == "user"] == [
        "Richiesta principale"
    ]
    await router.close()
