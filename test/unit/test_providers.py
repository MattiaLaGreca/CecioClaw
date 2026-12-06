"""Unit tests for the simplified Modular Provider Subsystem."""

from unittest.mock import AsyncMock, MagicMock, patch
import pytest

from core.common.exceptions import InferenceError
from core.providers.base import BaseInferenceProvider, ProviderResponse, SamplingProfile
from core.providers.openai import OpenAICompatibleProvider
from core.providers.router import ProviderRouter


# ─── 1. Provider Response Data Normalization & Formatting ────────────────────

class TestProviderNormalization:
    def test_provider_response_dataclass_fields(self):
        """ProviderResponse encapsulates content, thinking metadata, tool calls, and banners."""
        resp = ProviderResponse(
            content="Normal output",
            thinking="Step by step analysis",
            thinking_duration_s=2.45,
            thinking_tokens=128,
            tool_calls=[{"name": "finanza", "args": {}}],
            system_banners=["> ℹ️ [Sistema: Fallback attivo]"],
            usage={"prompt_tokens": 50, "completion_tokens": 150, "total_tokens": 200},
        )
        assert resp.content == "Normal output"
        assert resp.thinking == "Step by step analysis"
        assert resp.thinking_tokens == 128
        assert resp.thinking_duration_s == 2.45
        assert len(resp.system_banners) == 1
        assert resp.usage["total_tokens"] == 200

    def test_to_rendered_text_prepends_banners_and_thinking(self):
        """to_rendered_text renders blockquote banners and <think> accordion tags."""
        resp = ProviderResponse(
            content="Risposta finale pulita.",
            thinking="Ragionamento logico.",
            system_banners=["ℹ️ [Sistema: Eseguito switch modello]"],
        )
        rendered = resp.to_rendered_text()
        assert rendered.startswith("> ℹ️ [Sistema: Eseguito switch")
        assert "<think>Ragionamento logico.</think>" in rendered
        assert "Risposta finale pulita." in rendered

    def test_to_rendered_text_idempotent_banner_prefix(self):
        """to_rendered_text handles both bare and pre-prefixed banners without producing '> > '."""
        resp = ProviderResponse(
            content="Risposta",
            system_banners=["> ℹ️ [Sistema: Banner già formattato]"],
        )
        rendered = resp.to_rendered_text()
        assert "> >" not in rendered
        assert rendered.startswith("> ℹ️ [Sistema: Banner già formattato]")

    def test_sampling_profile_from_dict(self):
        """SamplingProfile.from_dict filters unknown keys safely."""
        prof = SamplingProfile.from_dict({
            "temperature": 0.3,
            "max_tokens": 2048,
            "unknown_field": "ignored",
        })
        assert prof.temperature == 0.3
        assert prof.max_tokens == 2048


# ─── 2. OpenAICompatibleProvider ─────────────────────────────────────────────

