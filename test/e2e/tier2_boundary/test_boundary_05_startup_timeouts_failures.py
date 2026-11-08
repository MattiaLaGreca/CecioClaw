"""Feature 5: API On-Demand Startup (Tier 2 Boundary & Edge Cases)."""

import pytest
from test.e2e.harness.contract_adapters import ReferenceInferenceEngineSupervisor, EngineState


class TestBoundary05StartupTimeoutsFailures:
    """Validate edge cases and timeout conditions during on-demand startup."""

    @pytest.mark.asyncio
    async def test_startup_rejected_when_standby_mode(self):
        sup = ReferenceInferenceEngineSupervisor()
        sup.set_master_switch(EngineState.STANDBY)
        with pytest.raises(RuntimeError, match="STANDBY"):
            await sup.ensure_running("model")

    @pytest.mark.asyncio
    async def test_startup_with_empty_model_key_uses_default(self):
        sup = ReferenceInferenceEngineSupervisor()
        status = await sup.ensure_running(model_key="")
        assert status.state == EngineState.ACTIVE
        assert status.active_model == ""

    @pytest.mark.asyncio
    async def test_startup_when_already_active_is_fast(self):
        sup = ReferenceInferenceEngineSupervisor()
        await sup.ensure_running("model_alpha")
        st1 = sup.get_status()
        st2 = await sup.ensure_running("model_alpha")
        assert st1.pid == st2.pid
        assert st2.state == EngineState.ACTIVE

    @pytest.mark.asyncio
    async def test_startup_updates_backend_type(self):
        sup = ReferenceInferenceEngineSupervisor()
        status = await sup.ensure_running("model_alpha", backend="dspark")
        assert status.backend == "dspark"

    @pytest.mark.asyncio
    async def test_startup_cleans_up_on_abort(self):
        sup = ReferenceInferenceEngineSupervisor()
        await sup.ensure_running("model_alpha")
        await sup.stop()
        assert sup.state == EngineState.STOPPED
        assert sup.pid is None
