"""Feature 7: Agnostic Fallback Routing (Tier 2 Boundary & Edge Cases)."""

import pytest
from test.e2e.harness.contract_adapters import (
    ReferenceInferenceEngineSupervisor,
    ReferenceProviderRouter,
    ReferenceFallbackProvider,
)


class TestBoundary07DoubleFallbackFailures:
    """Validate boundary cases and double failure handling in Fallback Routing."""

    @pytest.mark.asyncio
    async def test_fallback_with_empty_messages(self):
        fallback = ReferenceFallbackProvider()
        resp = await fallback.complete(messages=[])
        assert resp.content is not None
        assert len(resp.system_banners) == 1

    @pytest.mark.asyncio
    async def test_fallback_banner_contains_custom_reason(self):
        fallback = ReferenceFallbackProvider()
        resp = await fallback.complete(
            messages=[{"role": "user", "content": "Hi"}],
            reason="GPU Driver Crash (Code 43)",
        )
        assert "GPU Driver Crash (Code 43)" in resp.system_banners[0]

    @pytest.mark.asyncio
    async def test_fallback_provider_id_preserved(self):
        fallback = ReferenceFallbackProvider(provider_id="openai/gpt-4o")
        resp = await fallback.complete(messages=[])
        assert "openai/gpt-4o" in resp.system_banners[0]

    @pytest.mark.asyncio
    async def test_router_handles_none_tools(self):
        sup = ReferenceInferenceEngineSupervisor()
        router = ReferenceProviderRouter(sup)
        resp = await router.route_turn(
            model_key="model",
            fallback_key="fb",
            messages=[{"role": "user", "content": "Hi"}],
            tools=None,
            model_exists_on_disk=False,
        )
        assert resp.content is not None

    @pytest.mark.asyncio
    async def test_fallback_response_usage_is_valid(self):
        fallback = ReferenceFallbackProvider()
        resp = await fallback.complete(messages=[{"role": "user", "content": "Hi"}])
        assert "total_tokens" in resp.usage
        assert resp.usage["total_tokens"] > 0
