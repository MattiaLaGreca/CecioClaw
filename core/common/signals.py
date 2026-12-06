"""Cross-platform signal handling utilities for graceful daemon shutdown."""

from __future__ import annotations

import asyncio
import inspect
import logging
import signal
import sys
from typing import Any, Callable

logger = logging.getLogger("cecioclaw.common.signals")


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
