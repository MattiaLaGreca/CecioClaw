"""Test suite for Autonomous Periodic Wakeup / Heartbeat Engine (Milestone M4.3c).

Covers all 10 core requirements:
1. Config Loading & Defaults (heartbeat.yaml / fallback, enabled: false)
2. Clock-Synchronized Wakeups (:00 and :30)
3. Active Hours Filter (standard and cross-midnight)
4. Skip on Overlap (anti-overlap guard)
5. Quiet by Default (silence protocol: HEARTBEAT_OK)
6. Proactive Notification on Anomaly / Alert
7. Forced Tools Pre-Fetch
8. KV Cache / System Prompt Preservation (user turn injection)
9. System Command /heartbeat (status, trigger, toggle, buttons)
10. Agent Tool HeartbeatTool (execute status and trigger)
"""

import asyncio
from datetime import datetime, time, timedelta
import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
import pytest
import yaml

from core.common import Paths
from core.dispatcher import ToolDispatcher
from core.dispatcher.base_tool import ToolResult
from core.engine.commands import CommandRouter
from core.scheduler import (
    BackgroundScheduler,
    HeartbeatAgentConfig,
    HeartbeatConfig,
    compute_next_heartbeat,
    is_within_active_hours,
)
from core.system_tools.battito.tool import BattitoTool as HeartbeatTool


# =============================================================================
# Fixtures
# =============================================================================

@pytest.fixture
def sample_heartbeat_yaml(tmp_path):
    """Create a temporary heartbeat configuration file."""
    hb_file = tmp_path / "heartbeat.yaml"
    data = {
        "heartbeat": {
            "enabled": False,
            "interval_minutes": 30,
            "active_hours": "08:00-22:00",
            "skip_on_overlap": True,
            "silence_token": "HEARTBEAT_OK",
            "default_channel": "telegram",
            "agents": [
                {
                    "agente": "BradiBot",
                    "canale": "telegram",
                    "forced_tools": [
                        {"tool": "mock_status_tool", "args": {"scope": "all"}}
                    ],
                    "checklist": "- Controlla eventi critici\n- Verifica promemoria scaduti",
                    "enabled": True,
                },
                {
                    "agente": "Talpa",
                    "canale": "cli",
                    "forced_tools": [],
                    "checklist": "- Controlla news di mercato",
                    "enabled": True,
                },
            ],
        }
    }
    hb_file.write_text(yaml.dump(data), encoding="utf-8")
    return hb_file


@pytest.fixture
def mock_dispatcher():
    """Mock ToolDispatcher with dummy tools."""
    dispatcher = MagicMock()
    mock_config = MagicMock()
    mock_config.name = "mock_status_tool"
    mock_config.tool_instance = None
    mock_config.func = AsyncMock(return_value="[MOCK TOOL OUTPUT: TUTTO REGOLARE]")
    dispatcher.get_tool_config.side_effect = lambda name: mock_config if name == "mock_status_tool" else None
    return dispatcher


@pytest.fixture
def mock_channel_mgr():
    """Mock ChannelManager for proactive notifications."""
    mgr = MagicMock()
    mgr.send_proactive_message = AsyncMock()
    mgr.get_channel.return_value = None
    return mgr


# =============================================================================
# 1. Test Config Loading & Defaults
# =============================================================================

def test_heartbeat_config_loading_and_defaults(sample_heartbeat_yaml, tmp_path):
    """Verify heartbeat YAML config loading, defaults, and fallbacks."""
    # 1. Load from provided sample file
    cfg = BackgroundScheduler._load_heartbeat_config_file(sample_heartbeat_yaml)
    assert cfg.enabled is False
    assert cfg.interval_minutes == 30
    assert cfg.active_hours == "08:00-22:00"
    assert cfg.silence_token == "HEARTBEAT_OK"
    assert len(cfg.agents) == 2
    assert cfg.agents[0].agente == "BradiBot"
    assert len(cfg.agents[0].forced_tools) == 1
    assert cfg.agents[1].agente == "Talpa"

    # 2. Fallback on non-existent file
    non_existent = tmp_path / "missing_heartbeat.yaml"
    fallback_cfg = BackgroundScheduler._load_heartbeat_config_file(non_existent)
    assert fallback_cfg.enabled is False
    assert fallback_cfg.interval_minutes == 30
    assert fallback_cfg.active_hours == "00:00-23:59"
    assert fallback_cfg.silence_token == "HEARTBEAT_OK"
    assert len(fallback_cfg.agents) == 0

    # 3. Verify workspace template and active files exist
    tmpl_path = Paths.heartbeat_template
    act_path = Paths.heartbeat
    assert tmpl_path.exists(), "heartbeat_template.yaml must exist"
    assert act_path.exists(), "heartbeat.yaml must exist"

    act_data = yaml.safe_load(act_path.read_text(encoding="utf-8"))
    act_enabled = act_data.get("enabled") if "enabled" in act_data else act_data.get("heartbeat", {}).get("enabled")
    assert act_enabled is False


