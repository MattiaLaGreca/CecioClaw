"""Tier 3: Interaction between Web Station Backend and Telemetry Subsystem."""

import pytest


class TestInteractionTelemetryAndWebStation:
    """Validate interaction between Port 8055 Web Station and Hardware/Inference Telemetry."""

    def test_metrics_api_hardware_and_engine_correlation(self, web_station_client):
        resp = web_station_client.get("/metrics")
        assert resp.status_code == 200
        data = resp.json()

        # Correlate live status with hardware and slots
        assert "live" in data
        assert "hardware" in data
        assert "engine" in data
        assert "slots_summary" in data

    def test_slots_api_consistency_with_metrics(self, web_station_client):
        metrics_resp = web_station_client.get("/metrics")
        slots_resp = web_station_client.get("/api/slots")

        assert metrics_resp.status_code == 200
        assert slots_resp.status_code == 200

        metrics_slots = metrics_resp.json().get("slots", [])
        api_slots = slots_resp.json().get("slots", [])
        assert len(metrics_slots) == len(api_slots)

    def test_cecioclaw_status_link(self, web_station_client):
        resp = web_station_client.get("/api/cecioclaw/status")
        assert resp.status_code == 200
        data = resp.json()
        assert isinstance(data, dict)
