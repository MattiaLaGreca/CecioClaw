"""Session persistence for CecioEngine."""

import json
import asyncio
from pathlib import Path
from typing import Dict, Any, Optional
import logging
from core.common import Paths

logger = logging.getLogger("cecioclaw.engine.session")


class SessionWriter:
    """Handles writing sessions exclusively to canonical JSONL files."""

    def __init__(self, agent: str, session_id: str, base_dir: Optional[Path] = None) -> None:
        """Initialize SessionWriter for a given agent session.

        Args:
            agent: Name of the agent.
            session_id: Unique identifier for the session.
            base_dir: Optional base directory for sessions (defaults to Paths.sessions).
        """
        self._agent = agent
        self._session_id = session_id
        self._base_dir = Path(base_dir) if base_dir is not None else Paths.sessions

    def append_sync(self, entry: Dict[str, Any]) -> None:
        """Append a session entry synchronously to the JSONL file."""
        try:
            sess_dir = self._base_dir / self._agent
            sess_dir.mkdir(parents=True, exist_ok=True)
            jsonl_path = sess_dir / f"{self._session_id}.jsonl"

            with open(jsonl_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")

        except Exception as e:
            logger.error(f"Failed to append to session: {e}")

    async def append_async(self, entry: Dict[str, Any]) -> None:
        """Append a session entry asynchronously to JSONL without blocking event loop."""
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