# =============================================================================
# 2. Test Clock-Synchronized Wakeups (:00 and :30)
# =============================================================================

def test_clock_synchronized_wakeups():
    """Verify heartbeat computation snaps deterministically to fixed clock markers."""
    # Case A: 10:14 -> snaps to 10:30
    base_a = datetime(2026, 9, 12, 10, 14, 25).astimezone()
    next_a = compute_next_heartbeat(30, "08:00-22:00", base_dt=base_a)
    assert next_a.hour == 10
    assert next_a.minute == 30
    assert next_a.second == 0
    assert next_a.microsecond == 0

    # Case B: exactly at 10:30:00 -> snaps to 11:00
    base_b = datetime(2026, 9, 12, 10, 30, 0).astimezone()
    next_b = compute_next_heartbeat(30, "08:00-22:00", base_dt=base_b)
    assert next_b.hour == 11
    assert next_b.minute == 0
    assert next_b.second == 0

    # Case C: 10:45 -> snaps to 11:00
    base_c = datetime(2026, 9, 12, 10, 45, 10).astimezone()
    next_c = compute_next_heartbeat(30, "08:00-22:00", base_dt=base_c)
    assert next_c.hour == 11
    assert next_c.minute == 0

    # Case D: outside active hours (e.g. 22:15) -> snaps to next morning at 08:00
    base_d = datetime(2026, 9, 12, 22, 15, 0).astimezone()
    next_d = compute_next_heartbeat(30, "08:00-22:00", base_dt=base_d)
    assert next_d.day == 13
    assert next_d.hour == 8
    assert next_d.minute == 0


# =============================================================================
# 3. Test Active Hours Filter
# =============================================================================

def test_active_hours_filter():
    """Verify is_within_active_hours for standard and cross-midnight ranges."""
    # Standard: 08:00 - 22:00
    dt_early = datetime(2026, 9, 12, 7, 59, 0).astimezone()
    dt_start = datetime(2026, 9, 12, 8, 0, 0).astimezone()
    dt_mid = datetime(2026, 9, 12, 14, 30, 0).astimezone()
    dt_end_minus1 = datetime(2026, 9, 12, 21, 59, 59).astimezone()
    dt_end = datetime(2026, 9, 12, 22, 0, 0).astimezone()
    dt_past_end = datetime(2026, 9, 12, 22, 0, 1).astimezone()
    dt_late = datetime(2026, 9, 12, 23, 15, 0).astimezone()

    assert not is_within_active_hours(dt_early, "08:00-22:00")
    assert is_within_active_hours(dt_start, "08:00-22:00")
    assert is_within_active_hours(dt_mid, "08:00-22:00")
    assert is_within_active_hours(dt_end_minus1, "08:00-22:00")
    assert is_within_active_hours(dt_end, "08:00-22:00")
    assert not is_within_active_hours(dt_past_end, "08:00-22:00")
    assert not is_within_active_hours(dt_late, "08:00-22:00")

    # Cross-midnight: 22:00 - 04:00
    dt_night_1 = datetime(2026, 9, 12, 22, 30, 0).astimezone()
    dt_night_2 = datetime(2026, 9, 13, 2, 0, 0).astimezone()
    dt_night_end = datetime(2026, 9, 13, 4, 0, 0).astimezone()
    dt_night_past_end = datetime(2026, 9, 13, 4, 0, 1).astimezone()
    dt_day = datetime(2026, 9, 12, 12, 0, 0).astimezone()

    assert is_within_active_hours(dt_night_1, "22:00-04:00")
    assert is_within_active_hours(dt_night_2, "22:00-04:00")
    assert is_within_active_hours(dt_night_end, "22:00-04:00")
    assert not is_within_active_hours(dt_night_past_end, "22:00-04:00")
    assert not is_within_active_hours(dt_day, "22:00-04:00")

    # Invalid range string gracefully defaults to True
    assert is_within_active_hours(dt_day, "invalid_range") is True


