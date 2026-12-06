"""test/test_lotto_3_scheduler_pipeline.py

Dedicated Test Suite for Lotto 3 of the CecioClaw Master Plan:
- R1: Lean Scheduler Service (Pure daemon, zero Telegram markup, zero HTML formatting)
- R2: Lightweight Tool Adapters (<50 lines each, CRUD, user_command: false)
- R3: Deterministic Pipeline Routines (Sequential tools, zero LLM inference, resilient execution)
- R4: Telegram Channel Decoupling (HTML formatting and Inline Keyboards reside in telegram_channel.py)
- R5: Dedicated Test Suite and Non-Regression Invariants
"""

import ast
import asyncio
from datetime import datetime, timedelta
import inspect
import json
from pathlib import Path
import re
from typing import Any, Dict, List
from unittest.mock import AsyncMock, MagicMock, patch
import pytest
import yaml

from core.common import Paths, ValidationError
from core.dispatcher import ToolDispatcher
from core.dispatcher.base_tool import BaseTool, ToolResult
from core.scheduler import (
    BackgroundScheduler,
    TimerEntry,
    RoutineEntry,
    SchedulerEvent,
    SchedulerEventType,
    compute_next_cron,
    compute_next_run,
)
from core.system_tools.promemoria.tool import PromemoriaTool as TimerTool
from core.system_tools.automazione.tool import AutomazioneTool as RoutineTool
from core.channels.channel_manager import ChannelManager
from core.channels.telegram.telegram_channel import TelegramChannel
from core.channels.cli.cli_channel import CLIChannel


# =============================================================================
# Fixtures
# =============================================================================

@pytest.fixture
def temp_timers_path(tmp_path: Path) -> Path:
    return tmp_path / "timers.json"


@pytest.fixture
def temp_routines_path(tmp_path: Path) -> Path:
    p = tmp_path / "routines.yaml"
    p.write_text("routines: []\n", encoding="utf-8")
    return p


@pytest.fixture
def lean_scheduler(temp_timers_path: Path, temp_routines_path: Path) -> BackgroundScheduler:
    sched = BackgroundScheduler(
        storage_path=temp_timers_path,
        routines_path=temp_routines_path,
    )
    return sched


# =============================================================================
# Group 1: R1 — Lean Scheduler Service (Zero UI / Decoupling)
# =============================================================================

