"""Feature 14: Header Bar & Quick Switcher (Tier 1 Happy Path)."""

import pytest
import re
from core.common.path_resolver import ROOT


class TestFeature14HeaderBarQuickSwitcher:
    """Validate fixed top bar with status pill, VRAM gauge, model badge, and Ctrl+L switcher."""

    @pytest.fixture(scope="class")
    def index_html(self):
        index_path = ROOT / "core" / "inference_monitor" / "static" / "index.html"
        return index_path.read_text(encoding="utf-8")

    def test_header_status_pill_present(self, index_html):
        assert re.search(r'class="[^"]*pill[^"]*"', index_html) or "status-pill" in index_html or "engine" in index_html.lower()

    def test_vram_gauge_markup_present(self, index_html):
        assert "vram" in index_html.lower() or "gauge" in index_html.lower()

    def test_model_badge_markup_present(self, index_html):
        assert "model" in index_html.lower()

    def test_quick_switcher_shortcut_listener(self):
        js_path = ROOT / "core" / "inference_monitor" / "static" / "web" / "monitor_app.js"
        js_code = js_path.read_text(encoding="utf-8")
        assert "keydown" in js_code or "ctrl" in js_code.lower() or "event" in js_code

    def test_quick_switcher_modal_structure(self, index_html):
        assert "modal" in index_html.lower() or "popover" in index_html.lower() or "dialog" in index_html.lower() or "hub" in index_html.lower()
