"""Test suite for Milestone M5.5: Kernel Hardening, ToolResult, Async I/O,

Scheduler fixes, TaskTracker, and Accounting safety.
"""

import json
import time
import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from core.common import Paths, TaskTracker
from core.common.async_io import safe_read_text, atomic_write_text, atomic_write_json
from core.dispatcher.base_tool import BaseTool, ToolResult
from core.engine.context_builder import ContextBuilder
from core.engine.executor import EngineExecutor
from core.engine.llm_client import LLMClient
from core.engine.session_writer import SessionWriter
from core.scheduler.scheduler import BackgroundScheduler, RoutineEntry
from tools.finanza.finance_tracker import FinanceTracker


# =============================================================================
# 1. ToolResult & "Due Punti" Bug Fix Tests
# =============================================================================

def test_tool_result_dataclass():
    """Verify ToolResult dataclass fields and string conversion."""
    res_ok = ToolResult(success=True, output="Operazione riuscita con successo")
    assert res_ok.success is True
    assert str(res_ok) == "Operazione riuscita con successo"
    assert res_ok.error is None
    assert res_ok.data is None

    res_err = ToolResult(
        success=False,
        output="Fallimento critico",
        error="Dettaglio errore interno",
        data={"code": 500}
    )
    assert res_err.success is False
    assert str(res_err) == "Fallimento critico"
    assert res_err.error == "Dettaglio errore interno"
    assert res_err.data == {"code": 500}


def _create_mock_engine():
    mock_engine = MagicMock()
    mock_engine.current_agent = "RiccBot"
    mock_engine.session_id = "test_sess"
    mock_engine.context_max_tokens = 4000
    mock_engine.context_window = []
    mock_engine._append_session = AsyncMock()
    mock_engine._print_markdown = MagicMock()
    mock_engine._print = MagicMock()
    mock_engine._check_context_saturation = AsyncMock()
    mock_engine.agent_config = {"streaming": False}
    mock_engine.model_config = {}
    mock_engine.config.get_default.return_value = 25
    mock_engine.config.get_dict.return_value = {"test_tool": {}}

    mock_builder = MagicMock()
    mock_builder.build_system_prompt = AsyncMock(return_value="System Prompt")
    mock_engine._context_builder = mock_builder

    mock_llm = MagicMock()
    mock_llm.call_lmstudio = AsyncMock()
    mock_llm.call_api = AsyncMock()
    mock_engine._llm_client = mock_llm
    return mock_engine


@pytest.mark.asyncio
async def test_executor_tool_result_failure_without_colon(tmp_path):
    """Verify executor handles ToolResult(success=False) even without colon 'errore:'.

    Also verify keep_to_context='on_failure' keeps the result in context.
    """
    mock_engine = _create_mock_engine()

    # Tool returns ToolResult with success=False, but output has NO colon
    async def mock_tool_func(args, agent_name="default"):
        return ToolResult(
            success=False,
            output="Execution failed because file is missing",
            error="FileNotFound"
        )

    mock_dispatcher = MagicMock()
    tool_cfg = MagicMock()
    tool_cfg.name = "test_tool"
    tool_cfg.func = mock_tool_func
    tool_cfg.default_settings = {"keep_to_context": "on_failure", "show_output_chars": -1}
    mock_dispatcher.get_tool_config.return_value = tool_cfg

    executor = EngineExecutor(mock_engine)

    # Mock tool call from model
    tool_calls = [{
        "id": "call_fail_01",
        "name": "test_tool",
        "arguments": {}
    }]

    mock_engine._llm_client.call_lmstudio = AsyncMock(side_effect=[
        ("", tool_calls, ""),  # Iteration 1: model asks for tool
        ("Final answer after tool", [], "")  # Iteration 2: model concludes
    ])

    await executor.process_input("Trigger tool", mock_dispatcher, MagicMock())

    # Verify tool result was added to context because success=False and keep_to_context='on_failure'
    tool_msgs = [m for m in mock_engine.context_window if m.get("role") == "tool"]
    assert len(tool_msgs) == 1
    assert "Execution failed because file is missing" in tool_msgs[0]["content"]


