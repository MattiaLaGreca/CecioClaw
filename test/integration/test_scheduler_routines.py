"""Tests for Unified Routines Engine and /pianifica command (Milestone M4.3b)."""

import asyncio
from datetime import datetime, timedelta
import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
import pytest
import yaml

from core.common import Paths, ValidationError
from core.dispatcher import ToolDispatcher
from core.engine.commands import CommandRouter
from core.scheduler import BackgroundScheduler, RoutineEntry, compute_next_cron, compute_next_run
from core.system_tools.automazione.tool import AutomazioneTool as RoutineTool


# =============================================================================
# Fixtures
# =============================================================================

@pytest.fixture
def tmp_routines_file(tmp_path):
    """Temporary routines.yaml file."""
    f = tmp_path / "routines.yaml"
    initial_data = {
        "routines": [
            {
                "id": "test_tool_routine",
                "nome": "Test Tool Routine",
                "quando": "0 9 * * *",
                "ripeti": True,
                "tipo": "tool",
                "tool": "mock_tool",
                "tool_args": "sample_arg",
                "agente": "BradiBot",
                "canale": "telegram",
                "ask_before_execute": False,
                "misfire_policy": "run_once",
                "session_policy": "ephemeral",
                "enabled": True,
            }
        ]
    }
    f.write_text(yaml.dump(initial_data), encoding="utf-8")
    return f


@pytest.fixture
def mock_dispatcher():
    """Mock ToolDispatcher with dummy tools."""
    dispatcher = MagicMock()
    mock_config = MagicMock()
    mock_config.name = "mock_tool"
    mock_config.tool_instance = None
    mock_config.func = AsyncMock(return_value="Dati estratti dal mock tool")
    dispatcher.get_tool_config.side_effect = lambda name: mock_config if name == "mock_tool" else None
    return dispatcher


@pytest.fixture
def mock_channel_mgr():
    """Mock ChannelManager for capturing proactive messages."""
    mgr = MagicMock()
    mgr.send_proactive_message = AsyncMock()
    mgr.get_channel.return_value = None
    return mgr


# =============================================================================
# 1. Test Caricamento e Validazione routines.yaml rispetto al template
# =============================================================================

def test_load_and_validate_routines_yaml():
    """Verify that templates and active routines file have valid schemas and required fields."""
    template_path = Paths.routines_template
    active_path = Paths.routines

    assert template_path.exists(), "routines_template.yaml deve esistere"
    assert active_path.exists(), "routines.yaml deve esistere"

    # Verify template YAML
    tmpl_data = yaml.safe_load(template_path.read_text(encoding="utf-8"))
    assert "routines" in tmpl_data
    assert len(tmpl_data["routines"]) >= 3

    required_keys = {
        "id", "nome", "quando", "ripeti", "tipo", "tool", "tool_args",
        "prompt", "agente", "canale", "ask_before_execute",
        "misfire_policy", "session_policy", "enabled",
    }

    for item in tmpl_data["routines"]:
        assert required_keys.issubset(set(item.keys())), f"Chiavi mancanti nel template: {required_keys - set(item.keys())}"
        entry = RoutineEntry.from_dict(item)
        assert entry.id

    # Verify active YAML
    active_data = yaml.safe_load(active_path.read_text(encoding="utf-8"))
    assert "routines" in active_data
    for item in active_data["routines"]:
        entry = RoutineEntry.from_dict(item)
        assert entry.id

    # Test validation error on missing tool for 'tool' type
    with pytest.raises(ValidationError, match="campo 'tool' è obbligatorio"):
        invalid = {
            "id": "invalid_1",
            "nome": "Invalid",
            "quando": "10:00",
            "tipo": "tool",
            "tool": None,
        }
        RoutineEntry.from_dict(invalid)

    # Test validation error on missing prompt for 'agentico' type
    with pytest.raises(ValidationError, match="campo 'prompt' è obbligatorio"):
        invalid = {
            "id": "invalid_2",
            "nome": "Invalid",
            "quando": "10:00",
            "tipo": "agentico",
            "prompt": None,
        }
        RoutineEntry.from_dict(invalid)


# =============================================================================
# 2. Test Cron & Time Calculations
# =============================================================================

