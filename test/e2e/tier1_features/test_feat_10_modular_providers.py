"""Feature 10: Modular Provider Subsystem (Tier 1 Happy Path)."""

import pytest
from test.e2e.harness.contract_adapters import (
    BaseInferenceProvider,
    ProviderResponse,
    ReferenceInferenceEngineSupervisor,
    ReferenceLocalLlamaProvider,
    ReferenceFallbackProvider,
    ReferenceProviderRouter,
)


class TestFeature10ModularProviderSubsystem:
    """Validate modular core/providers/ hierarchy replacing monolithic API calls."""

    def test_base_provider_contract_implementation(self):
        assert issubclass(ReferenceLocalLlamaProvider, BaseInferenceProvider)
        assert issubclass(ReferenceFallbackProvider, BaseInferenceProvider)

    def test_provider_response_fields(self):
        resp = ProviderResponse(
            content="Hello world",
            thinking="Thinking text",
            thinking_duration_s=1.5,
            thinking_tokens=20,
            tool_calls=[],
            system_banners=[],
            usage={"total_tokens": 40},
        )
        assert resp.content == "Hello world"
        assert resp.thinking == "Thinking text"
        assert resp.thinking_duration_s == 1.5
        assert resp.thinking_tokens == 20
        assert resp.usage["total_tokens"] == 40

    @pytest.mark.asyncio
    async def test_local_llama_provider_completion(self):
        sup = ReferenceInferenceEngineSupervisor()
        provider = ReferenceLocalLlamaProvider(sup)
        resp = await provider.complete([{"role": "user", "content": "Test"}])
        assert isinstance(resp, ProviderResponse)
        assert len(resp.content) > 0

    @pytest.mark.asyncio
    async def test_fallback_provider_completion(self):
        provider = ReferenceFallbackProvider(provider_id="gemini-2.5-flash:default")
        resp = await provider.complete([{"role": "user", "content": "Test"}])
        assert isinstance(resp, ProviderResponse)
        assert "fallback" in resp.content.lower()

    @pytest.mark.asyncio
    async def test_provider_router_dispatches_correct_provider(self):
        sup = ReferenceInferenceEngineSupervisor()
        router = ReferenceProviderRouter(sup)
        resp = await router.route_turn(
            model_key="local_model",
            fallback_key="remote_fallback",
            messages=[{"role": "user", "content": "Test"}],
            model_exists_on_disk=True,
        )
        assert "local_llama" in resp.content
