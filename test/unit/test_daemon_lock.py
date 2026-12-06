"""Unit tests for single-instance daemon lock in core.main."""

import os
import sys
from unittest.mock import AsyncMock, patch

import pytest

from core.common import Paths
from core.main import _DaemonLock, main


def test_daemon_lock_prevents_second_acquire_and_recovers_on_release(tmp_path):
    """A second _DaemonLock on the same file fails while held and succeeds after release."""
    lock_path = tmp_path / "state" / ".daemon.lock"
    first = _DaemonLock(lock_path)
    second = _DaemonLock(lock_path)

    assert first.acquire() is True
    try:
        assert second.acquire() is False
        assert second.read_holder_pid() == os.getpid()
    finally:
        first.release()

    # After release, a new lock can be acquired cleanly.
    assert second.acquire() is True
    second.release()


def test_daemon_lock_release_is_idempotent(tmp_path):
    """Calling release() multiple times or without acquire() does not raise."""
    lock = _DaemonLock(tmp_path / ".daemon.lock")
    lock.release()
    assert lock.acquire() is True
    lock.release()
    lock.release()


@pytest.mark.asyncio
async def test_main_exits_when_daemon_lock_held(tmp_path, monkeypatch, capsys):
    """main() returns 1 and skips bootstrap if another daemon already holds the lock."""
    lock_path = tmp_path / ".daemon.lock"
    holder = _DaemonLock(lock_path)
    assert holder.acquire() is True

    monkeypatch.setattr(Paths, "daemon_lock", lock_path)
    monkeypatch.setattr(sys, "argv", ["core.main"])

    try:
        with patch("core.main.check_dependencies") as mock_deps:
            exit_code = await main()
        assert exit_code == 1
        mock_deps.assert_not_called()
        captured = capsys.readouterr()
        assert "already running" in captured.out
        assert str(os.getpid()) in captured.out
    finally:
        holder.release()


@pytest.mark.asyncio
async def test_main_cli_mode_bypasses_daemon_lock(tmp_path, monkeypatch):
    """--cli mode runs the remote client even when the daemon lock is held."""
    lock_path = tmp_path / ".daemon.lock"
    holder = _DaemonLock(lock_path)
    assert holder.acquire() is True

    monkeypatch.setattr(Paths, "daemon_lock", lock_path)
    monkeypatch.setattr(sys, "argv", ["core.main", "--cli"])

    try:
        with patch("core.channels.cli.run_cli_client", new_callable=AsyncMock, return_value=0) as mock_cli:
            exit_code = await main()
        assert exit_code == 0
        mock_cli.assert_awaited_once()
    finally:
        holder.release()
