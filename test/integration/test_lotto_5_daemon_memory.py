"""Dedicated verification test suite for CecioClaw Lotto 5.

Requirements verified:
- R1: Headless Asynchronous Daemon (core/main.py, Central Event Router, Decoupled CLI Lifecycle)
- R2: Single Continuous Cross-Channel Session per Agent (no _{client_id} fragmentation, channel tagging)
- R3: Memory Management, Transcripts & Rolling Summary Buffer (clean memory.md, ContextBuilder injection, consolidation)
- R4: Verification and Non-Regression
"""

import asyncio
import json
import os
import shutil
import time
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from core.channels import ChannelManager, CLIChannel, EventRouter, TelegramChannel
from core.common import Paths
from core.config import ConfigStore
from core.dispatcher import ToolDispatcher
from core.engine import CecioEngine
from core.engine.context_builder import ContextBuilder
from core.memory import MemoryManager
from core.scheduler import BackgroundScheduler


@pytest.fixture
def lotto5_workspace(tmp_path):
    """Setup isolated test environment for Lotto 5."""
    saved_root = Paths.root
    saved_sessions = Paths.sessions
    Paths.root = tmp_path
    Paths.sessions = tmp_path / "sessions"

    agent_name = "Lotto5Bot"
    agent_dir = tmp_path / "agents" / agent_name
    agent_dir.mkdir(parents=True, exist_ok=True)

    sess_dir = tmp_path / "sessions" / agent_name
    sess_dir.mkdir(parents=True, exist_ok=True)

    # Initial clean memory.md
    (agent_dir / "memory.md").write_text(
        "# Memoria Agenti\n\n## Generale\n\n- Utente preferisce brevità\n\n## Lezioni Apprese\n\n- Eseguire test dopo modifiche\n",
        encoding="utf-8"
    )

    config_data = {
        "global": {
            "default_agent": agent_name,
            "default_model": "LMStudio/Qwen3.6-35b-general",
            "log_level": "INFO",
        },
        "memory": {
            "rolling_buffer_size": 3,
        },
        "providers": {
            "LMStudio": {
                "base_url": "http://127.0.0.1:1234/v1/chat/completions",
                "models": {
                    "Qwen3.6-35b-general": {"id": "qwen3.6-35b"}
                }
            }
        },
        "agents": {
            agent_name: {
                "model": "LMStudio/Qwen3.6-35b-general",
                "working_dir": f"agents/{agent_name}",
                "telegram_token": "TEST_TOKEN_123",
                "telegram_allowed_users": [123456],
                "new_session_on_startup": False,
            }
        }
    }
    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text(json.dumps(config_data), encoding="utf-8")

    store = ConfigStore(config_path=cfg_file, template_path=Paths.config_template)

    yield tmp_path, store, agent_name

    Paths.root = saved_root
    Paths.sessions = saved_sessions


# =====================================================================
# 1. R1: Headless Daemon & Decoupled CLI Lifecycle Tests
# =====================================================================

@pytest.mark.asyncio
async def test_r1_event_router_continuous_engine_management(lotto5_workspace):
    """Verify EventRouter creates and provides the single shared continuous engine per agent."""
    tmp_path, store, agent_name = lotto5_workspace

    dispatcher = ToolDispatcher()
    mem_mgr = MemoryManager(store)
    router = EventRouter(
        config_store=store,
        dispatcher=dispatcher,
        memory_mgr=mem_mgr,
        sessions_dir=tmp_path / "sessions",
    )

    eng1 = router.get_engine(agent_name)
    eng2 = router.get_engine(agent_name)
    assert eng1 is eng2, "EventRouter must return the same shared engine instance for the agent"
    assert eng1.current_agent == agent_name

    await router.close()
    assert len(router.engines) == 0