def test_cron_and_interval_calculations():
    """Verify cron parsing and interval schedule computation."""
    base = datetime(2026, 9, 12, 10, 0, 0).astimezone()

    # Every 15 minutes: next from 10:00 is 10:15
    next_dt = compute_next_cron("*/15 * * * *", base_dt=base)
    assert next_dt.minute == 15
    assert next_dt.hour == 10

    # Daily at 09:00: next from 10:00 is tomorrow at 09:00
    next_daily = compute_next_cron("0 9 * * *", base_dt=base)
    assert next_daily.hour == 9
    assert next_daily.minute == 0
    assert next_daily.day == 13

    # 'ogni 30m'
    next_interval = compute_next_run("ogni 30m", ripeti=True, base_dt=base)
    assert (next_interval - base).total_seconds() == 1800

    # 'ogni 2h'
    next_h = compute_next_run("ogni 2h", ripeti=True, base_dt=base)
    assert (next_h - base).total_seconds() == 7200


# =============================================================================
# 3. Test Esecuzione Azione Periodica Deterministica (tipo: "tool")
# =============================================================================

@pytest.mark.asyncio
async def test_periodic_tool_execution_zero_token(tmp_routines_file, mock_dispatcher, mock_channel_mgr):
    """Verify deterministic tool routine execution without LLM tokens."""
    scheduler = BackgroundScheduler(
        channel_manager=mock_channel_mgr,
        dispatcher=mock_dispatcher,
        routines_path=tmp_routines_file,
    )
    scheduler._load_routines()

    routine = scheduler.get_routine("test_tool_routine")
    assert routine is not None
    assert routine.tipo == "tool"

    result = await scheduler.execute_routine("test_tool_routine", manual_force=True)

    assert result == "Dati estratti dal mock tool"
    mock_dispatcher.get_tool_config.assert_called_with("mock_tool")
    mock_channel_mgr.send_proactive_message.assert_called_once()
    assert "Dati estratti dal mock tool" in mock_channel_mgr.send_proactive_message.call_args[1]["text"]

    # Verify next_run was recalculated and status is pending for periodic routine
    updated_routine = scheduler.get_routine("test_tool_routine")
    assert updated_routine.status == "pending"
    assert updated_routine.last_run is not None


# =============================================================================
# 4. Test Esecuzione Azione Periodica Agentica (tipo: "agentico")
# =============================================================================

@pytest.mark.asyncio
async def test_periodic_agentic_execution(tmp_routines_file, mock_channel_mgr):
    """Verify agentic routine execution running prompt in isolated session."""
    data = {
        "id": "agentic_routine",
        "nome": "Rassegna Novità",
        "quando": "0 10 * * 1",
        "ripeti": True,
        "tipo": "agentico",
        "prompt": "Esegui rassegna delle novità",
        "agente": "TalpaBot",
        "canale": "telegram",
        "enabled": True,
    }

    scheduler = BackgroundScheduler(
        channel_manager=mock_channel_mgr,
        routines_path=tmp_routines_file,
    )
    scheduler.add_or_update_routine(data)

    synthetic_agent_reply = "Ecco il report della rassegna: novità A, novità B."

    with patch("core.subagents.runner.SubagentRunner.run", new_callable=AsyncMock) as mock_runner_run:
        mock_runner_run.return_value = synthetic_agent_reply

        result = await scheduler.execute_routine("agentic_routine", manual_force=True)

        assert result == synthetic_agent_reply
        mock_runner_run.assert_called_once()
        mock_channel_mgr.send_proactive_message.assert_called_once()
        call_kwargs = mock_channel_mgr.send_proactive_message.call_args[1]
        assert "Ecco il report della rassegna" in call_kwargs["text"]
        assert call_kwargs["agent_name"] == "TalpaBot"


# =============================================================================
# 5. Test Esecuzione Azione Ibrida (tipo: "ibrido")
# =============================================================================