@pytest.mark.asyncio
async def test_executor_tool_result_success_with_colon(tmp_path):
    """Verify executor handles ToolResult(success=True) even if output contains a colon.

    This ensures the 'due punti' bug is definitively eradicated.
    With keep_to_context='on_failure', success=True means the result is discarded from context.
    """
    mock_engine = _create_mock_engine()

    # Tool returns ToolResult with success=True, but output contains colons
    async def mock_tool_func(args, agent_name="default"):
        return ToolResult(
            success=True,
            output="Status: Completed successfully without errors: 100% done"
        )

    mock_dispatcher = MagicMock()
    tool_cfg = MagicMock()
    tool_cfg.name = "test_tool"
    tool_cfg.func = mock_tool_func
    tool_cfg.default_settings = {"keep_to_context": "on_failure", "show_output_chars": -1}
    mock_dispatcher.get_tool_config.return_value = tool_cfg

    executor = EngineExecutor(mock_engine)

    tool_calls = [{
        "id": "call_succ_01",
        "name": "test_tool",
        "arguments": {}
    }]

    mock_engine._llm_client.call_lmstudio = AsyncMock(side_effect=[
        ("", tool_calls, ""),
        ("Final answer", [], "")
    ])

    await executor.process_input("Trigger tool", mock_dispatcher, MagicMock())

    # Because success=True and keep_to_context='on_failure', full output is omitted and replaced by system success notice
    tool_msgs = [m for m in mock_engine.context_window if m.get("role") == "tool"]
    assert len(tool_msgs) == 1
    assert "Output omitted to save context" in tool_msgs[0]["content"]
    assert "Action completed successfully" in tool_msgs[0]["content"]
    assert "Status: Completed successfully" not in tool_msgs[0]["content"]


# =============================================================================
# 2. Async I/O & SessionWriter JSONL-only
# =============================================================================

@pytest.mark.asyncio
async def test_async_io_operations(tmp_path):
    """Verify safe_read_text, atomic_write_text, and atomic_write_json."""
    file_path = tmp_path / "subdir" / "sample.txt"
    json_path = tmp_path / "subdir" / "data.json"

    # 1. atomic_write_text & safe_read_text
    await atomic_write_text(file_path, "Hello Async I/O!")
    assert file_path.exists()
    content = await safe_read_text(file_path)
    assert content == "Hello Async I/O!"

    # 2. atomic_write_json
    payload = {"status": "ok", "items": [1, 2, 3]}
    await atomic_write_json(json_path, payload)
    assert json_path.exists()
    raw_json = await safe_read_text(json_path)
    loaded = json.loads(raw_json)
    assert loaded == payload


@pytest.mark.asyncio
async def test_session_writer_jsonl_only_no_md(tmp_path):
    """Verify SessionWriter writes strictly to .jsonl and NEVER produces a .md file."""
    writer = SessionWriter("TestAgent", "session_m55", base_dir=tmp_path)

    # Sync append
    writer.append({"role": "user", "content": "Messaggio sincrono"})

    # Async append
    await writer.append_async({"role": "ai", "content": "Risposta asincrona"})

    sess_dir = tmp_path / "TestAgent"
    jsonl_file = sess_dir / "session_m55.jsonl"
    md_file = sess_dir / "session_m55.md"

    # .jsonl must exist and contain both entries
    assert jsonl_file.exists()
    all_raw_lines = [json.loads(line) for line in jsonl_file.read_text(encoding="utf-8").strip().split("\n")]
    assert all_raw_lines[0].get("_type") == "metadata"
    assert all_raw_lines[0].get("session_id") == "session_m55"
    lines = [json.loads(line) for line in jsonl_file.read_text(encoding="utf-8").strip().split("\n")]
    lines = [l for l in lines if l.get("_type") != "metadata"]
    assert len(lines) == 2
    assert lines[0]["content"] == "Messaggio sincrono"
    assert lines[1]["content"] == "Risposta asincrona"

    # .md must NOT exist
    assert not md_file.exists()


# =============================================================================
# 3. ContextBuilder st_mtime Cache Tests
# =============================================================================

