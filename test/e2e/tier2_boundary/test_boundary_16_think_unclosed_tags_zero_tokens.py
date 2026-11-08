"""Feature 16: Collapsible <think> Accordion (Tier 2 Boundary & Edge Cases)."""

import pytest
from test.e2e.harness.dom_validator import DOMValidator


class TestBoundary16ThinkUnclosedTagsZeroTokens:
    """Validate boundary cases and unclosed tags in Collapsible <think> Accordion."""

    def test_unclosed_think_tag_extracts_cleanly(self):
        raw = "Prefisso <think>Questo tag non ha chiusura e continua fino alla fine"
        res = DOMValidator.extract_thinking_blocks(raw)
        assert res["has_thinking"] is True
        assert res.get("unclosed") is True
        assert "Questo tag non ha chiusura" in res["thinking"]
        assert res["content"] == "Prefisso"

    def test_empty_think_tags(self):
        raw = "<think></think>Risposta effettiva"
        res = DOMValidator.extract_thinking_blocks(raw)
        assert res["has_thinking"] is True
        assert res["thinking"] == ""
        assert res["content"] == "Risposta effettiva"

    def test_think_with_only_whitespace(self):
        raw = "<think>   \n\t  </think>Risposta effettiva"
        res = DOMValidator.extract_thinking_blocks(raw)
        assert res["has_thinking"] is True
        assert res["thinking"] == ""
        assert res["content"] == "Risposta effettiva"

    def test_case_insensitive_think_tags(self):
        raw = "<THINK>Ragionamento in maiuscolo</THINK>Contenuto"
        res = DOMValidator.extract_thinking_blocks(raw)
        assert res["has_thinking"] is True
        assert res["thinking"] == "Ragionamento in maiuscolo"
        assert res["content"] == "Contenuto"

    def test_multiline_reasoning_extraction(self):
        raw = "<think>\nLinea 1\nLinea 2\n</think>\nRisposta"
        res = DOMValidator.extract_thinking_blocks(raw)
        assert "Linea 1" in res["thinking"]
        assert "Linea 2" in res["thinking"]
        assert res["content"] == "Risposta"
