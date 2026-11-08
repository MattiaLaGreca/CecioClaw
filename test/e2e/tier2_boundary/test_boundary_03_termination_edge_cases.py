"""Feature 3: Clean Process Termination (Tier 2 Boundary & Edge Cases)."""

import pytest
from test.e2e.harness.contract_adapters import ReferenceInferenceEngineSupervisor, EngineState


class TestBoundary03TerminationEdgeCases:
    """Validate boundary conditions and race conditions in Process Termination."""

    @pytest.mark.asyncio
    async def test_stop_unstarted_engine_is_safe(self):
        sup = ReferenceInferenceEngineSupervisor()
        assert sup.state == EngineState.STOPPED
        await sup.stop()
        assert sup.state == EngineState.STOPPED
        assert sup.pid is None

    @pytest.mark.asyncio
    async def test_rapid_sequential_stops(self):
        sup = ReferenceInferenceEngineSupervisor()
        await sup.ensure_running("model")
        for _ in range(5):
            await sup.stop()
            assert sup.state == EngineState.STOPPED

    @pytest.mark.asyncio
    async def test_stop_resets_start_time(self):
        sup = ReferenceInferenceEngineSupervisor()
        await sup.ensure_running("model")
        assert sup._start_time is not None
        await sup.stop()
        assert sup._start_time is None

    @pytest.mark.asyncio
    async def test_job_object_cleanup_on_stop(self):
        sup = ReferenceInferenceEngineSupervisor()
        await sup.ensure_running("model")
        assert sup.job_object_assigned is True
        await sup.stop()
        assert sup.job_object_assigned is False

    @pytest.mark.asyncio
    async def test_stop_clears_active_model_reference(self):
        sup = ReferenceInferenceEngineSupervisor()
        await sup.ensure_running("model_x")
        await sup.stop()
        assert sup.active_model is None
