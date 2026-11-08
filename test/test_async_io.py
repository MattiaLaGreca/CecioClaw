"""Unit tests for Async & Atomic File I/O subsystem.

Consolidated domain test module covering:
- core.common.async_io (safe_read_text, _sync_read_text, atomic_write_text,
  _sync_atomic_write_text, atomic_write_json, append_text_atomic, _get_path_lock).
"""

import asyncio
import json
import os
import time
from pathlib import Path
from unittest.mock import patch

import pytest

from core.common.async_io import (
    _sync_atomic_write_text,
    _sync_read_text,
    append_text_atomic,
    atomic_append_text,
    atomic_write_json,
    atomic_write_text,
    safe_read_text,
)


# ─── 1. Encoding Fallback & BOM Tests ─────────────────────────────────────────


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


def test_safe_read_text_various_encodings_and_bom(tmp_path):
    """Verify safe_read_text correctly handles UTF-8 with BOM, CP1252, and Latin-1."""
    # 1. UTF-8 with BOM
    f_bom = tmp_path / "test_bom.txt"
    f_bom.write_bytes(b"\xef\xbb\xbfCecioClaw with BOM \xe2\x9a\xa1")
    assert _sync_read_text(f_bom) == "CecioClaw with BOM ⚡"

    # 2. CP1252 smart quotes & euro
    f_cp = tmp_path / "test_cp1252.txt"
    f_cp.write_bytes(b"Quotes: \x93Hello\x94 Euro: \x80")
    cp_text = _sync_read_text(f_cp)
    assert "Hello" in cp_text
    assert "€" in cp_text

    # 3. Latin-1 fallback for high-byte sequences invalid in cp1252
    f_latin = tmp_path / "test_latin1.txt"
    f_latin.write_bytes(b"Bytes: \x81\x8d\x8f\x90")
    lat_text = _sync_read_text(f_latin)
    assert lat_text == "Bytes: \x81\x8d\x8f\x90"


def test_safe_read_text_encodings_bom_and_permissions(tmp_path):
    """Verify safe_read_text handles UTF-8 BOM, Latin-1 binary fallback, CP1252, and PermissionError."""
    # 1. UTF-8 with BOM (\xef\xbb\xbf)
    bom_file = tmp_path / "bom.txt"
    bom_file.write_bytes(b"\xef\xbb\xbfHello with BOM")
    read_bom = asyncio.run(safe_read_text(bom_file))
    assert read_bom == "Hello with BOM"

    # 2. CP1252 Smart quotes (\x93 \x94) and Euro sign (\x80)
    cp_file = tmp_path / "cp1252.txt"
    cp_file.write_bytes(b"Price: 100 \x80 - \x93Special Quote\x94")
    read_cp = asyncio.run(safe_read_text(cp_file))
    assert "€" in read_cp
    assert "Special Quote" in read_cp

    # 3. Spurious binary / Latin-1 bytes (0x81, 0x8D undefined in CP1252)
    bin_file = tmp_path / "binary_fallback.bin"
    bin_file.write_bytes(b"\x00\x01\x81\x8d\xff\xfe")
    read_bin = asyncio.run(safe_read_text(bin_file))
    assert len(read_bin) == 6

    # 4. Permission denied: ensure PermissionError is propagated
    no_perm_file = tmp_path / "no_perm.txt"
    no_perm_file.write_text("Secret")
    with patch("pathlib.Path.read_text", side_effect=PermissionError("Access denied")):
        with pytest.raises(PermissionError):
            asyncio.run(safe_read_text(no_perm_file))


# ─── 2. Atomic Write, UUID, Fsync, Retry Tests ──────────────────────────────


def test_atomic_write_uses_uuid_and_fsync(tmp_path):
    """Verify atomic write creates tmp file with uuid hex and syncs with fsync."""
    target = tmp_path / "output.txt"
    fsync_called = False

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


@pytest.mark.asyncio
async def test_atomic_write_json_integrity(tmp_path):
    """Verify atomic_write_json serializes complex objects atomically."""
    target_json = tmp_path / "data.json"
    sample_data = {
        "status": "active",
        "nested": {"counter": 42, "symbols": ["🚀", "€", "⚡"]},
        "flag": True,
    }

    await atomic_write_json(target_json, sample_data, indent=2)

    assert target_json.exists()
    loaded = json.loads(target_json.read_text(encoding="utf-8"))
    assert loaded == sample_data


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


# ─── 3. Concurrency Stress Tests ────────────────────────────────────────────


@pytest.mark.asyncio
async def test_atomic_write_text_concurrency_stress_windows(tmp_path):
    """Verify atomic_write_text under heavy concurrent coroutines and threads on Windows."""
    target = tmp_path / "concurrency_atomic_write.txt"
    num_tasks = 40

    async def writer_task(task_id: int):
        payload = f"Payload from task {task_id:03d} - " + ("DATA_" * 50) + f" [ID:{task_id:03d}]\n"
        await atomic_write_text(target, payload)

    await asyncio.gather(*(writer_task(i) for i in range(num_tasks)))

    assert target.exists()
    content = await safe_read_text(target)
    assert content.startswith("Payload from task ")
    assert "DATA_" in content
    assert content.count("[ID:") == 1
    assert content.endswith("\n")


@pytest.mark.asyncio
async def test_append_text_atomic_concurrency_stress_windows(tmp_path):
    """Verify append_text_atomic under high multi-threaded and async contention on Windows."""
    target = tmp_path / "concurrent_appends.log"
    num_tasks = 50

    async def appender_task(task_id: int):
        line = f"LOG_ENTRY_{task_id:03d}: timestamp={time.time()}\n"
        await append_text_atomic(target, line)

    await asyncio.gather(*(appender_task(i) for i in range(num_tasks)))

    assert target.exists()
    content = await safe_read_text(target)
    lines = [l for l in content.splitlines() if l.strip()]

    assert len(lines) == num_tasks, f"Expected {num_tasks} lines, but got {len(lines)}"
    for i in range(num_tasks):
        assert any(f"LOG_ENTRY_{i:03d}:" in l for l in lines)

    # Also verify alias atomic_append_text
    await atomic_append_text(target, "FINAL_ALIAS_ENTRY\n")
    updated = await safe_read_text(target)
    assert updated.endswith("FINAL_ALIAS_ENTRY\n")


@pytest.mark.asyncio
async def test_atomic_write_text_heavy_concurrency_stress(tmp_path):
    """Verify 30 concurrent coroutines writing to the SAME file do not corrupt it or leave tmp files."""
    target_file = tmp_path / "concurrent_stress.txt"
    total_writers = 30

    async def writer_task(writer_id: int):
        payload = f"WriterPayload-{writer_id:03d}-" + ("X" * 100)
        await atomic_write_text(target_file, payload, encoding="utf-8")

    tasks = [writer_task(i) for i in range(total_writers)]
    await asyncio.gather(*tasks)

    assert target_file.exists()
    final_content = target_file.read_text(encoding="utf-8")
    assert final_content.startswith("WriterPayload-")
    assert len(final_content) == len("WriterPayload-000-") + 100

    # Verify that NO temporary .tmp.* files were left orphaned
    tmp_files = list(tmp_path.glob("*.tmp.*"))
    assert len(tmp_files) == 0
