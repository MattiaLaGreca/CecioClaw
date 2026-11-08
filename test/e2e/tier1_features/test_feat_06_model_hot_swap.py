"""Feature 6: Model Hot-Swap (Tier 1 Happy Path)."""

import pytest
from test.e2e.harness.contract_adapters import ReferenceInferenceEngineSupervisor, EngineState


class TestFeature06ModelHotSwap:
    """Validate unloading current model and loading newly requested model with load_params."""

    @pytest.mark.asyncio
    async def test_hot_swap_changes_active_model(self):
        sup = ReferenceInferenceEngineSupervisor()
        await sup.ensure_running("model_alpha")
        assert sup.active_model == "model_alpha"

        res = await sup.hot_swap("model_beta")
        assert res.success is True
        assert sup.active_model == "model_beta"

    @pytest.mark.asyncio
    async def test_hot_swap_records_old_and_new_models(self):
        sup = ReferenceInferenceEngineSupervisor()
        await sup.ensure_running("model_first")
        res = await sup.hot_swap("model_second")
        assert res.old_model == "model_first"
        assert res.new_model == "model_second"

    @pytest.mark.asyncio
    async def test_hot_swap_measures_duration(self):
        sup = ReferenceInferenceEngineSupervisor()
        await sup.ensure_running("model_1")
        res = await sup.hot_swap("model_2")
        assert res.duration_seconds >= 0.0

    @pytest.mark.asyncio
    async def test_hot_swap_preserves_engine_active_state(self):
        sup = ReferenceInferenceEngineSupervisor()
        await sup.ensure_running("model_1")
        await sup.hot_swap("model_2")
        assert sup.state == EngineState.ACTIVE
        assert sup.pid is not None

    @pytest.mark.asyncio
    async def test_hot_swap_when_same_model_is_noop(self):
        sup = ReferenceInferenceEngineSupervisor()
        await sup.ensure_running("model_1")
        res = await sup.hot_swap("model_1")
        assert res.success is True
        assert res.old_model == "model_1"
        assert res.new_model == "model_1"