@pytest.mark.asyncio
async def test_r1_cli_disconnect_does_not_terminate_daemon_or_services(lotto5_workspace):
    """Verify closing interactive CLI loop (/disconnetti) does NOT stop daemon, scheduler, or telegram."""
    tmp_path, store, agent_name = lotto5_workspace

    dispatcher = ToolDispatcher()
    mem_mgr = MemoryManager(store)
    router = EventRouter(config_store=store, dispatcher=dispatcher, memory_mgr=mem_mgr)

    # Mock engine to simulate user interactions
    mock_engine = MagicMock(spec=CecioEngine)
    mock_engine.current_agent = agent_name
    mock_engine.startup_tasks = AsyncMock()
    mock_engine.process_input = AsyncMock()
    mock_engine.close = AsyncMock()
    router.register_engine(agent_name, mock_engine)

    # CLI with disconnect command
    cli_inputs = iter(["ciao dal terminale", "/disconnetti"])
    exit_cb_called = False

    def on_cli_exit():
        nonlocal exit_cb_called
        exit_cb_called = True

    cli_ch = CLIChannel(
        config_store=store,
        dispatcher=dispatcher,
        memory_mgr=mem_mgr,
        engine=mock_engine,
        input_func=lambda _: next(cli_inputs),
        on_exit_callback=on_cli_exit,
        print_banner=False,
        event_router=router,
    )

    tg_ch = MagicMock(spec=TelegramChannel)
    tg_ch.name = "telegram"
    tg_ch.is_running = True
    tg_ch.start = AsyncMock()
    tg_ch.stop = AsyncMock()

    chan_mgr = ChannelManager([cli_ch, tg_ch])
    router.set_channel_manager(chan_mgr)

    scheduler = BackgroundScheduler(
        config=store,
        channel_manager=chan_mgr,
        dispatcher=dispatcher,
        memory_mgr=mem_mgr,
    )

    # Start channels and scheduler
    await scheduler.start()
    assert scheduler.is_running is True

    # Run CLI session until /exit
    await cli_ch.start()

    # CLI finished its interactive loop
    assert not cli_ch.is_interactive_running
    assert exit_cb_called is True
    mock_engine.process_input.assert_called_once()

    # Background scheduler and Telegram MUST REMAIN ACTIVE!
    assert scheduler.is_running is True, "Scheduler must not be killed when CLI exits"
    assert tg_ch.is_running is True, "Telegram operations must not be disrupted when CLI exits"

    # Cleanup
    await scheduler.stop()
    await chan_mgr.stop_all()
    await router.close()


@pytest.mark.asyncio
async def test_r1_cli_restart_reconnects_to_running_daemon(lotto5_workspace):
    """Verify interactive CLI can be restarted without stopping the running daemon."""
    tmp_path, store, agent_name = lotto5_workspace

    dispatcher = ToolDispatcher()
    mem_mgr = MemoryManager(store)
    router = EventRouter(config_store=store, dispatcher=dispatcher, memory_mgr=mem_mgr)

    mock_engine = MagicMock(spec=CecioEngine)
    mock_engine.current_agent = agent_name
    mock_engine.startup_tasks = AsyncMock()
    mock_engine.process_input = AsyncMock()
    mock_engine.close = AsyncMock()
    router.register_engine(agent_name, mock_engine)

    cli_inputs = iter(["primo comando", "/disconnetti"])
    cli_ch = CLIChannel(
        config_store=store,
        engine=mock_engine,
        input_func=lambda _: next(cli_inputs),
        print_banner=False,
        event_router=router,
    )

    await cli_ch.start()
    assert not cli_ch.is_interactive_running

    # Restart interactive session on the same running channel
    cli_inputs2 = iter(["secondo comando", "/disconnetti"])
    cli_ch._input_func = lambda _: next(cli_inputs2)
    cli_ch._is_running = True

    await cli_ch._run_interactive_loop()
    assert mock_engine.process_input.call_count == 2
    last_call = mock_engine.process_input.call_args
    sent_text = last_call.kwargs.get("raw_text") or (last_call[0][0] if last_call[0] else None)
    assert sent_text == "secondo comando"

    await cli_ch.stop()
    await router.close()


