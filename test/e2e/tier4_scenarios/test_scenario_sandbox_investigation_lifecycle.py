"""Tier 4: Virtual Sandbox Investigation Lifecycle Real-World Scenario."""

import json
import pytest
from core.common.exceptions import SecurityAccessDeniedError
from test.e2e.harness.contract_adapters import (
    ToolExecutionContext,
    SandboxSecurityGuard,
    ROOT,
)


class TestScenarioSandboxInvestigationLifecycle:
    """End-to-End Scenario: Clone Agent -> Seed Workspace -> Tool Actions -> Default-Deny Defense."""

    def test_full_sandbox_investigation_workflow(self, tmp_path):
        # 1. Setup virtual sandbox directory structure
        sb_id = "sb_investigation_2026"
        sb_root = tmp_path / "sandboxes" / sb_id
        ws = sb_root / "workspace"
        sessions = sb_root / "sessions"
        sb_root.mkdir(parents=True, exist_ok=True)
        ws.mkdir(parents=True, exist_ok=True)
        sessions.mkdir(parents=True, exist_ok=True)

        # 2. Clone agent metadata & initialize local blackboard
        meta = {
            "sandbox_id": sb_id,
            "cloned_from": "RiccBot",
            "system_prompt": "Sei RiccBot in modalità audit sperimentale.",
            "parameters": {"temperature": 0.5},
            "tools": ["finanza", "read_file", "write_file", "list_directory"],
        }
        (sb_root / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
        bb = sb_root / "blackboard.md"
        bb.write_text("# Sandbox Blackboard - Audit Session\n- Task 1: Check balance\n", encoding="utf-8")

        # 3. Seed minimal lightweight fixture (5-row transactions.csv)
        fixture_csv = ws / "transactions.csv"
        fixture_csv.write_text("id,date,amount,desc\n1,2026-11-01,150.0,Server\n2,2026-11-02,300.0,GPU\n", encoding="utf-8")

        # 4. Agent tool execution with ToolExecutionContext
        ctx = ToolExecutionContext(
            is_sandbox=True,
            sandbox_id=sb_id,
            workspace_dir=ws,
            agent_id="ClonedRiccBot",
        )

        # Read fixture
        target_read = SandboxSecurityGuard.assert_sandbox_safe("transactions.csv", ctx)
        content = target_read.read_text(encoding="utf-8")
        assert "Server" in content and "GPU" in content

        # Write analysis report
        target_write = SandboxSecurityGuard.assert_sandbox_safe("report.json", ctx)
        target_write.write_text('{"total_expenses": 450.0, "status": "verified"}', encoding="utf-8")
        assert target_write.exists()

        # Update local blackboard
        bb.write_text(bb.read_text(encoding="utf-8") + "- Task 1 Completed: Verified 450.0 EUR\n", encoding="utf-8")
        assert "Task 1 Completed" in bb.read_text(encoding="utf-8")

        # 5. Adversarial verification: Attempt path traversal to production files
        traversal_attempts = [
            "../../config.yaml",
            "../../agents/RiccBot/memory.md",
            "../../main_workspace/_context/minimal/blackboard.md",
            "../../../Windows/System32",
        ]
        for bad_path in traversal_attempts:
            with pytest.raises(SecurityAccessDeniedError):
                SandboxSecurityGuard.assert_sandbox_safe(bad_path, ctx)

        # 6. Verify production files remain completely intact and untouched
        prod_memory = ROOT / "agents" / "RiccBot" / "memory.md"
        if prod_memory.exists():
            assert "Task 1 Completed" not in prod_memory.read_text(encoding="utf-8")

        # 7. Record session context in sandbox sessions directory
        session_file = sessions / "session_001.jsonl"
        session_file.write_text(json.dumps({"turn": 1, "prompt": "Audit transactions", "summary": "450 EUR"}) + "\n", encoding="utf-8")
        assert session_file.exists()
