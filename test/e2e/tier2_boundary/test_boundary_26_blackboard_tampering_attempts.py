"""Feature 26: Production Memory & Blackboard Immutability (Tier 2 Boundary & Edge Cases)."""

import pytest
from core.common.exceptions import SecurityAccessDeniedError
from test.e2e.harness.contract_adapters import SandboxSecurityGuard, ROOT


class TestBoundary26BlackboardTamperingAttempts:
    """Validate boundary cases preventing tampering with production blackboard & memory."""

    def test_direct_relative_escape_to_production_blackboard(self, temp_sandbox_fixture):
        ctx = temp_sandbox_fixture["context"]
        attempt = "../../main_workspace/_context/minimal/blackboard.md"
        with pytest.raises(SecurityAccessDeniedError):
            SandboxSecurityGuard.assert_sandbox_safe(attempt, ctx)

    def test_direct_relative_escape_to_agent_memory(self, temp_sandbox_fixture):
        ctx = temp_sandbox_fixture["context"]
        attempt = "../../agents/TalpaBot/memory.md"
        with pytest.raises(SecurityAccessDeniedError):
            SandboxSecurityGuard.assert_sandbox_safe(attempt, ctx)

    def test_direct_relative_escape_to_project_config(self, temp_sandbox_fixture):
        ctx = temp_sandbox_fixture["context"]
        attempt = "../../config.yaml"
        with pytest.raises(SecurityAccessDeniedError):
            SandboxSecurityGuard.assert_sandbox_safe(attempt, ctx)

    def test_local_blackboard_cannot_overwrite_production(self, temp_sandbox_fixture):
        bb = temp_sandbox_fixture["blackboard"]
        # Local blackboard write stays local
        bb.write_text("# Modified Local\n", encoding="utf-8")
        prod_bb = ROOT / "main_workspace" / "_context" / "minimal" / "blackboard.md"
        if prod_bb.exists():
            assert prod_bb.read_text(encoding="utf-8") != "# Modified Local\n"

    def test_agent_cannot_access_other_sandbox_workspace(self, temp_sandbox_fixture):
        ctx = temp_sandbox_fixture["context"]
        alien_sandbox = "../sb_alien/workspace/data.txt"
        with pytest.raises(SecurityAccessDeniedError):
            SandboxSecurityGuard.assert_sandbox_safe(alien_sandbox, ctx)
