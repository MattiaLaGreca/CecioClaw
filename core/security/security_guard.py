"""SecurityGuard module for CecioClaw.

Provides SecurityGuard, DEFAULT_FORBIDDEN_PATTERNS, and security utilities
for sandboxed path resolution and access validation.
"""

from core.common.path_resolver import (
    ROOT,
    DEFAULT_FORBIDDEN_PATTERNS,
    SecurityGuard,
    SecurityEscalationRequired,
    _is_subpath,
    _get_configured_forbidden_paths,
    _get_agent_allowed_dirs,
)
from core.security.context import ToolExecutionContext

__all__ = [
    "ROOT",
    "DEFAULT_FORBIDDEN_PATTERNS",
    "SecurityGuard",
    "SecurityEscalationRequired",
    "ToolExecutionContext",
    "_is_subpath",
    "_get_configured_forbidden_paths",
    "_get_agent_allowed_dirs",
]
