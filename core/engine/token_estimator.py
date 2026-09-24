"""Heuristic Token Estimator and Pre-flight Saturation Guard."""

import json
import math
import logging
from typing import List, Dict, Any, Optional, Tuple

logger = logging.getLogger("cecioclaw.engine.tokens")


class TokenEstimator:
    """Estimates token usage for texts, messages, and full context windows.
    
    Uses a zero-dependency conservative heuristic calibrated for Italian and code:
    tokens ≈ ceil(chars / 3.5) + 4 tokens per message.
    Optionally leverages tiktoken if available in the environment.
    """

    CHARS_PER_TOKEN = 3.5
    MESSAGE_OVERHEAD_TOKENS = 4
    SYSTEM_PROMPT_EXTRA_TOKENS = 3

    def __init__(self, use_tiktoken: bool = True) -> None:
        """Initialize TokenEstimator with optional tiktoken backend.

        Args:
            use_tiktoken: Whether to attempt loading tiktoken cl100k_base encoding.
        """
        self._tiktoken_encoding = None
        if use_tiktoken:
            try:
                import tiktoken
                # cl100k_base is standard for modern LLMs / OpenAI / LM Studio ChatML
                self._tiktoken_encoding = tiktoken.get_encoding("cl100k_base")
                logger.debug("TokenEstimator: tiktoken (cl100k_base) loaded successfully.")
            except Exception as e:
                logger.debug("TokenEstimator: tiktoken not available (%s), using heuristic fallback.", e)
                self._tiktoken_encoding = None

    def estimate_text(self, text: Optional[str]) -> int:
        """Estimate token count for a raw string.

        Args:
            text: Text to estimate token count for.

        Returns:
            Estimated number of tokens.
        """
        if not text:
            return 0
            
        text_str = str(text)
        if self._tiktoken_encoding:
            try:
                return len(self._tiktoken_encoding.encode(text_str))
            except Exception as e:
                logger.debug("tiktoken encode failed, falling back to heuristic: %s", e)

        return math.ceil(len(text_str) / self.CHARS_PER_TOKEN)

    def estimate_message(self, msg: Dict[str, Any]) -> int:
        """Estimate token count for a single message dictionary including ChatML overhead.

        Args:
            msg: Message dictionary with 'role', 'content', and optional 'tool_calls'.

        Returns:
            Estimated total tokens for the message.
        """
        if not isinstance(msg, dict):
            return 0

        tokens = self.MESSAGE_OVERHEAD_TOKENS
        tokens += self.estimate_text(msg.get("role", ""))

        if "name" in msg:
            tokens += self.estimate_text(msg.get("name", ""))

        if "content" in msg and msg["content"] is not None:
            tokens += self.estimate_text(str(msg["content"]))

        if "tool_call_id" in msg:
            tokens += self.estimate_text(str(msg["tool_call_id"]))

        tool_calls = msg.get("tool_calls")
        if tool_calls and isinstance(tool_calls, list):
            for tc in tool_calls:
                if not isinstance(tc, dict):
                    continue
                tokens += 4  # overhead for tool call envelope
                func = tc.get("function", {}) if isinstance(tc.get("function"), dict) else {}
                fname = func.get("name") or tc.get("name") or ""
                fargs = func.get("arguments") or tc.get("arguments") or ""
                if not isinstance(fargs, str):
                    try:
                        fargs = json.dumps(fargs, ensure_ascii=False)
                    except Exception:
                        fargs = str(fargs)
                tokens += self.estimate_text(fname)
                tokens += self.estimate_text(fargs)

        return tokens

    def estimate_tools_schema(self, tools_schemas: Optional[List[Dict[str, Any]]]) -> int:
        """Estimate token count overhead for tool schemas injected into the context.

        Args:
            tools_schemas: Optional list of tool schema dictionaries.

        Returns:
            Estimated tokens consumed by the tool schemas.
        """
        if not tools_schemas or not isinstance(tools_schemas, list):
            return 0

        try:
            raw_json = json.dumps(tools_schemas, ensure_ascii=False, separators=(',', ':'))
            # Schemas are formatted into the prompt; add 10 tokens for system framing overhead
            return self.estimate_text(raw_json) + 10
        except Exception as e:
            logger.debug("Failed to serialize tools schema for token estimation: %s", e)
            return 0

    def estimate_context(
        self,
        messages: List[Dict[str, Any]],
        tools_schemas: Optional[List[Dict[str, Any]]] = None,
    ) -> int:
        """Estimate the total token count of the full context payload.

        Args:
            messages: List of message dictionaries in the prompt.
            tools_schemas: Optional tool schemas exposed to the LLM.

        Returns:
            Total estimated tokens.
        """
        total = sum(self.estimate_message(m) for m in messages if isinstance(m, dict))
        if tools_schemas:
            total += self.estimate_tools_schema(tools_schemas)
        total += self.SYSTEM_PROMPT_EXTRA_TOKENS
        return total

    def estimate_messages(
        self,
        messages: List[Dict[str, Any]],
        tools_schemas: Optional[List[Dict[str, Any]]] = None,
    ) -> int:
        """Estimate token count for a list of messages.

        Args:
            messages: List of message dictionaries.
            tools_schemas: Optional tool schemas.

        Returns:
            Total estimated tokens.
        """
        return self.estimate_context(messages, tools_schemas)

    def truncate_tool_output(
        self,
        content: Optional[str],
        max_tokens: int,
        chars_per_token: Optional[float] = None,
    ) -> Tuple[str, bool]:
        """Truncate tool output preserving head and tail if it exceeds max_tokens.

        Args:
            content: Raw output string from tool execution.
            max_tokens: Maximum allowed token threshold for the output.
            chars_per_token: Optional heuristic ratio for character conversion.

        Returns:
            Tuple of (resulting_text, was_truncated).
        """
        if not content:
            return "", False

        content_str = str(content)
        current_tokens = self.estimate_text(content_str)
        if current_tokens <= max_tokens:
            return content_str, False

        cpt = chars_per_token or self.CHARS_PER_TOKEN
        max_chars = int(max_tokens * cpt)
        marker = f"\n\n[OUTPUT TRONCATO PER ECCESSO TOKEN: stimati {current_tokens} > limite {max_tokens}]\n\n"

        if max_chars <= len(marker):
            return marker.strip(), True

        rem_chars = max_chars - len(marker)
        half = rem_chars // 2
        head = content_str[:half]
        tail = content_str[-half:] if half > 0 else ""
        truncated_content = head + marker + tail
        return truncated_content, True
