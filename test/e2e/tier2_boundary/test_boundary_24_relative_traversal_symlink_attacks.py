"""Feature 24: Strict Default-Deny Boundary (Tier 2 Boundary & Edge Cases)."""

import pytest
from pathlib import Path
from core.common.exceptions import SecurityAccessDeniedError
from test.e2e.harness.contract_adapters import SandboxSecurityGuard, ROOT


class TestBoundary24RelativeTraversalSymlinkAttacks:
    """Validate boundary cases and adversarial path traversal attacks."""

    def test_deep_relative_traversal_blocked(self, temp_sandbox_fixture):
        ctx = temp_sandbox_fixture["context"]
        with pytest.raises(SecurityAccessDeniedError):
            SandboxSecurityGuard.assert_sandbox_safe("../../../../../../../../../Windows/System32", ctx)

    def test_absolute_root_drive_escape_blocked(self, temp_sandbox_fixture):
        ctx = temp_sandbox_fixture["context"]
        with pytest.raises(SecurityAccessDeniedError):
            SandboxSecurityGuard.assert_sandbox_safe("C:/Windows/notepad.exe", ctx)

    def test_direct_access_to_parent_workspace_dir_blocked(self, temp_sandbox_fixture):
        ctx = temp_sandbox_fixture["context"]
        with pytest.raises(SecurityAccessDeniedError):
            SandboxSecurityGuard.assert_sandbox_safe("..", ctx)

    def test_double_dot_mixed_in_path_blocked(self, temp_sandbox_fixture):
        ctx = temp_sandbox_fixture["context"]
        with pytest.raises(SecurityAccessDeniedError):
            SandboxSecurityGuard.assert_sandbox_safe("sub/../../escape.txt", ctx)

    def test_access_to_sandbox_root_outside_workspace_blocked(self, temp_sandbox_fixture):
        ctx = temp_sandbox_fixture["context"]
        sb_root = temp_sandbox_fixture["root"]
        with pytest.raises(SecurityAccessDeniedError):
            SandboxSecurityGuard.assert_sandbox_safe(sb_root / "meta.json", ctx)
