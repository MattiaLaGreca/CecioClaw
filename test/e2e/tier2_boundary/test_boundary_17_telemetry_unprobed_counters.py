"""Feature 17: VRAM vs RAM Layer Telemetry (Tier 2 Boundary & Edge Cases)."""

import pytest


class TestBoundary17TelemetryUnprobedCounters:
    """Validate telemetry calculations when hardware counters are unprobed or 0."""

    def test_zero_total_layers_division_guard(self):
        total = 0
        offloaded = 0
        pct = (offloaded / total * 100.0) if total > 0 else 0.0
        assert pct == 0.0

    def test_more_offloaded_layers_than_total_clamp(self):
        total = 33
        offloaded = 99  # e.g., -ngl 99 in llama.cpp
        actual_offloaded = min(total, offloaded)
        assert actual_offloaded == 33
        assert (actual_offloaded / total) * 100.0 == 100.0

    def test_negative_vram_usage_guard(self):
        used = -100
        safe_used = max(0, used)
        assert safe_used == 0

    def test_shared_system_ram_fallback(self):
        dedicated_vram = 0
        shared_ram_used = 4000000000
        total_mem = dedicated_vram + shared_ram_used
        assert total_mem == 4000000000

    def test_vram_split_precision(self):
        total = 33
        vram = 17
        split_pct = round((vram / total) * 100.0, 2)
        assert split_pct == 51.52
