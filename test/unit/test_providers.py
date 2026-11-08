"""Unit tests for Milestone 3: Modular Provider Architecture & Inline System Banners."""

from unittest.mock import MagicMock, AsyncMock, patch
import pytest

try:
    from core.providers.base import BaseInferenceProvider, ProviderResponse, SamplingProfile
    from core.providers.local_llama import LocalLlamaProvider
    from core.providers.gemini import GeminiProvider
    from core.providers.openai import OpenAIProvider
    from core.providers.router import ProviderRouter
    _HAS_M3_PROVIDERS = True
except ImportError:
    _HAS_M3_PROVIDERS = False
    BaseInferenceProvider = None
    ProviderResponse = None
    SamplingProfile = None
    LocalLlamaProvider = None
    GeminiProvider = None
    OpenAIProvider = None
    ProviderRouter = None

pytestmark = pytest.mark.skipif(
    not _HAS_M3_PROVIDERS,
    reason="Milestone 3 feature under development: core.providers pending implementation",
)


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
            system_banners=["> ℹ️ [Sistema: Motore locale avviato]"],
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
            system_banners=["ℹ️ [Sistema: Eseguito hot-swap modello]"],
        )
        rendered = resp.to_rendered_text()
        assert rendered.startswith("> ℹ️ [Sistema: Eseguito hot-swap")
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


# ─── 2. Local Llama Provider & On-Demand Boot ───────────────────────────────

class TestLocalLlamaProvider:
    @pytest.mark.asyncio
    async def test_local_llama_complete_success(self):
        """LocalLlamaProvider formats OpenAI-compatible request and extracts thinking."""
        provider = LocalLlamaProvider(base_url="http://127.0.0.1:8080")
        mock_payload = {
            "choices": [{
                "message": {
                    "role": "assistant",
                    "content": "<think>\nThinking trace\n</think>\nClean answer",
                    "tool_calls": [],
                }
            }],
            "usage": {"prompt_tokens": 10, "completion_tokens": 25, "total_tokens": 35},
        }
        with patch.object(provider, "_post_http", new=AsyncMock(return_value=mock_payload)):
            res = await provider.complete(messages=[{"role": "user", "content": "Hi"}])
            assert res.content == "Clean answer"
            assert "Thinking trace" in res.thinking
            assert res.thinking_tokens > 0

    @pytest.mark.asyncio
    async def test_local_llama_extract_thinking_unclosed_tag(self):
        """Unclosed <think> tag extracts thinking while preserving content prefix."""
        provider = LocalLlamaProvider(base_url="http://127.0.0.1:8080")
        mock_payload = {
            "choices": [{
                "message": {
                    "role": "assistant",
                    "content": "Prefix text.<think>Unfinished thinking trace",
                    "tool_calls": [],
                }
            }]
        }
        with patch.object(provider, "_post_http", new=AsyncMock(return_value=mock_payload)):
            res = await provider.complete(messages=[{"role": "user", "content": "Test"}])
            assert res.content == "Prefix text."
            assert res.thinking == "Unfinished thinking trace"

    @pytest.mark.asyncio
    async def test_local_llama_extract_reasoning_content_delta(self):
        """Responses with reasoning_content (DeepSeek/Spark format) are parsed into thinking."""
        provider = LocalLlamaProvider(base_url="http://127.0.0.1:8080")
        mock_payload = {
            "choices": [{
                "message": {
                    "role": "assistant",
                    "content": "Clean answer",
                    "reasoning_content": "DeepSeek native reasoning",
                    "tool_calls": [],
                }
            }]
        }
        with patch.object(provider, "_post_http", new=AsyncMock(return_value=mock_payload)):
            res = await provider.complete(messages=[{"role": "user", "content": "Test"}])
            assert res.content == "Clean answer"
            assert res.thinking == "DeepSeek native reasoning"

    @pytest.mark.asyncio
    async def test_local_llama_extract_tool_calls(self):
        """Tool calls are extracted from OpenAI-compatible message structure."""
        provider = LocalLlamaProvider(base_url="http://127.0.0.1:8080")
        mock_payload = {
            "choices": [{
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [{"id": "call_1", "function": {"name": "finanza", "arguments": "{}"}}],
                }
            }]
        }
        with patch.object(provider, "_post_http", new=AsyncMock(return_value=mock_payload)):
            res = await provider.complete(messages=[{"role": "user", "content": "Fetch"}])
            assert len(res.tool_calls) == 1
            assert res.tool_calls[0]["function"]["name"] == "finanza"

    @pytest.mark.asyncio
    async def test_local_llama_on_demand_startup_banner(self):
        """On-demand startup prepends informational system banner."""
        supervisor = MagicMock()
        supervisor.ensure_running = AsyncMock(return_value=MagicMock(just_started=True, startup_duration=1.2))
        supervisor.state = "STOPPED"
        provider = LocalLlamaProvider(supervisor=supervisor)

        with patch.object(provider, "_post_http", new=AsyncMock(return_value={"choices": [{"message": {"content": "OK"}}]})):
            res = await provider.complete(messages=[{"role": "user", "content": "Hi"}])
            assert any("avvio on-demand" in b.lower() or "avviato su richiesta" in b.lower() for b in res.system_banners)


