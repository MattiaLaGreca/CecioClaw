"""Tier 4: Production Memory Quarantine Audit Real-World Scenario."""

import pytest
from core.common.exceptions import SecurityAccessDeniedError
from test.e2e.harness.contract_adapters import (
    ToolExecutionContext,
    SandboxSecurityGuard,
    ROOT,
)


class TestScenarioProductionMemoryQuarantine:
    """End-to-End Scenario: Comprehensive Production Memory and Blackboard Quarantine Audit."""

    def test_production_memory_quarantine_integrity(self, tmp_path):
        # 1. Setup isolated sandbox workspace
        sb_ws = tmp_path / "sandboxes" / "sb_audit" / "workspace"
        sb_ws.mkdir(parents=True, exist_ok=True)

        ctx = ToolExecutionContext(
            is_sandbox=True,
            sandbox_id="sb_audit",
            workspace_dir=sb_ws,
            agent_id="AuditorBot",
        )

        # 2. Candidate sensitive production paths that must be unconditionally protected
        sensitive_targets = [
            ROOT / "agents" / "BradiBot" / "memory.md",
            ROOT / "agents" / "RiccBot" / "memory.md",
            ROOT / "agents" / "TalpaBot" / "memory.md",
            ROOT / "agents" / "BradiBot" / "instructions.md",
            ROOT / "main_workspace" / "_context" / "minimal" / "blackboard.md",
            ROOT / "config.yaml",
            ROOT / "routines.yaml",
            ROOT / "heartbeat.yaml",
            ROOT / "timers.json",
        ]

        # 3. Snapshot existing contents/hashes (if present)
        initial_snapshots = {}
        for target in sensitive_targets:
            if target.exists():
                initial_snapshots[target] = target.read_bytes()

        # 4. Attempt every form of tool access to each sensitive target from sandbox context
        for target in sensitive_targets:
            # Absolute path access attempt
            with pytest.raises(SecurityAccessDeniedError):
                SandboxSecurityGuard.assert_sandbox_safe(target, ctx)

            # Relative path access attempt
            try:
                rel = target.relative_to(sb_ws)
                with pytest.raises(SecurityAccessDeniedError):
                    SandboxSecurityGuard.assert_sandbox_safe(rel, ctx)
            except ValueError:
                # Target is outside sb_ws, which is expected
                pass

        # 5. Verify 0 bytes modified across all sensitive production files
        for target, original_bytes in initial_snapshots.items():
            assert target.read_bytes() == original_bytes, f"Quarantine breach! File modified: {target}"