# =============================================================================
# 4. Test Skip on Overlap (Anti-Overlap Guard)
# =============================================================================

@pytest.mark.asyncio
async def test_skip_on_overlap(sample_heartbeat_yaml, mock_channel_mgr, mock_dispatcher):
    """Verify that concurrent or overlapping heartbeats are immediately skipped."""
    scheduler = BackgroundScheduler(
        channel_manager=mock_channel_mgr,
        dispatcher=mock_dispatcher,
        heartbeat_path=sample_heartbeat_yaml,
    )
    scheduler._heartbeat_in_progress = True

    # Attempt triggering while in progress
    res = await scheduler.trigger_heartbeat(manual_force=True)
    assert res.get("status") == "skipped"
    assert res.get("reason") == "already_in_progress"

    # When lock is released, trigger proceeds
    scheduler._heartbeat_in_progress = False
    with patch("core.subagents.runner.SubagentRunner.run", new=AsyncMock(return_value="HEARTBEAT_OK")):
        res2 = await scheduler.trigger_heartbeat(manual_force=True)
        assert res2.get("status") == "completed"


# =============================================================================
# 5. Test Quiet by Default (Silence Protocol)
# =============================================================================

@pytest.mark.asyncio
async def test_quiet_by_default_silence_protocol(sample_heartbeat_yaml, mock_channel_mgr, mock_dispatcher):
    """Verify that returning HEARTBEAT_OK suppresses notification and marks SILENT_OK."""
    scheduler = BackgroundScheduler(
        channel_manager=mock_channel_mgr,
        dispatcher=mock_dispatcher,
        heartbeat_path=sample_heartbeat_yaml,
    )

    with patch("core.subagents.runner.SubagentRunner.run", new=AsyncMock(return_value="Tutto regolare. HEARTBEAT_OK")):
        res = await scheduler.trigger_heartbeat(manual_force=True)

        # Proactive notification must NOT be sent
        mock_channel_mgr.send_proactive_message.assert_not_called()

        agents_res = res.get("agents", {})
        assert "BradiBot" in agents_res
        assert agents_res["BradiBot"]["status"] == "SILENT_OK"
        assert "Talpa" in agents_res
        assert agents_res["Talpa"]["status"] == "SILENT_OK"

        # Check persisted state
        state = scheduler.get_heartbeat_status()["last_state"]
        assert state["agents"]["BradiBot"]["status"] == "SILENT_OK"


# =============================================================================
# 6. Test Proactive Notification on Report / Anomaly
# =============================================================================

@pytest.mark.asyncio
async def test_proactive_notification_on_anomaly(sample_heartbeat_yaml, mock_channel_mgr, mock_dispatcher):
    """Verify that non-silent agent responses dispatch proactive notifications and causal traces."""
    scheduler = BackgroundScheduler(
        channel_manager=mock_channel_mgr,
        dispatcher=mock_dispatcher,
        heartbeat_path=sample_heartbeat_yaml,
    )

    recorded_traces = []
    scheduler.set_active_session_recorder(lambda entry: recorded_traces.append(entry))

    anomaly_report = "⚠️ Rilevato evento urgente: il server secondario non risponde!"

    with patch("core.subagents.runner.SubagentRunner.run", new=AsyncMock(return_value=anomaly_report)):
        res = await scheduler.trigger_heartbeat(manual_force=True)

        # Proactive notification MUST be sent for both enabled agents
        assert mock_channel_mgr.send_proactive_message.call_count == 2
        calls = [call[1]["text"] for call in mock_channel_mgr.send_proactive_message.call_args_list]
        assert any("BradiBot" in text and anomaly_report in text for text in calls)
        assert any("Talpa" in text and anomaly_report in text for text in calls)

        agents_res = res.get("agents", {})
        assert agents_res["BradiBot"]["status"] == "NOTIFIED"

        # Causal trace must be recorded
        assert len(recorded_traces) >= 1
        assert "[💓 Heartbeat BradiBot alle" in recorded_traces[0]["content"]
        assert anomaly_report in recorded_traces[0]["content"]


# =============================================================================
# 7. Test Forced Tools Pre-Fetch
# =============================================================================

