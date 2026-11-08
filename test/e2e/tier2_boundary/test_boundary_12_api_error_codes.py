"""Feature 12: Port 8055 FastAPI Server (Tier 2 Boundary & Edge Cases)."""

import pytest


class TestBoundary12APIErrorCodes:
    """Validate HTTP error codes, 404s, and method handling on port 8055."""

    def test_nonexistent_endpoint_returns_404(self, web_station_client):
        resp = web_station_client.get("/api/nonexistent_route_12345")
        assert resp.status_code == 404

    def test_method_not_allowed_on_get_only_routes(self, web_station_client):
        resp = web_station_client.post("/health", json={"data": "test"})
        assert resp.status_code == 405

    def test_method_not_allowed_on_metrics(self, web_station_client):
        resp = web_station_client.delete("/metrics")
        assert resp.status_code == 405

    def test_invalid_run_id_returns_404(self, web_station_client):
        resp = web_station_client.get("/api/runs/nonexistent_run_id_xyz")
        assert resp.status_code == 404
        assert resp.json().get("detail") == "Run not found"

    def test_malformed_limit_query_param(self, web_station_client):
        resp = web_station_client.get("/api/runs?limit=invalid_not_an_int")
        assert resp.status_code == 422  # Unprocessable Entity