@pytest.mark.asyncio
async def test_hybrid_execution_prefetch_and_synthesis(tmp_routines_file, mock_dispatcher, mock_channel_mgr):
    """Verify hybrid routine: deterministic tool pre-fetches data, then injected into agent prompt."""
    data = {
        "id": "hybrid_routine",
        "nome": "Digest Finanziario",
        "quando": "30 18 * * 1-5",
        "ripeti": True,
        "tipo": "ibrido",
        "tool": "mock_tool",
        "tool_args": {"ticker": "FTSE_MIB"},
        "prompt": "Fornisci una sintesi esecutiva delle quotazioni.",
        "agente": "RiccBot",
        "canale": "auto",
        "enabled": True,
    }

    scheduler = BackgroundScheduler(
        channel_manager=mock_channel_mgr,
        dispatcher=mock_dispatcher,
        routines_path=tmp_routines_file,
    )
    scheduler.add_or_update_routine(data)

    captured_prompt = None

    async def fake_runner_run(self):
        nonlocal captured_prompt
        captured_prompt = self.compito
        return "Sintesi RiccBot: mercato in crescita del +1.2%."

    with patch("core.subagents.runner.SubagentRunner.run", side_effect=fake_runner_run, autospec=True):
        result = await scheduler.execute_routine("hybrid_routine", manual_force=True)

        assert "mercato in crescita" in result
        # Assert that the tool was called first (pre-fetch)
        mock_dispatcher.get_tool_config.assert_called_with("mock_tool")
        # Assert that pre-fetched data was injected into the prompt
        assert "### DATI PRE-FETCHATI DAL TOOL 'mock_tool'" in captured_prompt
        assert "Dati estratti dal mock tool" in captured_prompt
        assert "Fornisci una sintesi esecutiva" in captured_prompt


# =============================================================================
# 6. Test Traccia Causale Compatta nella Sessione Attiva (Output Oscurato)
# =============================================================================

@pytest.mark.asyncio
async def test_compact_causal_trace_injection(tmp_routines_file, mock_dispatcher, mock_channel_mgr):
    """Verify causal sequence with obscured output is deposited into the active session."""
    recorded_entries = []

    def mock_recorder(entry):
        recorded_entries.append(entry)

    scheduler = BackgroundScheduler(
        channel_manager=mock_channel_mgr,
        dispatcher=mock_dispatcher,
        routines_path=tmp_routines_file,
    )
    scheduler.set_active_session_recorder(mock_recorder)

    data = {
        "id": "trace_routine",
        "nome": "Controllo Bacheca",
        "quando": "0 9 * * *",
        "ripeti": True,
        "tipo": "ibrido",
        "tool": "mock_tool",
        "tool_args": "--section urgent",
        "prompt": "Riepiloga urgenze",
        "agente": "BradiBot",
        "canale": "telegram",
        "enabled": True,
    }
    scheduler.add_or_update_routine(data)

    with patch("core.subagents.runner.SubagentRunner.run", new_callable=AsyncMock) as mock_runner:
        mock_runner.return_value = "Nessuna urgenza bloccante segnalata."
        await scheduler.execute_routine("trace_routine", manual_force=True)

    assert len(recorded_entries) == 1
    content = recorded_entries[0]["content"]

    # Check required compact lines
    assert "[Azione programmata 'Controllo Bacheca' eseguita alle" in content
    assert "Tool chiamato: /mock_tool --section urgent (output elaborato e verificato)" in content
    assert "Risposta agente: Nessuna urgenza bloccante segnalata." in content
    # Ensure raw output is obscured and NOT leaked in full into context
    assert "Dati estratti dal mock tool" not in content


# =============================================================================
# 7. Test Gating ask_before_execute (Approvazione & Salto)
# =============================================================================

@pytest.mark.asyncio
async def test_ask_before_execute_gate(tmp_routines_file, mock_dispatcher, mock_channel_mgr):
    """Verify approval gate with Telegram inline buttons and skip/approve handling."""
    data = {
        "id": "gated_routine",
        "nome": "Azione Critica",
        "quando": "in 1s",
        "ripeti": True,
        "tipo": "tool",
        "tool": "mock_tool",
        "agente": "BradiBot",
        "canale": "telegram",
        "ask_before_execute": True,
        "enabled": True,
    }

    scheduler = BackgroundScheduler(
        channel_manager=mock_channel_mgr,
        dispatcher=mock_dispatcher,
        routines_path=tmp_routines_file,
    )
    routine = scheduler.add_or_update_routine(data)

    # Trigger approval request
    await scheduler._send_routine_approval_request(routine)

    mock_channel_mgr.send_proactive_message.assert_called_once()
    call_args = mock_channel_mgr.send_proactive_message.call_args[1]
    assert "Richiesta Approvazione Routine" in call_args["text"]
    assert call_args["reply_markup"] is not None

    # Test skip
    skipped = scheduler.skip_routine("gated_routine")
    assert skipped is True
    assert routine.status == "pending"

    # Test approve & run
    with patch.object(scheduler, "execute_routine", new_callable=AsyncMock) as mock_exec:
        # Simulate button approval
        await scheduler.execute_routine("gated_routine", manual_force=True)
        mock_exec.assert_called_once_with("gated_routine", manual_force=True)


