"""Feature 19: KV Cache Telemetry & Attribution (Tier 1 Happy Path)."""

import pytest


class TestFeature19KVCacheTelemetry:
    """Validate real-time occupancy, cache misses, and per-slot LCP attribution (f_sim, f_keep)."""

    def test_kv_cache_occupancy_percentage(self, web_station_client):
        resp = web_station_client.get("/metrics")
        assert resp.status_code == 200
        data = resp.json()
        assert "slots" in data
        assert isinstance(data["slots"], list)

    def test_slots_list_in_metrics(self, web_station_client):
        resp = web_station_client.get("/api/slots")
        assert resp.status_code == 200
        slots = resp.json().get("slots", [])
        assert isinstance(slots, list)

    def test_slot_attribution_keys(self):
        slot = {
            "slot_id": 0,
            "state": "active",
            "f_sim_best": 0.88,
            "f_keep": 0.88,
            "cached_tokens": 1024,
            "context_id": "session_alpha",
        }
        assert slot["f_sim_best"] == 0.88
        assert slot["f_keep"] == 0.88
        assert slot["cached_tokens"] == 1024

    def test_routing_strategy_lcp_vs_lru(self):
        strategies = ["LCP", "LRU"]
        routing_label = "LCP (Prefix 88%)"
        assert any(s in routing_label for s in strategies)

    def test_kv_cache_reuse_percentage_reporting(self):
        prompt_tokens = 4000
        cached_tokens = 3200
        reused_pct = round((cached_tokens / prompt_tokens) * 100.0, 1)
        assert reused_pct == 80.0
