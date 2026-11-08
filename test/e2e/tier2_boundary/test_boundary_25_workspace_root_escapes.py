"""Feature 25: Context Path Decoupling (Tier 2 Boundary & Edge Cases)."""

import pytest
from core.common.exceptions import SecurityAccessDeniedError
from test.e2e.harness.contract_adapters import (
    ToolExecutionContext,
    SandboxSecurityGuard,
    ROOT,
)


class TestBoundary25WorkspaceRootEscapes:
    """Validate boundary cases and root escape prevention in Context Path Decoupling."""

    def test_missing_workspace_dir_in_sandbox_context_raises_error(self):
        ctx = ToolExecutionContext(is_sandbox=True, workspace_dir=None)
        with pytest.raises(SecurityAccessDeniedError, match="missing workspace_dir"):
            SandboxSecurityGuard.assert_sandbox_safe("file.txt", ctx)

    def test_empty_relative_path_resolves_to_workspace_dir(self, temp_sandbox_fixture):
        ctx = temp_sandbox_fixture["context"]
        p = SandboxSecurityGuard.assert_sandbox_safe(".", ctx)
        assert p == ctx.workspace_dir.resolve()

    def test_slash_prefixed_path_interpreted_as_absolute(self, temp_sandbox_fixture):
        ctx = temp_sandbox_fixture["context"]
        with pytest.raises(SecurityAccessDeniedError):
            SandboxSecurityGuard.assert_sandbox_safe("/etc/hosts", ctx)

    def test_backslashes_normalized_on_windows(self, temp_sandbox_fixture):
        ctx = temp_sandbox_fixture["context"]
        p = SandboxSecurityGuard.assert_sandbox_safe("dir\\sub\\file.txt", ctx)
        assert p.is_relative_to(ctx.workspace_dir.resolve())

    def test_non_sandbox_context_retains_production_bounds(self):
        ctx = ToolExecutionContext(is_sandbox=False)
        with pytest.raises(SecurityAccessDeniedError):
            SandboxSecurityGuard.assert_sandbox_safe("../../../outside_project.txt", ctx)
