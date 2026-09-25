"""Asynchronous background task tracker for graceful shutdown and lifecycle control."""

import asyncio
from typing import Set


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
        task.add_done_callback(self._tasks.discard)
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
