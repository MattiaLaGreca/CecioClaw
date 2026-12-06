"""Tests for Phase 2: public Plugin SDK and strict decoupling of tools/ extra plugins."""

import ast
from pathlib import Path

import pytest

from core.common.exceptions import SecurityAccessDeniedError
from core.common.paths import Paths
from core.dispatcher import (
    BaseTool,
    PluginSecurityError,
    ToolExecutionContext,
    ToolResult,
    assert_sandbox_safe,
    get_agent_allowed_dirs,
    normalize_tool_arguments,
)


def _iter_plugin_python_files():
    tools_root = Paths.root / "tools"
    if not tools_root.exists():
        return
    for py_file in tools_root.rglob("*.py"):
        if any(part in ("tests", "__pycache__", ".venv", ".git") for part in py_file.parts):
            continue
        yield py_file


def test_tools_plugins_only_depend_on_public_dispatcher_sdk():
    """Verify no extra plugin module under tools/ imports internal core.* modules outside core.dispatcher."""
    violations = []
    for py_file in _iter_plugin_python_files():
        tree = ast.parse(py_file.read_text(encoding="utf-8-sig"), filename=str(py_file))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.startswith("core.") and not alias.name.startswith("core.dispatcher"):
                        violations.append(f"{py_file}: import {alias.name}")
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                if mod == "core" or (mod.startswith("core.") and not mod.startswith("core.dispatcher")):
                    violations.append(f"{py_file}: from {mod} import ...")
    assert violations == [], f"Internal core.* dependencies found in tools/: {violations}"


def test_public_plugin_sdk_exports():
    """Verify core.dispatcher exposes public SDK contracts without coupling to external plugins."""
    assert PluginSecurityError is SecurityAccessDeniedError
    assert callable(assert_sandbox_safe)
    assert callable(get_agent_allowed_dirs)
    assert callable(normalize_tool_arguments)
    assert ToolExecutionContext is not None
    assert BaseTool is not None
    assert ToolResult is not None


@pytest.mark.asyncio
async def test_dummy_plugin_uses_public_sdk_for_sandbox_boundary(tmp_path):
    """Verify an in-memory BaseTool plugin enforces sandbox boundaries via the public SDK."""

    class DummySandboxPlugin(BaseTool):
        name = "dummy_plugin"
        description = "In-memory plugin testing public SDK sandbox enforcement."
        parameters = {
            "type": "object",
            "properties": {"filename": {"type": "string"}},
            "required": ["filename"],
        }

        async def execute(self, args, **kwargs):
            ctx = kwargs.get("execution_context")
            target = assert_sandbox_safe(args["filename"], execution_context=ctx)
            return ToolResult(success=True, output=str(target))

    sbx_dir = (tmp_path / "sandboxes" / "sb_sdk_test" / "workspace").resolve()
    sbx_dir.mkdir(parents=True)

    tool = DummySandboxPlugin()
    ctx = ToolExecutionContext(is_sandbox=True, sandbox_id="sb_sdk_test", workspace_dir=sbx_dir)
    res = await tool.execute({"filename": "notes.txt"}, execution_context=ctx)
    assert res.success is True
    assert Path(res.output) == sbx_dir / "notes.txt"

    # Path traversal outside sandbox raises PluginSecurityError (SecurityAccessDeniedError)
    with pytest.raises(PluginSecurityError):
        await tool.execute({"filename": "../../secret.txt"}, execution_context=ctx)

    # Missing workspace_dir raises PluginSecurityError
    bad_ctx = ToolExecutionContext(is_sandbox=True, sandbox_id="sb_bad", workspace_dir=None)
    with pytest.raises(PluginSecurityError):
        await tool.execute({"filename": "notes.txt"}, execution_context=bad_ctx)
