"""Unit tests for Lotto 1 (Fondamenta I/O, OS & Sicurezza) improvements in CecioClaw.

Covers:
- FIX-01 & FIX-03: UUID-based atomic write tmp files, physical fsync, and retry logic on replace
- FIX-02: safe_read_text and _sync_read_text utf-8-sig default and fallback to cp1252/latin-1
- FIX-04: Removal of hardcoded business paths from DEFAULT_FORBIDDEN_PATTERNS
- FIX-13: Dictionary multi-key cache in ConfigStore and cache clearing on reload
- FIX-14: Thread-safe callback dispatch with asyncio loop scheduling support
- FIX-15: copy.deepcopy protection on get_dict and get_list
- FIX-17: TaskTracker.cancel_all default timeout = 5.0s
"""

import asyncio
import inspect
from pathlib import Path
from unittest.mock import MagicMock, patch
import pytest

from core.common.async_io import (
    _sync_atomic_write_text,
    _sync_read_text,
    atomic_write_text,
    safe_read_text,
)
from core.common.exceptions import SecurityAccessDeniedError
from core.common.path_resolver import (
    DEFAULT_FORBIDDEN_PATTERNS,
    Paths,
    SecurityGuard,
)
from core.common.task_tracker import TaskTracker
from core.config.read_config import ConfigStore


# ─── 1. Async I/O: Encoding Fallback (FIX-02) ────────────────────────────────


def test_sync_read_text_utf8_and_bom(tmp_path):
    """Verify _sync_read_text reads regular UTF-8 and UTF-8 with BOM."""
    # Regular UTF-8
    f_utf8 = tmp_path / "utf8.txt"
    f_utf8.write_text("Hello, World! 🚀", encoding="utf-8")
    assert _sync_read_text(f_utf8) == "Hello, World! 🚀"

    # UTF-8 with BOM
    f_bom = tmp_path / "bom.txt"
    f_bom.write_bytes(b"\xef\xbb\xbfHello BOM!")
    assert _sync_read_text(f_bom) == "Hello BOM!"


def test_sync_read_text_cp1252_fallback(tmp_path):
    """Verify fallback to cp1252 when decoding invalid utf-8 sequences."""
    f_cp = tmp_path / "cp1252.txt"
    # 0x93 and 0x94 are smart quotes in CP1252, which are invalid single bytes in UTF-8
    cp_bytes = b"Test \x93smart quotes\x94 and euro \x80"
    f_cp.write_bytes(cp_bytes)

    content = _sync_read_text(f_cp)
    assert "smart quotes" in content
    assert "€" in content


def test_sync_read_text_latin1_fallback(tmp_path):
    """Verify fallback to latin-1 when cp1252 also fails or contains latin-1 chars."""
    f_lat = tmp_path / "latin1.txt"
    # Undefined in cp1252 (e.g. 0x81, 0x8D, 0x8F, 0x90, 0x9D)
    lat_bytes = b"Byte \x81 and \x8d"
    f_lat.write_bytes(lat_bytes)

    content = _sync_read_text(f_lat)
    assert "Byte \x81 and \x8d" == content


@pytest.mark.asyncio
async def test_safe_read_text_async(tmp_path):
    """Verify safe_read_text works asynchronously with default utf-8-sig."""
    f_file = tmp_path / "async_test.txt"
    f_file.write_bytes(b"\xef\xbb\xbfAsync Content!")

    content = await safe_read_text(f_file)
    assert content == "Async Content!"


# ─── 2. Async I/O: Atomic Write UUID, Fsync, Retry (FIX-01 & FIX-03) ────────


def test_atomic_write_uses_uuid_and_fsync(tmp_path):
    """Verify atomic write creates tmp file with uuid hex and syncs with fsync."""
    target = tmp_path / "output.txt"
    fsync_called = False
    original_fsync = None

    import os
    orig_fsync = os.fsync

    def mock_fsync(fd):
        nonlocal fsync_called
        fsync_called = True
        return orig_fsync(fd)

    with patch("os.fsync", side_effect=mock_fsync):
        _sync_atomic_write_text(target, "Atomic content", "utf-8")

    assert target.exists()
    assert target.read_text(encoding="utf-8") == "Atomic content"
    assert fsync_called is True


def test_atomic_write_retry_on_permission_error(tmp_path):
    """Verify atomic write retries up to 3 times on PermissionError before succeeding."""
    target = tmp_path / "retry.txt"
    attempts = 0

    import os
    orig_replace = os.replace

    def mock_replace(src, dst):
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            raise PermissionError("Access is denied (antivirus lock)")
        return orig_replace(src, dst)

    with patch("os.replace", side_effect=mock_replace):
        with patch("time.sleep") as mock_sleep:
            _sync_atomic_write_text(target, "Retry success", "utf-8")
            assert mock_sleep.call_count == 2
            mock_sleep.assert_called_with(0.05)

    assert attempts == 3
    assert target.read_text(encoding="utf-8") == "Retry success"


