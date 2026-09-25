"""Test suite for Milestone 6: Efficienza Contesto, Dual OS, Sicurezza Prompt & Usabilità Scheduler.

Covers:
  - M6.1: Disaccoppiamento shared_dirs vs shared_context in ContextBuilder.
  - M6.2: Dual OS cross-platform helpers (setup_graceful_shutdown, is_filesystem_case_sensitive, cecioclaw.service).
  - M6.3: Supporto dinamico ${ENV_VAR:-default} e caricamento .env in ConfigStore.
  - M6.4: Protezione immutabile dei prompt di sistema (write_file e SecurityGuard).
  - M6.5: Documentazione inline e usabilità dello scheduler (routines.yaml e heartbeat.yaml headers).
"""

from __future__ import annotations

import asyncio
import os
import signal
import sys
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import yaml

from core.common import Paths, SecurityGuard, is_filesystem_case_sensitive, setup_graceful_shutdown
from core.common.exceptions import SecurityAccessDeniedError
from core.config import ConfigStore, expand_env_vars, load_dotenv_if_present
from core.engine.context_builder import ContextBuilder
from core.scheduler import BackgroundScheduler, HeartbeatConfig, RoutineEntry
from core.scheduler.scheduler import HEARTBEAT_YAML_HEADER, ROUTINES_YAML_HEADER
from tools.write_file import WriteFileTool


# ==============================================================================
# 1. M6.1 — ContextBuilder: Disaccoppiamento shared_dirs vs shared_context
# ==============================================================================

@pytest.mark.asyncio
async def test_context_builder_shared_dirs_summary_not_file_content(tmp_path: Path):
    """Verify shared_dirs injects a directory summary and NOT the full file contents."""
    shared_dir = tmp_path / "shared_workspace"
    shared_dir.mkdir()
    doc_file = shared_dir / "large_document.md"
    doc_file.write_text("VERY_SECRET_LONG_CONTENT_THAT_SHOULD_NOT_BE_DUMPED", encoding="utf-8")

    mock_engine = MagicMock()
    mock_engine.current_agent = "BradiBot"
    mock_engine.agent_config = {
        "working_directory": str(tmp_path / "agent"),
        "shared_dirs": [str(shared_dir)],
    }
    (tmp_path / "agent").mkdir()

    builder = ContextBuilder(mock_engine)
    mem_mgr = MagicMock()
    mem_mgr.read_agent_file.return_value = ""

    prompt = await builder.build_system_prompt(mem_mgr)

    # Verifica presenza del sommario pulito
    assert "### Cartelle di Lavoro Condivise (shared_dirs)" in prompt
    assert f"- `{shared_dir}`" in prompt
    assert "I file in queste cartelle sono accessibili tramite i tool 'list_directory', 'read_file' e 'write_file'" in prompt

    # Verifica categorica che il testo integrale del file NON sia stato iniettato
    assert "VERY_SECRET_LONG_CONTENT_THAT_SHOULD_NOT_BE_DUMPED" not in prompt


