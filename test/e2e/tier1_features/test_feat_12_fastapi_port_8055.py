"""Feature 12: Port 8055 FastAPI Server (Tier 1 Happy Path)."""

import pytest


class TestFeature12FastAPIServerPort8055:
    """Validate hosting Web Station backend on port 8055 with REST APIs and SSE streaming."""

    def test_server_health_endpoint(self, web_station_client):
        resp = web_station_client.get("/health")
        assert resp.status_code == 200
        data = resp.json()
        assert data.get("status") == "ok"
        assert "app" in data

    def test_server_metrics_endpoint(self, web_station_client):
        resp = web_station_client.get("/metrics")
        assert resp.status_code == 200
        data = resp.json()
        assert "live" in data
        assert "hardware" in data
        assert "engine" in data

    def test_server_slots_endpoint(self, web_station_client):
        resp = web_station_client.get("/api/slots")
        assert resp.status_code == 200
        data = resp.json()
        assert "num_slots" in data
        assert "slots" in data
        assert isinstance(data["slots"], list)

    def test_server_cecioclaw_status_endpoint(self, web_station_client):
        resp = web_station_client.get("/api/cecioclaw/status")
        assert resp.status_code == 200
        data = resp.json()
        assert isinstance(data, dict)

    def test_server_cors_headers(self, web_station_client):
        resp = web_station_client.options(
            "/metrics",
            headers={"Origin": "http://127.0.0.1:8055", "Access-Control-Request-Method": "GET"},
        )
        assert resp.status_code in (200, 204)
        assert resp.headers.get("access-control-allow-origin") in ("*", "http://127.0.0.1:8055")