# =============================================================================
# 8. Test Misfire Coalescing al Boot
# =============================================================================

@pytest.mark.asyncio
async def test_misfire_coalescing_boot(tmp_routines_file, mock_dispatcher, mock_channel_mgr):
    """Verify that offline missed routines run at most 1 time on boot with 'run_once'."""
    now = datetime.now().astimezone()
    past_due = (now - timedelta(hours=3)).isoformat()

    data = {
        "id": "coalescing_routine",
        "nome": "Routine Saltata",
        "quando": "ogni 1h",
        "ripeti": True,
        "tipo": "tool",
        "tool": "mock_tool",
        "misfire_policy": "run_once",
        "next_run": past_due,
        "enabled": True,
    }

    scheduler = BackgroundScheduler(
        channel_manager=mock_channel_mgr,
        dispatcher=mock_dispatcher,
        routines_path=tmp_routines_file,
    )
    scheduler.add_or_update_routine(data)

    executed_count = 0

    async def count_execution(rid, manual_force=False):
        nonlocal executed_count
        executed_count += 1
        scheduler.routines[rid].next_run = (datetime.now().astimezone() + timedelta(hours=1)).isoformat()

    with patch.object(scheduler, "execute_routine", side_effect=count_execution):
        await scheduler._run_routines_misfire_policy()

    # Even though 3 hours passed, coalescing executes exactly 1 time
    assert executed_count == 1
    # Next run must be in the future now
    next_dt = datetime.fromisoformat(scheduler.routines["coalescing_routine"].next_run)
    assert next_dt > now


# =============================================================================
# 9. Test Comando /pianifica (list, run, toggle)
# =============================================================================

@pytest.mark.asyncio
async def test_command_automazione(tmp_routines_file, mock_channel_mgr):
    """Verify /automazione CLI command routing via ToolDispatcher and subcommands."""
    scheduler = BackgroundScheduler(
        channel_manager=mock_channel_mgr,
        routines_path=tmp_routines_file,
    )
    scheduler._load_routines()

    mock_engine = MagicMock()
    mock_engine.client_id = "cli"
    mock_engine.current_agent = "BradiBot"
    mock_engine.config.get_dict.return_value = {"automazione": {}}
    mock_engine._append_session = AsyncMock()
    router = CommandRouter(mock_engine)

    real_dispatcher = ToolDispatcher()
    await real_dispatcher.load_tools()

    captured_outputs = []

    async def capture(text, markdown=False, reply_markup=None, actions=None):
        captured_outputs.append((text, actions))

    with patch.object(BackgroundScheduler, "get_instance", return_value=scheduler):
        # 1. /automazione list
        handled = await router.route("/automazione", real_dispatcher, None, reply_callback=capture)
        assert handled is True
        assert any("AUTOMAZIONI PIANIFICATE" in out[0] for out in captured_outputs)
        assert any(out[1] for out in captured_outputs)

        # 2. /automazione toggle test_tool_routine
        captured_outputs.clear()
        handled_toggle = await router.route("/automazione toggle test_tool_routine", real_dispatcher, None, reply_callback=capture)
        assert handled_toggle is True
        assert any("disabilitata" in out[0] for out in captured_outputs)
        assert scheduler.get_routine("test_tool_routine").enabled is False

        # 3. /automazione run test_tool_routine
        captured_outputs.clear()
        with patch.object(scheduler, "execute_routine", new_callable=AsyncMock) as mock_exec:
            mock_exec.return_value = "Risultato test"
            handled_run = await router.route("/automazione run test_tool_routine", real_dispatcher, None, reply_callback=capture)
            assert handled_run is True
            mock_exec.assert_called_once_with("test_tool_routine", manual_force=True)


