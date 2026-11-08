"""Feature 20: Model Library & Header Inspector (Tier 2 Boundary & Edge Cases)."""

import pytest
from test.e2e.harness.mock_gguf import create_mock_gguf, parse_mock_gguf_header


class TestBoundary20InvalidGGUFHeaders:
    """Validate boundary cases and corrupt metadata in Model Library Inspector."""

    def test_gguf_with_unusual_architecture_name(self, tmp_path):
        f = create_mock_gguf(tmp_path / "custom.gguf", architecture="custom_transformer_v1")
        header = parse_mock_gguf_header(f)
        assert header["metadata"]["general.architecture"] == "custom_transformer_v1"

    def test_gguf_with_zero_block_count(self, tmp_path):
        f = create_mock_gguf(tmp_path / "zero_blocks.gguf", block_count=0)
        header = parse_mock_gguf_header(f)
        assert header["metadata"]["spark2_5.block_count"] == 0

    def test_gguf_with_huge_context_length(self, tmp_path):
        f = create_mock_gguf(tmp_path / "huge_ctx.gguf", context_length=1048576)
        header = parse_mock_gguf_header(f)
        assert header["metadata"]["spark2_5.context_length"] == 1048576

    def test_gguf_with_special_characters_in_filename(self, tmp_path):
        f = create_mock_gguf(tmp_path / "Model #1 [Special-Chars] (Q4_K).gguf")
        assert f.exists()
        header = parse_mock_gguf_header(f)
        assert header["version"] == 3

    def test_gguf_missing_parent_directory_handled(self, tmp_path):
        deep_path = tmp_path / "sub1" / "sub2" / "deep.gguf"
        f = create_mock_gguf(deep_path)
        assert f.exists()
        header = parse_mock_gguf_header(f)
        assert header["version"] == 3