@pytest.mark.asyncio
async def test_context_builder_mtime_cache(tmp_path):
    """Verify ContextBuilder caches read files and avoids repeated disk reads when mtime is unchanged."""
    mock_engine = MagicMock()
    mock_engine.agent_config = {
        "working_directory": str(tmp_path / "agents" / "RiccBot"),
        "load_optional_context": [],
        "shared_dirs": []
    }
    mock_engine.current_agent = "RiccBot"

    agent_dir = tmp_path / "agents" / "RiccBot"
    agent_dir.mkdir(parents=True)
    identity_file = agent_dir / "identity.md"
    identity_file.write_text("Io sono RiccBot originale.", encoding="utf-8")

    cb = ContextBuilder(mock_engine)
    mock_memory = MagicMock()
    mock_memory.read_agent_file.return_value = "Memoria di test"

    # First call: cache miss, reads from disk
    prompt1 = await cb.build_system_prompt(mock_memory)
    assert "Io sono RiccBot originale." in prompt1
    assert identity_file in cb._file_cache
    cached_mtime, cached_content = cb._file_cache[identity_file]
    assert cached_content == "Io sono RiccBot originale."

    # Spy on safe_read_text to confirm zero disk reads on cache hit
    with patch("core.engine.context_builder.safe_read_text", AsyncMock()) as mock_safe_read:
        prompt2 = await cb.build_system_prompt(mock_memory)
        assert "Io sono RiccBot originale." in prompt2
        mock_safe_read.assert_not_called()

    # Modify file and update mtime: cache must invalidate
    time.sleep(0.05)  # Ensure mtime changes
    identity_file.write_text("Io sono RiccBot aggiornato.", encoding="utf-8")

    prompt3 = await cb.build_system_prompt(mock_memory)
    assert "Io sono RiccBot aggiornato." in prompt3
    assert cb._file_cache[identity_file][1] == "Io sono RiccBot aggiornato."


# =============================================================================
# 4. FinanceTracker Anti-Corruption Hardening Tests
# =============================================================================

def test_finance_tracker_corrupted_categories_raises_without_bak(tmp_path):
    """Verify FinanceTracker raises RuntimeError and saves diagnostic copy if categories.json is corrupt and no .bak exists."""
    cat_path = tmp_path / "main_workspace" / "data" / "Contabilità" / "categories.json"
    cat_path.parent.mkdir(parents=True, exist_ok=True)
    cat_path.write_text("CORRUPTED { INVALID JSON ]]", encoding="utf-8")

    with pytest.raises(RuntimeError) as exc_info:
        FinanceTracker(base_dir=tmp_path)

    assert "File contabile corrotto" in str(exc_info.value)
    assert "Non sovrascrivere!" in str(exc_info.value)

    # Verify diagnostic file was created
    diag_files = list(cat_path.parent.glob("categories.json.corrupted.*"))
    assert len(diag_files) == 1
    assert diag_files[0].read_text(encoding="utf-8") == "CORRUPTED { INVALID JSON ]]"


def test_finance_tracker_corrupted_categories_restores_from_bak(tmp_path):
    """Verify FinanceTracker automatically restores from categories.json.bak when primary is corrupt."""
    cat_dir = tmp_path / "main_workspace" / "data" / "Contabilità"
    cat_dir.mkdir(parents=True, exist_ok=True)
    cat_path = cat_dir / "categories.json"
    bak_path = cat_dir / "categories.json.bak"

    cat_path.write_text("BROKEN JSON {{{{", encoding="utf-8")
    valid_data = {"categories": {"income": ["Stipendio"], "expense": ["Spesa"], "invested": []}}
    bak_path.write_text(json.dumps(valid_data), encoding="utf-8")

    ft = FinanceTracker(base_dir=tmp_path)
    assert ft.categories == valid_data


def test_finance_tracker_corrupted_state_raises_without_bak(tmp_path):
    """Verify FinanceTracker raises RuntimeError if state.json is corrupt and no .bak exists."""
    contab_dir = tmp_path / "main_workspace" / "data" / "Contabilità"
    contab_dir.mkdir(parents=True, exist_ok=True)
    state_path = contab_dir / "state.json"
    state_path.write_text("MALFORMED STATE DATA :::", encoding="utf-8")

    ft = FinanceTracker(base_dir=tmp_path)
    with pytest.raises(RuntimeError) as exc_info:
        ft._load_state()

    assert "File contabile corrotto" in str(exc_info.value)


# =============================================================================
# 5. Scheduler Telegram Broadcast & Filtering Tests
# =============================================================================