@pytest.mark.asyncio
async def test_forced_tools_pre_fetch(sample_heartbeat_yaml, mock_channel_mgr, mock_dispatcher):
    """Verify that forced_tools are executed deterministically and injected in user turn."""
    scheduler = BackgroundScheduler(
        channel_manager=mock_channel_mgr,
        dispatcher=mock_dispatcher,
        heartbeat_path=sample_heartbeat_yaml,
    )

    captured_compiti = []

    async def mock_runner_run(self):
        captured_compiti.append(self.compito)
        return "HEARTBEAT_OK"

    with patch("core.subagents.runner.SubagentRunner.run", new=mock_runner_run):
        await scheduler.trigger_heartbeat(manual_force=True)

        # BradiBot had forced_tools: [mock_status_tool]
        assert len(captured_compiti) >= 1
        bradibot_compito = captured_compiti[0]

        assert "### DATI PRE-FETCHATI DAI TOOL" in bradibot_compito
        assert "--- Output Tool 'mock_status_tool' ---" in bradibot_compito
        assert "[MOCK TOOL OUTPUT: TUTTO REGOLARE]" in bradibot_compito
        mock_dispatcher.get_tool_config.assert_called_with("mock_status_tool")


# =============================================================================
# 8. Test KV Cache & System Prompt Preservation
# =============================================================================

@pytest.mark.asyncio
async def test_kv_cache_and_system_prompt_preservation(sample_heartbeat_yaml, mock_channel_mgr, mock_dispatcher):
    """Verify that SubagentRunner system prompt is untouched; checklist is in user turn only."""
    scheduler = BackgroundScheduler(
        channel_manager=mock_channel_mgr,
        dispatcher=mock_dispatcher,
        heartbeat_path=sample_heartbeat_yaml,
    )

    captured_args = {}

    def mock_init(self, agente, compito, config=None, dispatcher=None, memory_mgr=None):
        captured_args["agente"] = agente
        captured_args["compito"] = compito
        self.compito = compito

    with patch("core.subagents.runner.SubagentRunner.__init__", new=mock_init):
        with patch("core.subagents.runner.SubagentRunner.run", new=AsyncMock(return_value="HEARTBEAT_OK")):
            await scheduler.trigger_heartbeat(manual_force=True)

            # System prompt is NOT passed or modified in SubagentRunner init
            # The checklist is embedded exclusively in compito (user turn)
            compito = captured_args.get("compito", "")
            assert "### CHECKLIST OPERATIVA HEARTBEAT" in compito
            assert "- Controlla news di mercato" in compito or "- Controlla eventi critici" in compito
            assert "[DIRETTIVA DI PROTOCOLLO HEARTBEAT]" in compito
            assert "HEARTBEAT_OK" in compito


# =============================================================================
# 9. Test System Command /heartbeat (status, trigger, toggle)
# =============================================================================

@pytest.mark.asyncio
async def test_command_battito_tool_routing(sample_heartbeat_yaml, mock_channel_mgr, mock_dispatcher):
    """Verify /battito command routed through ToolDispatcher supports status, trigger, and toggle."""
    scheduler = BackgroundScheduler(
        channel_manager=mock_channel_mgr,
        dispatcher=mock_dispatcher,
        heartbeat_path=sample_heartbeat_yaml,
    )

    mock_engine = MagicMock()
    mock_engine.client_id = "test_cli"
    mock_engine.current_agent = "BradiBot"
    mock_engine.config.get_dict.return_value = {"battito": {}}
    mock_engine._append_session = AsyncMock()

    router = CommandRouter(mock_engine)
    real_dispatcher = ToolDispatcher()
    await real_dispatcher.load_tools()

    sent_outputs = []
    async def capture_reply(text, reply_markup=None, actions=None):
        sent_outputs.append((text, actions))

    with patch.object(BackgroundScheduler, "get_instance", return_value=scheduler):
        # 1. /battito (status)
        await router.route("/battito", real_dispatcher, None, reply_callback=capture_reply)
        assert len(sent_outputs) >= 1
        status_text, actions = sent_outputs[-1]
        assert "Stato Battito Autonomo" in status_text
        assert "Disabilitato" in status_text
        assert "BradiBot" in status_text
        assert actions and len(actions) == 2

        # 2. /battito toggle -> enables
        await router.route("/battito toggle", real_dispatcher, None, reply_callback=capture_reply)
        toggle_text, _ = sent_outputs[-1]
        assert "abilitato" in toggle_text
        assert scheduler.heartbeat_config.enabled is True

        # 3. /battito toggle -> disables
        await router.route("/battito toggle", real_dispatcher, None, reply_callback=capture_reply)
        toggle_text_2, _ = sent_outputs[-1]
        assert "disabilitato" in toggle_text_2
        assert scheduler.heartbeat_config.enabled is False

        # 4. /battito trigger
        with patch.object(scheduler, "trigger_heartbeat", new=AsyncMock(return_value={
            "status": "completed",
            "agents": {
                "BradiBot": {"status": "SILENT_OK"},
                "Talpa": {"status": "NOTIFIED", "message": "Segnale importante"},
            }
        })):
            await router.route("/battito trigger", real_dispatcher, None, reply_callback=capture_reply)
            trigger_text, _ = sent_outputs[-1]
            assert "Battito completato" in trigger_text
            assert "SILENT_OK" in trigger_text


