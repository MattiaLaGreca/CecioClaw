"""Direct Google Gemini cloud inference provider."""

from __future__ import annotations

import logging
import os
from typing import Any, Dict, List, Optional, Tuple

import httpx
from .base import BaseInferenceProvider, ProviderResponse, SamplingProfile

logger = logging.getLogger("cecioclaw.providers.gemini")


class GeminiProvider(BaseInferenceProvider):
    """Google Gemini Cloud Provider honoring BaseInferenceProvider."""

    def __init__(
        self,
        api_key: Optional[str] = None,
        model_name: str = "gemini-2.5-flash",
        base_url: Optional[str] = None,
        timeout: float = 60.0,
    ) -> None:
        key = api_key if api_key is not None else os.environ.get("GEMINI_API_KEY")
        if not key or not str(key).strip():
            raise ValueError("GEMINI_API_KEY is required and cannot be empty.")

        self.api_key = str(key).strip()
        self.model_name = model_name
        self.base_url = (base_url or "https://generativelanguage.googleapis.com/v1beta/openai").rstrip("/")
        self.timeout = timeout

    async def _call_gemini_api(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        profile: Optional[SamplingProfile] = None,
    ) -> Tuple[str, List[Dict[str, Any]]]:
        """Internal Gemini call method, easily mockable in test suites."""
        url = f"{self.base_url}/chat/completions"
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}",
        }
        prof = profile or SamplingProfile()
        payload: Dict[str, Any] = {
            "model": self.model_name,
            "messages": messages,
            "temperature": prof.temperature,
            "max_tokens": prof.max_tokens,
            "top_p": prof.top_p,
        }
        if tools:
            payload["tools"] = tools

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(url, json=payload, headers=headers)
            resp.raise_for_status()
            data = resp.json()

        choices = data.get("choices", [{}])
        msg = choices[0].get("message", {})
        return msg.get("content", ""), msg.get("tool_calls", [])

    async def complete(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        profile: Optional[SamplingProfile] = None,
        **kwargs: Any,
    ) -> ProviderResponse:
        res = await self._call_gemini_api(messages, tools=tools, profile=profile)
        usage: Dict[str, Any] = {}
        if isinstance(res, tuple):
            if len(res) == 2:
                content, tool_calls = res
            elif len(res) >= 3:
                content, tool_calls, usage = res[0], res[1], res[2]
            else:
                content, tool_calls = str(res[0]), []
        else:
            content, tool_calls = str(res), []

        return ProviderResponse(
            content=content,
            thinking=None,
            thinking_duration_s=0.0,
            thinking_tokens=0,
            tool_calls=tool_calls or [],
            system_banners=kwargs.get("system_banners", []),
            usage=usage or {"prompt_tokens": 0, "completion_tokens": len(content.split()), "total_tokens": len(content.split())},
        )
