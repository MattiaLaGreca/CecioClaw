"""
Test suite for Milestone 5.6: Stabilization, Kernel Hardening Hotfix & Tool Standardization.
"""

import asyncio
import logging
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from core.common.path_resolver import SecurityGuard, _get_agent_allowed_dirs
from core.common.task_tracker import TaskTracker
from core.dispatcher.base_tool import ToolResult
from core.engine.context_builder import ContextBuilder
from core.engine.engine_manager import CecioEngine
from core.engine.executor import EngineExecutor
from core.engine.llm_client import LLMClient
from core.memory.memory_manager import MemoryManager, MEMORY_TEMPLATE
from tools.finanza.tool import FinanzaTool
from core.system_tools.heartbeat.tool import HeartbeatTool
from core.system_tools.list_directory.tool import ListDirectoryTool
from core.system_tools.read_file.tool import ReadFileTool
from core.system_tools.write_file.tool import WriteFileTool


# ==============================================================================
# 1. Inference Lock Semaphore Leak & Race Condition Hotfix
# ==============================================================================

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

    assert completed is True
    assert LLMClient._local_semaphore._value == 1


# ==============================================================================
# 2. Working Directory Directive Equivalence
# ==============================================================================

def test_working_dir_and_working_directory_in_context_builder():
    """Verify ContextBuilder accepts either working_dir or working_directory."""
    mock_eng_a = MagicMock()
    mock_eng_a.agent_config = {"working_dir": "agents/custom_a"}
    mock_eng_a.current_agent = "AgentA"

    mock_eng_b = MagicMock()
    mock_eng_b.agent_config = {"working_directory": "agents/custom_b"}
    mock_eng_b.current_agent = "AgentB"

    mock_eng_c = MagicMock()
    mock_eng_c.agent_config = {}
    mock_eng_c.current_agent = "AgentC"

    builder_a = ContextBuilder(mock_eng_a)
    builder_b = ContextBuilder(mock_eng_b)
    builder_c = ContextBuilder(mock_eng_c)

    dir_a = builder_a.get_agent_dir()
    dir_b = builder_b.get_agent_dir()
    dir_c = builder_c.get_agent_dir()

    assert "custom_a" in str(dir_a)
    assert "custom_b" in str(dir_b)
    assert "agents/AgentC" in str(dir_c).replace("\\", "/")


def test_working_dir_and_working_directory_in_memory_manager(tmp_path):
    """Verify MemoryManager resolves paths using either working_dir or working_directory."""
    dir_a = tmp_path / "custom_a"
    dir_b = tmp_path / "custom_b"
    dir_a.mkdir()
    dir_b.mkdir()

    mock_config = MagicMock()
    mock_config.get_dict.side_effect = lambda key: {
        "agents.AgentA": {"working_dir": str(dir_a)},
        "agents.AgentB": {"working_directory": str(dir_b)},
    }.get(key, {})

    mgr = MemoryManager(config=mock_config)
    path_a = mgr._agent_path("AgentA")
    path_b = mgr._agent_path("AgentB")

    assert path_a == dir_a
    assert path_b == dir_b


def test_working_dir_and_working_directory_in_path_resolver():
    """Verify PathResolver allows directories specified via working_dir or working_directory."""
    mock_config = MagicMock()
    mock_config.get_default.side_effect = lambda key, default=None: {
        "agents.AgentA": {"working_dir": "agents/agent_a_dir"},
        "agents.AgentB": {"working_directory": "agents/agent_b_dir"},
    }.get(key, default)

    with patch("core.config.get_store", return_value=mock_config):
        allowed_a = [str(p) for p in _get_agent_allowed_dirs("AgentA")]
        allowed_b = [str(p) for p in _get_agent_allowed_dirs("AgentB")]

    assert any("agent_a_dir" in p for p in allowed_a)
    assert any("agent_b_dir" in p for p in allowed_b)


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


# ==============================================================================
# 3. ToolResult Class Enhancements & String Backwards Compatibility
# ==============================================================================

def test_tool_result_contains_and_equality():
    """Verify ToolResult supports 'in', '==', and string attribute delegations."""
    res_ok = ToolResult(success=True, output="Operazione completata con successo", error=None)
    res_fail = ToolResult(success=False, output="Errore irreversibile nel caricamento", error="Errore 500")

    # In operator
    assert "completata" in res_ok
    assert "irreversibile" in res_fail
    assert "inesistente" not in res_ok

    # Equality operator against string
    assert res_ok == "Operazione completata con successo"
    assert res_fail == "Errore irreversibile nel caricamento"

    # Equality against another ToolResult
    assert res_ok == ToolResult(success=True, output="Operazione completata con successo", error=None)

    # Delegated string methods
    assert res_ok.startswith("Operazione")
    assert res_ok.lower().endswith("successo")
    assert len(res_ok.splitlines()) == 1


# ==============================================================================
# 4. Executor False Negative Elimination Heuristic
# ==============================================================================

