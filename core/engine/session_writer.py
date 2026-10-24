"""Session persistence for CecioEngine."""

import os
import json
import time
import asyncio
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Any, Optional
import logging
from core.common import Paths

from core.common.async_io import _get_path_lock

logger = logging.getLogger("cecioclaw.engine.session")


class SessionWriter:
    """Handles writing sessions exclusively to canonical JSONL files."""

    def __init__(
        self,
        agent: str,
        session_id: str,
        base_dir: Optional[Path] = None,
        parent_agent: Optional[str] = None,
        parent_session_id: Optional[str] = None,
    ) -> None:
        """Initialize SessionWriter for a given agent session.

        Args:
            agent: Name of the agent.
            session_id: Unique identifier for the session.
            base_dir: Optional base directory for sessions (defaults to Paths.sessions).
            parent_agent: Optional name of the parent agent in delegate/subtask hierarchies.
            parent_session_id: Optional session identifier of the parent agent.
        """
        self._agent = agent
        self._session_id = session_id
        self._base_dir = Path(base_dir) if base_dir is not None else Paths.sessions
        self._parent_agent = parent_agent
        self._parent_session_id = parent_session_id
        self._async_lock: Optional[asyncio.Lock] = None
        self._sync_lock = threading.Lock()

    @property
    def async_lock(self) -> asyncio.Lock:
        """Lazily initialize asyncio.Lock to avoid event loop binding issues."""
        if self._async_lock is None:
            self._async_lock = asyncio.Lock()
        return self._async_lock

    def append_sync(self, entry: Dict[str, Any]) -> None:
        """Append a session entry synchronously to the JSONL file with retry on Windows file lock."""
        entry_to_write = dict(entry)
        if "timestamp" not in entry_to_write:
            entry_to_write["timestamp"] = datetime.now(timezone.utc).isoformat()

        sess_dir = self._base_dir / self._agent
        sess_dir.mkdir(parents=True, exist_ok=True)
        jsonl_path = sess_dir / f"{self._session_id}.jsonl"

        with self._sync_lock, _get_path_lock(jsonl_path):

            max_retries = 3
            retry_delay = 0.05
            for attempt in range(max_retries):
                try:
                    needs_header = not jsonl_path.exists() or jsonl_path.stat().st_size == 0
                    with open(jsonl_path, "a", encoding="utf-8") as f:
                        if needs_header:
                            header = {
                                "_type": "metadata",
                                "session_id": self._session_id,
                                "agent": self._agent,
                                "created_at": datetime.now(timezone.utc).isoformat(),
                                "parent_agent": self._parent_agent,
                                "parent_session_id": self._parent_session_id,
                            }
                            f.write(json.dumps(header, ensure_ascii=False) + "\n")
                        f.write(json.dumps(entry_to_write, ensure_ascii=False) + "\n")
                        f.flush()
                        try:
                            os.fsync(f.fileno())
                        except (AttributeError, OSError):
                            pass
                    return
                except (PermissionError, OSError) as e:
                    if attempt == max_retries - 1:
                        logger.error(f"Failed to append to session {jsonl_path} after {max_retries} attempts: {e}")
                    else:
                        time.sleep(retry_delay * (2 ** attempt))

    async def append_async(self, entry: Dict[str, Any]) -> None:
        """Append a session entry asynchronously to JSONL protected by asyncio.Lock."""
        async with self.async_lock:
            await asyncio.to_thread(self.append_sync, entry)

    def append(self, entry: Dict[str, Any]) -> Any:
        """Append a session entry to the JSONL file.

        Supports both synchronous invocation and awaiting.

        Args:
            entry: Structured dictionary of the message/event to append.
        """
        self.append_sync(entry)

        class _DoneAwaitable:
            def __await__(self):
                async def _noop():
                    return None
                return _noop().__await__()

        return _DoneAwaitable()
