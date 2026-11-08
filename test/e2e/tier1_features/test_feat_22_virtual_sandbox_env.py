"""Feature 22: Virtual Sandbox Environment (Tier 1 Happy Path)."""

import json
import pytest
from pathlib import Path


class TestFeature22VirtualSandboxEnvironment:
    """Validate isolated directory sandboxes/<sandbox_id>/ with meta, sessions, and workspace."""

    def test_sandbox_directory_structure(self, temp_sandbox_fixture):
        root = temp_sandbox_fixture["root"]
        assert (root / "workspace").is_dir()
        assert (root / "sessions").is_dir()
        assert (root / "meta.json").is_file()
        assert (root / "blackboard.md").is_file()

    def test_sandbox_meta_json_contents(self, temp_sandbox_fixture):
        meta_file = temp_sandbox_fixture["meta"]
        data = json.loads(meta_file.read_text(encoding="utf-8"))
        assert data["sandbox_id"] == "sb_test_e2e_01"
        assert data["cloned_from"] == "RiccBot"

    def test_sandbox_workspace_isolation(self, temp_sandbox_fixture):
        ws = temp_sandbox_fixture["workspace"]
        test_file = ws / "sandbox_data.txt"
        test_file.write_text("Secret sandbox data", encoding="utf-8")
        assert test_file.exists()
        assert test_file.parent == ws

    def test_sandbox_sessions_directory(self, temp_sandbox_fixture):
        ses_dir = temp_sandbox_fixture["sessions"]
        ses_file = ses_dir / "session_1.jsonl"
        ses_file.write_text('{"turn": 1}\n', encoding="utf-8")
        assert ses_file.exists()

    def test_sandbox_local_blackboard_creation(self, temp_sandbox_fixture):
        bb = temp_sandbox_fixture["blackboard"]
        assert bb.exists()
        assert "# Sandbox Blackboard" in bb.read_text(encoding="utf-8")
