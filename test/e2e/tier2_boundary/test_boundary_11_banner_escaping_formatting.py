"""Feature 11: Inline System Notification Banners (Tier 2 Boundary & Edge Cases)."""

import pytest
from test.e2e.harness.contract_adapters import ProviderResponse


class TestBoundary11BannerEscapingFormatting:
    """Validate boundary cases, escaping, and formatting of Inline Banners."""

    def test_banner_with_special_characters(self):
        banner = "⚠️ [Sistema: Modello 'XhToken/Spark-X2.6-4B_Q4_K_M.gguf' (100% VRAM)]"
        resp = ProviderResponse(content="Risposta", system_banners=[banner])
        rendered = resp.to_rendered_text()
        assert "> ⚠️ [Sistema: Modello 'XhToken/Spark-X2.6-4B_Q4_K_M.gguf'" in rendered

    def test_banner_with_newlines_preserves_blockquote_structure(self):
        banner = "ℹ️ [Sistema: Linea 1\nLinea 2]"
        resp = ProviderResponse(content="Risposta", system_banners=[banner])
        rendered = resp.to_rendered_text()
        assert rendered.startswith("> ℹ️ [Sistema: Linea 1\nLinea 2]")

    def test_banner_with_html_tags_not_stripped(self):
        banner = "⚠️ [Sistema: <b>Attenzione</b> fallback attivo]"
        resp = ProviderResponse(content="Risposta", system_banners=[banner])
        rendered = resp.to_rendered_text()
        assert "<b>Attenzione</b>" in rendered

    def test_empty_system_banners_list(self):
        resp = ProviderResponse(content="Risposta pulita", system_banners=[])
        rendered = resp.to_rendered_text()
        assert rendered == "Risposta pulita"
        assert "> " not in rendered

    def test_banner_when_content_is_empty(self):
        banner = "ℹ️ [Sistema: Solo banner]"
        resp = ProviderResponse(content="", system_banners=[banner])
        rendered = resp.to_rendered_text()
        assert rendered == f"> {banner}\n\n"
