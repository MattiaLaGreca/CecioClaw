"""Cross-platform operating system utilities for CecioClaw.

Provides graceful signal handling for POSIX and Windows, and filesystem
case-sensitivity detection.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import os
import signal
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable, Optional, Union

logger = logging.getLogger("cecioclaw.common.os_helper")


def setup_graceful_shutdown(
    loop: asyncio.AbstractEventLoop,
    shutdown_callback: Callable[[], Any],
) -> bool:
    """Set up graceful shutdown signal handlers for the event loop.

    On POSIX platforms (Linux, macOS), registers handlers for SIGTERM and SIGINT
    using loop.add_signal_handler.
    On Windows (win32), skips registration safely without raising NotImplementedError
    or AttributeError, relying on standard KeyboardInterrupt or console control events.

    Args:
        loop: The running asyncio event loop.
        shutdown_callback: Synchronous or asynchronous callable to invoke on shutdown.

    Returns:
        True if signal handlers were successfully registered (POSIX),
        False if on Windows or if registration was not supported.
    """
    if sys.platform == "win32":
        logger.debug("Windows platform detected: loop.add_signal_handler skipped safely.")
        return False

    def _signal_handler(sig_name: str) -> None:
        logger.info("Received termination signal %s, initiating graceful shutdown...", sig_name)
        try:
            if inspect.iscoroutinefunction(shutdown_callback):
                loop.create_task(shutdown_callback())
            else:
                res = shutdown_callback()
                if inspect.iscoroutine(res):
                    loop.create_task(res)
        except Exception as exc:
            logger.error("Error executing shutdown callback for %s: %s", sig_name, exc)

    registered = False
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, lambda s=sig.name: _signal_handler(s))
            registered = True
        except (NotImplementedError, AttributeError, RuntimeError) as e:
            logger.debug("Could not register handler for signal %s: %s", sig, e)

    return registered


def is_filesystem_case_sensitive(path: Optional[Union[str, Path]] = None) -> bool:
    """Check if the filesystem at the given path is case-sensitive.

    Args:
        path: Path or directory to test. Defaults to current working directory.

    Returns:
        True if the filesystem is case-sensitive, False otherwise.
    """
    target_dir = Path(path).resolve() if path else Path.cwd().resolve()
    if target_dir.is_file():
        target_dir = target_dir.parent

    try:
        with tempfile.NamedTemporaryFile(dir=str(target_dir), prefix=".cecio_case_test_") as tmp:
            test_path = Path(tmp.name)
            flipped_name = ""
            flipped = False
            for ch in test_path.name:
                if not flipped and ch.isalpha():
                    flipped_name += ch.lower() if ch.isupper() else ch.upper()
                    flipped = True
                else:
                    flipped_name += ch
            flipped_path = test_path.parent / flipped_name
            return not flipped_path.exists()
    except Exception:
        return sys.platform != "win32" and sys.platform != "darwin"
