"""Test suite for Milestone M2.3: Summarize & Consolidate."""

import os
import json
import pytest
import shutil
from pathlib import Path
from unittest.mock import AsyncMock, patch

from core.common import Paths
from core.config import ConfigStore
from core.dispatcher import ToolDispatcher
from core.dispatcher.base_tool import BaseTool
from core.memory import MemoryManager, SessionSummarizer



@pytest.fixture
def temp_workspace(tmp_path):
    """Setup a temporary workspace directory structure."""
    saved_root = Paths.root
    saved_sessions = Paths.sessions
    Paths.root = tmp_path
    Paths.sessions = tmp_path / "sessions"
    
    agent_dir = tmp_path / "agents" / "BradiBot"
    agent_dir.mkdir(parents=True, exist_ok=True)
    
    sess_dir = tmp_path / "sessions" / "BradiBot"
    sess_dir.mkdir(parents=True, exist_ok=True)

    # Ensure tools directory exists in temp_workspace for ToolDispatcher
    shutil.copytree(saved_root / "tools", tmp_path / "tools", dirs_exist_ok=True)
    if (saved_root / "core" / "system_tools").exists():
        shutil.copytree(saved_root / "core" / "system_tools", tmp_path / "core" / "system_tools", dirs_exist_ok=True)
    
    config_data = {
        "global": {
            "default_agent": "BradiBot",
            "default_model": "LMStudio/Qwen3.6-35b-general"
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
            "BradiBot": {
                "model": "LMStudio/Qwen3.6-35b-general",
                "working_dir": f"agents/BradiBot",
                "tools": {
                    "finanza": {}
                }
            }
        }
    }
    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text(json.dumps(config_data), encoding="utf-8")
    
    store = ConfigStore(config_path=cfg_file, template_path=Paths.config_template)
    
    yield tmp_path, store
    
    Paths.root = saved_root
    Paths.sessions = saved_sessions


@pytest.mark.asyncio
async def test_summarize_session_core_service_not_in_tool_schema(temp_workspace):
    """Verify session summarization resides in core SessionSummarizer and is not exposed as an agent tool."""
    tmp_path, store = temp_workspace

    dispatcher = ToolDispatcher()
    await dispatcher.load_tools()

    assert dispatcher.get_tool_config("summarize_session") is None

    schemas = dispatcher.get_tools_schema("BradiBot")
    schema_names = [s["function"]["name"] for s in schemas]
    assert "summarize_session" not in schema_names
    assert "summarize" not in schema_names


@pytest.mark.asyncio
async def test_riassumi_command_routing_and_cli_parsing(temp_workspace):
    """Verify /riassumi SystemCommand in CommandRouter parses flags and calls SessionSummarizer."""
    tmp_path, store = temp_workspace
    from core.engine.engine_manager import CecioEngine

    engine = CecioEngine(config=store, client_id="cli", agent_name="BradiBot")
    dispatcher = ToolDispatcher()
    await dispatcher.load_tools()
    mem_mgr = MemoryManager(store)

    captured = []
    async def callback(msg, **kwargs):
        captured.append(msg)

    with patch.object(SessionSummarizer, "summarize_session", new=AsyncMock()) as mock_sum:
        from core.dispatcher.base_tool import ToolResult
        mock_sum.return_value = ToolResult(success=True, output="Sommario test")
        routed = await engine._router.route("/riassumi sess_123 --mode structural --model Custom/Model", dispatcher, mem_mgr, reply_callback=callback)
        assert routed is True
        mock_sum.assert_awaited_once()
        kw = mock_sum.await_args.kwargs
        assert kw["session_id"] == "sess_123"
        assert kw["mode"] == "structural"
        assert kw["model"] == "Custom/Model"
        assert any("Sommario test" in c for c in captured)
    await engine.close()