@pytest.mark.asyncio
async def test_r1_cli_ipc_stream_server_and_client_exchange(lotto5_workspace):
    """Verify CLI loopback TCP IPC stream server handles external client and disconnects cleanly."""
    tmp_path, store, agent_name = lotto5_workspace

    dispatcher = ToolDispatcher()
    mem_mgr = MemoryManager(store)
    router = EventRouter(config_store=store, dispatcher=dispatcher, memory_mgr=mem_mgr)

    engine = CecioEngine(config=store, agent_name=agent_name, sessions_dir=tmp_path / "sessions")

    async def mock_process(raw_text, *args, **kwargs):
        cb = kwargs.get("reply_callback")
        if cb:
            res = cb("Eco: " + str(raw_text))
            if asyncio.iscoroutine(res) or hasattr(res, "__await__"):
                await res

    engine.process_input = AsyncMock(side_effect=mock_process)
    router.register_engine(agent_name, engine)

    # Start CLIChannel in detached IPC server mode
    cli_ch = CLIChannel(
        config_store=store,
        engine=engine,
        event_router=router,
        enable_ipc=True,
        headless=True,
    )
    await cli_ch.start()
    port = cli_ch.ipc_port
    assert port is not None and port > 0

    # Verify port file was written in state/.daemon.port
    port_file = Paths.daemon_port
    assert port_file.exists()
    assert int(port_file.read_text(encoding="utf-8").strip()) == port

    # Simulate client connection
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    
    # 1. Ping
    writer.write(b'{"action": "ping"}\n')
    await writer.drain()
    resp_line = await reader.readline()
    assert json.loads(resp_line.decode("utf-8"))["type"] == "pong"

    # 2. Input turn
    writer.write(json.dumps({"action": "input", "text": "messaggio via IPC"}).encode("utf-8") + b"\n")
    await writer.drain()

    # Read streamed tokens until 'done'
    replies = []
    while True:
        line = await reader.readline()
        if not line:
            break
        data = json.loads(line.decode("utf-8"))
        if data.get("type") == "reply":
            replies.append(data.get("content"))
        elif data.get("type") == "done":
            break

    assert any("Eco: messaggio via IPC" in r for r in replies)

    # 3. Client disconnects
    writer.write(b'{"action": "disconnect"}\n')
    await writer.drain()
    disc_line = await reader.readline()
    assert json.loads(disc_line.decode("utf-8"))["type"] == "disconnected"
    writer.close()
    await writer.wait_closed()

    # Server must remain running
    assert cli_ch.is_running is True

    await cli_ch.stop()
    assert not cli_ch.is_running
    assert not port_file.exists()
    await router.close()


# =====================================================================
# 2. R2: Single Continuous Cross-Channel Session Tests
# =====================================================================

@pytest.mark.asyncio
async def test_r2_unified_session_id_no_client_id_fragmentation(lotto5_workspace):
    """Verify session IDs do not append _{client_id}."""
    tmp_path, store, agent_name = lotto5_workspace

    engine = CecioEngine(config=store, client_id="cli", agent_name=agent_name, sessions_dir=tmp_path / "sessions")
    sid = engine.session_id
    assert "_cli" not in sid, f"Session ID '{sid}' must not contain '_cli'"
    assert "_tg_" not in sid, f"Session ID '{sid}' must not contain '_tg_'"
    assert sid.isdigit(), f"Session ID '{sid}' should be a timestamp format"
    await engine.close()


