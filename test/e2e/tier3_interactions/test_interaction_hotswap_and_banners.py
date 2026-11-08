"""Tier 3: Interaction between Hot-Swap, Inline Banners, and Model Switcher."""

import pytest
from test.e2e.harness.contract_adapters import (
    ReferenceInferenceEngineSupervisor,
    ProviderResponse,
    EngineState,
)


class TestInteractionHotswapAndBanners:
    """Validate interaction between Model Hot-Swapping and Inline Notification Banners."""

    @pytest.mark.asyncio
    async def test_hotswap_generates_system_banner(self):
        sup = ReferenceInferenceEngineSupervisor()
        await sup.ensure_running("model_old")
        assert sup.active_model == "model_old"

        res = await sup.hot_swap("model_new")
        assert res.success is True

        banner = f"ℹ️ [Sistema: Eseguito hot-swap modello: caricato {res.new_model} (scaricato {res.old_model})]"
        resp = ProviderResponse(content="Risposta con nuovo modello", system_banners=[banner])
        rendered = resp.to_rendered_text()

        assert rendered.startswith("> ℹ️ [Sistema: Eseguito hot-swap modello: caricato model_new (scaricato model_old)]")
        assert "Risposta con nuovo modello" in rendered

    @pytest.mark.asyncio
    async def test_supervisor_status_matches_hotswapped_model(self):
        sup = ReferenceInferenceEngineSupervisor()
        await sup.ensure_running("initial")
        await sup.hot_swap("swapped")
        status = sup.get_status()
        assert status.active_model == "swapped"
        assert status.state == EngineState.ACTIVE
