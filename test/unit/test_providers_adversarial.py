"""Adversarial stress-testing and boundary verification for Simplified Modular Providers."""

from unittest.mock import AsyncMock, MagicMock
import httpx
import pytest

from core.common.exceptions import InferenceError
from core.engine.llm_client import extract_thinking
from core.providers.base import BaseInferenceProvider, ProviderResponse
from core.providers.openai import OpenAICompatibleProvider
from core.providers.router import ProviderRouter


# ══════════════════════════════════════════════════════════════════════════════
# 1. Thinking Extraction Stress-Testing
# ══════════════════════════════════════════════════════════════════════════════

class TestAdversarialThinkingExtraction:
    """Stress-test extraction of thinking and CoT blocks against adversarial texts."""

    def test_unclosed_think_tag_at_start(self):
        clean, thinking = extract_thinking("<think>Ongoing thinking trace")
        assert clean == ""
        assert thinking == "Ongoing thinking trace"

    def test_unclosed_think_tag_in_middle(self):
        clean, thinking = extract_thinking("User answer preview.\n<think>In-progress stream...")
        assert clean == "User answer preview."
        assert thinking == "In-progress stream..."

    def test_empty_think_tags(self):
        clean, thinking = extract_thinking("<think></think>Clean answer content")
        assert clean == "Clean answer content"
        assert thinking == ""
        resp = ProviderResponse(content=clean, thinking=thinking or None)
        assert resp.to_rendered_text() == "Clean answer content"

    def test_thought_tags_extraction(self):
        clean, thinking = extract_thinking("<thought>Alt tag reasoning</thought>Clean answer")
        assert clean == "Clean answer"
        assert thinking == "Alt tag reasoning"

    def test_non_thinking_tags_preserved_intact(self):
        raw = "The sculpture <thinker> and condition x < think < 5."
        clean, thinking = extract_thinking(raw)
        assert clean == raw
        assert thinking == ""


# ══════════════════════════════════════════════════════════════════════════════
# 2. Banner Rendering & Idempotency Stress-Testing
# ══════════════════════════════════════════════════════════════════════════════

class TestAdversarialBannerRendering:
    def test_format_banner_idempotency(self):
        b1 = BaseInferenceProvider.format_banner("Motore offline", level="warning")
        b2 = BaseInferenceProvider.format_banner("> ⚠️ [Sistema: Motore offline]", level="warning")
        assert b1 == "> ⚠️ [Sistema: Motore offline]"
        assert b2 == "> ⚠️ [Sistema: Motore offline]"

    def test_to_rendered_text_skips_empty_banners(self):
        resp = ProviderResponse(
            content="Ok",
            system_banners=["", "   ", "> ℹ️ [Sistema: Valido]"],
        )
        rendered = resp.to_rendered_text()
        assert rendered == "> ℹ️ [Sistema: Valido]\n\nOk"


# ══════════════════════════════════════════════════════════════════════════════
# 3. Provider Router Failover Stress-Testing
# ══════════════════════════════════════════════════════════════════════════════

class TestAdversarialProviderRouter:
    @pytest.mark.asyncio
    async def test_httpx_timeout_triggers_fallback(self):
        router = ProviderRouter()
        primary = MagicMock(spec=BaseInferenceProvider)
        primary.complete = AsyncMock(side_effect=httpx.ReadTimeout("Read timed out"))
        fallback = MagicMock(spec=BaseInferenceProvider)
        fallback.complete = AsyncMock(return_value=ProviderResponse(content="Recovered"))

        router.register_provider("LMStudio", primary)
        router.register_provider("Google", fallback)

        res = await router.route_and_complete(
            model_key="LMStudio/Qwen",
            fallback_key="Google/Gemini",
            messages=[{"role": "user", "content": "ping"}],
        )
        assert res.content == "Recovered"
        assert len(res.system_banners) == 1
        assert "Google/Gemini" in res.system_banners[0]

    @pytest.mark.asyncio
    async def test_double_failover_failure_raises_connection_error(self):
        router = ProviderRouter()
        primary = MagicMock(spec=BaseInferenceProvider)
        primary.complete = AsyncMock(side_effect=ConnectionError("Primary down"))
        fallback = MagicMock(spec=BaseInferenceProvider)
        fallback.complete = AsyncMock(side_effect=RuntimeError("Fallback quota exceeded"))

        router.register_provider("LMStudio", primary)
        router.register_provider("Google", fallback)

        with pytest.raises(ConnectionError, match="Double failover failure"):
            await router.route_and_complete(
                model_key="LMStudio/Qwen",
                fallback_key="Google/Gemini",
                messages=[{"role": "user", "content": "ping"}],
            )

    @pytest.mark.asyncio
    async def test_fallback_banner_not_duplicated_if_provider_already_added_one(self):
        router = ProviderRouter()
        primary = MagicMock(spec=BaseInferenceProvider)
        primary.complete = AsyncMock(side_effect=ConnectionError("Down"))
        existing_banner = BaseInferenceProvider.format_banner(
            "Fallback attivo su Google/Gemini — Motivo: Down",
            level="warning",
        )
        fallback = MagicMock(spec=BaseInferenceProvider)
        fallback.complete = AsyncMock(
            return_value=ProviderResponse(content="Ok", system_banners=[existing_banner])
        )

        router.register_provider("LMStudio", primary)
        router.register_provider("Google", fallback)

        res = await router.route_and_complete(
            model_key="LMStudio/Qwen",
            fallback_key="Google/Gemini",
            messages=[{"role": "user", "content": "ping"}],
        )
        assert len(res.system_banners) == 1

    def test_missing_fallback_provider_raises_inference_error(self):
        router = ProviderRouter()
        with pytest.raises(InferenceError, match="Fallback provider"):
            import asyncio
            asyncio.run(
                router._execute_fallback(
                    fallback_key="Missing/Model",
                    messages=[],
                    tools=None,
                    profile=None,
                    reason="test",
                    target_model="LMStudio/Qwen",
                )
            )

    def test_openai_compatible_model_id_resolution_fallbacks(self):
        prov = OpenAICompatibleProvider(
            base_url="http://127.0.0.1:1234/v1",
            models={"Alias": {"id": "canonical-id"}},
            default_model="fallback-default",
        )
        assert prov._resolve_model_id("LMStudio/Alias") == "canonical-id"
        assert prov._resolve_model_id("canonical-id") == "canonical-id"
        assert prov._resolve_model_id("unknown-model") == "unknown-model"
        assert prov._resolve_model_id("") == "canonical-id"
