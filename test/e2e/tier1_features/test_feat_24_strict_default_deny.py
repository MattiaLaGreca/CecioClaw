"""Feature 24: Strict Default-Deny Boundary (Tier 1 Happy Path)."""

import pytest
from core.common.exceptions import SecurityAccessDeniedError
from test.e2e.harness.contract_adapters import SandboxSecurityGuard, ROOT


class TestFeature24StrictDefaultDenyBoundary:
    """Validate rejecting by default ANY file access outside sandboxes/<sandbox_id>/workspace/."""

    def test_default_deny_allows_access_inside_workspace(self, temp_sandbox_fixture):
        ctx = temp_sandbox_fixture["context"]
        resolved = SandboxSecurityGuard.assert_sandbox_safe("data.csv", ctx)
        assert resolved == (ctx.workspace_dir / "data.csv").resolve()

    def test_default_deny_blocks_parent_directory_traversal(self, temp_sandbox_fixture):
        ctx = temp_sandbox_fixture["context"]
        with pytest.raises(SecurityAccessDeniedError, match="outside sandbox workspace"):
            SandboxSecurityGuard.assert_sandbox_safe("../meta.json", ctx)

    def test_default_deny_blocks_absolute_system_paths(self, temp_sandbox_fixture):
        ctx = temp_sandbox_fixture["context"]
        with pytest.raises(SecurityAccessDeniedError):
            SandboxSecurityGuard.assert_sandbox_safe(ROOT / "config.yaml", ctx)

    def test_default_deny_blocks_production_main_workspace_access(self, temp_sandbox_fixture):
        ctx = temp_sandbox_fixture["context"]
        with pytest.raises(SecurityAccessDeniedError):
            SandboxSecurityGuard.assert_sandbox_safe(ROOT / "main_workspace" / "data", ctx)

    def test_default_deny_raises_security_access_denied_error(self, temp_sandbox_fixture):
        ctx = temp_sandbox_fixture["context"]
        with pytest.raises(SecurityAccessDeniedError):
            SandboxSecurityGuard.assert_sandbox_safe("../../../etc/passwd", ctx)
