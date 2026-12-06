"""Public Plugin SDK for standalone CecioClaw external tools (`tools/`).

External plugins must import CecioClaw contracts exclusively from `core.dispatcher`
(which re-exports this SDK) instead of reaching into internal `core.*` modules.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, List, Optional, Union

from core.common.exceptions import SecurityAccessDeniedError
from core.security.context import ToolExecutionContext

from .base_tool import BaseTool, ToolResult
from .tool_arguments import (
    determine_tool_parameter_key,
    normalize_tool_arguments,
    register_tool_primary_param,
)

PluginSecurityError = SecurityAccessDeniedError


def assert_sandbox_safe(target_path: Union[str, Path], execution_context: Any) -> Path:
    """Validate that `target_path` stays inside the sandbox workspace when running sandboxed."""
    from core.security.security_guard import SecurityGuard

    return SecurityGuard.assert_sandbox_safe(target_path, execution_context)


def get_agent_allowed_dirs(
    agent_name: str,
    execution_context: Optional[Any] = None,
) -> List[Path]:
    """Resolve allowed workspace/shared directories for an agent or active sandbox context."""
    if execution_context is not None and getattr(execution_context, "is_sandbox", False):
        ws_dir = getattr(execution_context, "workspace_dir", None)
        if not ws_dir:
            raise PluginSecurityError("Access denied: Sandbox context missing workspace_dir")
        return [Path(ws_dir).resolve()]

    from core.security.security_guard import _get_agent_allowed_dirs

    return _get_agent_allowed_dirs(agent_name)


__all__ = [
    "BaseTool",
    "ToolResult",
    "ToolExecutionContext",
    "PluginSecurityError",
    "assert_sandbox_safe",
    "get_agent_allowed_dirs",
    "normalize_tool_arguments",
    "determine_tool_parameter_key",
    "register_tool_primary_param",
]
