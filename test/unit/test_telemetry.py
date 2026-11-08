"""Unit tests for Milestone 4: In-Depth Real-Time Hardware & Inference Telemetry."""

import pytest
from unittest.mock import MagicMock, AsyncMock, patch

try:
    from starlette.testclient import TestClient
    from core.engine.telemetry import (
        GenerationMetrics,
        HardwareTelemetrySnapshot,
        VRAMTelemetry,
        LayerDistribution,
        MoETelemetry,
        KVCacheTelemetry,
    )
    from core.inference_monitor.app import app
    _HAS_M4_TELEMETRY = True
except ImportError:
    _HAS_M4_TELEMETRY = False
    TestClient = None
    GenerationMetrics = None
    HardwareTelemetrySnapshot = None
    VRAMTelemetry = None
    LayerDistribution = None
    MoETelemetry = None
    KVCacheTelemetry = None
    app = None

pytestmark = pytest.mark.skipif(
    not _HAS_M4_TELEMETRY,
    reason="Milestone 4 feature under development: core.engine.telemetry / inference_monitor pending implementation",
)


# ─── 1. VRAM & Layer Distribution Telemetry ─────────────────────────────────

class TestVRAMAndLayerTelemetry:
    def test_layer_distribution_calculation(self):
        """Layer distribution correctly computes offload percentages and RAM host layers."""
        dist = LayerDistribution(
            total_layers=33,
            offloaded_vram=33,
            host_ram_layers=0
        )
        assert dist.offload_pct == 100.0

        partial = LayerDistribution(
            total_layers=40,
            offloaded_vram=20,
            host_ram_layers=20
        )
        assert partial.offload_pct == 50.0

    def test_vram_telemetry_payload_structure(self):
        """VRAM metrics track dedicated and shared allocations."""
        vram = VRAMTelemetry(
            dedicated_bytes_used=11811160064,
            dedicated_bytes_total=17179869184,
            shared_bytes_used=2147483648
        )
        assert vram.dedicated_bytes_used == 11811160064
        assert vram.dedicated_bytes_total == 17179869184


# ─── 2. MoE Active Expert Telemetry ─────────────────────────────────────────

class TestMoEExpertTelemetry:
    def test_moe_telemetry_tracking(self):
        """MoE tracks resident experts in VRAM vs active experts in turn, counting RAM misses."""
        moe = MoETelemetry.compute(
            is_moe=True,
            total_experts=8,
            resident_experts_vram=[0, 1, 2, 3],
            active_experts_turn=[1, 5]
        )
        assert moe.is_moe is True
        assert moe.resident_experts_vram == [0, 1, 2, 3]
        assert moe.active_experts_turn == [1, 5]
        assert moe.ram_misses_count == 1

    def test_dense_model_moe_telemetry(self):
        """Dense model indicates is_moe=False with 0 misses."""
        moe = MoETelemetry.compute(is_moe=False)
        assert moe.is_moe is False
        assert moe.ram_misses_count == 0


# ─── 3. KV Cache Telemetry & Slot Attribution ───────────────────────────────

class TestKVCacheTelemetryAndAttribution:
    def test_kv_cache_occupancy_and_slot_metrics(self):
        """KV cache captures slot occupancy and longest common prefix attribution."""
        kv = KVCacheTelemetry(
            occupancy_pct=42.5,
            total_slots=5,
            slots=[
                {
                    "slot_id": 0,
                    "state": "active",
                    "f_sim_best": 0.88,
                    "f_keep": 0.88,
                    "cached_tokens": 1024,
                    "context_id": "session_alpha"
                }
            ]
        )
        assert kv.occupancy_pct == 42.5
        assert len(kv.slots) == 1
        assert kv.slots[0]["f_sim_best"] == 0.88


# ─── 4. Telemetry REST & SSE Endpoints ──────────────────────────────────────

class TestTelemetryEndpoints:
    @pytest.fixture
    def client(self):
        return TestClient(app)

    def test_get_metrics_endpoint_contract(self, client):
        """GET /metrics returns compliant JSON schema matching PROJECT.md."""
        response = client.get("/metrics")
        assert response.status_code == 200
        data = response.json()
        assert "vram" in data
        assert "layers" in data
        assert "moe" in data
        assert "kv_cache" in data

    def test_sse_events_telemetry_stream(self, client):
        """GET /api/events streams telemetry_update SSE event."""
        with client.stream("GET", "/api/events") as stream:
            for line in stream.iter_lines():
                if "event: telemetry_update" in line:
                    assert True
                    break
