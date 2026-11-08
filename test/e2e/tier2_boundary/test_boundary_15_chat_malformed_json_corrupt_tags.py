"""Feature 15: Unified Chat Message Rendering (Tier 2 Boundary & Edge Cases)."""

import pytest
from test.e2e.harness.dom_validator import DOMValidator


class TestBoundary15ChatMalformedJSONCorruptTags:
    """Validate boundary cases and corrupt tag handling in Unified Chat."""

    def test_message_with_unclosed_html_tags(self):
        html = '<div class="chat-msg chat-msg--assistant"><div class="chat-content"><b>Test unclosed'
        val = DOMValidator.validate_chat_message_html(html)
        assert val["has_base_container"] is True
        assert val["has_chat_content"] is True

    def test_message_without_banner_is_valid(self):
        html = '<div class="chat-msg chat-msg--assistant"><div class="chat-content">Clean</div></div>'
        val = DOMValidator.validate_chat_message_html(html)
        assert val["has_banner"] is False
        assert val["has_base_container"] is True

    def test_message_without_think_accordion_is_valid(self):
        html = '<div class="chat-msg chat-msg--assistant"><div class="chat-content">Direct text</div></div>'
        val = DOMValidator.validate_chat_message_html(html)
        assert val["has_think_accordion"] is False
        assert val["has_chat_content"] is True

    def test_message_with_corrupt_msg_id(self):
        html = '<div class="chat-msg chat-msg--assistant" data-msg-id=""><div class="chat-content">Msg</div></div>'
        val = DOMValidator.validate_chat_message_html(html)
        assert val["has_base_container"] is True

    def test_message_with_extra_classes(self):
        html = '<div class="chat-msg chat-msg--assistant chat-msg--highlight" data-msg-id="1"><div class="chat-content">Hi</div></div>'
        val = DOMValidator.validate_chat_message_html(html)
        assert val["has_base_container"] is True
