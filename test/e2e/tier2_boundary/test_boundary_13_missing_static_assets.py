"""Feature 13: Zero-npm SPA Dark Theme (Tier 2 Boundary & Edge Cases)."""

import pytest


class TestBoundary13MissingStaticAssets:
    """Validate boundary cases and missing static file handling."""

    def test_missing_css_file_returns_404(self, web_station_client):
        resp = web_station_client.get("/web/nonexistent_styles.css")
        assert resp.status_code == 404

    def test_missing_font_file_returns_404(self, web_station_client):
        resp = web_station_client.get("/web/fonts/missing_font.woff2")
        assert resp.status_code == 404

    def test_path_traversal_in_static_files_blocked(self, web_station_client):
        resp = web_station_client.get("/web/../../config.yaml")
        # Starlette StaticFiles rejects parent directory escapes
        assert resp.status_code in (404, 400)

    def test_trailing_slash_handling(self, web_station_client):
        resp = web_station_client.get("/web/")
        assert resp.status_code in (404, 403, 200)

    def test_non_existent_asset_extension(self, web_station_client):
        resp = web_station_client.get("/web/file.unknown_ext")
        assert resp.status_code == 404