@pytest.mark.asyncio
async def test_summarize_structural_execution(temp_workspace):
    """Verify structural summarization extraction without network/LLM calls and disk archiving."""
    tmp_path, store = temp_workspace
    
    sess_id = "test_sess_001"
    sess_dir = tmp_path / "sessions" / "BradiBot"
    sess_file = sess_dir / f"{sess_id}.jsonl"
    
    events = [
        {"role": "user", "content": "[10:00] Controlla il bilancio e aggiungi spesa"},
        {"role": "tool", "name": "finanza", "content": "Bilancio: 500€"},
        {"role": "assistant", "content": "Il tuo bilancio attuale è 500€."},
        {"role": "user", "content": "[10:02] Aggiungi 25 euro per pizza"},
        {"role": "tool", "name": "finanza", "content": "Transazione 1 aggiunta"},
        {"role": "assistant", "content": "Spesa registrata!"}
    ]
    with open(sess_file, "w", encoding="utf-8") as f:
        for e in events:
            f.write(json.dumps(e) + "\n")

    result = await SessionSummarizer.summarize_session(
        agent_name="BradiBot",
        session_id=sess_id,
        mode="structural",
    )

    assert f"### Session {sess_id}" in result
    assert "2 interazioni" in result
    assert "`finanza` (2)" in result
    assert "pizza" in result

    # Verify disk archive was created
    summary_file = sess_dir / f"{sess_id}.summary.md"
    assert summary_file.exists()
    assert summary_file.read_text(encoding="utf-8") == result

    # Verify rolling summary buffer was updated
    mem_file = tmp_path / "agents" / "BradiBot" / "memory.md"
    assert mem_file.exists()
    mem_mgr = MemoryManager(store)
    closed = mem_mgr.get_closed_sessions("BradiBot")
    assert any(sess_id in s["session_id"] for s in closed)


@pytest.mark.asyncio
async def test_summarize_auto_fallback_on_llm_failure(temp_workspace):
    """Verify automatic fallback from auto mode to structural mode when LLM fails."""
    tmp_path, store = temp_workspace
    
    sess_id = "test_sess_fallback"
    sess_dir = tmp_path / "sessions" / "BradiBot"
    sess_file = sess_dir / f"{sess_id}.jsonl"
    
    events = [
        {"role": "user", "content": "Esegui ricerca"},
        {"role": "tool", "name": "web_search", "content": "Risultato ricerca"}
    ]
    with open(sess_file, "w", encoding="utf-8") as f:
        for e in events:
            f.write(json.dumps(e) + "\n")

    # Mock LLM to raise connection error
    with patch.object(SessionSummarizer, "summarize_via_llm", side_effect=RuntimeError("Connection refused")):
        result = await SessionSummarizer.summarize_session(
            agent_name="BradiBot",
            session_id=sess_id,
            mode="auto",
        )

    # Should not raise, should have fallen back to structural summary
    assert f"### Session {sess_id}" in result
    assert "`web_search` (1)" in result

    summary_file = sess_dir / f"{sess_id}.summary.md"
    assert summary_file.exists()


def test_memory_rolling_buffer(temp_workspace):
    """Verify that memory.md retains at most max_rolling closed sessions (anti-bloat)."""
    tmp_path, store = temp_workspace
    mem_mgr = MemoryManager(store)
    
    agent = "BradiBot"
    
    # Insert 5 consecutive sessions with rolling limit = 3
    for i in range(1, 6):
        sid = f"session_{i:03d}"
        summary = f"- Sommario per la sessione numero {i}"
        mem_mgr.append_session_summary(agent, sid, summary, max_rolling=3)

    closed = mem_mgr.get_closed_sessions(agent)
    assert len(closed) == 3

    retained_ids = [s["session_id"] for s in closed]
    # S1 and S2 must have been pruned; S3, S4, S5 must remain
    assert "session_001" not in retained_ids
    assert "session_002" not in retained_ids
    assert "session_003" in retained_ids
    assert "session_004" in retained_ids
    assert "session_005" in retained_ids

    # Update session_005 in place: should update without adding duplicate
    mem_mgr.append_session_summary(agent, "session_005", "- Sommario aggiornato", max_rolling=3)
    closed_after = mem_mgr.get_closed_sessions(agent)
    assert len(closed_after) == 3
    assert "Sommario aggiornato" in closed_after[-1]["content"]


