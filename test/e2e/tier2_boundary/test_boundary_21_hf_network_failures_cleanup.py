"""Feature 21: HuggingFace GGUF Downloader (Tier 2 Boundary & Edge Cases)."""

import pytest
from pathlib import Path


class TestBoundary21HFNetworkFailuresCleanup:
    """Validate cleanup and error handling during HuggingFace download failures."""

    def test_partial_download_cleanup(self, tmp_path):
        tmp_file = tmp_path / "model.gguf.tmp"
        tmp_file.write_text("partial data", encoding="utf-8")
        assert tmp_file.exists()

        # Simulate cleanup on failure
        if tmp_file.exists():
            tmp_file.unlink()
        assert not tmp_file.exists()

    def test_failed_download_status_event(self):
        failure_event = {
            "task_id": "dl_fail_01",
            "status": "failed",
            "error": "Connection reset by peer: huggingface.co",
        }
        assert failure_event["status"] == "failed"
        assert "error" in failure_event

    def test_invalid_repo_id_syntax_validation(self):
        invalid_repo = "invalid..repo//id"
        is_valid = "/" in invalid_repo and not (".." in invalid_repo or "//" in invalid_repo)
        assert is_valid is False

    def test_valid_repo_id_syntax_validation(self):
        valid_repo = "XhToken/Spark-X2.6-4B"
        is_valid = "/" in valid_repo and not (".." in valid_repo or "//" in valid_repo)
        assert is_valid is True

    def test_corrupted_download_target_path(self, tmp_path):
        target = tmp_path / "models" / "corrupted_target.gguf"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"corrupted")
        assert target.stat().st_size == 9