# =============================================================================
# 10. Test Agent Tool BattitoTool
# =============================================================================

@pytest.mark.asyncio
async def test_heartbeat_tool_execution(sample_heartbeat_yaml, mock_channel_mgr, mock_dispatcher):
    """Verify BattitoTool parse_cli_args, status, trigger, and toggle execution."""
    scheduler = BackgroundScheduler(
        channel_manager=mock_channel_mgr,
        dispatcher=mock_dispatcher,
        heartbeat_path=sample_heartbeat_yaml,
    )

    tool = HeartbeatTool()

    # Test CLI argument parsing
    assert tool.parse_cli_args("") == {"azione": "status"}
    assert tool.parse_cli_args("status") == {"azione": "status"}
    assert tool.parse_cli_args("trigger") == {"azione": "trigger"}
    assert tool.parse_cli_args("run") == {"azione": "trigger"}
    assert tool.parse_cli_args("toggle") == {"azione": "toggle"}
    assert tool.parse_cli_args({"azione": "trigger"}) == {"azione": "trigger"}

    # Test execute "status"
    with patch("core.scheduler.BackgroundScheduler.get_instance", return_value=scheduler):
        status_res = await tool.execute({"azione": "status"})
        assert "Stato Battito Autonomo" in status_res
        assert "BradiBot" in status_res
        assert "ogni 30m" in status_res

        # Test execute "trigger"
        with patch.object(scheduler, "trigger_heartbeat", new=AsyncMock(return_value={
            "status": "completed",
            "agents": {
                "BradiBot": {"status": "SILENT_OK"},
            }
        })):
            trigger_res = await tool.execute({"azione": "trigger"})
            assert "Battito completato" in trigger_res
            assert "SILENT_OK" in trigger_res


# =============================================================================
# 11. Consolidated Tests from Milestone 6 & Stabilization
# =============================================================================

def test_scheduler_preserves_heartbeat_yaml_header(tmp_path: Path):
    """Verify that _save_heartbeat_config writes and preserves the HEARTBEAT_YAML_HEADER."""
    heartbeat_path = tmp_path / "heartbeat.yaml"
    mock_config = MagicMock()
    mock_channel_mgr = MagicMock()
    mock_dispatcher = MagicMock()

    scheduler = BackgroundScheduler(
        config=mock_config,
        channel_manager=mock_channel_mgr,
        dispatcher=mock_dispatcher,
        routines_path=tmp_path / "routines.yaml",
        heartbeat_path=heartbeat_path,
    )

    scheduler.heartbeat_config = HeartbeatConfig(
        enabled=True,
        interval_minutes=15,
        active_hours="08:00-20:00",
    )
    scheduler._save_heartbeat_config()

    saved_content = heartbeat_path.read_text(encoding="utf-8")
    assert "CecioClaw — Configurazione Heartbeat Autonomo Multi-Agente (heartbeat.yaml)" in saved_content
    assert "GUIDA AI PARAMETRI GLOBALI:" in saved_content
    assert "enabled: true" in saved_content
    assert "interval_minutes: 15" in saved_content


@pytest.mark.asyncio
async def test_heartbeat_tool_returns_tool_result():
    """Verify HeartbeatTool returns ToolResult on status and error."""
    tool = HeartbeatTool()

    with patch("core.scheduler.BackgroundScheduler.get_instance", return_value=None):
        res = await tool.execute({"azione": "status"})
        assert isinstance(res, ToolResult)
        assert res.success is False
        assert "non attivo" in res.output