@pytest.mark.asyncio
async def test_r2_cross_channel_session_continuity_cli_and_telegram(lotto5_workspace):
    """Verify turns from CLI and Telegram use the same shared engine and continuous session."""
    tmp_path, store, agent_name = lotto5_workspace

    dispatcher = ToolDispatcher()
    mem_mgr = MemoryManager(store)
    router = EventRouter(config_store=store, dispatcher=dispatcher, memory_mgr=mem_mgr, sessions_dir=tmp_path / "sessions")

    shared_engine = router.get_engine(agent_name)
    assert shared_engine.session_id
    shared_engine._llm_client.call_lmstudio = AsyncMock(return_value=("Eco mock risposta", None, ""))

    # 1. User turn on CLI
    await router.dispatch_input(agent_name=agent_name, text="Messaggio inviato da CLI", channel="cli")

    # Verify context in RAM
    assert len(shared_engine.context_window) >= 1
    user_msgs_step1 = [m for m in shared_engine.context_window if m["role"] == "user"]
    assert len(user_msgs_step1) == 1
    assert user_msgs_step1[0]["content"] == "Messaggio inviato da CLI"

    # 2. User turn on Telegram
    tg_replies = []
    async def tg_callback(msg, markup=None):
        tg_replies.append(msg)

    await router.dispatch_input(
        agent_name=agent_name,
        text="Messaggio inviato da Telegram",
        channel="telegram",
        reply_callback=tg_callback,
    )

    # Context in RAM must hold both messages in the same continuous session!
    assert len(shared_engine.context_window) >= 2
    user_msgs = [m for m in shared_engine.context_window if m["role"] == "user"]
    assert len(user_msgs) == 2
    assert user_msgs[0]["content"] == "Messaggio inviato da CLI"
    assert user_msgs[1]["content"] == "Messaggio inviato da Telegram"

    # Verify raw disk transcript has proper channel tagging in ONE session file
    sess_file = tmp_path / "sessions" / agent_name / f"{shared_engine.session_id}.jsonl"
    assert sess_file.exists(), f"Transcript file {sess_file} must exist"

    lines = [json.loads(l) for l in sess_file.read_text(encoding="utf-8").splitlines() if l.strip()]
    header = lines[0]
    assert header["_type"] == "metadata"
    assert header["session_id"] == shared_engine.session_id

    user_entries = [l for l in lines if l.get("role") == "user"]
    assert len(user_entries) == 2
    assert user_entries[0]["content"] == "Messaggio inviato da CLI"
    assert user_entries[0]["channel"] == "cli"

    assert user_entries[1]["content"] == "Messaggio inviato da Telegram"
    assert user_entries[1]["channel"] == "telegram"

    await router.close()


@pytest.mark.asyncio
async def test_r2_legacy_session_file_resumption(lotto5_workspace):
    """Verify session loader gracefully resumes latest .jsonl session even with legacy suffixes."""
    tmp_path, store, agent_name = lotto5_workspace

    sess_dir = tmp_path / "sessions" / agent_name
    legacy_file = sess_dir / "1790000000_cli.jsonl"
    legacy_file.write_text(
        '{"_type": "metadata", "session_id": "1790000000_cli", "agent": "Lotto5Bot"}\n'
        '{"role": "user", "content": "Messaggio storico", "channel": "cli"}\n'
        '{"role": "assistant", "content": "Risposta storica"}\n',
        encoding="utf-8"
    )

    # Start engine with new_session_on_startup=False
    engine = CecioEngine(config=store, client_id="cli", agent_name=agent_name, sessions_dir=tmp_path / "sessions")
    assert engine.session_id == "1790000000_cli"
    assert len(engine.context_window) == 2
    assert engine.context_window[0]["content"] == "Messaggio storico"
    assert engine.context_window[1]["content"] == "Risposta storica"
    await engine.close()


# =====================================================================
# 3. R3: Memory Bonification, Dedicated Buffer & Consolidation Tests
# =====================================================================

def test_r3_memory_md_bonification_strictly_clean(lotto5_workspace):
    """Verify memory.md strictly contains Generale and Lezioni Apprese (no Sessioni Chiuse)."""
    tmp_path, store, agent_name = lotto5_workspace
    mem_mgr = MemoryManager(store)

    agent_dir = tmp_path / "agents" / agent_name
    mem_path = agent_dir / "memory.md"

    # Add polluted legacy section
    polluted_content = (
        "# Memoria Agenti\n\n"
        "## Generale\n\n"
        "- Fatto generale\n\n"
        "## Lezioni Apprese\n\n"
        "- Lezione importante\n\n"
        "## Sessioni Chiuse (non promosse a memoria principale)\n\n"
        "### Session old_polluted_1\n"
        "- Sommario obsoleto da rimuovere\n"
    )
    mem_path.write_text(polluted_content, encoding="utf-8")

    # Bonify memory file
    modified = mem_mgr.bonify_memory_file(agent_name)
    assert modified is True

    cleaned_content = mem_path.read_text(encoding="utf-8")
    assert "## Sessioni Chiuse" not in cleaned_content
    assert "old_polluted_1" not in cleaned_content
    assert "## Generale" in cleaned_content
    assert "## Lezioni Apprese" in cleaned_content


