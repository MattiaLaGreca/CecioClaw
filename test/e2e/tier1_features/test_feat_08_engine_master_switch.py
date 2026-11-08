"""Feature 8: Engine Master Switch (Tier 1 Happy Path)."""

import pytest
from test.e2e.harness.contract_adapters import (
    ReferenceInferenceEngineSupervisor,
    ReferenceProviderRouter,
    EngineState,
)


class TestFeature08EngineMasterSwitch:
    """Validate toggling ACTIVE / STANDBY mode, terminating engine and routing to fallback."""

    @pytest.mark.asyncio
    async def test_master_switch_to_standby_terminates_engine(self):
        sup = ReferenceInferenceEngineSupervisor()
        await sup.ensure_running("spark-x2.6-4b")
        assert sup.state == EngineState.ACTIVE

        sup.set_master_switch(EngineState.STANDBY)
        assert sup.state == EngineState.STANDBY
        assert sup.pid is None
        assert sup.active_model is None

    @pytest.mark.asyncio
    async def test_master_switch_standby_diverts_to_fallback(self):
        sup = ReferenceInferenceEngineSupervisor()
        sup.set_master_switch(EngineState.STANDBY)
        router = ReferenceProviderRouter(sup)

        resp = await router.route_turn(
            model_key="spark-x2.6-4b",
            fallback_key="gemini-2.5-flash:default",
            messages=[{"role": "user", "content": "Hello"}],
            model_exists_on_disk=True,
        )
        assert len(resp.system_banners) == 1
        assert "STANDBY" in resp.system_banners[0]

    @pytest.mark.asyncio
    async def test_master_switch_back_to_active(self):
        sup = ReferenceInferenceEngineSupervisor()
        sup.set_master_switch(EngineState.STANDBY)
        assert sup.state == EngineState.STANDBY

        sup.set_master_switch(EngineState.ACTIVE)
        assert sup.state == EngineState.ACTIVE

    @pytest.mark.asyncio
    async def test_master_switch_standby_suppresses_on_demand_boot(self):
        sup = ReferenceInferenceEngineSupervisor()
        sup.set_master_switch(EngineState.STANDBY)

        with pytest.raises(RuntimeError, match="STANDBY"):
            await sup.ensure_running("spark-x2.6-4b")

    def test_master_switch_status_reporting(self):
        sup = ReferenceInferenceEngineSupervisor()
        sup.set_master_switch(EngineState.STANDBY)
        status = sup.get_status()
        assert status.state == EngineState.STANDBY
        assert status.pid is None
