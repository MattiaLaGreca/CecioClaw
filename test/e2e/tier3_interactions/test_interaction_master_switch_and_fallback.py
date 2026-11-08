"""Tier 3: Interaction between Master Switch, Clean Termination, and Fallback Routing."""

import pytest
from test.e2e.harness.contract_adapters import (
    ReferenceInferenceEngineSupervisor,
    ReferenceProviderRouter,
    EngineState,
)


class TestInteractionMasterSwitchAndFallback:
    """Validate interaction between Master Switch STANDBY toggle and Fallback Agnostic Routing."""

    @pytest.mark.asyncio
    async def test_switch_to_standby_diverts_agent_and_terminates_engine(self):
        sup = ReferenceInferenceEngineSupervisor()
        await sup.ensure_running("spark-x2.6-4b")
        assert sup.state == EngineState.ACTIVE
        assert sup.pid is not None

        # Toggle to STANDBY
        sup.set_master_switch(EngineState.STANDBY)
        assert sup.state == EngineState.STANDBY
        assert sup.pid is None

        # Subsequent inference request automatically routes to fallback
        router = ReferenceProviderRouter(sup)
        resp = await router.route_turn(
            model_key="spark-x2.6-4b",
            fallback_key="gemini-2.5-flash",
            messages=[{"role": "user", "content": "Help me calculate revenue"}],
            model_exists_on_disk=True,
        )
        assert len(resp.system_banners) == 1
        assert "STANDBY" in resp.system_banners[0]
        assert "fallback" in resp.content.lower()

    @pytest.mark.asyncio
    async def test_switch_back_to_active_restores_local_routing(self):
        sup = ReferenceInferenceEngineSupervisor()
        sup.set_master_switch(EngineState.STANDBY)
        router = ReferenceProviderRouter(sup)

        # In STANDBY, fallback is active
        resp1 = await router.route_turn("m", "fb", [{"role": "user", "content": "q"}], model_exists_on_disk=True)
        assert "STANDBY" in resp1.system_banners[0]

        # Toggle back to ACTIVE
        sup.set_master_switch(EngineState.ACTIVE)
        resp2 = await router.route_turn("m", "fb", [{"role": "user", "content": "q"}], model_exists_on_disk=True)
        assert "local_llama" in resp2.content
