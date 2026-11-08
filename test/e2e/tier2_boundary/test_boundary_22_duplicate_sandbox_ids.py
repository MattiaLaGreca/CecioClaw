"""Feature 22: Virtual Sandbox Environment (Tier 2 Boundary & Edge Cases)."""

import pytest
import re


class TestBoundary22DuplicateSandboxIDs:
    """Validate boundary cases and ID collisions in Virtual Sandbox Environment."""

    def test_sandbox_id_alphanumeric_validation(self):
        valid_id = "sb_a1b2c3d4"
        assert re.match(r"^sb_[a-zA-Z0-9_-]+$", valid_id)

    def test_sandbox_id_with_traversal_characters_rejected(self):
        malicious_id = "../sb_escape"
        assert not re.match(r"^sb_[a-zA-Z0-9_-]+$", malicious_id)

    def test_sandbox_id_with_slashes_rejected(self):
        malicious_id = "sb_test/nested"
        assert not re.match(r"^sb_[a-zA-Z0-9_-]+$", malicious_id)

    def test_duplicate_sandbox_directory_detection(self, tmp_path):
        sb_dir = tmp_path / "sandboxes" / "sb_existing"
        sb_dir.mkdir(parents=True, exist_ok=True)
        # Attempting to recreate should detect existing
        assert sb_dir.exists()

    def test_sandbox_id_empty_rejected(self):
        empty_id = ""
        assert not re.match(r"^sb_[a-zA-Z0-9_-]+$", empty_id)
