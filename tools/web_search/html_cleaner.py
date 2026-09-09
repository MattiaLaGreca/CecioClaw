"""HTML to clean text extractor using Python standard library html.parser.

Features:
- Strips script, style, noscript, nav, footer, header, svg, form, iframe, etc.
- Preserves structure: Markdown-style headings (#, ##), paragraphs, lists (- ), line breaks.
- Unescapes HTML entities and normalizes whitespace.
- Supports controlled truncation with max_chars and an explicit truncation footer.
"""

import html
import re
from html.parser import HTMLParser
from typing import Optional

IGNORED_TAGS = {
    "script",
    "style",
    "noscript",
    "nav",
    "footer",
    "header",
    "svg",
    "form",
    "iframe",
    "head",
    "template",
    "aside",
    "object",
    "embed",
    "canvas",
    "select",
    "option",
    "button",
    "menu",
}

BLOCK_TAGS = {
    "p",
    "div",
    "section",
    "article",
    "blockquote",
    "pre",
    "tr",
    "table",
    "ul",
    "ol",
}


class HTMLTextExtractor(HTMLParser):
    """Resilient HTML text extractor based on Python's native HTMLParser."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self._chunks = []
        self._ignored_depth = 0
        self._pending_heading = None

    def handle_starttag(self, tag: str, attrs):
        tag = tag.lower()
        if tag in IGNORED_TAGS:
            self._ignored_depth += 1
            return

        if self._ignored_depth > 0:
            return

        if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            level = int(tag[1])
            self._ensure_newline()
            self._pending_heading = "#" * level + " "
        elif tag == "p":
            self._ensure_double_newline()
        elif tag in BLOCK_TAGS:
            self._ensure_newline()
        elif tag == "br":
            self._chunks.append("\n")
        elif tag == "hr":
            self._ensure_newline()
            self._chunks.append("---\n")
        elif tag == "li":
            self._ensure_newline()
            self._chunks.append("- ")

    def handle_endtag(self, tag: str):
        tag = tag.lower()
        if tag in IGNORED_TAGS:
            if self._ignored_depth > 0:
                self._ignored_depth -= 1
            return

        if self._ignored_depth > 0:
            return

        if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self._pending_heading = None
            self._ensure_newline()
        elif tag == "p":
            self._ensure_double_newline()
        elif tag in BLOCK_TAGS or tag == "li":
            self._ensure_newline()

    def handle_data(self, data: str):
        if self._ignored_depth > 0:
            return

        if self._pending_heading:
            self._chunks.append(self._pending_heading)
            self._pending_heading = None

        self._chunks.append(data)

    def _ensure_newline(self):
        if self._chunks and not self._chunks[-1].endswith("\n"):
            self._chunks.append("\n")

    def _ensure_double_newline(self):
        if not self._chunks:
            return
        last = self._chunks[-1]
        if last.endswith("\n\n"):
            return
        if last.endswith("\n"):
            self._chunks.append("\n")
        else:
            self._chunks.append("\n\n")

    def get_text(self) -> str:
        raw_text = "".join(self._chunks)
        # Normalize and clean lines
        lines = []
        for line in raw_text.splitlines():
            clean_line = re.sub(r"[ \t]+", " ", line).strip()
            lines.append(clean_line)

        cleaned = "\n".join(lines)
        # Collapse 3 or more newlines to double newline
        cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
        return cleaned.strip()


def clean_html(html_content: str, max_chars: Optional[int] = None) -> str:
    """Extract clean readable text from HTML content.

    Args:
        html_content: Raw HTML text.
        max_chars: Optional character limit. If exceeded, the text is truncated
                   with a clear marker.

    Returns:
        Cleaned plain text extracted from HTML.
    """
    if not html_content or not isinstance(html_content, str):
        return ""

    try:
        extractor = HTMLTextExtractor()
        extractor.feed(html_content)
        extractor.close()
        text = extractor.get_text()
    except Exception:
        # Resilient fallback: regex tag strip if parser fails
        text = re.sub(r"<[^>]+>", " ", html_content)
        text = html.unescape(text)
        text = re.sub(r"\s+", " ", text).strip()

    if max_chars is not None and max_chars > 0 and len(text) > max_chars:
        text = text[:max_chars].rstrip() + f"\n\n[... Contenuto troncato a {max_chars} caratteri ...]"

    return text
