"""Adversarial stress-testing and boundary verification for Milestone 3 Modular Providers.

Authored by m3_challenger_2 for empirical gate verification.
Covers:
1. Thinking Extraction Stress-Testing (nested, unclosed, empty, alternative, non-thinking tags, content preservation)
2. Provider Response & Banner Rendering Stress-Testing (special characters, HTML, markdown, mixed formatting, idempotency)
3. Provider Router Failover Stress-Testing (httpx errors, ConnectionError, RuntimeError, double failures, SSD missing, standby)
4. Cloud Providers Validation (Gemini and OpenAI API key validation)
"""

from unittest.mock import AsyncMock, MagicMock, patch
import httpx
import pytest

from core.providers.base import BaseInferenceProvider, ProviderResponse, SamplingProfile
from core.providers.gemini import GeminiProvider
from core.providers.local_llama import LocalLlamaProvider
from core.providers.openai import OpenAIProvider
from core.providers.router import ProviderRouter


# ══════════════════════════════════════════════════════════════════════════════
# 1. Thinking Extraction Stress-Testing
# ══════════════════════════════════════════════════════════════════════════════

class TestAdversarialThinkingExtraction:
    """Stress-test extraction of thinking and CoT blocks against adversarial texts."""

    def test_nested_think_tags_behavior(self):
        """Test extraction behavior on nested <think> tags.

        With secondary pass stripping stray think/thought tags, clean content is free of orphan tags.
        """
        provider = LocalLlamaProvider()
        nested_text = "<think>outer <think>inner</think></think>Final answer"
        clean, thinking = provider._extract_thinking(nested_text)

        # The non-greedy regex matches '<think>outer <think>inner</think>'
        assert thinking == "outer <think>inner"
        # Secondary pass strips the orphan </think> tag
        assert clean == "Final answer"

    def test_unclosed_think_tag_at_start(self):
        """Unclosed <think> tag at the start of text: entire text is captured as thinking."""
        provider = LocalLlamaProvider()
        raw = "<think>This is an ongoing thinking trace that was never closed"
        clean, thinking = provider._extract_thinking(raw)
        assert clean == ""
        assert thinking == "This is an ongoing thinking trace that was never closed"

    def test_unclosed_think_tag_in_middle(self):
        """Unclosed <think> tag in the middle of text: prefix is clean, suffix is thinking."""
        provider = LocalLlamaProvider()
        raw = "User answer preview text.\n<think>In-progress stream without closure..."
        clean, thinking = provider._extract_thinking(raw)
        assert clean == "User answer preview text."
        assert thinking == "In-progress stream without closure..."

    def test_unclosed_think_tag_at_end(self):
        """Unclosed <think> tag at the exact end of text: prefix is clean, thinking is empty string."""
        provider = LocalLlamaProvider()
        raw = "Clean response without anything following.<think>"
        clean, thinking = provider._extract_thinking(raw)
        assert clean == "Clean response without anything following."
        assert thinking == ""

    def test_unclosed_think_tag_at_end_with_whitespace(self):
        """Unclosed <think> tag at end with trailing whitespace."""
        provider = LocalLlamaProvider()
        raw = "Clean response.<think>   \n\t  "
        clean, thinking = provider._extract_thinking(raw)
        assert clean == "Clean response."
        assert thinking == ""

    def test_empty_think_tags(self):
        """Empty <think></think> tags: clean content is preserved, thinking is empty string."""
        provider = LocalLlamaProvider()
        raw = "<think></think>Clean answer content"
        clean, thinking = provider._extract_thinking(raw)
        assert clean == "Clean answer content"
        assert thinking == ""

        # And verify rendering does not produce an empty <think></think>
        resp = ProviderResponse(content=clean, thinking=thinking)
        rendered = resp.to_rendered_text()
        assert "<think></think>" not in rendered
        assert rendered == "Clean answer content"

    def test_empty_think_tags_with_internal_whitespace(self):
        """Tags with only whitespace: <think>   </think>."""
        provider = LocalLlamaProvider()
        raw = "<think>  \n\t  </think>Clean content"
        clean, thinking = provider._extract_thinking(raw)
        assert clean == "Clean content"
        assert thinking == ""

    def test_thought_tags_extraction(self):
        """Support <thought>...</thought> tags as used by certain reasoning models."""
        provider = LocalLlamaProvider()
        raw = "<thought>Thinking in alternative thought tag</thought>Clean answer"
        clean, thinking = provider._extract_thinking(raw)
        assert clean == "Clean answer"
        assert thinking == "Thinking in alternative thought tag"

    def test_unclosed_thought_tag(self):
        """Support unclosed <thought> tag."""
        provider = LocalLlamaProvider()
        raw = "Intro text.<thought>Unclosed thought stream"
        clean, thinking = provider._extract_thinking(raw)
        assert clean == "Intro text."
        assert thinking == "Unclosed thought stream"

    def test_non_thinking_tags_preserved_intact(self):
        """Non-thinking tags like <thinker>, <thinking>, <think, or math inequalities are NOT stripped."""
        provider = LocalLlamaProvider()

        # 1. <thinker>
        raw1 = "The sculpture <thinker> by Auguste Rodin is famous."
        clean1, thinking1 = provider._extract_thinking(raw1)
        assert clean1 == raw1
        assert thinking1 is None

        # 2. <thinking>
        raw2 = "Engaging in <thinking> deeply about system design."
        clean2, thinking2 = provider._extract_thinking(raw2)
        assert clean2 == raw2
        assert thinking2 is None

        # 3. <think without closing bracket
        raw3 = "I <think this might be a problem if parsed loosely."
        clean3, thinking3 = provider._extract_thinking(raw3)
        assert clean3 == raw3
        assert thinking3 is None

        # 4. Math inequalities: x < y and z > w
        raw4 = "Check if value < think_limit and threshold > 10."
        clean4, thinking4 = provider._extract_thinking(raw4)
        assert clean4 == raw4
        assert thinking4 is None

    def test_content_preservation_complex_multiline_and_unicode(self):
        """Verify that multiline content with Unicode, emoji, code blocks is preserved without corruption."""
        provider = LocalLlamaProvider()
        raw = (
            "Ecco la soluzione richiesta:\n"
            "```python\ndef solve(x):\n    return x * 2\n```\n"
            "<think>\n"
            "Ragiono in italiano 🧠.\n"
            "Calcolo la complessità O(1) e verifico i casi limite.\n"
            "</think>\n"
            "Spero che la risposta sia chiara! 🚀 Ciao."
        )
        clean, thinking = provider._extract_thinking(raw)
        assert "Ecco la soluzione richiesta:" in clean
        assert "```python\ndef solve(x):\n    return x * 2\n```" in clean
        assert "Spero che la risposta sia chiara! 🚀 Ciao." in clean
        assert "<think>" not in clean
        assert "</think>" not in clean
        assert "Ragiono in italiano 🧠." in thinking
        assert "Calcolo la complessità O(1)" in thinking

    def test_case_insensitivity_of_think_tags(self):
        """Case variations: <THINK>, <Thought>, <Think>...</think> are all supported."""
        provider = LocalLlamaProvider()

        # Upper case
        c1, t1 = provider._extract_thinking("<THINK>all upper</THINK>clean")
        assert c1 == "clean"
        assert t1 == "all upper"

        # Mixed case
        c2, t2 = provider._extract_thinking("<Thought>Mixed Case</Thought>clean")
        assert c2 == "clean"
        assert t2 == "Mixed Case"

        # Mismatched casing between open and close
        c3, t3 = provider._extract_thinking("<think>mismatched open close</THINK>clean")
        assert c3 == "clean"
        assert t3 == "mismatched open close"

    def test_multiple_separate_think_blocks_behavior(self):
        """With multiple separate <think> blocks, first block is captured as thinking,
        and secondary pass strips tags from clean content.
        """
        provider = LocalLlamaProvider()
        raw = "<think>first block</think>middle answer<think>second block</think>final answer"
        clean, thinking = provider._extract_thinking(raw)
        assert thinking == "first block"
        assert clean == "middle answersecond blockfinal answer"

    @pytest.mark.asyncio
    async def test_native_reasoning_content_takes_precedence_over_tags(self):
        """When message contains both reasoning_content and <think> in content:
        reasoning_content is used as thinking, leaving content unstripped.
        """
        provider = LocalLlamaProvider()
        payload = {
            "choices": [{
                "message": {
                    "content": "<think>tag reasoning</think>Visible answer",
                    "reasoning_content": "native API reasoning trace",
                }
            }]
        }
        with patch.object(provider, "_post_http", new=AsyncMock(return_value=payload)):
            res = await provider.complete(messages=[])
            assert res.thinking == "native API reasoning trace"
            assert res.content == "<think>tag reasoning</think>Visible answer"

    @pytest.mark.asyncio
    async def test_empty_choices_and_missing_keys_graceful_handling(self):
        """Empty choices list or missing message fields gracefully defaults to empty strings."""
        provider = LocalLlamaProvider()
        payload = {"choices": []}
        with patch.object(provider, "_post_http", new=AsyncMock(return_value=payload)):
            res = await provider.complete(messages=[])
            assert res.content == ""
            assert res.thinking is None
            assert res.tool_calls == []
            assert res.system_banners == []


