"""Feature 6: Model Hot-Swap (Tier 2 Boundary & Edge Cases)."""

import pytest
from test.e2e.harness.contract_adapters import ReferenceInferenceEngineSupervisor, EngineState


class TestBoundary06HotSwapFailures:
    """Validate boundary cases and failure recovery during hot-swapping."""

    @pytest.mark.asyncio
    async def test_hot_swap_same_model_returns_clean_result(self):
        sup = ReferenceInferenceEngineSupervisor()
        await sup.ensure_running("model_alpha")
        res = await sup.hot_swap("model_alpha")
        assert res.success is True
        assert res.old_model == "model_alpha"
        assert res.new_model == "model_alpha"

    @pytest.mark.asyncio
    async def test_hot_swap_maintains_running_state(self):
        sup = ReferenceInferenceEngineSupervisor()
        await sup.ensure_running("model_1")
        await sup.hot_swap("model_2")
        assert sup.state == EngineState.ACTIVE
        assert sup.active_model == "model_2"

    @pytest.mark.asyncio
    async def test_consecutive_hot_swaps(self):
        sup = ReferenceInferenceEngineSupervisor()
        await sup.ensure_running("m1")
        for i in range(2, 6):
            res = await sup.hot_swap(f"m{i}")
            assert res.success is True
            assert res.new_model == f"m{i}"
            assert sup.active_model == f"m{i}"

    @pytest.mark.asyncio
    async def test_hot_swap_duration_is_non_negative(self):
        sup = ReferenceInferenceEngineSupervisor()
        await sup.ensure_running("m1")
        res = await sup.hot_swap("m2")
        assert res.duration_seconds >= 0.0

    @pytest.mark.asyncio
    async def test_hot_swap_with_custom_load_params(self):
        sup = ReferenceInferenceEngineSupervisor()
        await sup.ensure_running("m1")
        custom_lp = {"n_gpu_layers": 48, "ctx_size": 16384}
        res = await sup.hot_swap("m2", load_params=custom_lp)
        assert res.success is True
        assert sup.active_model == "m2"
