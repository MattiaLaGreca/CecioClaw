"""Feature 25: Context Path Decoupling (Tier 1 Happy Path)."""

import pytest
from pathlib import Path
from test.e2e.harness.contract_adapters import (
    ToolExecutionContext,
    SandboxSecurityGuard,
    ROOT,
)


class TestFeature25ContextPathDecoupling:
    """Validate ToolExecutionContext carries workspace_dir and resolves relative paths safely."""

    def test_context_carries_workspace_dir(self, tmp_path):
        ws = tmp_path / "custom_ws"
        ctx = ToolExecutionContext(is_sandbox=True, workspace_dir=ws)
        assert ctx.workspace_dir == ws
        assert ctx.is_sandbox is True

    def test_context_carries_sandbox_id_and_flag(self):
        ctx = ToolExecutionContext(is_sandbox=True, sandbox_id="sb_123", agent_id="TalpaBot")
        assert ctx.is_sandbox is True
        assert ctx.sandbox_id == "sb_123"
        assert ctx.agent_id == "TalpaBot"

    def test_resolve_relative_path_using_context(self, temp_sandbox_fixture):
        ctx = temp_sandbox_fixture["context"]
        p = SandboxSecurityGuard.assert_sandbox_safe("accounting/ledger.csv", ctx)
        assert p == (ctx.workspace_dir / "accounting" / "ledger.csv").resolve()

    def test_resolve_without_context_defaults_to_production(self):
        ctx = ToolExecutionContext(is_sandbox=False)
        p = SandboxSecurityGuard.assert_sandbox_safe("data/notes.txt", ctx)
        assert p == (ROOT / "main_workspace" / "data" / "notes.txt").resolve()

    def test_nested_subdirectory_resolution_in_workspace(self, temp_sandbox_fixture):
        ctx = temp_sandbox_fixture["context"]
        sub = "level1/level2/level3/file.json"
        p = SandboxSecurityGuard.assert_sandbox_safe(sub, ctx)
        assert p.is_relative_to(ctx.workspace_dir.resolve())