# ══════════════════════════════════════════════════════════════════════════════
# 2. Provider Response & Banner Rendering Stress-Testing
# ══════════════════════════════════════════════════════════════════════════════

class TestAdversarialBannerRendering:
    """Stress-test banner rendering, idempotency, special characters, and formatting."""

    def test_empty_and_whitespace_banners_filtered_out(self):
        """Empty, whitespace-only, or None banners are omitted and do not produce stray blockquotes."""
        resp = ProviderResponse(
            content="Risposta",
            system_banners=["", "   ", "\t\n", None, "   \n  "],
        )
        rendered = resp.to_rendered_text()
        assert rendered == "Risposta"
        assert ">" not in rendered

    def test_mixed_preformatted_and_bare_banners_no_double_blockquotes(self):
        """Mixed preformatted ('> ℹ️ ...') and bare ('ℹ️ ...') banners render without '> > '."""
        banners = [
            "> ℹ️ [Sistema: Banner pre-formattato standard]",
            "ℹ️ [Sistema: Banner senza freccia]",
            "> ⚠️ [Sistema: Warning pre-formattato]",
            ">NoSpaceAfterArrow [Sistema: Senza spazio]",
            ">  ExtraSpaceAfterArrow [Sistema: Due spazi]",
            "Bare warning without icon",
        ]
        resp = ProviderResponse(content="Corpo testo", system_banners=banners)
        rendered = resp.to_rendered_text()

        # Crucial invariant: NO double blockquotes ever
        assert "> >" not in rendered
        assert ">  >" not in rendered

        # All banners must be rendered with a leading '> '
        for line in rendered.split("\n\n")[:-1]:  # Exclude content part
            assert line.startswith("> ")

    def test_special_characters_and_symbols_in_banners(self):
        """Banners with symbols, punctuation, quotes, backslashes, and emojis."""
        raw_banner = "ℹ️ [Sistema: Attenzione! @#$%^&*()_+~`|}{[]:;?><,./'\" 🚀 🔥 🤖]"
        resp = ProviderResponse(content="OK", system_banners=[raw_banner])
        rendered = resp.to_rendered_text()
        assert "> ℹ️ [Sistema: Attenzione! @#$%^&*()_+~`|}{[]:;?><,./'\" 🚀 🔥 🤖]" in rendered

    def test_html_and_markdown_tags_in_banners(self):
        """Banners containing HTML (<script>, <b>) or markdown (**bold**, `code`)."""
        banner_html = "<script>alert('xss')</script> and <b>bold text</b>"
        banner_md = "**Attenzione**: errore in `supervisor.ensure_running()`"
        resp = ProviderResponse(content="Fine", system_banners=[banner_html, banner_md])
        rendered = resp.to_rendered_text()
        assert f"> {banner_html}" in rendered
        assert f"> {banner_md}" in rendered

    def test_multiline_banner_rendering(self):
        """Multi-line banners are rendered without crashing."""
        multiline_banner = "Riga 1 dell'avviso\nRiga 2 dell'avviso"
        resp = ProviderResponse(content="Test", system_banners=[multiline_banner])
        rendered = resp.to_rendered_text()
        assert "Riga 1 dell'avviso" in rendered
        assert "Riga 2 dell'avviso" in rendered
        assert "> >" not in rendered

    def test_format_banner_idempotency_and_level_handling(self):
        """BaseInferenceProvider.format_banner correctly handles various input shapes."""
        # Bare text
        b1 = BaseInferenceProvider.format_banner("Modello avviato", level="info")
        assert b1 == "> ℹ️ [Sistema: Modello avviato]"

        # Text with already existing [Sistema: ...]
        b2 = BaseInferenceProvider.format_banner("[Sistema: Già formattato]", level="warning")
        assert b2 == "> ⚠️ [Sistema: Già formattato]"

        # Text with generic bracket [...]
        b3 = BaseInferenceProvider.format_banner("[Messaggio generico]", level="info")
        assert b3 == "> ℹ️ [Sistema: Messaggio generico]"

        # Text already starting with > icon
        b4 = BaseInferenceProvider.format_banner("> ℹ️ [Sistema: Completo]", level="info")
        assert b4 == "> ℹ️ [Sistema: Completo]"