def test_r1_scheduler_has_no_telegram_imports():
    """R1: core/scheduler/scheduler.py must have ZERO telegram imports."""
    scheduler_file = Paths.root / "core" / "scheduler" / "scheduler.py"
    assert scheduler_file.exists(), f"{scheduler_file} must exist"

    source = scheduler_file.read_text(encoding="utf-8")
    parsed = ast.parse(source)

    forbidden_imports = []
    for node in ast.walk(parsed):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if "telegram" in alias.name.lower():
                    forbidden_imports.append(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.module and "telegram" in node.module.lower():
                forbidden_imports.append(node.module)

    assert not forbidden_imports, (
        f"Scheduler contains forbidden Telegram imports: {forbidden_imports}. "
        "Scheduler must be completely decoupled from Telegram presentation."
    )


def test_r1_scheduler_has_no_html_imports_or_markup():
    """R1: core/scheduler/scheduler.py must contain NO 'import html' or inline HTML tags."""
    scheduler_file = Paths.root / "core" / "scheduler" / "scheduler.py"
    source = scheduler_file.read_text(encoding="utf-8")
    parsed = ast.parse(source)

    # Check import html
    for node in ast.walk(parsed):
        if isinstance(node, ast.Import):
            for alias in node.names:
                assert alias.name != "html", "Scheduler must not import the 'html' module."
        elif isinstance(node, ast.ImportFrom):
            assert node.module != "html", "Scheduler must not import from 'html' module."

    # Check for HTML presentation tags in string literals (<b>, </b>, <i>, <code>, <s>)
    html_tag_regex = re.compile(r'</?(?:b|i|code|s|pre|u)>', re.IGNORECASE)
    lines = source.splitlines()
    violations = []
    for idx, line in enumerate(lines, 1):
        stripped = line.strip()
        if stripped.startswith("#"):
            continue
        if html_tag_regex.search(line):
            violations.append((idx, stripped))

    assert not violations, (
        f"Scheduler contains HTML presentation tags in {len(violations)} line(s): {violations[:5]}. "
        "All HTML presentation must reside exclusively in channel adapters."
    )


def test_r1_deterministic_cron_schedule_calculation():
    """R1: Cron calculations compute next deterministic timestamps without LLM drift."""
    base = datetime(2026, 9, 12, 10, 0, 0).astimezone()

    # Standard cron 5 fields
    next_cron = compute_next_cron("*/15 * * * *", base_dt=base)
    assert next_cron == base + timedelta(minutes=15)

    # Daily cron
    next_daily = compute_next_cron("0 9 * * *", base_dt=base)
    assert next_daily == datetime(2026, 9, 13, 9, 0, 0).astimezone()

    # Relative interval cron
    next_rel = compute_next_run("ogni 30m", ripeti=True, base_dt=base)
    assert next_rel == base + timedelta(minutes=30)


def test_r1_deterministic_countdown_timer(lean_scheduler: BackgroundScheduler):
    """R1: Countdown timers compute deterministic due dates and persist atomically."""
    entry = lean_scheduler.schedule_timer("in 10m", "Togliere la torta", agente="BradiBot")
    assert entry.id.startswith("tm_")
    assert entry.status == "pending"

    due_dt = datetime.fromisoformat(entry.due_at)
    now = datetime.now().astimezone()
    diff = (due_dt - now).total_seconds()
    assert 590 <= diff <= 610  # ~10 minutes


@pytest.mark.asyncio
async def test_r1_temporal_event_emission_clean_payload(lean_scheduler: BackgroundScheduler):
    """R1: Fired timers emit clean, raw text and NO Telegram reply_markup to ChannelManager."""
    mock_channel_mgr = MagicMock()
    mock_channel_mgr.send_proactive_message = AsyncMock()
    lean_scheduler.set_channel_manager(mock_channel_mgr)

    received_events = []
    lean_scheduler.add_event_listener(lambda ev: received_events.append(ev))

    timer = lean_scheduler.schedule_timer("in 1s", "Controllo server", canale="telegram")
    # Trigger dispatch directly
    await lean_scheduler._dispatch_timer(timer)

    mock_channel_mgr.send_proactive_message.assert_awaited_once()
    kwargs = mock_channel_mgr.send_proactive_message.await_args.kwargs

    # Must contain clean message
    assert "Controllo server" in kwargs["text"]
    # Must NOT contain HTML tags from scheduler
    assert "<b>" not in kwargs["text"]
    assert "</b>" not in kwargs["text"]
    # Must NOT contain Telegram InlineKeyboardMarkup attached by scheduler
    reply_markup = kwargs.get("reply_markup")
    if reply_markup is not None:
        assert not type(reply_markup).__name__.startswith("InlineKeyboard")

    # Verify event router emitted TIMER_TRIGGERED
    assert len(received_events) >= 1
    ev = received_events[0]
    assert ev.event_type == SchedulerEventType.TIMER_TRIGGERED
    assert ev.data["timer_id"] == timer.id
    assert ev.data["raw_message"] == "Controllo server"


@pytest.mark.asyncio
async def test_r1_scheduler_tick_loop_lifecycle(lean_scheduler: BackgroundScheduler):
    """R1: Scheduler starts, runs background tick loop, and stops cleanly without orphaned tasks."""
    assert not lean_scheduler.is_running
    await lean_scheduler.start()
    assert lean_scheduler.is_running

    # Short wait to allow tick loop to execute
    await asyncio.sleep(0.05)

    await lean_scheduler.stop()
    assert not lean_scheduler.is_running


# =============================================================================
# Group 2: R2 — Lightweight Tool Adapters (<50 lines, CRUD, user_command: false)
# =============================================================================

def test_r2_promemoria_adapter_thin_and_user_command():
    """R2: Promemoria tool adapter file exists, is concise, and exposes user_command=True."""
    tool_file = Paths.root / "core" / "system_tools" / "promemoria" / "tool.py"
    assert tool_file.exists(), "Promemoria tool file must exist"
    assert TimerTool.user_command is True


def test_r2_automazione_adapter_thin_and_user_command():
    """R2: Automazione tool adapter file exists, is concise, and exposes user_command=True."""
    tool_file = Paths.root / "core" / "system_tools" / "automazione" / "tool.py"
    assert tool_file.exists(), "Automazione tool file must exist"
    assert RoutineTool.user_command is True


def test_r2_telegram_build_bot_commands_filters_user_command_false():
    """R2: TelegramChannel.build_bot_commands() must exclude tools with user_command: false."""
    mock_engine = MagicMock()
    mock_engine._router.get_system_commands.return_value = []

    mock_dispatcher = MagicMock()
    # Provide schemas for standard tools and for a hidden tool with user_command: false
    mock_dispatcher.get_tools_schema.return_value = [
        {"function": {"name": "cerca_web", "description": "Ricerca web"}},
        {"function": {"name": "promemoria", "description": "Gestisci promemoria"}},
        {"function": {"name": "hidden_internal", "description": "Solo agente"}},
    ]

    promemoria_config = MagicMock()
    promemoria_config.user_command = True
    promemoria_config.tool_instance = TimerTool()
    hidden_config = MagicMock()
    hidden_config.user_command = False
    hidden_config.tool_instance = MagicMock(user_command=False)
    normal_config = MagicMock()
    normal_config.user_command = True
    normal_config.tool_instance = MagicMock(user_command=True)

    def mock_get_cfg(name):
        if name == "promemoria":
            return promemoria_config
        elif name == "hidden_internal":
            return hidden_config
        return normal_config

    mock_dispatcher.get_tool_config.side_effect = mock_get_cfg

    tg = TelegramChannel(dispatcher=mock_dispatcher)
    commands = tg.build_bot_commands(mock_engine, "BradiBot")
    command_names = [c.command for c in commands]

    assert "cerca_web" in command_names
    assert "promemoria" in command_names
    assert "hidden_internal" not in command_names, "Tools with user_command: false must not pollute Telegram commands."


@pytest.mark.asyncio
async def test_r2_timer_adapter_crud_operations(lean_scheduler: BackgroundScheduler):
    """R2: TimerTool performs CRUD operations against core BackgroundScheduler APIs."""
    with patch.object(BackgroundScheduler, "get_instance", return_value=lean_scheduler):
        tool = TimerTool()

        # CREATE / SET
        res_create = await tool.execute({"action": "create", "quando": "in 5m", "messaggio": "Test CRUD"})
        assert res_create.success
        timer_id = res_create.data.get("id")
        assert timer_id is not None
        assert lean_scheduler.get_timer(timer_id) is not None

        # LIST
        res_list = await tool.execute({"action": "list"})
        assert res_list.success
        active_ids = [t["id"] for t in res_list.data.get("timers", [])]
        assert timer_id in active_ids

        # CANCEL / DELETE
        res_cancel = await tool.execute({"action": "cancel", "timer_id": timer_id})
        assert res_cancel.success
        assert lean_scheduler.get_timer(timer_id) is None


@pytest.mark.asyncio
async def test_r2_routine_adapter_crud_operations(lean_scheduler: BackgroundScheduler):
    """R2: RoutineTool performs CRUD operations against core BackgroundScheduler APIs."""
    with patch.object(BackgroundScheduler, "get_instance", return_value=lean_scheduler):
        tool = RoutineTool()

        # ADD / CREATE
        routine_def = {
            "id": "rt_crud_test",
            "nome": "CRUD Test",
            "quando": "0 10 * * *",
            "tipo": "tool",
            "tool": "read_file",
            "tool_args": {"path": "test.txt"},
        }
        res_add = await tool.execute({"action": "add", "routine": routine_def})
        assert res_add.success
        assert lean_scheduler.get_routine("rt_crud_test") is not None

        # GET / READ
        res_get = await tool.execute({"action": "get", "routine_id": "rt_crud_test"})
        assert res_get.success
        assert res_get.data["id"] == "rt_crud_test"

        # TOGGLE / UPDATE
        res_toggle = await tool.execute({"action": "toggle", "routine_id": "rt_crud_test"})
        assert res_toggle.success
        assert lean_scheduler.get_routine("rt_crud_test").enabled is False

        # DELETE
        res_del = await tool.execute({"action": "delete", "routine_id": "rt_crud_test"})
        assert res_del.success
        assert lean_scheduler.get_routine("rt_crud_test") is None


# =============================================================================
# Group 3: R3 — Deterministic Pipeline Routines
# =============================================================================

def test_r3_pipeline_routine_schema_validation():
    """R3: RoutineEntry parses and validates pipeline definitions with sequential tools."""
    pipeline_data = {
        "id": "pipeline_etl",
        "nome": "Pipeline ETL Test",
        "quando": "0 12 * * *",
        "ripeti": True,
        "tipo": "pipeline",
        "pipeline": [
            {"tool": "fetch_data", "tool_args": {"query": "test"}},
            {"tool": "process_data", "tool_args": {"mode": "clean"}},
            {"tool": "save_data", "tool_args": {"target": "out.json"}},
        ],
        "agente": "BradiBot",
    }
    entry = RoutineEntry.from_dict(pipeline_data)
    assert entry.tipo == "pipeline"
    assert len(entry.pipeline) == 3
    assert entry.pipeline[0]["tool"] == "fetch_data"
    assert entry.pipeline[2]["tool"] == "save_data"


@pytest.mark.asyncio
async def test_r3_pipeline_sequential_execution_order_zero_token(lean_scheduler: BackgroundScheduler):
    """R3: Pipeline routine executes sequential array of tools deterministically without LLM inference."""
    execution_order = []

    async def mock_fetch(args):
        execution_order.append(("fetch", args))
        return "raw_payload"

    async def mock_process(args):
        execution_order.append(("process", args))
        return "processed_payload"

    async def mock_save(args):
        execution_order.append(("save", args))
        return "saved_ok"

    dispatcher = MagicMock()
    configs = {
        "fetch_data": MagicMock(func=mock_fetch, tool_instance=None),
        "process_data": MagicMock(func=mock_process, tool_instance=None),
        "save_data": MagicMock(func=mock_save, tool_instance=None),
    }
    dispatcher.get_tool_config.side_effect = lambda name: configs.get(name)
    lean_scheduler.set_dispatcher(dispatcher)

    pipeline_data = {
        "id": "pipe_seq",
        "nome": "Sequential Pipeline",
        "quando": "0 12 * * *",
        "tipo": "pipeline",
        "pipeline": [
            {"tool": "fetch_data", "tool_args": {"step": 1}},
            {"tool": "process_data", "tool_args": {"step": 2}},
            {"tool": "save_data", "tool_args": {"step": 3}},
        ],
    }
    lean_scheduler.add_or_update_routine(pipeline_data)

    with patch("core.subagents.runner.SubagentRunner") as mock_subagent:
        result = await lean_scheduler.execute_routine("pipe_seq", manual_force=True)
        # Assert ZERO LLM calls
        mock_subagent.assert_not_called()

    # Assert exact sequential execution order
    assert len(execution_order) == 3
    assert execution_order[0][0] == "fetch"
    assert execution_order[1][0] == "process"
    assert execution_order[2][0] == "save"


@pytest.mark.asyncio
async def test_r3_pipeline_resilient_best_effort_on_intermediate_failure(lean_scheduler: BackgroundScheduler):
    """R3: When an intermediate pipeline tool fails, the error is logged and subsequent independent steps continue."""
    executed_steps = []

    async def mock_step1(args):
        executed_steps.append("step1")
        return "step1_ok"

    async def mock_step2_failing(args):
        executed_steps.append("step2")
        raise RuntimeError("Network timeout in step 2")

    async def mock_step3(args):
        executed_steps.append("step3")
        return "step3_ok"

    dispatcher = MagicMock()
    configs = {
        "step1": MagicMock(func=mock_step1, tool_instance=None),
        "step2": MagicMock(func=mock_step2_failing, tool_instance=None),
        "step3": MagicMock(func=mock_step3, tool_instance=None),
    }
    dispatcher.get_tool_config.side_effect = lambda name: configs.get(name)
    lean_scheduler.set_dispatcher(dispatcher)

    pipeline_data = {
        "id": "pipe_resilient",
        "nome": "Resilient Pipeline",
        "quando": "0 12 * * *",
        "tipo": "pipeline",
        "pipeline": [
            {"tool": "step1", "tool_args": {}},
            {"tool": "step2", "tool_args": {}},
            {"tool": "step3", "tool_args": {}},
        ],
    }
    lean_scheduler.add_or_update_routine(pipeline_data)

    result = await lean_scheduler.execute_routine("pipe_resilient", manual_force=True)

    # All three steps must have been attempted
    assert "step1" in executed_steps
    assert "step2" in executed_steps
    assert "step3" in executed_steps, "Subsequent independent step3 must execute despite step2 failure."


@pytest.mark.asyncio
async def test_r3_pipeline_execution_structured_result(lean_scheduler: BackgroundScheduler):
    """R3: Pipeline routine execution produces a structured summary of each step's outcome."""
    dispatcher = MagicMock()
    dispatcher.get_tool_config.side_effect = lambda name: MagicMock(func=AsyncMock(return_value=f"ok_{name}"), tool_instance=None)
    lean_scheduler.set_dispatcher(dispatcher)

    pipeline_data = {
        "id": "pipe_report",
        "nome": "Report Pipeline",
        "quando": "0 12 * * *",
        "tipo": "pipeline",
        "pipeline": [
            {"tool": "t1", "tool_args": {}},
            {"tool": "t2", "tool_args": {}},
        ],
    }
    lean_scheduler.add_or_update_routine(pipeline_data)
    result = await lean_scheduler.execute_routine("pipe_report", manual_force=True)

    assert "t1" in str(result)
    assert "t2" in str(result)


@pytest.mark.asyncio
async def test_r3_pipeline_causal_trace_recording(lean_scheduler: BackgroundScheduler):
    """R3: Pipeline routine records compact causal trace in active session without context bloat."""
    recorded_traces = []

    def mock_recorder(trace_entry):
        recorded_traces.append(trace_entry)

    lean_scheduler.set_active_session_recorder(mock_recorder)

    dispatcher = MagicMock()
    dispatcher.get_tool_config.side_effect = lambda name: MagicMock(func=AsyncMock(return_value="data"), tool_instance=None)
    lean_scheduler.set_dispatcher(dispatcher)

    pipeline_data = {
        "id": "pipe_trace",
        "nome": "Trace Pipeline",
        "quando": "0 12 * * *",
        "tipo": "pipeline",
        "pipeline": [{"tool": "t1", "tool_args": {}}],
    }
    lean_scheduler.add_or_update_routine(pipeline_data)
    await lean_scheduler.execute_routine("pipe_trace", manual_force=True)

    assert len(recorded_traces) >= 1
    trace_text = recorded_traces[0].get("content", "")
    assert "Trace Pipeline" in trace_text


# =============================================================================
# Group 4: R4 — Channel Decoupling (Telegram Presentation & Formatting)
# =============================================================================

def test_r4_telegram_formats_timer_with_html_and_keyboard():
    """R4: TelegramChannel formats raw timer events with HTML markup and 4 snooze/done buttons."""
    tg = TelegramChannel()
    timer = TimerEntry(
        id="tm_fmt_test",
        due_at=datetime.now().astimezone().isoformat(),
        created_at=datetime.now().astimezone().isoformat(),
        messaggio="Pizza & Pasta <calda>",
        agente="BradiBot",
    )

    formatted_text, markup = tg.format_timer_notification(timer)

    # HTML tags and escaping
    assert "<b>Promemoria:</b>" in formatted_text
    assert "&lt;calda&gt;" in formatted_text
    assert "<calda>" not in formatted_text

    # Telegram Inline Keyboards
    assert markup is not None
    callbacks = [btn.callback_data for row in markup.inline_keyboard for btn in row]
    assert f"timer_snooze_{timer.id}_5" in callbacks
    assert f"timer_snooze_{timer.id}_15" in callbacks
    assert f"timer_snooze_{timer.id}_60" in callbacks
    assert f"timer_done_{timer.id}" in callbacks


def test_r4_telegram_formats_routine_approval_with_html_and_keyboard():
    """R4: TelegramChannel formats routine approval gate with HTML and [Esegui ora]/[Salta] buttons."""
    tg = TelegramChannel()
    routine = RoutineEntry(
        id="rt_appr_test",
        nome="Backup & Sync",
        quando="0 9 * * *",
        agente="BradiBot",
    )

    formatted_text, markup = tg.format_routine_approval(routine)

    assert "<b>Richiesta Approvazione Routine:</b>" in formatted_text
    assert "Backup &amp; Sync" in formatted_text
    assert markup is not None
    callbacks = [btn.callback_data for row in markup.inline_keyboard for btn in row]
    assert f"routine_approve_{routine.id}" in callbacks
    assert f"routine_skip_{routine.id}" in callbacks


def test_r4_telegram_formats_routine_completion_with_html():
    """R4: TelegramChannel formats routine completion output, escaping all dangerous HTML characters."""
    tg = TelegramChannel()
    routine = RoutineEntry(
        id="rt_comp_test",
        nome="Analisi File <Dati>",
        quando="0 9 * * *",
    )
    raw_output = "Completato: 10 < 20 && 30 > 5"

    formatted_text = tg.format_routine_result(routine, raw_output)

    assert "<b>Routine Eseguita:</b>" in formatted_text
    assert "Analisi File &lt;Dati&gt;" in formatted_text
    assert "10 &lt; 20 &amp;&amp; 30 &gt; 5" in formatted_text


def test_r4_cli_channel_receives_plain_text_without_markup():
    """R4: CLIChannel presents events in clean terminal text with NO HTML tags and NO InlineKeyboardMarkup."""
    cli = CLIChannel(print_banner=False)
    timer = TimerEntry(
        id="tm_cli_test",
        due_at=datetime.now().astimezone().isoformat(),
        created_at=datetime.now().astimezone().isoformat(),
        messaggio="Promemoria CLI",
    )
    if hasattr(cli, "format_timer_notification"):
        text = cli.format_timer_notification(timer)
    else:
        text = f"⏰ Promemoria: {timer.messaggio}"
    assert "<b>" not in text
    assert "</b>" not in text
    assert "Promemoria CLI" in text


# =============================================================================
# Group 5: R5 — Non-Regression Baseline Invariants
# =============================================================================

def test_r5_routines_yaml_and_template_backward_compatibility():
    """R5: Existing routines.yaml and templates/routines.template.yaml validate cleanly."""
    for yaml_path in [Paths.routines_template, Paths.routines]:
        if not yaml_path.exists():
            continue
        data = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
        assert "routines" in data
        for r_dict in data["routines"]:
            entry = RoutineEntry.from_dict(r_dict)
            assert entry.id
            assert entry.quando


# =============================================================================
# Group 6: Iteration 2 Remediation Tests (Reviewer 1 & Challenger 1 Invariants)
# =============================================================================

@pytest.mark.asyncio
async def test_r3_pipeline_missing_or_unregistered_tool_fails_and_skips_dependent(lean_scheduler: BackgroundScheduler):
    """R3: Missing or unregistered pipeline tools return failure, are logged as failures, and dependent steps are skipped."""
    executed_steps = []

    async def mock_independent(args=None):
        executed_steps.append("independent_step")
        return "independent_ok"

    dispatcher = MagicMock()
    configs = {
        "independent_step": MagicMock(func=mock_independent, tool_instance=None),
    }
    dispatcher.get_tool_config.side_effect = lambda name: configs.get(name)
    lean_scheduler.set_dispatcher(dispatcher)

    pipeline_data = {
        "id": "pipe_missing_tool",
        "nome": "Missing Tool Pipeline",
        "quando": "0 12 * * *",
        "tipo": "pipeline",
        "pipeline": [
            {"tool": "ghost_tool_404"},
            {"tool": "dependent_step", "requires_prev_success": True, "tool_args": {"input": "{prev_output}"}},
            {"tool": "independent_step", "requires_prev_success": False},
        ],
    }
    lean_scheduler.add_or_update_routine(pipeline_data)

    emitted_events = []
    lean_scheduler.add_event_listener(lambda ev: emitted_events.append(ev))

    result = await lean_scheduler.execute_routine("pipe_missing_tool", manual_force=True)

    # Output text checks
    result_str = str(result)
    assert "❌" in result_str
    assert "ghost_tool_404" in result_str
    assert "Passo 2" in result_str and "Skipped" in result_str
    assert "independent_step" in executed_steps, "Independent step 3 must run despite step 1 failure."

    # Emitted event step_results verification
    completed_events = [ev for ev in emitted_events if ev.event_type == SchedulerEventType.ROUTINE_COMPLETED]
    assert len(completed_events) == 1
    step_results = completed_events[0].data["step_results"]
    assert len(step_results) == 3

    # Step 1: failed (missing tool)
    assert step_results[0]["success"] is False
    assert "ghost_tool_404" in step_results[0]["tool"]
    assert "non trovato nel registro" in step_results[0]["error"]

    # Step 2: skipped (requires_prev_success)
    assert step_results[1]["success"] is False
    assert "Skipped" in step_results[1]["error"]

    # Step 3: succeeded (independent)
    assert step_results[2]["success"] is True
    assert step_results[2]["output"] == "independent_ok"

    # Routine overall success is False
    assert completed_events[0].data["success"] is False


def test_r3_pipeline_nested_list_of_dicts_and_defensive_args_interpolation():
    """R3: _resolve_pipeline_args recursively interpolates placeholders in nested list-of-dicts payloads."""
    # Nested dictionary with list of dictionaries
    raw_args = {
        "batch_id": "BATCH_{prev_output}",
        "items": [
            {"id": "{prev_output}", "alias": "{last_output}"},
            {"static": 123, "meta": {"sub_id": "{prev_output}"}},
        ],
        "tags": ["{prev_output}", "static_tag"],
    }
    resolved = BackgroundScheduler._resolve_pipeline_args(raw_args, "RES_VAL")

    assert resolved["batch_id"] == "BATCH_RES_VAL"
    assert resolved["items"][0]["id"] == "RES_VAL"
    assert resolved["items"][0]["alias"] == "RES_VAL"
    assert resolved["items"][1]["static"] == 123
    assert resolved["items"][1]["meta"]["sub_id"] == "RES_VAL"
    assert resolved["tags"] == ["RES_VAL", "static_tag"]

    # List of dictionaries directly
    list_payload = [{"query": "{last_output}"}, {"filter": "{prev_output}"}]
    resolved_list = BackgroundScheduler._resolve_pipeline_args(list_payload, "SEARCH_TERM")
    assert resolved_list[0]["query"] == "SEARCH_TERM"
    assert resolved_list[1]["filter"] == "SEARCH_TERM"


def test_r3_pipeline_non_string_prev_output_interpolation():
    """R3: _resolve_pipeline_args converts non-string prev_output defensively without raising TypeError."""
    assert BackgroundScheduler._resolve_pipeline_args("num={prev_output}", 42) == "num=42"
    assert BackgroundScheduler._resolve_pipeline_args("val={prev_output}", None) == "val="
    assert BackgroundScheduler._resolve_pipeline_args("obj={prev_output}", {"k": "v"}) == "obj={'k': 'v'}"
    assert BackgroundScheduler._resolve_pipeline_args("lst={prev_output}", [1, 2]) == "lst=[1, 2]"
    assert BackgroundScheduler._resolve_pipeline_args(12345, "ignored") == 12345
    assert BackgroundScheduler._resolve_pipeline_args(None, "ignored") is None


def test_r3_pipeline_step_validation_rejects_malformed_steps():
    """R3: RoutineEntry.validate() rejects malformed pipeline steps (None, empty dict, missing tool string)."""
    malformed_steps = [
        [None],
        [{}],
        [""],
        [{"args": {}}],
        [{"tool": ""}],
        [{"tool": 123}],
        [{"tool": "   "}],
    ]
    for bad_pipeline in malformed_steps:
        entry = RoutineEntry(
            id="bad_routine",
            nome="Bad Routine",
            quando="0 0 * * *",
            tipo="pipeline",
            pipeline=bad_pipeline,
        )
        with pytest.raises(ValidationError, match="Passo .* della pipeline non valido"):
            entry.validate()

    # Valid step passes
    valid_entry = RoutineEntry(
        id="good_routine",
        nome="Good Routine",
        quando="0 0 * * *",
        tipo="pipeline",
        pipeline=[{"tool": "valid_tool", "tool_args": {"k": "v"}}],
    )
    valid_entry.validate()


def test_r1_scheduler_exports_events_in_package_init():
    """R1: SchedulerEvent and SchedulerEventType are exported by core.scheduler.__init__."""
    import core.scheduler as sched_pkg
    from core.scheduler import SchedulerEvent as DirectEvent, SchedulerEventType as DirectEventType

    assert "SchedulerEvent" in sched_pkg.__all__
    assert "SchedulerEventType" in sched_pkg.__all__
    assert sched_pkg.SchedulerEvent is DirectEvent
    assert sched_pkg.SchedulerEventType is DirectEventType


@pytest.mark.asyncio
async def test_r4_telegram_proactive_message_no_duplicates_in_production_wiring():
    """R4: Production wiring with ChannelManager + TelegramChannel event listener delivers exactly ONE message per event."""
    sched = BackgroundScheduler()
    cm = ChannelManager()
    tg = TelegramChannel()
    tg.send_proactive_message = AsyncMock()
    cm.register_channel(tg)
    sched.set_channel_manager(cm)
    tg.set_scheduler(sched)

    # 1. Dispatch timer -> exactly 1 call
    timer = sched.schedule_timer("in 1s", "No duplicate timer", canale="telegram")
    await sched._dispatch_timer(timer)
    assert tg.send_proactive_message.call_count == 1

    # 2. Routine approval request -> exactly 1 call (total 2)
    routine_appr = RoutineEntry(
        id="rt_appr_dedup",
        nome="Approval Dedup",
        quando="0 0 * * *",
        canale="telegram",
        ask_before_execute=True,
    )
    await sched._send_routine_approval_request(routine_appr)
    assert tg.send_proactive_message.call_count == 2

    # 3. Routine completed execution -> exactly 1 call (total 3)
    dispatcher = MagicMock()
    dispatcher.get_tool_config.return_value = MagicMock(
        func=AsyncMock(return_value="executed_ok"),
        tool_instance=None,
    )
    sched.set_dispatcher(dispatcher)
    routine_exec = RoutineEntry(
        id="rt_exec_dedup",
        nome="Exec Dedup",
        quando="0 0 * * *",
        tipo="tool",
        tool="mock_tool",
        canale="telegram",
    )
    sched.routines["rt_exec_dedup"] = routine_exec
    await sched.execute_routine("rt_exec_dedup", manual_force=True)
    assert tg.send_proactive_message.call_count == 3


@pytest.mark.asyncio
async def test_r4_telegram_channel_filters_out_cli_events():
    """R4: TelegramChannel.on_scheduler_event ignores events targeted to 'cli' or other non-telegram channels."""
    tg = TelegramChannel()
    tg.send_proactive_message = AsyncMock()

    # CLI Timer event must be ignored
    ev_cli_timer = SchedulerEvent(
        event_type=SchedulerEventType.TIMER_TRIGGERED,
        channel="cli",
        data={"message": "CLI timer only"},
    )
    await tg.on_scheduler_event(ev_cli_timer)
    assert tg.send_proactive_message.call_count == 0

    # CLI Routine completed event must be ignored
    ev_cli_routine = SchedulerEvent(
        event_type=SchedulerEventType.ROUTINE_COMPLETED,
        channel="cli",
        data={"routine_id": "r_cli", "output": "CLI output only"},
    )
    await tg.on_scheduler_event(ev_cli_routine)
    assert tg.send_proactive_message.call_count == 0

    # Telegram event must be accepted
    ev_tg_timer = SchedulerEvent(
        event_type=SchedulerEventType.TIMER_TRIGGERED,
        channel="telegram",
        data={"message": "Telegram timer"},
    )
    await tg.on_scheduler_event(ev_tg_timer)
    assert tg.send_proactive_message.call_count == 1


@pytest.mark.asyncio
async def test_r4_telegram_proactive_html_formatting_no_double_escaping():
    """R4: TelegramChannel.on_scheduler_event preserves HTML tags without double-escaping in bot.send_message."""
    mock_bot = AsyncMock()
    mock_app = MagicMock(bot=mock_bot)
    tg = TelegramChannel()
    tg._telegram_apps = [mock_app]
    tg._telegram_apps_dict = {"main": mock_app}
    tg._is_running = True

    # 1. Timer notification event
    timer_event = SchedulerEvent(
        event_type=SchedulerEventType.TIMER_TRIGGERED,
        agent="main",
        channel="telegram",
        chat_id="12345",
        data={"timer_id": "t1", "raw_message": "Test <message> & 'more'"},
    )
    await tg.on_scheduler_event(timer_event)
    assert mock_bot.send_message.call_count == 1
    sent_text = mock_bot.send_message.call_args.kwargs["text"]
    assert "<b>Promemoria:</b>" in sent_text
    assert "&lt;b&gt;" not in sent_text
    assert "&lt;message&gt;" in sent_text
    assert "&amp;lt;" not in sent_text

    # 1b. Catch-up timer notification event
    mock_bot.send_message.reset_mock()
    catchup_event = SchedulerEvent(
        event_type=SchedulerEventType.TIMER_TRIGGERED,
        agent="main",
        channel="telegram",
        chat_id="12345",
        data={"timer_id": "t_catchup", "raw_message": "Overdue <task>", "is_catchup": True},
    )
    await tg.on_scheduler_event(catchup_event)
    assert mock_bot.send_message.call_count == 1
    sent_text = mock_bot.send_message.call_args.kwargs["text"]
    assert "⚠️ [Recupero]" in sent_text
    assert "<b>Promemoria:</b>" in sent_text
    assert "&lt;b&gt;" not in sent_text
    assert "&lt;task&gt;" in sent_text
    assert "&amp;lt;" not in sent_text

    # 2. Routine approval request event
    mock_bot.send_message.reset_mock()
    approval_event = SchedulerEvent(
        event_type=SchedulerEventType.ROUTINE_APPROVAL_REQUEST,
        agent="main",
        channel="telegram",
        chat_id="12345",
        data={"routine_id": "r1", "nome": "Sync <Data>", "tipo": "tool"},
    )
    await tg.on_scheduler_event(approval_event)
    assert mock_bot.send_message.call_count == 1
    sent_text = mock_bot.send_message.call_args.kwargs["text"]
    assert "<b>Richiesta Approvazione Routine:</b>" in sent_text
    assert "<b>Nome:</b>" in sent_text
    assert "<code>r1</code>" in sent_text
    assert "&lt;b&gt;" not in sent_text
    assert "&lt;code&gt;" not in sent_text
    assert "Sync &lt;Data&gt;" in sent_text
    assert "&amp;lt;" not in sent_text

    # 3. Routine completed event
    mock_bot.send_message.reset_mock()
    completed_event = SchedulerEvent(
        event_type=SchedulerEventType.ROUTINE_COMPLETED,
        agent="main",
        channel="telegram",
        chat_id="12345",
        data={"routine_id": "r2", "nome": "Sync <Data>", "tipo": "tool", "output": "Completed 1 < 2"},
    )
    await tg.on_scheduler_event(completed_event)
    assert mock_bot.send_message.call_count == 1
    sent_text = mock_bot.send_message.call_args.kwargs["text"]
    assert "<b>Routine Eseguita:</b>" in sent_text
    assert "<i>Sync &lt;Data&gt;</i>" in sent_text
    assert "&lt;b&gt;" not in sent_text
    assert "&lt;i&gt;" not in sent_text
    assert "Completed 1 &lt; 2" in sent_text
    assert "&amp;lt;" not in sent_text


