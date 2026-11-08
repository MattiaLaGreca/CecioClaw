"""Feature 5: API On-Demand Startup (Tier 1 Happy Path)."""

import pytest
from test.e2e.harness.contract_adapters import (
    ReferenceInferenceEngineSupervisor,
    ReferenceLocalLlamaProvider,
    EngineState,
)


class TestFeature05APIOnDemandStartup:
    """Validate automatic boot of llama-server on agent request if engine is down."""

    @pytest.mark.asyncio
    async def test_on_demand_startup_triggers_when_stopped(self):
        sup = ReferenceInferenceEngineSupervisor()
        assert sup.state == EngineState.STOPPED

        status = await sup.ensure_running("spark-x2.6-4b")
        assert status.state == EngineState.ACTIVE
        assert status.active_model == "spark-x2.6-4b"

    @pytest.mark.asyncio
    async def test_on_demand_startup_transitions_through_booting_to_active(self):
        sup = ReferenceInferenceEngineSupervisor()
        await sup.ensure_running("spark-x2.6-4b")
        assert sup.state == EngineState.ACTIVE

    @pytest.mark.asyncio
    async def test_on_demand_startup_assigns_valid_status(self):
        sup = ReferenceInferenceEngineSupervisor(port=8080)
        status = await sup.ensure_running("spark-x2.6-4b")
        assert status.pid is not None
        assert status.port == 8080
        assert status.uptime_seconds >= 0.0

    @pytest.mark.asyncio
    async def test_on_demand_completion_includes_system_banner(self):
        sup = ReferenceInferenceEngineSupervisor()
        provider = ReferenceLocalLlamaProvider(sup)
        assert sup.state == EngineState.STOPPED

        resp = await provider.complete([{"role": "user", "content": "Ciao"}])
        assert sup.state == EngineState.ACTIVE
        assert len(resp.system_banners) >= 1
        assert "Motore locale avviato su richiesta" in resp.system_banners[0]

    @pytest.mark.asyncio
    async def test_on_demand_startup_respects_target_model(self):
        sup = ReferenceInferenceEngineSupervisor()
        status = await sup.ensure_running("qwen-35b-moe")
        assert status.active_model == "qwen-35b-moe"
