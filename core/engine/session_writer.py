"""Session persistence for CecioEngine."""

import json
from pathlib import Path
from typing import Dict, Any, Optional
import logging
from core.common import Paths

logger = logging.getLogger("cecioclaw.engine.session")

class SessionWriter:
    """Handles writing sessions to JSONL and Markdown files."""

    ROLE_MAP = {
        "user": "[USER]",
        "ai": "[AI]",
        "tool": "[TOOL]",
        "user_tool": "[DIRECT TOOL]",
        "system": "[SYSTEM]",
    }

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

    def append(self, entry: Dict[str, Any]) -> None:
        """Append a session entry to both JSONL and Markdown files.

        Args:
            entry: Structured dictionary of the message/event to append.
        """
        try:
            sess_dir = self._base_dir / self._agent
            sess_dir.mkdir(parents=True, exist_ok=True)

            jsonl_path = sess_dir / f"{self._session_id}.jsonl"
            md_path = sess_dir / f"{self._session_id}.md"

            with open(jsonl_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")

            role_label = self.ROLE_MAP.get(entry.get("role"), "[LOG]")
            content = str(entry.get("content", ""))

            with open(md_path, "a", encoding="utf-8") as f:
                f.write(f"\n{role_label} {content}...\n")

        except Exception as e:
            logger.error(f"Failed to append to session: {e}")