"""Unit test suite for Lotto 6: Delega Multi-Agente & Workspace Effimeri (MB 2.4).

Covers:
  1. Declarative configuration in config.yaml / config_template.yaml (subagents section & general_worker).
  2. Ephemeral agent lifecycle in engine_manager.py (statelessness, zero memory.md, no session summarization, audit .jsonl).
  3. Scoped Context Permissions (file_contesto validation, zero raw prompt dump, on-demand read_file authorization via SecurityService).
  4. Declarative filesystem perimeter in ContextBuilder (working_dir, shared_dirs, scoped_files).
  5. AgentConcurrencyQueue per-agent turn serialization and distinct-agent parallelism.
  6. Delegation slot pinning (slot 1), anti-recursion, and anti-self-delegation guards.
"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
import pytest

from core.common import Paths
from core.config import ConfigStore, get_store, reset_store
from core.dispatcher import ToolDispatcher
from core.engine.concurrency import AgentConcurrencyQueue
from core.engine.context_builder import ContextBuilder
from core.engine.engine_manager import CecioEngine
from core.memory import MemoryManager
from core.security import SecurityGuard, SecurityService
from core.subagents.runner import SubagentRunner, SubagentConfigStore
from core.system_tools.read_file.tool import ReadFileTool
from core.system_tools.write_file.tool import WriteFileTool


@pytest.fixture(autouse=True)
def clean_environment():
    reset_store()
    AgentConcurrencyQueue.reset()
    yield
    reset_store()
    AgentConcurrencyQueue.reset()


# ─── 1. Declarative Configuration & general_worker ─────────────────────────

def test_declarative_subagents_and_general_worker_config():
    """Verify subagents section and general_worker are properly loaded from config.yaml."""
    store = get_store()

    # 1.1 subagents section
    assert store.has("subagents")
    assert store.get("subagents.delegation_slot_id") == 1
    assert store.get("subagents.default_timeout") == 180
    assert store.get("subagents.max_depth") == 1

    # 1.2 general_worker agent
    assert store.has("agents.general_worker")
    gw = store.get_dict("agents.general_worker")
    assert gw.get("ephemeral") is True
    assert gw.get("new_session_on_startup") is True
    assert gw.get("summarize_sessions_on_startup") is False
    assert gw.get("working_dir") == "main_workspace"
    assert "main_workspace/ResearchResults" in gw.get("shared_dirs", [])
    assert "main_workspace/data" in gw.get("shared_dirs", [])
    assert "subagent_directive.md" in gw.get("load_optional_context", [])
    tools = gw.get("tools", {})
    assert set(tools.keys()) == {"read_file", "write_file", "list_directory"}


def test_subagent_runner_general_worker_declarative_with_fallback():
    """Verify SubagentRunner loads general_worker from config store and falls back safely if missing."""
    store = get_store()
    runner = SubagentRunner(agente="general_worker", config=store)

    assert runner.resolve_target_agent("general_worker") == "general_worker"
    assert runner.resolve_target_agent("generico") == "general_worker"
    assert runner.resolve_target_agent("generic_worker") == "general_worker"

    # Test fallback when agents.general_worker is not in store
    mock_empty_store = MagicMock(spec=ConfigStore)
    mock_empty_store.has.return_value = False
    mock_empty_store.get_default.side_effect = lambda k, default=None: default
    mock_empty_store.get_dict.return_value = {}

    runner_fallback = SubagentRunner(agente="general_worker", config=mock_empty_store)
    # Target resolution falls back safely
    assert runner_fallback.resolve_target_agent("general_worker") == "general_worker"


# ─── 2. Core Ephemeral Agents Lifecycle ────────────────────────────────────

def test_normalize_agent_config_ephemeral():
    """Verify _normalize_agent_config correctly normalizes ephemeral field to boolean."""
    assert CecioEngine._normalize_agent_config({"ephemeral": True})["ephemeral"] is True
    assert CecioEngine._normalize_agent_config({"ephemeral": "true"})["ephemeral"] is True
    assert CecioEngine._normalize_agent_config({"ephemeral": "1"})["ephemeral"] is True
    assert CecioEngine._normalize_agent_config({"ephemeral": False})["ephemeral"] is False
    assert CecioEngine._normalize_agent_config({"ephemeral": "false"})["ephemeral"] is False
    assert CecioEngine._normalize_agent_config({})["ephemeral"] is False


@pytest.mark.asyncio
async def test_ephemeral_agent_always_starts_clean_session(tmp_path: Path):
    """Verify an ephemeral agent always creates a new session and never resumes old .jsonl sessions."""
    store = get_store()
    sess_dir = tmp_path / "sessions"
    agent_dir = sess_dir / "general_worker"
    agent_dir.mkdir(parents=True)

    # Pre-populate an old session file
    old_session_file = agent_dir / "old_session_12345_cli.jsonl"
    old_entry = json.dumps({"role": "user", "content": "Vecchia conversazione passata"}) + "\n"
    old_session_file.write_text(old_entry, encoding="utf-8")

    engine = CecioEngine(
        config=store,
        client_id="cli",
        agent_name="general_worker",
        sessions_dir=sess_dir,
    )

    # Must start clean with empty context and new session ID
    assert engine.context_window == []
    assert engine.session_id != "old_session_12345_cli"
    await engine.close()


@pytest.mark.asyncio
async def test_ephemeral_agent_bypasses_startup_session_summarization(tmp_path: Path):
    """Verify startup_tasks / summarize_past_sessions is completely bypassed (returns 0) for ephemeral agents."""
    store = get_store()
    sess_dir = tmp_path / "sessions"
    agent_dir = sess_dir / "general_worker"
    agent_dir.mkdir(parents=True)

    old_file = agent_dir / "past_session_cli.jsonl"
    old_file.write_text(
        json.dumps({"role": "user", "content": "test"}) + "\n"
        + json.dumps({"role": "assistant", "content": "reply"}) + "\n",
        encoding="utf-8",
    )

    engine = CecioEngine(
        config=store,
        client_id="cli",
        agent_name="general_worker",
        sessions_dir=sess_dir,
    )

    dispatcher = MagicMock()
    mem_mgr = MagicMock()

    res = await engine.startup_tasks(dispatcher, mem_mgr)
    assert res == 0
    mem_mgr.append_session_summary.assert_not_called()

    # Also test via explicit alias
    res_alias = await engine.summarize_past_sessions(dispatcher, mem_mgr)
    assert res_alias == 0
    mem_mgr.append_session_summary.assert_not_called()
    await engine.close()


@pytest.mark.asyncio
async def test_ephemeral_agent_rolls_session_without_memory_update(tmp_path: Path):
    """Verify _auto_roll_session / roll_session resets context without summarizing or appending to memory.md."""
    store = get_store()
    sess_dir = tmp_path / "sessions"

    engine = CecioEngine(
        config=store,
        client_id="cli",
        agent_name="general_worker",
        sessions_dir=sess_dir,
    )
    engine.context_window = [
        {"role": "user", "content": "Question 1"},
        {"role": "assistant", "content": "Answer 1"},
    ]
    old_session_id = engine.session_id

    dispatcher = MagicMock()
    mem_mgr = MagicMock()

    await engine.roll_session(dispatcher, mem_mgr)

    assert engine.context_window == []
    assert engine.session_id != old_session_id
    mem_mgr.append_session_summary.assert_not_called()
    dispatcher.get_tool_config.assert_not_called()
    await engine.close()


@pytest.mark.asyncio
async def test_ephemeral_agent_maintains_jsonl_audit_log(tmp_path: Path):
    """Verify that execution turns for ephemeral agents still generate .jsonl audit logs."""
    store = get_store()
    sess_dir = tmp_path / "sessions"

    engine = CecioEngine(
        config=store,
        client_id="cli",
        agent_name="general_worker",
        sessions_dir=sess_dir,
    )

    await engine._append_session({"role": "user", "content": "Audit task command"})
    await engine._append_session({"role": "ai", "content": "Audit task result"})

    session_file = sess_dir / "general_worker" / f"{engine.session_id}.jsonl"
    assert session_file.exists()
    lines = [json.loads(l) for l in session_file.read_text(encoding="utf-8").strip().splitlines()]
    assert any(m.get("_type") == "metadata" for m in lines)
    assert any(m.get("content") == "Audit task command" for m in lines)
    assert any(m.get("content") == "Audit task result" for m in lines)
    await engine.close()


# ─── 3. Scoped Context Permissions & Zero Raw Dump ──────────────────────────

def test_resolve_scoped_files():
    """Verify resolve_scoped_files validates paths within project root and formats relative paths."""
    valid_file = "main_workspace/data/report.csv"
    display, resolved = SubagentRunner.resolve_scoped_files([valid_file])
    assert len(display) == 1
    assert display[0] == "main_workspace/data/report.csv"
    assert resolved[0] == (Paths.root / valid_file).resolve()

    # Reject non-existent file outside project root
    display_bad, resolved_bad = SubagentRunner.resolve_scoped_files(["C:/Windows/System32/non_existent_secret.dll"])
    assert len(display_bad) == 0
    assert len(resolved_bad) == 0


def test_build_subagent_prompt_zero_raw_dump(tmp_path: Path):
    """Verify build_subagent_prompt formats executive summary without dumping raw file text."""
    runner = SubagentRunner()
    doc = tmp_path / "sample_doc.txt"
    doc.write_text("SENSITIVE_CONTENT_THAT_MUST_NOT_BE_DUMPED_IN_PROMPT", encoding="utf-8")

    prompt = runner.build_subagent_prompt(
        compito="Estrai i totali finanziari",
        file_contesto=[str(doc)],
        dettagli="Output in formato JSON",
    )

    assert "### COMPITO DELEGATO" in prompt
    assert "Estrai i totali finanziari" in prompt
    assert "### FILE DI CONTESTO AUTORIZZATI (consultabili on-demand via 'read_file')" in prompt
    assert "sample_doc.txt" in prompt
    assert "SENSITIVE_CONTENT_THAT_MUST_NOT_BE_DUMPED_IN_PROMPT" not in prompt


@pytest.mark.asyncio
async def test_scoped_files_authorized_for_read_file_inspection():
    """Verify SecurityService authorizes read_file for scoped_files even if outside regular sandbox."""
    # Create an external file inside project root but outside general_worker sandbox (test directory)
    test_file = Paths.root / "test" / "_tmp_scoped_test_file.txt"
    test_file.write_text("L1: Colonna A, Colonna B\nL2: Dato 1, Dato 2\n", encoding="utf-8")

    reader = ReadFileTool()
    writer = WriteFileTool()

    try:
        # Before registration: read_file should fail (outside sandbox)
        auth_before = SecurityService.resolve_and_authorize(
            "test/_tmp_scoped_test_file.txt",
            agent_name="general_worker",
            operation="read",
        )
        assert not auth_before.is_authorized

        # Register scoped file
        SecurityService.register_scoped_files("general_worker", [test_file])

        # After registration: read_file is authorized!
        auth_after = SecurityService.resolve_and_authorize(
            "test/_tmp_scoped_test_file.txt",
            agent_name="general_worker",
            operation="read",
        )
        assert auth_after.is_authorized
        assert auth_after.resolved_path == test_file.resolve()

        # Execute read_file tool
        read_res = await reader.execute({"path": "test/_tmp_scoped_test_file.txt"}, agent_name="general_worker")
        assert read_res.success is True
        assert "Colonna A" in read_res.output

        # write_file must NOT be authorized for scoped files outside regular sandbox
        write_res = await writer.execute(
            {"path": "test/_tmp_scoped_test_file.txt", "content": "Attacco di scrittura"},
            agent_name="general_worker",
        )
        assert write_res.success is False
        assert "Accesso negato" in write_res.output
    finally:
        SecurityService.unregister_scoped_files("general_worker")
        test_file.unlink(missing_ok=True)

    # After unregistration: back to unauthorized
    auth_final = SecurityService.resolve_and_authorize(
        "test/_tmp_scoped_test_file.txt",
        agent_name="general_worker",
        operation="read",
    )
    assert not auth_final.is_authorized


@pytest.mark.asyncio
async def test_subagent_delegation_slot_pinning_and_anti_self_delegation():
    """Verify delegation_slot_id is applied to subagent engine and self-delegation is blocked."""
    store = get_store()
    runner = SubagentRunner(
        agente="BradiBot",
        compito="Self delegation attempt",
        parent_agent="BradiBot",
        config=store,
    )

    # Self delegation blocked
    res_self = await runner.run()
    assert "**Esito:** Fallito" in res_self
    assert "non può delegare un compito a se stesso" in res_self

    # Delegation slot pinning to slot 1
    runner_valid = SubagentRunner(
        agente="TalpaBot",
        compito="Valid task",
        parent_agent="BradiBot",
        config=store,
    )
    with patch("core.subagents.runner.CecioEngine") as mock_engine_cls:
        mock_inst = MagicMock()
        mock_inst.close = AsyncMock()
        mock_inst.context_window = [{"role": "assistant", "content": "**Esito:** Completato\nSintesi: OK"}]
        mock_inst.process_input = AsyncMock()
        mock_engine_cls.return_value = mock_inst

        await runner_valid.run()

        # Verify config override holds inference_slot_id: 1
        _, kwargs = mock_engine_cls.call_args
        sub_cfg = kwargs["config"]
        assert sub_cfg.get("agents.TalpaBot.inference_slot_id") == 1
        assert mock_inst._llm_client._override_slot_id == 1


# ─── 4. Declarative Filesystem Perimeter in ContextBuilder ─────────────────

@pytest.mark.asyncio
async def test_context_builder_declarative_filesystem_perimeter():
    """Verify ContextBuilder includes working_dir, shared_dirs, and scoped_files in system prompt."""
    mock_engine = MagicMock()
    mock_engine.current_agent = "general_worker"
    mock_engine.agent_config = {
        "working_dir": "main_workspace",
        "shared_dirs": ["main_workspace/data", "main_workspace/ResearchResults"],
        "scoped_files": ["main_workspace/data/target_report.csv"],
        "ephemeral": True,
    }
    builder = ContextBuilder(mock_engine)
    mem_mgr = MagicMock()

    prompt = await builder.build_system_prompt(mem_mgr)

    # Standardized filesystem block
    assert "### Cartelle di Lavoro Condivise (shared_dirs)" in prompt
    assert "- **working_dir:** `main_workspace`" in prompt
    assert "- `main_workspace/data`" in prompt
    assert "- `main_workspace/ResearchResults`" in prompt
    assert "- **scoped_files:**" in prompt
    assert "- `main_workspace/data/target_report.csv`" in prompt

    # Ephemeral agent must NOT include memory.md
    assert "### memory.md" not in prompt
    mem_mgr.read_agent_file.assert_not_called()


# ─── 5. AgentConcurrencyQueue Serialization & Parallelism ──────────────────

@pytest.mark.asyncio
async def test_agent_concurrency_queue_serializes_same_agent():
    """Verify concurrent tasks for the same agent are serialized in FIFO order."""
    execution_order = []

    async def turn_worker(worker_id: int, duration: float):
        async with AgentConcurrencyQueue.acquire("TalpaBot"):
            execution_order.append(f"start_{worker_id}")
            await asyncio.sleep(duration)
            execution_order.append(f"end_{worker_id}")

    # Launch two concurrent turns for TalpaBot
    task1 = asyncio.create_task(turn_worker(1, 0.05))
    task2 = asyncio.create_task(turn_worker(2, 0.02))

    await asyncio.gather(task1, task2)

    # Worker 1 must completely finish before Worker 2 begins
    assert execution_order == ["start_1", "end_1", "start_2", "end_2"]


@pytest.mark.asyncio
async def test_agent_concurrency_queue_allows_different_agents_in_parallel():
    """Verify concurrent tasks for different agents execute in parallel without blocking."""
    events = []

    async def agent_task(agent_name: str, delay: float):
        async with AgentConcurrencyQueue.acquire(agent_name):
            events.append(f"{agent_name}_start")
            await asyncio.sleep(delay)
            events.append(f"{agent_name}_end")

    # Start BradiBot (0.05s) and TalpaBot (0.02s) concurrently
    task_bradi = asyncio.create_task(agent_task("BradiBot", 0.06))
    task_talpa = asyncio.create_task(agent_task("TalpaBot", 0.02))

    await asyncio.gather(task_bradi, task_talpa)

    # TalpaBot must start and complete while BradiBot is still running
    assert events[0] == "BradiBot_start"
    assert events[1] == "TalpaBot_start"
    assert events[2] == "TalpaBot_end"
    assert events[3] == "BradiBot_end"
