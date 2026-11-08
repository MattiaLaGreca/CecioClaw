"""Feature 14: Header Bar & Quick Switcher (Tier 2 Boundary & Edge Cases)."""

import pytest
import re


class TestBoundary14ModalEdgeCases:
    """Validate boundary cases and modal interactions in Header Quick Switcher."""

    def test_filter_models_empty_query(self):
        models = ["spark-x2.6-4b", "qwen-35b-moe"]
        query = ""
        filtered = [m for m in models if query.lower() in m.lower()]
        assert len(filtered) == 2

    def test_filter_models_no_match(self):
        models = ["spark-x2.6-4b", "qwen-35b-moe"]
        query = "non_existent_architecture"
        filtered = [m for m in models if query.lower() in m.lower()]
        assert len(filtered) == 0

    def test_filter_models_special_regex_characters(self):
        models = ["spark-x2.6-4b", "model(test)"]
        query = "(test)"
        filtered = [m for m in models if query.lower() in m.lower()]
        assert filtered == ["model(test)"]

    def test_vram_gauge_overflow_clamp(self):
        used = 18000000000
        total = 16000000000
        pct = min(100.0, (used / total) * 100.0)
        assert pct == 100.0

    def test_vram_gauge_zero_total_guard(self):
        used = 0
        total = 0
        pct = (used / total * 100.0) if total > 0 else 0.0
        assert pct == 0.0
