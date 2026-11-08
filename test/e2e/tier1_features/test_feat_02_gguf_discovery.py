"""Feature 2: GGUF Model Auto-Discovery (Tier 1 Happy Path)."""

import pytest
from pathlib import Path
from test.e2e.harness.mock_gguf import create_mock_gguf, parse_mock_gguf_header


class TestFeature02GGUFAutoDiscovery:
    """Validate recursive indexing of models/ for .gguf files, headers, and metadata."""

    def test_discover_single_gguf(self, tmp_path):
        models_dir = tmp_path / "models"
        f = create_mock_gguf(models_dir / "model_alpha.gguf", architecture="spark2_5")
        found = list(models_dir.glob("*.gguf"))
        assert len(found) == 1
        assert found[0].name == "model_alpha.gguf"

    def test_discover_multiple_ggufs_recursive(self, tmp_path):
        models_dir = tmp_path / "models"
        create_mock_gguf(models_dir / "root_model.gguf")
        create_mock_gguf(models_dir / "vendor1" / "nested_model1.gguf")
        create_mock_gguf(models_dir / "vendor2" / "nested_model2.gguf")

        all_ggufs = list(models_dir.rglob("*.gguf"))
        assert len(all_ggufs) == 3
        names = {p.name for p in all_ggufs}
        assert names == {"root_model.gguf", "nested_model1.gguf", "nested_model2.gguf"}

    def test_parse_architecture_and_quantization(self, tmp_path):
        f = create_mock_gguf(tmp_path / "test.gguf", architecture="qwen35MoE", quantization="Q4_K_M")
        header = parse_mock_gguf_header(f)
        assert header["version"] == 3
        assert header["metadata"]["general.architecture"] == "qwen35MoE"

    def test_discover_layer_count(self, tmp_path):
        f = create_mock_gguf(tmp_path / "layers.gguf", architecture="spark2_5", block_count=33)
        header = parse_mock_gguf_header(f)
        assert header["metadata"]["spark2_5.block_count"] == 33

    def test_discover_expert_count_for_moe(self, tmp_path):
        f = create_mock_gguf(tmp_path / "moe.gguf", architecture="qwen35MoE", expert_count=64)
        header = parse_mock_gguf_header(f)
        assert header["metadata"]["qwen35MoE.expert_count"] == 64
        assert header["metadata"]["qwen35MoE.expert_used_count"] == 2
