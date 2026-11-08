"""Tier 4: Web Station Operator Full Lifecycle Scenario."""

import pytest
from test.e2e.harness.contract_adapters import (
    ReferenceInferenceEngineSupervisor,
    ReferenceProviderRouter,
    EngineState,
)


class TestScenarioFullStationOperatorWorkflow:
    """End-to-End Scenario: Operator Station Boots -> Checks HUD -> Master Switch -> Fallback -> Recovery."""

    @pytest.mark.asyncio
    async def test_full_station_operator_lifecycle(self, web_station_client):
        # 1. Station boots on port 8055: Operator requests /health and /metrics
        health_resp = web_station_client.get("/health")
        assert health_resp.status_code == 200
        assert health_resp.json()["status"] == "ok"

        metrics_resp = web_station_client.get("/metrics")
        assert metrics_resp.status_code == 200
        hud_data = metrics_resp.json()
        assert "hardware" in hud_data
        assert "slots" in hud_data

        # 2. Operator checks CecioClaw kernel status
        cecio_resp = web_station_client.get("/api/cecioclaw/status")
        assert cecio_resp.status_code == 200

        # 3. Operator toggles Master Switch to STANDBY
        sup = ReferenceInferenceEngineSupervisor(port=8080)
        await sup.ensure_running("spark-x2.6-4b")
        assert sup.state == EngineState.ACTIVE

        sup.set_master_switch(EngineState.STANDBY)
        assert sup.state == EngineState.STANDBY
        assert sup.pid is None

        # 4. Agent request arrives while in STANDBY -> Diverted cleanly to Fallback with warning banner
        router = ReferenceProviderRouter(sup)
        turn_resp = await router.route_turn(
            model_key="spark-x2.6-4b",
            fallback_key="gemini-2.5-flash",
            messages=[{"role": "user", "content": "Operator turn in standby"}],
            model_exists_on_disk=True,
        )
        assert len(turn_resp.system_banners) == 1
        assert "STANDBY" in turn_resp.system_banners[0]
        assert "fallback" in turn_resp.content.lower()

        # 5. Operator switches Master Switch back to ACTIVE -> Engine restores
        sup.set_master_switch(EngineState.ACTIVE)
        assert sup.state == EngineState.ACTIVE

        # 6. Subsequent request handled by local engine
        turn_active = await router.route_turn(
            model_key="spark-x2.6-4b",
            fallback_key="gemini-2.5-flash",
            messages=[{"role": "user", "content": "Operator turn in active"}],
            model_exists_on_disk=True,
        )
        assert "local_llama" in turn_active.content

        # 7. Operator shuts down engine cleanly
        await sup.stop()
        assert sup.state == EngineState.STOPPED
