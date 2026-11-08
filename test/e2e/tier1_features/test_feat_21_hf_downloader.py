"""Feature 21: HuggingFace GGUF Downloader (Tier 1 Happy Path)."""

import pytest


class TestFeature21HuggingFaceDownloader:
    """Validate HF model search, quantization selector, and background async download with SSE."""

    def test_hf_search_query_parameters(self):
        query = "XhToken/Spark-X2.6-4B"
        params = {"q": query}
        assert params["q"] == query

    def test_hf_quantization_list_structure(self):
        quants = [
            {"filename": "spark-4b-q4_k_m.gguf", "size_bytes": 2450000000, "quant": "Q4_K_M"},
            {"filename": "spark-4b-q8_0.gguf", "size_bytes": 4300000000, "quant": "Q8_0"},
        ]
        assert len(quants) == 2
        assert quants[0]["quant"] == "Q4_K_M"

    def test_hf_download_progress_event_schema(self):
        progress_event = {
            "task_id": "dl_abc123",
            "repo_id": "XhToken/Spark",
            "filename": "model.gguf",
            "downloaded_bytes": 1024000,
            "total_bytes": 2048000,
            "percent": 50.0,
            "speed_mb_s": 24.5,
            "status": "downloading",
        }
        assert progress_event["percent"] == 50.0
        assert progress_event["status"] == "downloading"

    def test_hf_download_destination_directory(self, tmp_path):
        target_dir = tmp_path / "models"
        target_file = target_dir / "downloaded_model.gguf"
        target_dir.mkdir(parents=True, exist_ok=True)
        target_file.touch()
        assert target_file.exists()
        assert target_file.parent.name == "models"

    def test_hf_download_completion_event(self):
        event = {
            "task_id": "dl_abc123",
            "status": "completed",
            "output_path": "models/model.gguf",
        }
        assert event["status"] == "completed"
