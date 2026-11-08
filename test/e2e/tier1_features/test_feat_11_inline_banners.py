"""Feature 11: Inline System Notification Banners (Tier 1 Happy Path)."""

import pytest
from test.e2e.harness.contract_adapters import ProviderResponse


class TestFeature11InlineNotificationBanners:
    """Validate prepending markdown blockquote banners for hot-swap, fallback, and wakeup."""

    def test_banner_format_for_hotswap(self):
        banner = "ℹ️ [Sistema: Eseguito hot-swap modello: caricato spark-x2.6-4b (scaricato qwen-35b)]"
        resp = ProviderResponse(content="Risposta", system_banners=[banner])
        rendered = resp.to_rendered_text()
        assert rendered.startswith("> ℹ️ [Sistema: Eseguito hot-swap")

    def test_banner_format_for_fallback(self):
        banner = "⚠️ [Sistema: Fallback attivo su gemini-2.5-flash — Motivo: modello locale non presente su SSD]"
        resp = ProviderResponse(content="Risposta", system_banners=[banner])
        rendered = resp.to_rendered_text()
        assert rendered.startswith("> ⚠️ [Sistema: Fallback attivo")

    def test_banner_format_for_on_demand_start(self):
        banner = "ℹ️ [Sistema: Motore locale avviato su richiesta in 1.4s]"
        resp = ProviderResponse(content="Risposta", system_banners=[banner])
        rendered = resp.to_rendered_text()
        assert rendered.startswith("> ℹ️ [Sistema: Motore locale avviato")

    def test_rendered_output_prepends_blockquotes(self):
        resp = ProviderResponse(
            content="Contenuto risposta finale",
            thinking="Pensiero CoT",
            system_banners=["ℹ️ [Sistema: Hot-swap completato]"],
        )
        rendered = resp.to_rendered_text()
        lines = rendered.splitlines()
        assert lines[0].startswith("> ")
        assert "<think>Pensiero CoT</think>" in rendered
        assert "Contenuto risposta finale" in rendered

    def test_multiple_banners_prepended_in_order(self):
        banners = [
            "ℹ️ [Sistema: Motore locale avviato]",
            "ℹ️ [Sistema: Hot-swap completato]",
        ]
        resp = ProviderResponse(content="Risposta", system_banners=banners)
        rendered = resp.to_rendered_text()
        first_idx = rendered.index(banners[0])
        second_idx = rendered.index(banners[1])
        assert first_idx < second_idx