class TestOpenAICompatibleProvider:
    @pytest.mark.asyncio
    async def test_complete_resolves_model_and_extracts_thinking(self):
        """OpenAICompatibleProvider resolves configured model id and extracts <think> blocks."""
        provider = OpenAICompatibleProvider(
            base_url="http://127.0.0.1:1234/v1",
            models={"Qwen3.5-9b": {"id": "qwythos-9b"}},
        )
        assert provider.endpoint_url == "http://127.0.0.1:1234/v1/chat/completions"

        captured = {}

        async def fake_post(url, payload, headers):
            captured["url"] = url
            captured["payload"] = payload
            captured["headers"] = headers
            return {
                "choices": [{
                    "message": {
                        "role": "assistant",
                        "content": "<think>\nThinking trace\n</think>\nClean answer",
                        "tool_calls": [],
                    }
                }],
                "usage": {"prompt_tokens": 10, "completion_tokens": 25, "total_tokens": 35},
            }

        with patch.object(provider, "_post_http", new=fake_post):
            res = await provider.complete(
                messages=[{"role": "user", "content": "Hi"}],
                model_key="LMStudio/Qwen3.5-9b",
            )
            assert captured["payload"]["model"] == "qwythos-9b"
            assert "Authorization" not in captured["headers"]
            assert res.content == "Clean answer"
            assert res.thinking == "Thinking trace"

    @pytest.mark.asyncio
    async def test_complete_includes_bearer_auth_when_api_key_set(self):
        """OpenAICompatibleProvider sends Bearer token when api_key is configured."""
        provider = OpenAICompatibleProvider(
            base_url="https://api.example.com/v1",
            models={"Fast": {"id": "fast-1"}},
            api_key="sk-test-123",
        )
        captured = {}

        async def fake_post(url, payload, headers):
            captured["headers"] = headers
            return {
                "choices": [{
                    "message": {
                        "content": "Done",
                        "reasoning_content": "Internal chain",
                        "tool_calls": [],
                    }
                }]
            }

        with patch.object(provider, "_post_http", new=fake_post):
            res = await provider.complete(
                messages=[{"role": "user", "content": "Test"}],
                model_key="Example/Fast",
            )
            assert captured["headers"]["Authorization"] == "Bearer sk-test-123"
            assert res.content == "Done"
            assert res.thinking == "Internal chain"


# ─── 3. ProviderRouter & Fallback ────────────────────────────────────────────

class TestProviderRouter:
    def test_sync_from_config_registers_valid_providers(self):
        """sync_from_config registers OpenAICompatibleProvider for each provider with base_url."""
        fake_store = MagicMock()
        fake_store.get_dict.return_value = {
            "LMStudio": {
                "base_url": "http://127.0.0.1:1234/v1/chat/completions",
                "models": {"Qwen": {"id": "qwen-9b"}},
            },
            "Google": {
                "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
                "api_key": "secret-key",
                "models": {"Gemini": {"id": "gemini-flash"}},
            },
            "Invalid": {"models": {}},
        }
        router = ProviderRouter()
        router.sync_from_config(fake_store)

        assert router.get_provider("LMStudio/Qwen") is not None
        assert router.get_provider("Google/Gemini") is not None
        assert router.get_provider("Invalid") is None

    def test_no_providers_raises_inference_error(self):
        """Routing with no registered providers raises InferenceError."""
        router = ProviderRouter()
        with pytest.raises(InferenceError):
            router._resolve_target_provider("LMStudio/Qwen")

    @pytest.mark.asyncio
    async def test_primary_failure_triggers_fallback_with_banner(self):
        """When primary provider raises an error, router falls back and prepends warning banner."""
        router = ProviderRouter()
        primary = MagicMock(spec=BaseInferenceProvider)
        primary.complete = AsyncMock(side_effect=ConnectionError("Primary offline"))

        fallback = MagicMock(spec=BaseInferenceProvider)
        fallback.complete = AsyncMock(return_value=ProviderResponse(content="Risposta da fallback"))

        router.register_provider("LMStudio", primary)
        router.register_provider("Google", fallback)

        res = await router.route_and_complete(
            model_key="LMStudio/Qwen",
            fallback_key="Google/Gemini",
            messages=[{"role": "user", "content": "Ciao"}],
        )
        assert res.content == "Risposta da fallback"
        assert len(res.system_banners) == 1
        assert "Google/Gemini" in res.system_banners[0]
        assert "Primary offline" in res.system_banners[0]

    @pytest.mark.asyncio
    async def test_primary_failure_without_fallback_reraises(self):
        """When no fallback_key is configured, primary exception propagates."""
        router = ProviderRouter()
        primary = MagicMock(spec=BaseInferenceProvider)
        primary.complete = AsyncMock(side_effect=ConnectionError("Offline"))
        router.register_provider("LMStudio", primary)

        with pytest.raises(ConnectionError, match="Offline"):
            await router.route_and_complete(
                model_key="LMStudio/Qwen",
                messages=[{"role": "user", "content": "Ciao"}],
            )
