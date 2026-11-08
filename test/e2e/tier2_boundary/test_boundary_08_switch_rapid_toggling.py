"""Feature 8: Engine Master Switch (Tier 2 Boundary & Edge Cases)."""

import pytest
from test.e2e.harness.contract_adapters import ReferenceInferenceEngineSupervisor, EngineState


class TestBoundary08SwitchRapidToggling:
    """Validate boundary cases and rapid toggling of Engine Master Switch."""

    def test_rapid_toggling_active_standby(self):
        sup = ReferenceInferenceEngineSupervisor()
        for i in range(10):
            state = EngineState.ACTIVE if i % 2 == 0 else EngineState.STANDBY
            sup.set_master_switch(state)
            assert sup.state == state

    def test_standby_clears_active_model_and_pid(self):
        sup = ReferenceInferenceEngineSupervisor()
        sup.state = EngineState.ACTIVE
        sup.active_model = "test_model"
        sup.pid = 1234
        sup.set_master_switch(EngineState.STANDBY)
        assert sup.state == EngineState.STANDBY
        assert sup.active_model is None
        assert sup.pid is None

    def test_setting_same_state_is_noop(self):
        sup = ReferenceInferenceEngineSupervisor()
        sup.set_master_switch(EngineState.STANDBY)
        assert sup.state == EngineState.STANDBY
        sup.set_master_switch(EngineState.STANDBY)
        assert sup.state == EngineState.STANDBY

    def test_standby_status_serialization(self):
        sup = ReferenceInferenceEngineSupervisor()
        sup.set_master_switch(EngineState.STANDBY)
        st = sup.get_status()
        assert st.state == EngineState.STANDBY
        assert st.pid is None

    @pytest.mark.asyncio
    async def test_ensure_running_throws_during_standby(self):
        sup = ReferenceInferenceEngineSupervisor()
        sup.set_master_switch(EngineState.STANDBY)
        with pytest.raises(RuntimeError):
            await sup.ensure_running("model")
