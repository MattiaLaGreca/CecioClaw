"""Feature 13: Zero-npm SPA Dark Theme (Tier 1 Happy Path)."""

import pytest
from core.common.path_resolver import ROOT
from test.e2e.harness.dom_validator import DOMValidator


class TestFeature13ZeroNpmSPADarkTheme:
    """Validate dark single-page application built with pure HTML5/CSS3/vanilla ES modules."""

    def test_root_index_html_served(self, web_station_client):
        resp = web_station_client.get("/")
        assert resp.status_code == 200
        assert "text/html" in resp.headers.get("content-type", "")
        assert "<!DOCTYPE html>" in resp.text or "<html" in resp.text

    def test_tokens_css_contains_dark_palette(self, web_station_client):
        resp = web_station_client.get("/web/tokens.css")
        assert resp.status_code == 200
        text = resp.text
        # Check dark tokens
        assert "--st-bg:" in text or "#0b0f19" in text
        assert "--st-accent:" in text or "#38bdf8" in text

    def test_components_css_served(self, web_station_client):
        resp = web_station_client.get("/web/components.css")
        assert resp.status_code == 200
        assert len(resp.text) > 100

    def test_monitor_app_js_served(self, web_station_client):
        resp = web_station_client.get("/web/monitor_app.js")
        assert resp.status_code == 200
        assert "function" in resp.text or "const" in resp.text or "let" in resp.text

    def test_static_assets_complete_on_disk(self):
        static_dir = ROOT / "core" / "inference_monitor" / "static"
        status = DOMValidator.validate_static_assets(static_dir)
        for asset, exists in status.items():
            assert exists is True, f"Asset missing: {asset}"
