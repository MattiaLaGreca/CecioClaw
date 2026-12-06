"""Synchronous and asynchronous atomic file I/O operations for CecioClaw."""

import asyncio
import json
import logging
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, Optional

logger = logging.getLogger("cecioclaw.common.file_io")


def sync_read_text(path: Path, encoding: str = "utf-8-sig") -> str:
    """Synchronously read text from a file with automatic encoding fallback."""
    file_path = Path(path)
    try:
        return file_path.read_text(encoding=encoding)
    except UnicodeDecodeError as err:
        logger.warning(
            "Failed decoding %s with %s (%s). Attempting fallback to cp1252.",
            file_path,
            encoding,
            err,
        )
        try:
            return file_path.read_text(encoding="cp1252")
        except UnicodeDecodeError:
            logger.warning(
                "Failed decoding %s with cp1252. Attempting fallback to latin-1.",
                file_path,
            )
            return file_path.read_text(encoding="latin-1")


async def safe_read_text(path: Path, encoding: str = "utf-8-sig") -> str:
    """Read text from a file asynchronously without blocking the event loop.

    Args:
        path: Path to the file.
        encoding: File encoding, defaults to utf-8-sig.

    Returns:
        The content of the file as string.
    """
    return await asyncio.to_thread(sync_read_text, Path(path), encoding)


_path_locks: Dict[Path, threading.RLock] = {}
_path_locks_lock = threading.Lock()


def get_path_lock(path: Path) -> threading.RLock:
    """Return a re-entrant per-path lock keyed by resolved path."""
    resolved = Path(path).resolve()
    with _path_locks_lock:
        if resolved not in _path_locks:
            _path_locks[resolved] = threading.RLock()
        return _path_locks[resolved]


def sync_atomic_write_text(path: Path, content: str, encoding: str = "utf-8") -> None:
    """Synchronously write text to a temporary file and atomically replace target."""
    target_path = Path(path)
    target_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target_path.with_name(f"{target_path.name}.tmp.{uuid.uuid4().hex}")
    with get_path_lock(target_path):
        try:
            with open(tmp_path, "w", encoding=encoding) as f:
                f.write(content)
                f.flush()
                os.fsync(f.fileno())

            last_error: Optional[Exception] = None
            for attempt in range(3):
                try:
                    os.replace(tmp_path, target_path)
                    last_error = None
                    break
                except (PermissionError, OSError) as err:
                    last_error = err
                    if attempt < 2:
                        time.sleep(0.05)

            if last_error is not None:
                raise last_error
        finally:
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass


async def atomic_write_text(path: Path, content: str, encoding: str = "utf-8") -> None:
    """Write text to a file atomically via temporary file and replace in to_thread.

    Args:
        path: Destination file path.
        content: Text content to write.
        encoding: File encoding, defaults to utf-8.
    """
    await asyncio.to_thread(sync_atomic_write_text, Path(path), content, encoding)


def sync_append_text_atomic(path: Path, content: str, encoding: str = "utf-8") -> None:
    """Synchronously append text to a target file protected by path lock with retries."""
    target_path = Path(path)
    target_path.parent.mkdir(parents=True, exist_ok=True)
    with get_path_lock(target_path):
        last_error: Optional[Exception] = None
        for attempt in range(5):
            try:
                with open(target_path, "a", encoding=encoding) as f:
                    f.write(content)
                    f.flush()
                    try:
                        os.fsync(f.fileno())
                    except OSError:
                        pass
                last_error = None
                break
            except (PermissionError, OSError) as err:
                last_error = err
                time.sleep(0.02 * (2 ** attempt))

        if last_error is not None:
            raise last_error


async def append_text_atomic(path: Path, content: str, encoding: str = "utf-8") -> None:
    """Append text to a file atomically without blocking the event loop.

    Args:
        path: Destination file path.
        content: Text content to append.
        encoding: File encoding, defaults to utf-8.
    """
    await asyncio.to_thread(sync_append_text_atomic, Path(path), content, encoding)


atomic_append_text = append_text_atomic


def sync_atomic_write_json(path: Path, data: Any, indent: int = 2) -> None:
    """Synchronously serialize data to JSON and atomically write to file."""
    content = json.dumps(data, indent=indent, ensure_ascii=False)
    sync_atomic_write_text(path, content, "utf-8")


async def atomic_write_json(path: Path, data: Any, indent: int = 2) -> None:
    """Serialize and write data to a JSON file atomically in to_thread.

    Args:
        path: Destination file path.
        data: Python object to serialize.
        indent: JSON indentation spaces.
    """
    await asyncio.to_thread(sync_atomic_write_json, Path(path), data, indent)
