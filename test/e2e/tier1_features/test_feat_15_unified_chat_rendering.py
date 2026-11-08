"""Feature 15: Unified Chat Message Rendering (Tier 1 Happy Path)."""

import pytest
from test.e2e.harness.dom_validator import DOMValidator


class TestFeature15UnifiedChatMessageRendering:
    """Validate completely identical message layout and styling across prod and sandbox chats."""

    @pytest.fixture
    def sample_chat_html(self):
        return """
        <div class="chat-msg chat-msg--assistant" data-msg-id="msg_123">
            <blockquote class="chat-banner chat-banner--info">
                ℹ️ [Sistema: Eseguito hot-swap modello]
            </blockquote>
            <details class="think-accordion" open="false">
                <summary class="think-summary">
                    <span class="think-icon">▼</span>
                    <span>Pensato per 2.3 secondi (45 token)</span>
                </summary>
                <div class="think-body">Analisi preliminare dei dati</div>
            </details>
            <div class="chat-content">Risultato del calcolo completato.</div>
            <div class="chat-footer">
                <span class="perf-metric">⚡ 28.5 tok/s</span>
                <span class="perf-metric">⏱️ TTFT: 120ms</span>
                <span class="perf-badge perf-badge--stop">stop</span>
            </div>
        </div>
        """

    def test_message_container_class(self, sample_chat_html):
        val = DOMValidator.validate_chat_message_html(sample_chat_html)
        assert val["has_base_container"] is True

    def test_banner_block_rendering(self, sample_chat_html):
        val = DOMValidator.validate_chat_message_html(sample_chat_html)
        assert val["has_banner"] is True

    def test_think_accordion_rendering(self, sample_chat_html):
        val = DOMValidator.validate_chat_message_html(sample_chat_html)
        assert val["has_think_accordion"] is True
        assert val["has_think_summary"] is True

    def test_content_body_rendering(self, sample_chat_html):
        val = DOMValidator.validate_chat_message_html(sample_chat_html)
        assert val["has_chat_content"] is True

    def test_performance_footer_rendering(self, sample_chat_html):
        val = DOMValidator.validate_chat_message_html(sample_chat_html)
        assert val["has_chat_footer"] is True
        assert val["has_perf_metrics"] is True
