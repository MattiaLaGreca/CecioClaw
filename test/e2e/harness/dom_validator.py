"""DOM and UI Asset structure validator for Zero-npm SPA and Unified Chat."""

import re
from pathlib import Path
from typing import Dict, Any, List


class DOMValidator:
    """Validates HTML/DOM and CSS token conformance for CecioClaw Web Station."""

    @staticmethod
    def validate_chat_message_html(html_str: str) -> Dict[str, Any]:
        """Validate structure of a rendered unified chat message per R2/Master Plan §5.2."""
        results = {
            "has_base_container": bool(re.search(r'class="[^"]*chat-msg[^"]*"', html_str)),
            "has_banner": bool(re.search(r'class="[^"]*chat-banner[^"]*"', html_str)),
            "has_think_accordion": bool(re.search(r'<details[^>]*class="[^"]*think-accordion[^"]*"', html_str)),
            "has_think_summary": bool(re.search(r'<summary[^>]*class="[^"]*think-summary[^"]*"', html_str)),
            "think_duration_token_pattern": bool(re.search(r'Pensato per\s+[\d\.]+\s+secondi\s+\(\d+\s+token\)', html_str)),
            "has_chat_content": bool(re.search(r'class="[^"]*chat-content[^"]*"', html_str)),
            "has_chat_footer": bool(re.search(r'class="[^"]*chat-footer[^"]*"', html_str)),
            "has_perf_metrics": bool(re.search(r'class="[^"]*perf-metric[^"]*"', html_str)),
        }
        return results

    @staticmethod
    def extract_thinking_blocks(raw_text: str) -> Dict[str, Any]:
        """Validate reasoning extraction logic from raw LLM output."""
        pattern = r"<(?:think|thought)>(.*?)</(?:think|thought)>"
        match = re.search(pattern, raw_text, re.DOTALL | re.IGNORECASE)
        if match:
            thinking = match.group(1).strip()
            content = re.sub(pattern, "", raw_text, flags=re.DOTALL | re.IGNORECASE).strip()
            return {"has_thinking": True, "thinking": thinking, "content": content}

        # Check for unclosed tag
        unclosed = re.search(r"<(?:think|thought)>(.*)", raw_text, re.DOTALL | re.IGNORECASE)
        if unclosed:
            prefix = raw_text[: unclosed.start()].strip()
            remainder = unclosed.group(1).strip()
            return {"has_thinking": True, "thinking": remainder, "content": prefix, "unclosed": True}

        return {"has_thinking": False, "thinking": "", "content": raw_text.strip()}

    @staticmethod
    def validate_static_assets(static_root: Path) -> Dict[str, bool]:
        """Check all required zero-npm SPA assets exist on disk."""
        static_root = Path(static_root)
        index_html = static_root / "index.html"
        web_dir = static_root / "web"

        required_files = [
            index_html,
            web_dir / "tokens.css",
            web_dir / "components.css",
            web_dir / "monitor_app.css",
            web_dir / "monitor_app.js",
            web_dir / "sprite.svg",
        ]
        status = {p.name: p.exists() for p in required_files}
        fonts_dir = web_dir / "fonts"
        status["fonts_dir"] = fonts_dir.is_dir() and len(list(fonts_dir.glob("*.woff2"))) > 0
        return status
