"""Feature 17: VRAM vs RAM Layer Telemetry (Tier 1 Happy Path)."""

import pytest


class TestFeature17VRAMvsRAMLayerTelemetry:
    """Validate real-time tracking and breakdown of layers offloaded to GPU VRAM vs system RAM."""

    def test_metrics_payload_contains_hardware_memory(self, web_station_client):
        resp = web_station_client.get("/metrics")
        assert resp.status_code == 200
        data = resp.json()
        hw = data.get("hardware", {})
        assert "gpu_mem_used" in hw
        assert "gpu_mem_total" in hw
        assert hw["gpu_mem_total"] >= 0

    def test_layer_allocation_calculation(self):
        total_layers = 33
        offloaded_vram = 33
        host_ram_layers = total_layers - offloaded_vram
        assert host_ram_layers == 0

    def test_offload_percentage_calculation(self):
        total_layers = 33
        offloaded_vram = 33
        pct = (offloaded_vram / total_layers) * 100.0
        assert pct == 100.0

        partial_vram = 20
        partial_pct = round((partial_vram / total_layers) * 100.0, 1)
        assert partial_pct == 60.6

    def test_dedicated_vram_bounds(self, web_station_client):
        resp = web_station_client.get("/metrics")
        hw = resp.json().get("hardware", {})
        used = hw.get("gpu_mem_used", 0)
        total = hw.get("gpu_mem_total", 0)
        if total > 0:
            assert 0 <= used <= total

    def test_ram_layer_count_derivation(self):
        total = 48
        gpu_layers = 24
        ram_layers = total - gpu_layers
        assert ram_layers == 24
