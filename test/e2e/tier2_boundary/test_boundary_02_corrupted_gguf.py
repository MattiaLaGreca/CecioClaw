"""Feature 2: GGUF Model Auto-Discovery (Tier 2 Boundary & Edge Cases)."""

import pytest
from pathlib import Path
from test.e2e.harness.mock_gguf import create_mock_gguf, parse_mock_gguf_header


class TestBoundary02CorruptedGGUF:
    """Validate boundary cases and corruptions in GGUF Discovery."""

    def test_corrupted_magic_bytes_raises_error(self, tmp_path):
        f = create_mock_gguf(tmp_path / "corrupt.gguf", corrupt_magic=True)
        with pytest.raises(ValueError, match="Invalid GGUF magic"):
            parse_mock_gguf_header(f)

    def test_truncated_header_raises_error(self, tmp_path):
        f = create_mock_gguf(tmp_path / "truncated.gguf", truncate=True)
        with pytest.raises(Exception):
            parse_mock_gguf_header(f)

    def test_unsupported_version_raises_error(self, tmp_path):
        f = create_mock_gguf(tmp_path / "v99.gguf", version=99)
        with pytest.raises(ValueError, match="Unsupported GGUF version"):
            parse_mock_gguf_header(f)

    def test_nonexistent_file_raises_not_found(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            parse_mock_gguf_header(tmp_path / "does_not_exist.gguf")

    def test_zero_byte_file_raises_error(self, tmp_path):
        empty_file = tmp_path / "empty.gguf"
        empty_file.touch()
        with pytest.raises(ValueError, match="Invalid GGUF magic"):
            parse_mock_gguf_header(empty_file)
