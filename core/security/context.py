"""core/security/context.py
Tool execution context for sandboxing and security boundary enforcement.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Union


@dataclass
class ToolExecutionContext:
    """Carries execution metadata and sandbox boundaries for tool execution."""

    is_sandbox: bool = False
    sandbox_id: Optional[str] = None
    workspace_dir: Optional[Path] = None
    agent_id: Optional[str] = None
    client_id: Optional[str] = None

    def __post_init__(self) -> None:
        """Normalize workspace_dir to a resolved Path object if provided."""
        if self.workspace_dir is not None and not isinstance(self.workspace_dir, Path):
            self.workspace_dir = Path(self.workspace_dir).resolve()
        elif isinstance(self.workspace_dir, Path):
            self.workspace_dir = self.workspace_dir.resolve()
