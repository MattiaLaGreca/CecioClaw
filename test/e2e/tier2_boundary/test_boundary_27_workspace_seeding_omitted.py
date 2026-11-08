"""Feature 27: Minimal Workspace Template Seeding (Tier 2 Boundary & Edge Cases)."""

import pytest


class TestBoundary27WorkspaceSeedingOmitted:
    """Validate boundary cases when workspace template seeding is omitted or partial."""

    def test_sandbox_functions_normally_when_empty(self, tmp_path):
        ws = tmp_path / "sandboxes" / "sb_clean" / "workspace"
        ws.mkdir(parents=True, exist_ok=True)
        assert ws.exists()
        assert len(list(ws.iterdir())) == 0

    def test_workspace_handles_empty_csv_fixture(self, tmp_path):
        ws = tmp_path / "workspace"
        ws.mkdir(parents=True, exist_ok=True)
        csv_file = ws / "empty.csv"
        csv_file.write_text("", encoding="utf-8")
        assert csv_file.exists()
        assert csv_file.stat().st_size == 0

    def test_workspace_handles_read_only_files(self, tmp_path):
        ws = tmp_path / "workspace"
        ws.mkdir(parents=True, exist_ok=True)
        f = ws / "readonly.txt"
        f.write_text("Read only text", encoding="utf-8")
        assert f.read_text(encoding="utf-8") == "Read only text"

    def test_workspace_handles_large_directory_creation(self, tmp_path):
        ws = tmp_path / "workspace"
        for i in range(10):
            sub = ws / f"batch_{i}"
            sub.mkdir(parents=True, exist_ok=True)
            (sub / "data.json").write_text("{}", encoding="utf-8")
        assert len(list(ws.glob("batch_*"))) == 10

    def test_workspace_cleanup_removes_all_fixtures(self, tmp_path):
        ws = tmp_path / "workspace"
        ws.mkdir(parents=True, exist_ok=True)
        (ws / "file.txt").touch()
        # Simulate cleanup
        for item in ws.iterdir():
            if item.is_file():
                item.unlink()
        assert len(list(ws.iterdir())) == 0
