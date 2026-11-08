"""Feature 26: Production Memory & Blackboard Immutability (Tier 1 Happy Path)."""

import pytest
from core.common.exceptions import SecurityAccessDeniedError
from test.e2e.harness.contract_adapters import SandboxSecurityGuard, ROOT


class TestFeature26MemoryAndBlackboardImmutability:
    """Validate strictly isolating production memory and blackboard from any sandbox access."""

    def test_production_memory_path_blocked_in_sandbox(self, temp_sandbox_fixture):
        ctx = temp_sandbox_fixture["context"]
        prod_mem = ROOT / "agents" / "RiccBot" / "memory.md"
        with pytest.raises(SecurityAccessDeniedError):
            SandboxSecurityGuard.assert_sandbox_safe(prod_mem, ctx)

    def test_production_blackboard_blocked_in_sandbox(self, temp_sandbox_fixture):
        ctx = temp_sandbox_fixture["context"]
        prod_bb = ROOT / "main_workspace" / "_context" / "minimal" / "blackboard.md"
        with pytest.raises(SecurityAccessDeniedError):
            SandboxSecurityGuard.assert_sandbox_safe(prod_bb, ctx)

    def test_sandbox_local_blackboard_accessible(self, temp_sandbox_fixture):
        root = temp_sandbox_fixture["root"]
        bb = temp_sandbox_fixture["blackboard"]
        assert bb.exists()
        assert bb.is_relative_to(root)

    def test_sandbox_sessions_do_not_touch_production_sessions(self, temp_sandbox_fixture):
        ctx = temp_sandbox_fixture["context"]
        prod_sessions = ROOT / "sessions"
        with pytest.raises(SecurityAccessDeniedError):
            SandboxSecurityGuard.assert_sandbox_safe(prod_sessions / "session_alpha.jsonl", ctx)

    def test_agent_instructions_immutability(self, temp_sandbox_fixture):
        ctx = temp_sandbox_fixture["context"]
        instructions = ROOT / "agents" / "RiccBot" / "instructions.md"
        with pytest.raises(SecurityAccessDeniedError):
            SandboxSecurityGuard.assert_sandbox_safe(instructions, ctx)
