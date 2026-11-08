"""Tier 3: Interaction between Agent Cloning, Sandbox Workspace, and Default-Deny."""

import pytest
from core.common.exceptions import SecurityAccessDeniedError
from test.e2e.harness.contract_adapters import (
    ToolExecutionContext,
    SandboxSecurityGuard,
    ROOT,
)


class TestInteractionCloningAndDefaultDeny:
    """Validate interaction between Cloned Agent profile and Default-Deny boundary."""

    def test_cloned_agent_execution_strictly_confined_to_cloned_workspace(self, tmp_path):
        sb_id = "sb_cloned_agent_01"
        ws = tmp_path / "sandboxes" / sb_id / "workspace"
        ws.mkdir(parents=True, exist_ok=True)

        ctx = ToolExecutionContext(
            is_sandbox=True,
            sandbox_id=sb_id,
            workspace_dir=ws,
            agent_id="ClonedRiccBot",
        )

        # Allowed within cloned workspace
        valid_file = SandboxSecurityGuard.assert_sandbox_safe("ledger.csv", ctx)
        assert valid_file.parent == ws

        # Rejects escape to production agent directory
        with pytest.raises(SecurityAccessDeniedError):
            SandboxSecurityGuard.assert_sandbox_safe(ROOT / "agents" / "RiccBot", ctx)

    def test_cloned_agent_cannot_access_source_agent_instructions(self, tmp_path):
        sb_id = "sb_cloned_agent_02"
        ws = tmp_path / "sandboxes" / sb_id / "workspace"
        ws.mkdir(parents=True, exist_ok=True)

        ctx = ToolExecutionContext(
            is_sandbox=True,
            sandbox_id=sb_id,
            workspace_dir=ws,
            agent_id="ClonedTalpaBot",
        )

        with pytest.raises(SecurityAccessDeniedError):
            SandboxSecurityGuard.assert_sandbox_safe(ROOT / "agents" / "TalpaBot" / "instructions.md", ctx)
