"""Unit tests for root/dedicated launcher scripts and config-driven terminal auto-launch."""

from pathlib import Path
from unittest.mock import MagicMock, patch

from core.main import _launch_configured_terminals


ROOT = Path(__file__).resolve().parents[2]


def test_root_contains_only_daemon_run_scripts():
    """Verify root only has run.bat/run.sh and no run_web scripts."""
    assert (ROOT / "run.bat").exists()
    assert (ROOT / "run.sh").exists()
    assert not (ROOT / "run_web.bat").exists()
    assert not (ROOT / "run_web.sh").exists()

    bat_text = (ROOT / "run.bat").read_text(encoding="utf-8")
    sh_text = (ROOT / "run.sh").read_text(encoding="utf-8")
    assert "core.main" in bat_text
    assert "/MAX" not in bat_text
    assert "core.main" in sh_text


def test_dedicated_cli_and_web_scripts_exist():
    """Verify CLI and Web launcher scripts live in their dedicated folders."""
    cli_bat = ROOT / "core" / "channels" / "cli" / "run.bat"
    cli_sh = ROOT / "core" / "channels" / "cli" / "run.sh"
    web_bat = ROOT / "core" / "channels" / "web" / "run.bat"
    web_sh = ROOT / "core" / "channels" / "web" / "run.sh"

    cli_bat_text = cli_bat.read_text(encoding="utf-8")
    web_bat_text = web_bat.read_text(encoding="utf-8")

    assert cli_bat.exists() and "core.channels.cli" in cli_bat_text
    assert "/MAX" in cli_bat_text
    assert cli_sh.exists() and "core.channels.cli" in cli_sh.read_text(encoding="utf-8")
    assert web_bat.exists() and "core.channels.web.web_channel" in web_bat_text
    assert "/MAX" not in web_bat_text
    assert web_sh.exists() and "core.channels.web.web_channel" in web_sh.read_text(encoding="utf-8")


def test_maximize_ansi_sequence_only_in_cli():
    """Verify ANSI maximize escape sequence is removed from daemon and present in CLI."""
    main_text = (ROOT / "core" / "main.py").read_text(encoding="utf-8")
    cli_text = (ROOT / "core" / "channels" / "cli" / "__init__.py").read_text(encoding="utf-8")
    assert "\\033[9;1t" not in main_text
    assert "\\033[9;1t" in cli_text


def test_launch_configured_terminals_respects_flags(monkeypatch):
    """Verify _launch_configured_terminals only launches enabled channels."""
    monkeypatch.delenv("CECIOCLAW_NO_AUTO_LAUNCH", raising=False)

    mock_cfg = MagicMock()
    mock_cfg.get_default.side_effect = lambda key, default=None: {
        "channels.cli.auto_launch": True,
        "channels.web.auto_launch": False,
    }.get(key, default)

    with patch("core.main._launch_in_new_terminal") as mock_launch:
        _launch_configured_terminals(mock_cfg)
        assert mock_launch.call_count == 1
        called_path, called_title = mock_launch.call_args[0]
        assert called_path.name.startswith("run.")
        assert "channels" in str(called_path) and "cli" in str(called_path)
        assert called_title == "CecioClaw CLI"
        assert mock_launch.call_args.kwargs.get("maximize") is True


def test_launch_configured_terminals_skips_when_suppressed(monkeypatch):
    """Verify CECIOCLAW_NO_AUTO_LAUNCH=1 prevents spawning terminals on restart."""
    monkeypatch.setenv("CECIOCLAW_NO_AUTO_LAUNCH", "1")
    mock_cfg = MagicMock()
    mock_cfg.get_default.return_value = True

    with patch("core.main._launch_in_new_terminal") as mock_launch:
        _launch_configured_terminals(mock_cfg)
        mock_launch.assert_not_called()
