"""Tier 3: Interaction between Supervisor, Multi-Binary, and Modular Providers."""

import pytest
from test.e2e.harness.contract_adapters import (
    ReferenceInferenceEngineSupervisor,
    ReferenceLocalLlamaProvider,
    ReferenceProviderRouter,
    SamplingProfile,
    EngineState,
)


class TestInteractionSupervisorAndProviders:
    """Validate pairwise interaction between Inference Supervisor and Modular Providers."""

    @pytest.mark.asyncio
    async def test_on_demand_boot_via_provider_completion(self):
        sup = ReferenceInferenceEngineSupervisor()
        assert sup.state == EngineState.STOPPED
        provider = ReferenceLocalLlamaProvider(sup)

        resp = await provider.complete([{"role": "user", "content": "Compute"}])
        assert sup.state == EngineState.ACTIVE
        assert sup.pid is not None
        assert len(resp.system_banners) == 1
        assert "Motore locale avviato su richiesta" in resp.system_banners[0]

    @pytest.mark.asyncio
    async def test_provider_profile_respected_during_supervisor_execution(self):
        sup = ReferenceInferenceEngineSupervisor()
        await sup.ensure_running("spark-x2.6-4b")
        provider = ReferenceLocalLlamaProvider(sup)

        think_profile = SamplingProfile(enable_thinking=True, temperature=0.6)
        resp = await provider.complete([{"role": "user", "content": "Analyze"}], profile=think_profile)
        assert resp.thinking is not None
        assert resp.thinking_tokens > 0

        no_think_profile = SamplingProfile(enable_thinking=False, temperature=0.7)
        resp_no = await provider.complete([{"role": "user", "content": "Analyze"}], profile=no_think_profile)
        assert resp_no.thinking is None

    @pytest.mark.asyncio
    async def test_multi_binary_dispatch_with_router(self, tmp_path):
        sup = ReferenceInferenceEngineSupervisor()
        router = ReferenceProviderRouter(sup)
        resp = await router.route_turn(
            model_key="spark-x2.6-4b",
            fallback_key="gemini-2.5-flash",
            messages=[{"role": "user", "content": "Hello"}],
            model_exists_on_disk=True,
        )
        assert resp.content is not None
        assert sup.state == EngineState.ACTIVE