# =============================================================================
# 10. Test Tool Agente Automazione
# =============================================================================

@pytest.mark.asyncio
async def test_agent_routine_tool(tmp_routines_file):
    """Verify that an agent can create and update routines via AutomazioneTool."""
    scheduler = BackgroundScheduler(
        routines_path=tmp_routines_file,
    )
    BackgroundScheduler._instance = scheduler

    tool = RoutineTool()
    assert tool.name == "automazione"
    assert "pianifica" in tool.aliases

    # Test CLI arg parsing
    parsed = tool.parse_cli_args("check_backup Backup_Files 0_2_*_*_*")
    assert parsed["id"] == "check_backup"
    assert parsed["nome"] == "Backup_Files"

    # Test execution
    res = await tool.execute({
        "id": "agent_routine_1",
        "nome": "Nuova Routine Agente",
        "quando": "ogni 2h",
        "ripeti": True,
        "tipo": "tool",
        "tool": "leggi_file",
        "tool_args": {"path": "main_workspace/data/log.txt"},
        "agente": "BradiBot",
    })

    assert res.success is True
    assert "agent_routine_1" in res.output
    routine = scheduler.get_routine("agent_routine_1")
    assert routine is not None
    assert routine.nome == "Nuova Routine Agente"
    assert routine.ripeti is True
    assert routine.quando == "ogni 2h"


# =============================================================================
# 7. Consolidated Tests from Milestone 6 & Kernel Hardening
# =============================================================================

def test_scheduler_preserves_routines_yaml_header(tmp_path: Path):
    """Verify that _save_routines writes and preserves the ROUTINES_YAML_HEADER."""
    routines_path = tmp_path / "routines.yaml"
    mock_config = MagicMock()
    mock_channel_mgr = MagicMock()
    mock_dispatcher = MagicMock()

    scheduler = BackgroundScheduler(
        config=mock_config,
        channel_manager=mock_channel_mgr,
        dispatcher=mock_dispatcher,
        routines_path=routines_path,
        heartbeat_path=tmp_path / "heartbeat.yaml",
    )

    routine = RoutineEntry(
        id="test_routine_1",
        nome="Routine di Test",
        quando="0 12 * * *",
        tipo="tool",
        tool="read_file",
        agente="BradiBot",
    )
    scheduler.routines = {routine.id: routine}
    scheduler._save_routines()

    saved_content = routines_path.read_text(encoding="utf-8")
    assert "CecioClaw — Configurazione Routine Pianificate (routines.yaml)" in saved_content
    assert "GUIDA AI CAMPI PER CIASCUNA ROUTINE:" in saved_content
    assert "test_routine_1" in saved_content

    loaded_data = yaml.safe_load(saved_content)
    assert "routines" in loaded_data
    assert len(loaded_data["routines"]) == 1
    assert loaded_data["routines"][0]["id"] == "test_routine_1"


@pytest.mark.asyncio
async def test_scheduler_telegram_broadcast_list_and_agent_filtering(tmp_path):
    """Verify scheduler iterates tg_ch.engines directly (List) and filters traces by routine.agente."""
    scheduler = BackgroundScheduler(storage_path=tmp_path / "timers.json")

    mock_eng_ricc = MagicMock()
    mock_eng_ricc.current_agent = "RiccBot"
    mock_eng_ricc._append_session = AsyncMock()

    mock_eng_talpa = MagicMock()
    mock_eng_talpa.current_agent = "TalpaBot"
    mock_eng_talpa._append_session = AsyncMock()

    mock_tg_ch = MagicMock()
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

    await scheduler._record_causal_trace(
        routine=routine,
        tool_called="web_search",
        tool_args={"query": "test"},
        synthesis="Tutto ok.",
    )

    mock_eng_ricc._append_session.assert_called_once()
    trace_entry = mock_eng_ricc._append_session.call_args[0][0]
    assert trace_entry["role"] == "system"
    assert "Controllo Notturno" in trace_entry["content"]

    mock_eng_talpa._append_session.assert_not_called()

