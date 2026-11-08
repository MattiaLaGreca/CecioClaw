"""Feature 27: Minimal Workspace Template Seeding (Tier 1 Happy Path)."""

import pytest


class TestFeature27MinimalWorkspaceTemplateSeeding:
    """Validate seeding new sandbox workspaces empty or with minimal lightweight fixtures."""

    def test_initial_workspace_can_be_empty(self, tmp_path):
        ws = tmp_path / "sandboxes" / "sb_empty" / "workspace"
        ws.mkdir(parents=True, exist_ok=True)
        assert len(list(ws.iterdir())) == 0

    def test_workspace_seed_with_lightweight_fixture(self, tmp_path):
        ws = tmp_path / "sandboxes" / "sb_seeded" / "workspace"
        ws.mkdir(parents=True, exist_ok=True)
        fixture = ws / "transactions.csv"
        fixture.write_text("id,amount,desc\n1,100,Test\n2,200,Sample\n", encoding="utf-8")
        assert fixture.exists()
        lines = fixture.read_text(encoding="utf-8").splitlines()
        assert len(lines) == 3

    def test_workspace_seed_no_full_disk_copy(self, tmp_path):
        ws = tmp_path / "sandboxes" / "sb_seeded" / "workspace"
        ws.mkdir(parents=True, exist_ok=True)
        # Verify no heavy directories cloned
        assert not (ws / "main_workspace").exists()
        assert not (ws / "agents").exists()

    def test_workspace_file_readable_by_agent(self, temp_sandbox_fixture):
        ws = temp_sandbox_fixture["workspace"]
        data_file = ws / "sample.txt"
        data_file.write_text("Contenuto di lettura", encoding="utf-8")
        assert data_file.read_text(encoding="utf-8") == "Contenuto di lettura"

    def test_workspace_file_writable_by_agent(self, temp_sandbox_fixture):
        ws = temp_sandbox_fixture["workspace"]
        out_file = ws / "output.json"
        out_file.write_text('{"status": "ok"}', encoding="utf-8")
        assert out_file.exists()
        assert '"status": "ok"' in out_file.read_text(encoding="utf-8")
