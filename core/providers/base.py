"""Base interfaces and data structures for modular inference providers."""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, AsyncGenerator, Dict, List, Optional


@dataclass
class SamplingProfile:
    """Cognitive sampling parameters for an inference turn."""

    temperature: float = 0.6
    top_p: float = 0.95
    top_k: int = 40
    min_p: float = 0.05
    repeat_penalty: float = 1.1
    max_tokens: int = 4096
    enable_thinking: bool = True
    presence_penalty: float = 0.0
    frequency_penalty: float = 0.0
    stop: Optional[List[str]] = None
    chat_template_kwargs: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> SamplingProfile:
        valid_fields = {f for f in cls.__dataclass_fields__}
        filtered = {k: v for k, v in data.items() if k in valid_fields}
        return cls(**filtered)


@dataclass
class ProviderResponse:
    """Standardized response container across all inference providers."""

    content: str
    thinking: Optional[str] = None
    thinking_duration_s: float = 0.0
    thinking_tokens: int = 0
    tool_calls: List[Dict[str, Any]] = field(default_factory=list)
    system_banners: List[str] = field(default_factory=list)
    usage: Dict[str, Any] = field(default_factory=dict)

    def to_rendered_text(self) -> str:
        """Render response to chat markdown, prepending system banners and <think>."""
        parts: List[str] = []
        for banner in self.system_banners:
            if not banner:
                continue
            b = banner.strip()
            if not b:
                continue
            if b.startswith("> "):
                parts.append(f"{b}\n\n")
            elif b.startswith(">"):
                parts.append(f"> {b[1:].strip()}\n\n")
            else:
                parts.append(f"> {banner}\n\n")

        prefix = "".join(parts)
        think_part = f"<think>{self.thinking}</think>\n" if self.thinking else ""
        return f"{prefix}{think_part}{self.content}"


class BaseInferenceProvider(ABC):
    """Abstract Base Class for all LLM inference providers."""

    @abstractmethod
    async def complete(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        profile: Optional[SamplingProfile] = None,
        **kwargs: Any,
    ) -> ProviderResponse:
        """Execute a full inference turn and return a normalized ProviderResponse."""
        pass

    async def stream_complete(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        profile: Optional[SamplingProfile] = None,
        **kwargs: Any,
    ) -> AsyncGenerator[Dict[str, Any], None]:
        """Stream response chunks (default implementation yields full response)."""
        resp = await self.complete(messages, tools=tools, profile=profile, **kwargs)
        yield {
            "content": resp.content,
            "thinking": resp.thinking,
            "banners": resp.system_banners,
            "tool_calls": resp.tool_calls,
            "usage": resp.usage,
        }

    @staticmethod
    def format_banner(text: str, level: str = "info") -> str:
        """Format an inline system notification banner in markdown blockquote format.

        Examples:
            level="info":    > ℹ️ [Sistema: text]
            level="warning": > ⚠️ [Sistema: text]
        """
        icon = "ℹ️" if level.lower() == "info" else "⚠️"
        clean = text.strip()
        if clean.startswith(">"):
            clean = clean.lstrip("> ").strip()
        if clean.startswith("ℹ️") or clean.startswith("⚠️"):
            clean = clean[2:].strip()

        if clean.startswith("[Sistema:") and clean.endswith("]"):
            inner = clean
        elif clean.startswith("[") and clean.endswith("]"):
            inner = f"[Sistema: {clean[1:-1].strip()}]"
        else:
            inner = f"[Sistema: {clean}]"

        return f"> {icon} {inner}"