def test_consolidate_memory(temp_workspace):
    """Verify consolidation of enduring facts into stable sections and buffer clearing."""
    tmp_path, store = temp_workspace
    mem_mgr = MemoryManager(store)
    agent = "BradiBot"

    # Setup closed sessions in memory
    mem_mgr.append_session_summary(
        agent,
        "sess_01",
        "- Preferenza: l'utente preferisce risposte concise\n- Lezione: verificare i file prima della modifica"
    )
    mem_mgr.append_session_summary(
        agent,
        "sess_02",
        "- Confermato saldo iniziale contabilità\n- Regola: mai cancellare transazioni confermate"
    )

    closed = mem_mgr.get_closed_sessions(agent)
    assert len(closed) == 2

    # Consolidate with explicit distilled lists
    res = mem_mgr.consolidate_memory(
        agent,
        distilled_general=["L'utente richiede sempre report sintetici", "Saldo iniziale fissato a 500 euro"],
        distilled_lessons=["Verificare i percorsi prima della scrittura"]
    )

    assert res["status"] == "success"
    assert len(res["added_general"]) == 2
    assert len(res["added_lessons"]) == 1
    assert res["cleared_sessions_count"] == 2

    # Verify memory.md content
    mem_path = tmp_path / "agents" / agent / "memory.md"
    content = mem_path.read_text(encoding="utf-8")

    assert "- L'utente richiede sempre report sintetici" in content
    assert "- Saldo iniziale fissato a 500 euro" in content
    assert "- Verificare i percorsi prima della scrittura" in content

    # Closed sessions section must now be empty
    closed_after = mem_mgr.get_closed_sessions(agent)
    assert len(closed_after) == 0


def test_consolidate_memory_structural_autodistill(temp_workspace):
    """Verify structural auto-distillation when consolidate_memory is called with no args."""
    tmp_path, store = temp_workspace
    mem_mgr = MemoryManager(store)
    agent = "BradiBot"

    mem_mgr.append_session_summary(
        agent,
        "sess_auto_1",
        "- L'utente predilige la valuta EUR\n- Lezione appresa: verificare sempre gli ID delle transazioni"
    )

    res = mem_mgr.consolidate_memory(agent)
    assert res["status"] == "success"
    assert res["cleared_sessions_count"] == 1
    assert len(res["added_general"]) >= 1
    assert len(res["added_lessons"]) >= 1

    closed_after = mem_mgr.get_closed_sessions(agent)
    assert len(closed_after) == 0


@pytest.mark.asyncio
async def test_command_router_consolidate(temp_workspace):
    """Verify CommandRouter routes /consolidate and /promuovi_memoria."""
    tmp_path, store = temp_workspace
    
    from core.engine.engine_manager import CecioEngine
    engine = CecioEngine(config=store, client_id="cli", agent_name="BradiBot")
    dispatcher = ToolDispatcher()
    await dispatcher.load_tools()
    mem_mgr = MemoryManager(store)

    # Route with empty closed sessions
    captured = []
    async def callback(msg, **kwargs):
        captured.append(msg)

    routed = await engine._router.route("/consolida", dispatcher, mem_mgr, reply_callback=callback)
    assert routed is True
    assert any("Nessuna sessione chiusa" in m for m in captured)

    # Add a session and test /consolida
    mem_mgr.append_session_summary("BradiBot", "sess_router", "- Nuova informazione acquisita")
    captured.clear()

    routed_again = await engine._router.route("/consolida", dispatcher, mem_mgr, reply_callback=callback)
    assert routed_again is True
    assert any("Memoria consolidata" in m for m in captured)
    await engine.close()


@pytest.mark.asyncio
async def test_summarize_discards_single_unanswered_session(temp_workspace):
    """Verify single-message session without assistant response is discarded and deleted."""
    tmp_path, store = temp_workspace

    sess_id = "test_single_unanswered"
    sess_dir = tmp_path / "sessions" / "BradiBot"
    sess_file = sess_dir / f"{sess_id}.jsonl"

    # Only 1 user message, no assistant response
    events = [{"role": "user", "content": "mostrami le ultime transazioni"}]
    with open(sess_file, "w", encoding="utf-8") as f:
        for e in events:
            f.write(json.dumps(e) + "\n")

    result = await SessionSummarizer.summarize_session(
        agent_name="BradiBot",
        session_id=sess_id,
        mode="auto",
    )

    # Must be marked failed/discarded and session file deleted
    assert result.success is False
    assert "eliminata a priori" in result.output
    assert not sess_file.exists()

