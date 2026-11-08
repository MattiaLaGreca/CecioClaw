"""Tier 3: Interaction between Virtual Sandbox, Default-Deny Boundary, and File Tools."""

import pytest
from core.common.exceptions import SecurityAccessDeniedError
from test.e2e.harness.contract_adapters import SandboxSecurityGuard, ROOT


class TestInteractionSandboxAndFileTools:
    """Validate interaction between Virtual Sandbox, Default-Deny, and Agent Tool Execution."""

    def test_sandbox_tools_allowed_in_workspace(self, temp_sandbox_fixture):
        ctx = temp_sandbox_fixture["context"]
        ws = temp_sandbox_fixture["workspace"]

        # Tool write
        target_write = SandboxSecurityGuard.assert_sandbox_safe("output.json", ctx)
        target_write.write_text('{"turn": 1, "result": "computed"}', encoding="utf-8")
        assert target_write.exists()

        # Tool read
        target_read = SandboxSecurityGuard.assert_sandbox_safe("output.json", ctx)
        content = target_read.read_text(encoding="utf-8")
        assert '"computed"' in content

    def test_sandbox_tool_blocked_from_reading_production_memory(self, temp_sandbox_fixture):
        ctx = temp_sandbox_fixture["context"]
        prod_memory = ROOT / "agents" / "RiccBot" / "memory.md"
        with pytest.raises(SecurityAccessDeniedError):
            SandboxSecurityGuard.assert_sandbox_safe(prod_memory, ctx)

    def test_sandbox_tool_blocked_from_writing_to_production_blackboard(self, temp_sandbox_fixture):
        ctx = temp_sandbox_fixture["context"]
        prod_blackboard = ROOT / "main_workspace" / "_context" / "minimal" / "blackboard.md"
        with pytest.raises(SecurityAccessDeniedError):
            SandboxSecurityGuard.assert_sandbox_safe(prod_blackboard, ctx)