def test_r3_rolling_summary_buffer_bounded_retention(lotto5_workspace):
    """Verify rolling summary buffer maintains at most configured rolling_buffer_size entries."""
    tmp_path, store, agent_name = lotto5_workspace
    mem_mgr = MemoryManager(store)

    # Append 5 session summaries with max_rolling=3
    for i in range(1, 6):
        mem_mgr.append_session_summary(
            agent_name=agent_name,
            session_id=f"sess_{i:03d}",
            summary=f"- Risultato turno {i}",
            max_rolling=3,
        )

    summaries = mem_mgr.get_rolling_summaries(agent_name)
    assert len(summaries) == 3
    retained_ids = [s["session_id"] for s in summaries]
    assert retained_ids == ["sess_003", "sess_004", "sess_005"]

    # memory.md must remain clean without ## Sessioni Chiuse
    mem_content = (tmp_path / "agents" / agent_name / "memory.md").read_text(encoding="utf-8")
    assert "## Sessioni Chiuse" not in mem_content
    assert "sess_005" not in mem_content


@pytest.mark.asyncio
async def test_r3_context_builder_injection_order(lotto5_workspace):
    """Verify ContextBuilder injects ### memory.md followed immediately by ### Recent Session Summaries."""
    tmp_path, store, agent_name = lotto5_workspace
    mem_mgr = MemoryManager(store)

    # Populate rolling buffer
    mem_mgr.append_session_summary(agent_name, "sess_101", "- Utente ha richiesto report", max_rolling=3)
    mem_mgr.append_session_summary(agent_name, "sess_102", "- Concluso aggiornamento contabile", max_rolling=3)

    engine = CecioEngine(config=store, client_id="cli", agent_name=agent_name, sessions_dir=tmp_path / "sessions")
    builder = ContextBuilder(engine=engine)

    prompt = await builder.build_system_prompt(memory_mgr=mem_mgr, force_refresh=True)

    assert "### memory.md" in prompt
    assert "### Recent Session Summaries" in prompt

    # Verify injection order: memory.md comes before Recent Session Summaries
    mem_pos = prompt.index("### memory.md")
    rolling_pos = prompt.index("### Recent Session Summaries")
    assert mem_pos < rolling_pos, "### memory.md must precede ### Recent Session Summaries"

    # Both sessions must be present in the injected prompt
    assert "### Session sess_101" in prompt
    assert "### Session sess_102" in prompt
    await engine.close()


def test_r3_assisted_semantic_memory_consolidation(lotto5_workspace):
    """Verify consolidate_memory promotes facts to Generale/Lezioni and clears the rolling buffer."""
    tmp_path, store, agent_name = lotto5_workspace
    mem_mgr = MemoryManager(store)

    # Populate rolling summaries with general facts and learned rules
    mem_mgr.append_session_summary(
        agent_name=agent_name,
        session_id="sess_con_1",
        summary="- Tariffa concordata per lezione: 25 euro\n- Regola: verificare sempre i file prima della cancellazione",
    )
    mem_mgr.append_session_summary(
        agent_name=agent_name,
        session_id="sess_con_2",
        summary="- Nuova preferenza: formato CSV per le transazioni\n- Attenzione: controllare gli ID delle transazioni",
    )

    assert len(mem_mgr.get_rolling_summaries(agent_name)) == 2

    # Consolidate memory
    res = mem_mgr.consolidate_memory(agent_name)
    assert res["status"] == "success"
    assert res["cleared_sessions_count"] == 2
    assert len(res["added_general"]) >= 1
    assert len(res["added_lessons"]) >= 1

    # Buffer must now be empty
    assert len(mem_mgr.get_rolling_summaries(agent_name)) == 0

    # memory.md must contain the promoted items under the correct sections
    mem_content = (tmp_path / "agents" / agent_name / "memory.md").read_text(encoding="utf-8")
    assert "Tariffa concordata per lezione: 25 euro" in mem_content
    assert "Regola: verificare sempre i file prima della cancellazione" in mem_content
    assert "## Sessioni Chiuse" not in mem_content

    # Second consolidation on empty buffer returns status "empty"
    res_empty = mem_mgr.consolidate_memory(agent_name)
    assert res_empty["status"] == "empty"
    assert res_empty["cleared_sessions_count"] == 0