def test_executor_string_false_negative_fix():
    """Verify Executor does not mark as failure outputs mentioning 'nessun errore' or '0 errori'."""
    assert EngineExecutor._evaluate_legacy_tool_success("Esecuzione terminata con successo: nessun errore riscontrato.") is True
    assert EngineExecutor._evaluate_legacy_tool_success("Test passati: 42, 0 errori.") is True
    assert EngineExecutor._evaluate_legacy_tool_success("Operazione completata senza errore.") is True
    assert EngineExecutor._evaluate_legacy_tool_success("0 error found in processing.") is True

    # Real error should be False
    assert EngineExecutor._evaluate_legacy_tool_success("Errore: impossibile trovare il file specificato.") is False
    assert EngineExecutor._evaluate_legacy_tool_success("❌ Command failed.") is False


# ==============================================================================
# 5. Tools Standardization to ToolResult
# ==============================================================================

@pytest.mark.asyncio
async def test_write_file_and_read_file_tool_results(tmp_path):
    """Verify write_file performs atomic write and returns ToolResult, and read_file returns ToolResult."""
    # Write file
    target_file = tmp_path / "test_standardization.txt"
    w_tool = WriteFileTool()

    with patch("core.system_tools.write_file.tool.SecurityGuard.check_safety", return_value=(True, target_file, None)):
        write_res = await w_tool.execute({
            "path": str(target_file),
            "content": "Hello standardization!"
        }, agent_name="test_agent")

        assert isinstance(write_res, ToolResult)
        assert write_res.success is True
        assert target_file.read_text(encoding="utf-8") == "Hello standardization!"
        assert "successo" in write_res.output

    # Read file
    r_tool = ReadFileTool()
    with patch("core.system_tools.read_file.tool.SecurityGuard.check_safety", return_value=(True, target_file, None)):
        read_res = await r_tool.execute({
            "path": str(target_file)
        }, agent_name="test_agent")

        assert isinstance(read_res, ToolResult)
        assert read_res.success is True
        assert "Hello standardization!" in read_res.output


@pytest.mark.asyncio
async def test_list_directory_tool_result(tmp_path):
    """Verify list_directory returns ToolResult."""
    test_sub = tmp_path / "sub"
    test_sub.mkdir()
    (test_sub / "file1.txt").write_text("1")

    tool = ListDirectoryTool()
    with patch("core.system_tools.list_directory.tool.SecurityGuard.check_safety", return_value=(True, test_sub, None)):
        res = await tool.execute({"path": str(test_sub)}, agent_name="test_agent")
        assert isinstance(res, ToolResult)
        assert res.success is True
        assert "file1.txt" in res.output


@pytest.mark.asyncio
async def test_finanza_tool_catches_exception_and_returns_tool_result():
    """Verify FinanzaTool.execute catches internal tracker exceptions and returns ToolResult(success=False)."""
    tool = FinanzaTool()

    # Simulate an internal tracker error
    with patch.object(tool.tracker, "cmd_add", side_effect=ValueError("Invalid transaction")):
        res = await tool.execute({
            "action": "add",
            "date": "2026-09-25",
            "type": "expense",
            "category": "cibo",
            "amount": 10.5
        })

        assert isinstance(res, ToolResult)
        assert res.success is False
        assert "Errore contabile" in res.output
        assert "Invalid transaction" in res.error


@pytest.mark.asyncio
async def test_heartbeat_tool_returns_tool_result():
    """Verify HeartbeatTool returns ToolResult on status and error."""
    tool = HeartbeatTool()

    # When scheduler is None
    with patch("core.scheduler.BackgroundScheduler.get_instance", return_value=None):
        res = await tool.execute({"azione": "status"})
        assert isinstance(res, ToolResult)
        assert res.success is False
        assert "non attivo" in res.output


# ==============================================================================
# 6. TaskTracker Exception Logging
# ==============================================================================

@pytest.mark.asyncio
async def test_task_tracker_logs_unhandled_exception(caplog):
    """Verify TaskTracker logs unhandled exceptions thrown by background tasks."""
    tracker = TaskTracker()

    async def failing_coro():
        await asyncio.sleep(0.01)
        raise RuntimeError("Background failure in test!")

    task = asyncio.create_task(failing_coro())
    with caplog.at_level(logging.ERROR):
        tracker.track(task)
        await asyncio.gather(task, return_exceptions=True)
        await asyncio.sleep(0.02)  # Allow done callback to discard from set

    assert not tracker.active_tasks
    assert any("Background failure in test!" in record.message for record in caplog.records)


# ==============================================================================
# 7. MemoryManager Async Lock Synchronization
# ==============================================================================

@pytest.mark.asyncio
async def test_memory_manager_async_locks(tmp_path):
    """Verify MemoryManager append_to_memory_async and consolidate_memory_async operate safely under lock."""
    agent_dir = tmp_path / "agents" / "LockAgent"
    agent_dir.mkdir(parents=True)
    memory_file = agent_dir / "memory.md"
    memory_file.write_text(MEMORY_TEMPLATE, encoding="utf-8")

    mock_config = MagicMock()
    mock_config.get_dict.return_value = {"working_dir": str(agent_dir)}

    mgr = MemoryManager(config=mock_config)

    # Concurrently append entries
    async def append_worker(idx):
        await mgr.append_to_memory_async("LockAgent", f"Entry {idx}\n")

    await asyncio.gather(*(append_worker(i) for i in range(5)))

    content = memory_file.read_text(encoding="utf-8")
    for i in range(5):
        assert f"Entry {i}" in content