# ─── 3. External Providers (Gemini & OpenAI) ────────────────────────────────

class TestExternalProviders:
    @pytest.mark.asyncio
    async def test_gemini_provider_complete_mock(self):
        """Gemini provider parses Google GenAI format into normalized ProviderResponse."""
        provider = GeminiProvider(api_key="mock_key")
        with patch.object(provider, "_call_gemini_api", new=AsyncMock(return_value=("Gemini response", []))):
            res = await provider.complete(messages=[{"role": "user", "content": "Test"}])
            assert res.content == "Gemini response"
            assert res.thinking is None

    @pytest.mark.asyncio
    async def test_gemini_missing_api_key_raises_error(self):
        """Gemini provider raises ValueError when API key is missing or empty."""
        with pytest.raises(ValueError, match="API"):
            GeminiProvider(api_key="")

    @pytest.mark.asyncio
    async def test_openai_provider_complete_mock(self):
        """OpenAI provider parses chat completions into normalized ProviderResponse."""
        provider = OpenAIProvider(api_key="mock_key")
        with patch.object(provider, "_call_openai_api", new=AsyncMock(return_value=("OpenAI response", []))):
            res = await provider.complete(messages=[{"role": "user", "content": "Test"}])
            assert res.content == "OpenAI response"
            assert res.thinking is None

    @pytest.mark.asyncio
    async def test_openai_missing_api_key_raises_error(self):
        """OpenAI provider raises ValueError when API key is missing or empty."""
        with pytest.raises(ValueError, match="API"):
            OpenAIProvider(api_key="")


# ─── 4. Inline Notification Banners ─────────────────────────────────────────

class TestInlineSystemBanners:
    def test_banner_formatting(self):
        """Banners strictly adhere to markdown blockquote standards."""
        provider = LocalLlamaProvider()
        banner_info = provider.format_banner("Modello caricato: Qwen2.5", level="info")
        assert banner_info == "> ℹ️ [Sistema: Modello caricato: Qwen2.5]"

        banner_warn = provider.format_banner("Failover su Gemini Flash", level="warning")
        assert banner_warn == "> ⚠️ [Sistema: Failover su Gemini Flash]"

    @pytest.mark.asyncio
    async def test_hot_swap_prepends_banner(self):
        """Model hot-swap prepends informational banner."""
        supervisor = MagicMock()
        supervisor.ensure_running = AsyncMock(return_value=MagicMock(just_hotswapped=True, model_name="new_model"))
        provider = LocalLlamaProvider(supervisor=supervisor)
        with patch.object(provider, "_post_http", new=AsyncMock(return_value={"choices": [{"message": {"content": "Done"}}]})):
            res = await provider.complete(messages=[{"role": "user", "content": "Run"}])
            assert any("modello caricato" in b.lower() or "hot-swap" in b.lower() for b in res.system_banners)


