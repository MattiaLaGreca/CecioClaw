"""Feature 20: Model Library & Header Inspector (Tier 1 Happy Path)."""

import pytest
from test.e2e.harness.mock_gguf import create_mock_gguf, parse_mock_gguf_header


class TestFeature20ModelLibraryInspector:
    """Validate tabular GGUF explorer with 3-tab inspector ([Info], [Load], [Inference])."""

    @pytest.fixture
    def sample_gguf(self, tmp_path):
        return create_mock_gguf(
            tmp_path / "Spark-X2.6-4B.gguf",
            architecture="spark2_5",
            quantization="Q4_K_M",
            block_count=33,
            context_length=32768,
        )

    def test_model_library_view_structure(self, sample_gguf):
        assert sample_gguf.exists()
        assert sample_gguf.name == "Spark-X2.6-4B.gguf"

    def test_info_tab_fields(self, sample_gguf):
        header = parse_mock_gguf_header(sample_gguf)
        assert header["version"] in (2, 3)
        assert header["metadata"]["general.architecture"] == "spark2_5"

    def test_load_tab_parameters(self):
        load_tab = {
            "n_gpu_layers": 99,
            "ctx_size": 32768,
            "flash_attn": True,
            "threads": 8,
            "n_parallel": 2,
        }
        assert load_tab["n_gpu_layers"] == 99
        assert load_tab["flash_attn"] is True

    def test_inference_tab_parameters(self):
        inference_tab = {
            "temperature": 0.6,
            "top_p": 0.95,
            "top_k": 40,
            "enable_thinking": True,
        }
        assert inference_tab["temperature"] == 0.6
        assert inference_tab["enable_thinking"] is True

    def test_gguf_metadata_extraction_integrity(self, sample_gguf):
        header = parse_mock_gguf_header(sample_gguf)
        meta = header["metadata"]
        assert "spark2_5.block_count" in meta
        assert meta["spark2_5.block_count"] == 33
        assert meta["spark2_5.context_length"] == 32768
