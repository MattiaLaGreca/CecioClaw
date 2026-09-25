"""Asynchronous non-blocking file I/O operations for CecioClaw."""

import os
import json
import asyncio
from pathlib import Path
from typing import Any


def _sync_read_text(path: Path, encoding: str) -> str:
    """Synchronously read text from a file."""
    return Path(path).read_text(encoding=encoding)


async def safe_read_text(path: Path, encoding: str = "utf-8") -> str:
    """Read text from a file asynchronously without blocking the event loop.

    Args:
        path: Path to the file.
        encoding: File encoding, defaults to utf-8.

    Returns:
        The content of the file as string.
    """
    return await asyncio.to_thread(_sync_read_text, Path(path), encoding)


def _sync_atomic_write_text(path: Path, content: str, encoding: str) -> None:
    """Synchronously write text to a temporary file and atomically replace target."""
    target_path = Path(path)
    target_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target_path.with_name(f"{target_path.name}.tmp.{os.getpid()}")
    try:
        tmp_path.write_text(content, encoding=encoding)
        os.replace(tmp_path, target_path)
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
    await asyncio.to_thread(_sync_atomic_write_text, Path(path), content, encoding)


def _sync_atomic_write_json(path: Path, data: Any, indent: int) -> None:
    """Synchronously serialize data to JSON and atomically write to file."""
    content = json.dumps(data, indent=indent, ensure_ascii=False)
    _sync_atomic_write_text(path, content, "utf-8")


async def atomic_write_json(path: Path, data: Any, indent: int = 2) -> None:
    """Serialize and write data to a JSON file atomically in to_thread.

    Args:
        path: Destination file path.
        data: Python object to serialize.
        indent: JSON indentation spaces.
    """
    await asyncio.to_thread(_sync_atomic_write_json, Path(path), data, indent)
