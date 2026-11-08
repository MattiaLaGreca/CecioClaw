"""Unit tests for System Lifecycle, Signals & Task Tracker subsystem.

Consolidated domain test module covering:
- core.common.task_tracker.TaskTracker (tracking, auto-discard on completion,
  cancel_all timeout and task cancellation, exception logging).
- core.common.system_signals.setup_graceful_shutdown (Windows safe no-op, POSIX signal handlers
  for SIGTERM / SIGINT, async coroutine shutdown support).
- Platform utilities: is_filesystem_case_sensitive, systemd service unit file integrity.
"""

import asyncio
import inspect
import logging
from pathlib import Path
import signal
import sys
from unittest.mock import MagicMock, patch

import pytest

from core.common import Paths, is_filesystem_case_sensitive, setup_graceful_shutdown
from core.common.task_tracker import TaskTracker


# ─── 1. TaskTracker Lifecycle & Cancellation ──────────────────────────────────


def test_task_tracker_cancel_all_default_timeout():
    """Verify TaskTracker.cancel_all default timeout is 5.0 seconds."""
    sig = inspect.signature(TaskTracker.cancel_all)
    assert sig.parameters["timeout"].default == 5.0


@pytest.mark.asyncio
async def test_task_tracker_cancel_all_cancels_running_tasks():
    """Verify TaskTracker cancels running tasks properly."""
    tracker = TaskTracker()
    task_cancelled = False

    async def long_running():
        nonlocal task_cancelled
        try:
            await asyncio.sleep(10.0)
        except asyncio.CancelledError:
            task_cancelled = True
            raise

    t = asyncio.create_task(long_running())
    tracker.track(t)
    assert len(tracker.active_tasks) == 1

    # Allow the task to start running
    await asyncio.sleep(0.01)

    await tracker.cancel_all()
    assert t.cancelled() is True
    assert task_cancelled is True
    assert len(tracker.active_tasks) == 0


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


# ─── 2. Graceful Shutdown & Cross-Platform Signals ───────────────────────────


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


# ─── 3. Platform & Deployment Verification ───────────────────────────────────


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