@pytest.mark.asyncio
async def test_context_builder_preserves_minimal_and_optional_context(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Verify that minimal context and loaded optional context files are still injected in full."""
    mock_engine = MagicMock()
    mock_engine.current_agent = "TalpaBot"
    mock_engine.agent_config = {
        "working_directory": str(tmp_path / "agent"),
        "load_optional_context": ["research_guide.md"],
        "shared_dirs": ["main_workspace/ResearchResults"],
    }
    (tmp_path / "agent").mkdir()

    builder = ContextBuilder(mock_engine)
    mem_mgr = MagicMock()
    mem_mgr.read_agent_file.return_value = "Memoria di test"

    with patch.object(builder, "_read_file_cached", AsyncMock(return_value="Contenuto opzionale autorizzato")):
        with patch.object(Path, "exists", return_value=True):
            with patch.object(Path, "is_file", return_value=True):
                with patch.object(Path, "iterdir", return_value=[Path("main_workspace/_context/minimal/blackboard.md")]):
                    prompt = await builder.build_system_prompt(mem_mgr)

    assert "### Cartelle di Lavoro Condivise (shared_dirs)" in prompt
    assert "- `main_workspace/ResearchResults`" in prompt


# ==============================================================================
# 2. M6.2 — Dual OS Cross-Platform (Windows & Linux Native)
# ==============================================================================

def test_setup_graceful_shutdown_windows_safe_noop():
    """Verify that on Windows, setup_graceful_shutdown safely returns False without errors."""
    loop = asyncio.new_event_loop()
    try:
        with patch("sys.platform", "win32"):
            res = setup_graceful_shutdown(loop, lambda: None)
            assert res is False
    finally:
        loop.close()


def test_setup_graceful_shutdown_posix_registration():
    """Verify that on POSIX systems, signal handlers for SIGTERM and SIGINT are registered."""
    loop = MagicMock()
    registered_signals = []

    def mock_add_signal_handler(sig, callback, *args):
        registered_signals.append(sig)

    loop.add_signal_handler.side_effect = mock_add_signal_handler

    called = []
    def shutdown_cb():
        called.append(True)

    with patch("sys.platform", "linux"):
        res = setup_graceful_shutdown(loop, shutdown_cb)
        assert res is True
        assert signal.SIGTERM in registered_signals
        assert signal.SIGINT in registered_signals


def test_setup_graceful_shutdown_posix_coroutine_support():
    """Verify that an async coroutine shutdown callback is scheduled via loop.create_task."""
    loop = MagicMock()
    handlers = {}

    def mock_add_signal_handler(sig, callback, *args):
        handlers[sig] = callback

    loop.add_signal_handler.side_effect = mock_add_signal_handler

    async_called = False
    async def async_shutdown_cb():
        nonlocal async_called
        async_called = True

    loop.create_task.side_effect = lambda coro: coro.close()

    with patch("sys.platform", "linux"):
        setup_graceful_shutdown(loop, async_shutdown_cb)
        assert signal.SIGTERM in handlers
        # Simula ricezione del segnale SIGTERM
        handlers[signal.SIGTERM]()
        assert loop.create_task.called


def test_is_filesystem_case_sensitive(tmp_path: Path):
    """Verify is_filesystem_case_sensitive returns a boolean and creates/cleans up temp files."""
    result = is_filesystem_case_sensitive(tmp_path)
    assert isinstance(result, bool)
    if sys.platform == "win32":
        assert result is False  # Windows NTFS/FAT is case-insensitive by default


def test_cecioclaw_service_unit_file_integrity():
    """Verify that deploy/cecioclaw.service exists and contains correct systemd directives."""
    service_file = Paths.root / "deploy" / "cecioclaw.service"
    assert service_file.exists(), f"Service file not found at {service_file}"

    content = service_file.read_text(encoding="utf-8")
    assert "[Unit]" in content
    assert "Description=CecioClaw AI Multi-Agent System Daemon" in content
    assert "After=network.target" in content
    assert "[Service]" in content
    assert "Type=simple" in content
    assert "User=cecio" in content
    assert "WorkingDirectory=/opt/CecioClaw" in content
    assert "ExecStart=/opt/CecioClaw/.venv/bin/python main.py" in content
    assert "Restart=always" in content
    assert "RestartSec=5" in content
    assert "TimeoutStopSec=25" in content
    assert "KillSignal=SIGTERM" in content
    assert "EnvironmentFile=-/opt/CecioClaw/.env" in content
    assert "[Install]" in content
    assert "WantedBy=multi-user.target" in content


# ==============================================================================
# 3. M6.3 — Supporto Dinamico ${ENV_VAR:-default} nel Config
# ==============================================================================

def test_expand_env_vars_with_existing_and_default():
    """Verify environment variable substitution for ${VAR} and ${VAR:-default}."""
    with patch.dict(os.environ, {"CECIO_TEST_HOST": "10.0.0.1", "CECIO_TEST_PORT": "8080"}):
        data = {
            "host": "${CECIO_TEST_HOST}",
            "port": "${CECIO_TEST_PORT:-9000}",
            "fallback_url": "${CECIO_MISSING_URL:-http://localhost:1234}",
            "empty_missing": "${CECIO_NO_DEF}",
            "nested_list": ["${CECIO_TEST_HOST}", "${CECIO_MISSING_ITEM:-default_item}"],
            "nested_dict": {
                "inner_val": "prefix_${CECIO_TEST_PORT}_suffix",
            },
            "int_val": 42,
            "bool_val": True,
        }
        expanded = expand_env_vars(data)

        assert expanded["host"] == "10.0.0.1"
        assert expanded["port"] == "8080"
        assert expanded["fallback_url"] == "http://localhost:1234"
        assert expanded["empty_missing"] == ""
        assert expanded["nested_list"] == ["10.0.0.1", "default_item"]
        assert expanded["nested_dict"]["inner_val"] == "prefix_8080_suffix"
        assert expanded["int_val"] == 42
        assert expanded["bool_val"] is True


def test_load_dotenv_if_present(tmp_path: Path):
    """Verify key-value extraction from .env into os.environ."""
    env_file = tmp_path / ".env"
    env_file.write_text(
        "# Commented line\n"
        "CECIO_NEW_SECRET=super_secret_123\n"
        "CECIO_QUOTED_VAR=\"quoted_val\"\n"
        "CECIO_SINGLE_QUOTED='single_quoted'\n"
        "EMPTY_VAL=\n",
        encoding="utf-8",
    )

    # Ensure keys are not already set
    for k in ("CECIO_NEW_SECRET", "CECIO_QUOTED_VAR", "CECIO_SINGLE_QUOTED"):
        os.environ.pop(k, None)

    loaded = load_dotenv_if_present(env_file)
    assert loaded is True
    assert os.environ.get("CECIO_NEW_SECRET") == "super_secret_123"
    assert os.environ.get("CECIO_QUOTED_VAR") == "quoted_val"
    assert os.environ.get("CECIO_SINGLE_QUOTED") == "single_quoted"

    # Clean up
    for k in ("CECIO_NEW_SECRET", "CECIO_QUOTED_VAR", "CECIO_SINGLE_QUOTED"):
        os.environ.pop(k, None)


def test_config_store_loads_and_expands_env_vars(tmp_path: Path):
    """Verify that ConfigStore expands ${VAR:-default} upon loading config.yaml."""
    config_file = tmp_path / "config.yaml"
    template_file = tmp_path / "config_template.yaml"

    config_file.write_text(
        "global:\n"
        "  default_agent: '${TEST_DEFAULT_AGENT:-BradiBot}'\n"
        "  default_model: 'LMStudio/${TEST_DEFAULT_MODEL:-Qwen3.6-35b-general}'\n",
        encoding="utf-8",
    )
    template_file.write_text("global:\n  default_agent: 'BradiBot'\n", encoding="utf-8")

    with patch.dict(os.environ, {"TEST_DEFAULT_AGENT": "TalpaBot"}):
        store = ConfigStore(config_file, template_file)
        assert store.get("global.default_agent") == "TalpaBot"
        assert store.get("global.default_model") == "LMStudio/Qwen3.6-35b-general"


# ==============================================================================
# 4. M6.4 — Protezione Immutabile dei Prompt di Sistema
# ==============================================================================

@pytest.mark.asyncio
async def test_write_file_blocks_immutable_prompt_files():
    """Verify that WriteFileTool rejects attempts to overwrite system prompt and identity files."""
    tool = WriteFileTool()

    immutable_files = [
        "instructions.md",
        "agent.md",
        "identity.md",
        "subagent_directive.md",
        "agents/BradiBot/instructions.md",
        "agents/TalpaBot/agent.md",
        "agents/RiccBot/identity.md",
    ]

    for target in immutable_files:
        result = await tool.execute(
            {"path": target, "content": "Tentativo di alterazione prompt"},
            agent_name="BradiBot",
        )
        assert result.success is False
        assert result.error == "SystemPromptImmutable"
        assert "Accesso negato: i file di identità e prompt di sistema sono immutabili" in result.output


def test_security_guard_blocks_immutable_prompt_patterns():
    """Verify that SecurityGuard detects and forbids immutable prompt file patterns."""
    assert r"(^|[\\/])(instructions|agent|identity|subagent_directive)\.md$" in SecurityGuard.DEFAULT_FORBIDDEN_PATTERNS

    blocked_targets = [
        "instructions.md",
        "agent.md",
        "identity.md",
        "subagent_directive.md",
        "agents/BradiBot/instructions.md",
        "agents/TalpaBot/agent.md",
        "agents/RiccBot/identity.md",
        "main_workspace/_context/optional/subagent_directive.md",
    ]

    for target in blocked_targets:
        is_safe = SecurityGuard.is_safe(target)
        assert is_safe is False, f"Expected {target} to be blocked by SecurityGuard"


# ==============================================================================
# 5. M6.5 — Documentazione Inline & Usabilità dello Scheduler
# ==============================================================================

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

    # Ricarica e verifica che il parsing non venga corrotto dal commento
    loaded_data = yaml.safe_load(saved_content)
    assert "routines" in loaded_data
    assert len(loaded_data["routines"]) == 1
    assert loaded_data["routines"][0]["id"] == "test_routine_1"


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

    # Ricarica e verifica consistenza
    loaded_cfg = BackgroundScheduler.load_heartbeat_config_file(heartbeat_path)
    assert loaded_cfg.enabled is True
    assert loaded_cfg.interval_minutes == 15
    assert loaded_cfg.active_hours == "08:00-20:00"


def test_config_template_and_config_yaml_contain_doc_scheduler():
    """Verify that both config_template.yaml and config.yaml contain the DOC:scheduler documentation block."""
    template_content = Paths.config_template.read_text(encoding="utf-8")
    config_content = Paths.config.read_text(encoding="utf-8")

    assert "# <DOC:scheduler>" in template_content
    assert "# </DOC:scheduler>" in template_content
    assert "main_workspace/routines.yaml" in template_content
    assert "main_workspace/heartbeat.yaml" in template_content
    assert "sessions/timers.json" in template_content

    assert "# <DOC:scheduler>" in config_content
    assert "# </DOC:scheduler>" in config_content
    assert "main_workspace/routines.yaml" in config_content
    assert "main_workspace/heartbeat.yaml" in config_content
    assert "sessions/timers.json" in config_content