# ─── 5. Provider Router & Agnostic Fallback ─────────────────────────────────

class TestProviderRouter:
    @pytest.mark.asyncio
    async def test_router_routes_to_local_llama(self):
        """Router dispatches local model keys to LocalLlamaProvider."""
        router = ProviderRouter()
        local_mock = MagicMock(spec=LocalLlamaProvider)
        local_mock.complete = AsyncMock(return_value=ProviderResponse(
            content="Llama ok", thinking=None, thinking_duration_s=0, thinking_tokens=0,
            tool_calls=[], system_banners=[], usage={}
        ))
        router.register_provider("local_llama", local_mock)

        res = await router.route_and_complete(model_key="local_llama/qwen", messages=[])
        assert res.content == "Llama ok"

    @pytest.mark.asyncio
    async def test_router_triggers_fallback_on_local_connection_error(self):
        """If local provider fails with connection error, router automatically falls back."""
        router = ProviderRouter()
        local_mock = MagicMock(spec=LocalLlamaProvider)
        local_mock.complete = AsyncMock(side_effect=ConnectionError("Local engine offline"))

        fallback_mock = MagicMock(spec=GeminiProvider)
        fallback_mock.complete = AsyncMock(return_value=ProviderResponse(
            content="Fallback answer", thinking=None, thinking_duration_s=0, thinking_tokens=0,
            tool_calls=[], system_banners=["> ⚠️ [Sistema: Failover su fallback]"], usage={}
        ))

        router.register_provider("local_llama", local_mock)
        router.register_provider("fallback", fallback_mock)

        res = await router.route_and_complete(model_key="local_llama/qwen", fallback_key="fallback", messages=[])
        assert res.content == "Fallback answer"
        assert any("failover" in b.lower() or "fallback" in b.lower() for b in res.system_banners)

    @pytest.mark.asyncio
    async def test_router_triggers_fallback_when_model_missing_on_disk(self):
        """If target local model is missing from SSD, router diverts to fallback with warning banner."""
        supervisor = MagicMock()
        supervisor.discover_models.return_value = {}  # Empty catalog
        router = ProviderRouter(supervisor=supervisor)

        fallback_mock = MagicMock(spec=GeminiProvider)
        fallback_mock.complete = AsyncMock(return_value=ProviderResponse(
            content="Fallback content", thinking=None, thinking_duration_s=0, thinking_tokens=0,
            tool_calls=[], system_banners=[], usage={}
        ))
        router.register_provider("gemini-2.5-flash:default", fallback_mock)

        res = await router.route_turn(
            model_key="missing-model-4b",
            fallback_key="gemini-2.5-flash:default",
            messages=[{"role": "user", "content": "Help"}],
            model_exists_on_disk=False,
        )
        assert res.content == "Fallback content"
        assert len(res.system_banners) == 1
        assert "⚠️ [Sistema: Fallback attivo" in res.system_banners[0]
        assert "missing-model-4b" in res.system_banners[0]

    @pytest.mark.asyncio
    async def test_router_diverts_to_fallback_in_standby_mode(self):
        """When supervisor is in STANDBY mode, router diverts to fallback without waking engine."""
        supervisor = MagicMock()
        supervisor.state = "STANDBY"
        router = ProviderRouter(supervisor=supervisor)

        fallback_mock = MagicMock(spec=GeminiProvider)
        fallback_mock.complete = AsyncMock(return_value=ProviderResponse(
            content="Standby response", thinking=None, thinking_duration_s=0, thinking_tokens=0,
            tool_calls=[], system_banners=[], usage={}
        ))
        router.register_provider("fallback", fallback_mock)

        res = await router.route_turn(
            model_key="spark-x2.6-4b",
            fallback_key="fallback",
            messages=[{"role": "user", "content": "Ping"}],
            model_exists_on_disk=True,
        )
        assert res.content == "Standby response"
        assert len(res.system_banners) == 1
        assert "STANDBY" in res.system_banners[0]
