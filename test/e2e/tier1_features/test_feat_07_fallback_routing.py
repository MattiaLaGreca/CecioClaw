"""Feature 7: Agnostic Fallback Routing (Tier 1 Happy Path)."""

import pytest
from test.e2e.harness.contract_adapters import (
    ReferenceInferenceEngineSupervisor,
    ReferenceProviderRouter,
)


class TestFeature07AgnosticFallbackRouting:
    """Validate routing turn to agent's fallback_model with warning banner on missing model."""

    @pytest.mark.asyncio
    async def test_fallback_routed_when_model_missing_on_disk(self):
        sup = ReferenceInferenceEngineSupervisor()
        router = ReferenceProviderRouter(sup)
        resp = await router.route_turn(
            model_key="missing-model-4b",
            fallback_key="gemini-2.5-flash:default",
            messages=[{"role": "user", "content": "Test prompt"}],
            model_exists_on_disk=False,
        )
        assert resp.content is not None
        assert len(resp.system_banners) == 1

    @pytest.mark.asyncio
    async def test_fallback_prepends_warning_banner(self):
        sup = ReferenceInferenceEngineSupervisor()
        router = ReferenceProviderRouter(sup)
        resp = await router.route_turn(
            model_key="non_existent.gguf",
            fallback_key="gemini-2.5-flash:default",
            messages=[{"role": "user", "content": "Help"}],
            model_exists_on_disk=False,
        )
        banner = resp.system_banners[0]
        assert "⚠️ [Sistema: Fallback attivo" in banner

    @pytest.mark.asyncio
    async def test_fallback_banner_contains_target_model_name(self):
        sup = ReferenceInferenceEngineSupervisor()
        router = ReferenceProviderRouter(sup)
        resp = await router.route_turn(
            model_key="spark-x2.6-99b",
            fallback_key="gemini-2.5-flash:default",
            messages=[{"role": "user", "content": "Hello"}],
            model_exists_on_disk=False,
        )
        assert "spark-x2.6-99b" in resp.system_banners[0]

    @pytest.mark.asyncio
    async def test_fallback_banner_contains_fallback_provider_id(self):
        sup = ReferenceInferenceEngineSupervisor()
        router = ReferenceProviderRouter(sup)
        resp = await router.route_turn(
            model_key="missing-model",
            fallback_key="gemini-2.5-flash:default",
            messages=[{"role": "user", "content": "Hello"}],
            model_exists_on_disk=False,
        )
        assert "gemini-2.5-flash:default" in resp.system_banners[0]

    @pytest.mark.asyncio
    async def test_fallback_returns_successful_completion_content(self):
        sup = ReferenceInferenceEngineSupervisor()
        router = ReferenceProviderRouter(sup)
        resp = await router.route_turn(
            model_key="missing-model",
            fallback_key="gemini-2.5-flash:default",
            messages=[{"role": "user", "content": "Explain relativity"}],
            model_exists_on_disk=False,
        )
        assert len(resp.content) > 0
        assert resp.usage["total_tokens"] > 0
