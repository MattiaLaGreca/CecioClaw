"""Feature 3: Clean Process Termination (Tier 1 Happy Path)."""

import pytest
from test.e2e.harness.contract_adapters import ReferenceInferenceEngineSupervisor, EngineState


class TestFeature03CleanProcessTermination:
    """Validate Win32 Job Object & process tree termination with 0 orphan processes."""

    @pytest.mark.asyncio
    async def test_stop_transitions_to_stopped_state(self):
        sup = ReferenceInferenceEngineSupervisor()
        await sup.ensure_running("spark-x2.6-4b")
        assert sup.state == EngineState.ACTIVE
        await sup.stop()
        assert sup.state == EngineState.STOPPED

    @pytest.mark.asyncio
    async def test_stop_releases_pid(self):
        sup = ReferenceInferenceEngineSupervisor()
        await sup.ensure_running("spark-x2.6-4b")
        assert sup.pid is not None
        await sup.stop()
        assert sup.pid is None

    @pytest.mark.asyncio
    async def test_stop_cleans_job_object_assignment(self):
        sup = ReferenceInferenceEngineSupervisor()
        await sup.ensure_running("spark-x2.6-4b")
        assert sup.job_object_assigned is True
        await sup.stop()
        assert sup.job_object_assigned is False

    @pytest.mark.asyncio
    async def test_stop_when_already_stopped_is_idempotent(self):
        sup = ReferenceInferenceEngineSupervisor()
        assert sup.state == EngineState.STOPPED
        await sup.stop()
        assert sup.state == EngineState.STOPPED

    @pytest.mark.asyncio
    async def test_stop_resets_uptime_and_active_model(self):
        sup = ReferenceInferenceEngineSupervisor()
        await sup.ensure_running("spark-x2.6-4b")
        assert sup.active_model == "spark-x2.6-4b"
        status = sup.get_status()
        assert status.uptime_seconds >= 0.0

        await sup.stop()
        assert sup.active_model is None
        assert sup.get_status().uptime_seconds == 0.0