# ══════════════════════════════════════════════════════════════════════════════
# 3. Provider Router Failover Stress-Testing
# ══════════════════════════════════════════════════════════════════════════════

class TestAdversarialRouterFailover:
    """Stress-test ProviderRouter failover across various network, HTTP, and runtime errors."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize("error_instance", [
        httpx.ConnectError("Connection refused by peer at 127.0.0.1:8080"),
        httpx.TimeoutException("Read timed out after 120s"),
        httpx.HTTPStatusError("500 Server Error", request=MagicMock(), response=MagicMock(status_code=500)),
        ConnectionError("Local engine offline at http://127.0.0.1:8080"),
        RuntimeError("Unexpected native engine memory fault"),
    ])
    async def test_router_cleanly_falls_back_on_all_primary_errors(self, error_instance):
        """Verify router intercepts all connection, timeout, HTTP 500, and runtime errors and executes fallback."""
        router = ProviderRouter()

        primary_mock = AsyncMock(spec=LocalLlamaProvider)
        primary_mock.complete = AsyncMock(side_effect=error_instance)

        fallback_mock = AsyncMock(spec=GeminiProvider)
        fallback_mock.complete = AsyncMock(return_value=ProviderResponse(
            content="Fallback completion success",
            thinking=None,
            thinking_duration_s=0.0,
            thinking_tokens=0,
            tool_calls=[],
            system_banners=[],
            usage={"total_tokens": 50},
        ))

        router.register_provider("primary_llama", primary_mock)
        router.register_provider("fallback_cloud", fallback_mock)

        res = await router.route_and_complete(
            model_key="primary_llama",
            fallback_key="fallback_cloud",
            messages=[{"role": "user", "content": "Adversarial test prompt"}],
        )

        # Primary was called and raised
        assert primary_mock.complete.called
        # Fallback was executed and returned response
        assert fallback_mock.complete.called
        assert res.content == "Fallback completion success"
        # Warning banner is attached
        assert len(res.system_banners) == 1
        assert "⚠️ [Sistema: Fallback attivo su fallback_cloud" in res.system_banners[0]
        # Banner mentions the failure reason
        assert str(error_instance) in res.system_banners[0]

    @pytest.mark.asyncio
    async def test_router_double_failure_behavior(self):
        """When primary fails AND fallback provider also fails (double failure):

        We verify that a descriptive ConnectionError detailing both failures is raised.
        """
        router = ProviderRouter()

        primary_mock = AsyncMock(spec=LocalLlamaProvider)
        primary_mock.complete = AsyncMock(side_effect=ConnectionError("Primary engine offline"))

        fallback_mock = AsyncMock(spec=OpenAIProvider)
        fallback_mock.complete = AsyncMock(side_effect=RuntimeError("Fallback quota exceeded 429"))

        router.register_provider("primary_llama", primary_mock)
        router.register_provider("fallback_openai", fallback_mock)

        with pytest.raises(ConnectionError) as exc_info:
            await router.route_and_complete(
                model_key="primary_llama",
                fallback_key="fallback_openai",
                messages=[{"role": "user", "content": "Double failure test"}],
            )

        err = exc_info.value
        assert "Double failover failure" in str(err)
        assert "primary_llama" in str(err)
        assert "Primary engine offline" in str(err)
        assert "fallback_openai" in str(err)
        assert "Fallback quota exceeded 429" in str(err)
        assert err.__cause__ is not None
        assert isinstance(err.__cause__, RuntimeError)

    @pytest.mark.asyncio
    async def test_router_missing_model_on_disk_skips_primary_and_attaches_warning_banner(self):
        """When model_exists_on_disk=False: primary must NOT be called, fallback executes with warning banner."""
        router = ProviderRouter()

        primary_mock = AsyncMock(spec=LocalLlamaProvider)
        primary_mock.complete = AsyncMock(return_value=ProviderResponse(content="Should not be called"))

        fallback_mock = AsyncMock(spec=GeminiProvider)
        fallback_mock.complete = AsyncMock(return_value=ProviderResponse(
            content="Fallback content due to missing file",
            system_banners=[],
        ))

        router.register_provider("missing_model_key", primary_mock)
        router.register_provider("fallback_provider", fallback_mock)

        res = await router.route_and_complete(
            model_key="missing_model_key",
            fallback_key="fallback_provider",
            messages=[{"role": "user", "content": "Test missing"}],
            model_exists_on_disk=False,
        )

        assert not primary_mock.complete.called
        assert fallback_mock.complete.called
        assert res.content == "Fallback content due to missing file"
        assert len(res.system_banners) == 1
        assert "⚠️ [Sistema: Fallback attivo su fallback_provider" in res.system_banners[0]
        assert "non presente su SSD" in res.system_banners[0]

    @pytest.mark.asyncio
    async def test_router_standby_mode_skips_primary_and_diverts_immediately(self):
        """When supervisor is in STANDBY mode: primary must NOT be called, fallback executes immediately."""
        supervisor = MagicMock()
        supervisor.state = "STANDBY"
        router = ProviderRouter(supervisor=supervisor)

        primary_mock = AsyncMock(spec=LocalLlamaProvider)
        primary_mock.complete = AsyncMock(return_value=ProviderResponse(content="Should not be called"))

        fallback_mock = AsyncMock(spec=GeminiProvider)
        fallback_mock.complete = AsyncMock(return_value=ProviderResponse(
            content="Fallback content due to standby",
            system_banners=[],
        ))

        router.register_provider("local_model", primary_mock)
        router.register_provider("fallback_model", fallback_mock)

        res = await router.route_and_complete(
            model_key="local_model",
            fallback_key="fallback_model",
            messages=[{"role": "user", "content": "Test standby"}],
            model_exists_on_disk=True,
        )

        assert not primary_mock.complete.called
        assert fallback_mock.complete.called
        assert res.content == "Fallback content due to standby"
        assert len(res.system_banners) == 1
        assert "STANDBY" in res.system_banners[0]

    @pytest.mark.asyncio
    async def test_router_no_fallback_configured_raises_primary_error_directly(self):
        """When primary fails and fallback_key is None, the original primary exception is raised directly."""
        router = ProviderRouter()
        primary_mock = AsyncMock(spec=LocalLlamaProvider)
        primary_mock.complete = AsyncMock(side_effect=ConnectionError("Primary failed with no fallback"))

        router.register_provider("only_primary", primary_mock)

        with pytest.raises(ConnectionError, match="Primary failed with no fallback"):
            await router.route_and_complete(
                model_key="only_primary",
                fallback_key=None,
                messages=[],
            )

    @pytest.mark.asyncio
    async def test_router_unregistered_fallback_key_raises_value_error(self):
        """When fallback_key is unresolvable, router._execute_fallback must not re-invoke
        the crashed primary provider, and instead raises ValueError immediately.
        """
        router = ProviderRouter()
        primary_mock = AsyncMock(spec=LocalLlamaProvider)
        primary_mock.complete = AsyncMock(side_effect=RuntimeError("Primary crashed"))

        router.register_provider("primary", primary_mock)

        with pytest.raises(ValueError, match="not found in registered providers"):
            await router.route_and_complete(
                model_key="primary",
                fallback_key="non_existent_fallback",
                messages=[],
            )

        # Primary was only called once, never re-invoked
        assert primary_mock.complete.call_count == 1


# ══════════════════════════════════════════════════════════════════════════════
# 4. Cloud Providers Validation
# ══════════════════════════════════════════════════════════════════════════════

class TestAdversarialCloudProviders:
    """Stress-test Gemini and OpenAI provider constructors and API key validations."""

    def test_gemini_empty_and_whitespace_keys_raise_value_error(self, monkeypatch):
        """GeminiProvider raises ValueError on empty, whitespace, or missing API keys."""
        monkeypatch.delenv("GEMINI_API_KEY", raising=False)

        # 1. Empty string
        with pytest.raises(ValueError, match="GEMINI_API_KEY"):
            GeminiProvider(api_key="")

        # 2. Whitespace only
        with pytest.raises(ValueError, match="GEMINI_API_KEY"):
            GeminiProvider(api_key="    ")

        # 3. None with unset env var
        with pytest.raises(ValueError, match="GEMINI_API_KEY"):
            GeminiProvider(api_key=None)

    def test_openai_empty_and_whitespace_keys_raise_value_error(self, monkeypatch):
        """OpenAIProvider raises ValueError on empty, whitespace, or missing API keys."""
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)

        # 1. Empty string
        with pytest.raises(ValueError, match="OPENAI_API_KEY"):
            OpenAIProvider(api_key="")

        # 2. Whitespace only
        with pytest.raises(ValueError, match="OPENAI_API_KEY"):
            OpenAIProvider(api_key="   \t\n")

        # 3. None with unset env var
        with pytest.raises(ValueError, match="OPENAI_API_KEY"):
            OpenAIProvider(api_key=None)

    def test_cloud_providers_valid_keys_strip_whitespace(self):
        """Valid keys are stored stripped and do not raise."""
        gemini = GeminiProvider(api_key="  gemini-secret-key-123  ")
        assert gemini.api_key == "gemini-secret-key-123"

        openai = OpenAIProvider(api_key="  sk-openai-key-456  ")
        assert openai.api_key == "sk-openai-key-456"
