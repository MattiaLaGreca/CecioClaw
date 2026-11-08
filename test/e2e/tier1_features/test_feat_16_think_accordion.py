"""Feature 16: Collapsible <think> Accordion (Tier 1 Happy Path)."""

import pytest
from test.e2e.harness.dom_validator import DOMValidator


class TestFeature16CollapsibleThinkAccordion:
    """Validate collapsible reasoning accordion displaying elapsed duration (s) and token count."""

    def test_extract_thinking_from_think_tags(self):
        raw = "<think>Questo è il ragionamento CoT</think>Questa è la risposta."
        res = DOMValidator.extract_thinking_blocks(raw)
        assert res["has_thinking"] is True
        assert res["thinking"] == "Questo è il ragionamento CoT"
        assert res["content"] == "Questa è la risposta."

    def test_extract_thinking_from_thought_tags(self):
        raw = "<thought>Pensiero interno</thought>Risposta visibile."
        res = DOMValidator.extract_thinking_blocks(raw)
        assert res["has_thinking"] is True
        assert res["thinking"] == "Pensiero interno"
        assert res["content"] == "Risposta visibile."

    def test_duration_and_token_summary_formatting(self):
        html = '<summary class="think-summary"><span>▼</span><span>Pensato per 1.5 secondi (32 token)</span></summary>'
        val = DOMValidator.validate_chat_message_html(html)
        assert val["think_duration_token_pattern"] is True

    def test_no_accordion_when_thinking_empty(self):
        raw = "Risposta diretta senza CoT."
        res = DOMValidator.extract_thinking_blocks(raw)
        assert res["has_thinking"] is False
        assert res["thinking"] == ""
        assert res["content"] == "Risposta diretta senza CoT."

    def test_accordion_details_summary_elements(self):
        html = '<details class="think-accordion" open="false"><summary class="think-summary">Pensato per 0.8 secondi (12 token)</summary><div class="think-body">Corpo</div></details>'
        val = DOMValidator.validate_chat_message_html(html)
        assert val["has_think_accordion"] is True
        assert val["has_think_summary"] is True
