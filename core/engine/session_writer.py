"""Session persistence for CecioEngine."""

import json
from pathlib import Path
from typing import Dict, Any


class SessionWriter:
    """Handles writing sessions to JSONL and Markdown files."""

    ROLE_MAP = {
        "user": "[USER]",
        "ai": "[AI]",
        "tool": "[TOOL]",
        "user_tool": "[DIRECT TOOL]",
        "system": "[SYSTEM]",
    }

    def __init__(self, agent: str, session_id: str):
        self._agent = agent
        self._session_id = session_id

    def append(self, entry: Dict[str, Any]) -> None:
        """Append a session entry to both JSONL and Markdown files."""
        try:
            sess_dir = Path("sessions") / self._agent
            sess_dir.mkdir(parents=True, exist_ok=True)

            jsonl_path = sess_dir / f"{self._session_id}.jsonl"
            md_path = sess_dir / f"{self._session_id}.md"

            with open(jsonl_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")

            role_label = self.ROLE_MAP.get(entry.get("role"), "[LOG]")
            content = str(entry.get("content", ""))[:150]

            with open(md_path, "a", encoding="utf-8") as f:
                f.write(f"\n{role_label} {content}...\n")

        except Exception as e:
            import logging
            logger = logging.getLogger("cecioclaw.engine.session")
            logger.error(f"Failed to append to session: {e}")