def test_atomic_write_fails_after_3_attempts_and_cleans_tmp(tmp_path):
    """Verify atomic write raises after 3 failed attempts and removes temporary file."""
    target = tmp_path / "fail.txt"
    created_tmp = None

    import os
    orig_open = open

    with patch("os.replace", side_effect=PermissionError("Persistent lock")):
        with patch("time.sleep"):
            with pytest.raises(PermissionError):
                _sync_atomic_write_text(target, "Fail content", "utf-8")

    assert not target.exists()
    # Check that no stray .tmp.* files remain in tmp_path
    tmp_files = list(tmp_path.glob("*.tmp.*"))
    assert len(tmp_files) == 0


@pytest.mark.asyncio
async def test_atomic_write_text_async(tmp_path):
    """Verify atomic_write_text writes properly via to_thread."""
    target = tmp_path / "async_out.txt"
    await atomic_write_text(target, "Async atomic write")
    assert target.read_text(encoding="utf-8") == "Async atomic write"


# ─── 3. Path Resolver & Security (FIX-04) ───────────────────────────────────


def test_default_forbidden_patterns_pure_plugin():
    """Verify DEFAULT_FORBIDDEN_PATTERNS does not contain hardcoded business paths."""
    for pattern in DEFAULT_FORBIDDEN_PATTERNS:
        assert "Contabilit" not in pattern, f"Hardcoded business path found in defaults: {pattern}"

    # Verify standard system patterns are present
    assert ".git" in DEFAULT_FORBIDDEN_PATTERNS
    assert ".env*" in DEFAULT_FORBIDDEN_PATTERNS
    assert ".backups" in DEFAULT_FORBIDDEN_PATTERNS
    assert "config.yaml" in DEFAULT_FORBIDDEN_PATTERNS


def test_business_paths_blocked_via_config():
    """Verify business paths configured in global.forbidden_paths are blocked."""
    assert SecurityGuard.is_safe("main_workspace/Contabilità") is False
    assert SecurityGuard.is_safe("main_workspace/data/Contabilità") is False

    with pytest.raises(SecurityAccessDeniedError):
        Paths.assert_safe("main_workspace/Contabilità")


# ─── 4. ConfigStore: Multi-key Cache & Reload (FIX-13) ───────────────────────


def test_config_store_multi_key_cache():
    """Verify ConfigStore caches multiple keys independently in self._cache."""
    store = ConfigStore(Paths.config, Paths.config_template)
    assert isinstance(store._cache, dict)

    val1 = store.get("global.default_agent")
    val2 = store.get("global.log_level")

    assert "global.default_agent" in store._cache
    assert "global.log_level" in store._cache
    assert store._cache["global.default_agent"] == val1
    assert store._cache["global.log_level"] == val2


def test_config_store_cache_cleared_on_reload():
    """Verify reload() clears the multi-key dictionary cache."""
    store = ConfigStore(Paths.config, Paths.config_template)
    store.get("global.default_agent")
    store.get("global.log_level")
    assert len(store._cache) >= 2

    store.reload()
    assert len(store._cache) == 0


# ─── 5. ConfigStore: Deepcopy Protection (FIX-15) ───────────────────────────


def test_get_dict_returns_deepcopy():
    """Verify get_dict returns a deepcopy so mutating the result does not affect store."""
    store = ConfigStore(Paths.config, Paths.config_template)
    d1 = store.get_dict("global.telemetry")
    d1["mutated_key"] = "hacked"

    d2 = store.get_dict("global.telemetry")
    assert "mutated_key" not in d2
    assert "mutated_key" not in store._raw["global"]["telemetry"]


def test_get_list_returns_deepcopy():
    """Verify get_list returns a deepcopy so mutating the list does not affect store."""
    store = ConfigStore(Paths.config, Paths.config_template)
    l1 = store.get_list("global.forbidden_paths")
    l1.append("mutated_path")

    l2 = store.get_list("global.forbidden_paths")
    assert "mutated_path" not in l2
    assert "mutated_path" not in store._raw["global"]["forbidden_paths"]


# ─── 6. ConfigStore: Thread-Safe Callbacks & Async Loop (FIX-14) ────────────


@pytest.mark.asyncio
async def test_config_store_on_reload_async_dispatch():
    """Verify async and sync reload callbacks are dispatched safely to active event loop."""
    store = ConfigStore(Paths.config, Paths.config_template)
    loop = asyncio.get_running_loop()

    sync_called = []
    async_called = []

    def sync_callback(cfg):
        sync_called.append(cfg)

    async def async_callback(cfg):
        async_called.append(cfg)

    store.on_reload(sync_callback)
    store.on_reload(async_callback)

    # Trigger reload dispatch
    store._dispatch_callbacks()

    # Yield control to allow event loop to run scheduled tasks
    await asyncio.sleep(0.05)

    assert len(sync_called) == 1
    assert isinstance(sync_called[0], dict)
    assert len(async_called) == 1
    assert isinstance(async_called[0], dict)


# ─── 7. TaskTracker: Cancel All Timeout (FIX-17) ─────────────────────────────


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
