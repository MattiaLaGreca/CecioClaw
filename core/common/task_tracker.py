"""Asynchronous background task tracker for graceful shutdown and lifecycle control."""

import asyncio
from logging import getLogger
from typing import Set

logger = getLogger("cecioclaw.common.task_tracker")


class TaskTracker:
    """Tracks background asyncio tasks and ensures clean cancellation and shutdown."""

    def __init__(self) -> None:
        self._tasks: Set[asyncio.Task] = set()

    def track(self, task: asyncio.Task) -> asyncio.Task:
        """Track a background task and automatically discard when done.

        Args:
            task: An asyncio.Task instance.

        Returns:
            The tracked task.
        """
        self._tasks.add(task)

        def _on_done(t: asyncio.Task) -> None:
            self._tasks.discard(t)
            try:
                if not t.cancelled():
                    exc = t.exception()
                    if exc:
                        logger.error("Unhandled exception in background task %r: %s", t.get_name(), exc, exc_info=exc)
            except asyncio.CancelledError:
                pass
            except Exception as e:
                logger.error("Error inspecting background task %r completion: %s", t.get_name(), e)

        task.add_done_callback(_on_done)
        return task

    @property
    def active_tasks(self) -> Set[asyncio.Task]:
        """Return a copy of currently tracked active tasks."""
        return set(self._tasks)

    async def cancel_all(self, timeout: float = 2.0) -> None:
        """Cancel all tracked tasks and wait for them to terminate within timeout.

        Args:
            timeout: Maximum seconds to wait for cancellation to finish.
        """
        if not self._tasks:
            return

        tasks_to_cancel = [t for t in list(self._tasks) if not t.done()]
        for task in tasks_to_cancel:
            task.cancel()

        if tasks_to_cancel:
            try:
                await asyncio.wait_for(
                    asyncio.gather(*tasks_to_cancel, return_exceptions=True),
                    timeout=timeout
                )
            except (asyncio.TimeoutError, Exception):
                pass

        self._tasks.clear()