@pytest.mark.asyncio
async def test_scheduler_telegram_broadcast_list_and_agent_filtering(tmp_path):
    """Verify scheduler iterates tg_ch.engines directly (List) and filters traces by routine.agente."""
    scheduler = BackgroundScheduler(storage_path=tmp_path / "timers.json")

    # Mock Telegram Channel with list of engines
    mock_eng_ricc = MagicMock()
    mock_eng_ricc.current_agent = "RiccBot"
    mock_eng_ricc._append_session = AsyncMock()

    mock_eng_talpa = MagicMock()
    mock_eng_talpa.current_agent = "TalpaBot"
    mock_eng_talpa._append_session = AsyncMock()

    mock_tg_ch = MagicMock()
    # tg_ch.engines is a LIST of CecioEngine instances, not a dict
    mock_tg_ch.engines = [mock_eng_ricc, mock_eng_talpa]

    mock_ch_mgr = MagicMock()
    mock_ch_mgr.get_channel.side_effect = lambda name: mock_tg_ch if name == "telegram" else None
    scheduler._channel_manager = mock_ch_mgr

    routine = RoutineEntry(
        id="test_routine_01",
        nome="Controllo Notturno",
        tipo="tool",
        agente="RiccBot",
        quando="0 2 * * *",
        tool="web_search",
    )

    # Record causal trace
    await scheduler._record_causal_trace(
        routine=routine,
        tool_called="web_search",
        tool_args={"query": "test"},
        synthesis="Tutto ok.",
    )

    # RiccBot engine must have received the session trace
    mock_eng_ricc._append_session.assert_called_once()
    trace_entry = mock_eng_ricc._append_session.call_args[0][0]
    assert trace_entry["role"] == "system"
    assert "Controllo Notturno" in trace_entry["content"]

    # TalpaBot engine must NOT have received it (filtered by agent)
    mock_eng_talpa._append_session.assert_not_called()


# =============================================================================
# 6. TaskTracker Graceful Cancellation & Lifecycle Tests
# =============================================================================

@pytest.mark.asyncio
async def test_task_tracker_lifecycle_and_cancellation():
    """Verify TaskTracker tracks tasks, auto-discards on completion, and cancels cleanly."""
    tracker = TaskTracker()

    # 1. Normal completion auto-discard
    async def quick_work():
        await asyncio.sleep(0.01)
        return 42

    t1 = tracker.track(asyncio.create_task(quick_work()))
    assert t1 in tracker.active_tasks
    await t1
    assert t1 not in tracker.active_tasks

    # 2. Cancel all running background tasks
    async def slow_work():
        await asyncio.sleep(10.0)

    t2 = tracker.track(asyncio.create_task(slow_work()))
    t3 = tracker.track(asyncio.create_task(slow_work()))
    assert len(tracker.active_tasks) == 2

    await tracker.cancel_all(timeout=1.0)
    assert len(tracker.active_tasks) == 0
    assert t2.cancelled()
    assert t3.cancelled()


# =============================================================================
# 7. LLMClient Inference Lock & Interactive User Precedence Tests
# =============================================================================

@pytest.mark.asyncio
async def test_llm_client_local_endpoint_detection():
    """Verify is_local_endpoint correctly identifies local servers."""
    assert LLMClient.is_local_endpoint("http://127.0.0.1:1234/v1/chat/completions") is True
    assert LLMClient.is_local_endpoint("http://localhost:11434/api/chat") is True
    assert LLMClient.is_local_endpoint("http://0.0.0.0:1234/chat/completions") is True
    assert LLMClient.is_local_endpoint("https://api.openai.com/v1/chat/completions") is False
    assert LLMClient.is_local_endpoint("https://api.anthropic.com/v1/messages") is False


@pytest.mark.asyncio
async def test_llm_client_background_waits_for_interactive_user():
    """Verify background inference waits until interactive user inference finishes."""
    LLMClient.reset_inference_state()

    mock_engine = MagicMock()
    mock_engine.is_background = False
    client = LLMClient(mock_engine)

    execution_order = []

    async def simulate_user_turn():
        async with client.inference_lock("http://127.0.0.1:1234", is_background=False):
            execution_order.append("user_start")
            await asyncio.sleep(0.1)
            execution_order.append("user_end")

    async def simulate_background_turn():
        # Small delay so user turn enters first
        await asyncio.sleep(0.01)
        async with client.inference_lock("http://127.0.0.1:1234", is_background=True):
            execution_order.append("bg_start")
            await asyncio.sleep(0.02)
            execution_order.append("bg_end")

    # Run concurrently
    await asyncio.gather(simulate_user_turn(), simulate_background_turn())

    # Background must start only AFTER user turn finishes
    assert execution_order == ["user_start", "user_end", "bg_start", "bg_end"]
    LLMClient.reset_inference_state()
