"""OpenAI-compatible HTTP inference provider."""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

import httpx
from core.engine.llm_client import extract_thinking, normalize_endpoint
from .base import BaseInferenceProvider, ProviderResponse, SamplingProfile

logger = logging.getLogger("cecioclaw.providers.openai")


class OpenAICompatibleProvider(BaseInferenceProvider):
    """OpenAI-compatible provider configured from config.yaml (LM Studio, Google OpenAI endpoint, etc.)."""

    def __init__(
        self,
        base_url: str,
        models: Optional[Dict[str, Dict[str, Any]]] = None,
        api_key: Optional[str] = None,
        default_model: str = "default",
        timeout: float = 120.0,
    ) -> None:
        self.endpoint_url = normalize_endpoint(base_url)
        self.models: Dict[str, Dict[str, Any]] = dict(models or {})
        self.api_key = str(api_key).strip() if api_key else ""
        self.default_model = default_model
        self.timeout = timeout

    def _resolve_model_id(self, model_key: Optional[str]) -> str:
        """Resolve a configured model key or bare id to the provider's canonical model id."""
        raw = str(model_key or "").strip()
        if "/" in raw:
            raw = raw.split("/", 1)[1].strip()

        if raw and raw in self.models and isinstance(self.models[raw], dict):
            m_id = str(self.models[raw].get("id") or "").strip()
            if m_id:
                return m_id

        if raw:
            for m_cfg in self.models.values():
                if isinstance(m_cfg, dict) and str(m_cfg.get("id") or "").strip() == raw:
                    return raw

        if not raw or raw == "default":
            for m_cfg in self.models.values():
                if isinstance(m_cfg, dict):
                    m_id = str(m_cfg.get("id") or "").strip()
                    if m_id:
                        return m_id
            return self.default_model

        return raw

    async def _post_http(
        self,
        url: str,
        payload: Dict[str, Any],
        headers: Dict[str, str],
    ) -> Dict[str, Any]:
        """Execute HTTP POST request against the OpenAI-compatible completions endpoint."""
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(url, json=payload, headers=headers)
            resp.raise_for_status()
            return resp.json()

    async def complete(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        profile: Optional[SamplingProfile] = None,
        **kwargs: Any,
    ) -> ProviderResponse:
        """Execute non-streaming chat completion on the configured OpenAI-compatible endpoint."""
        model_id = self._resolve_model_id(kwargs.get("model_key"))
        prof = profile or SamplingProfile()
        headers: Dict[str, str] = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        payload: Dict[str, Any] = {
            "model": model_id,
            "messages": messages,
            "temperature": prof.temperature,
            "top_p": prof.top_p,
            "max_tokens": prof.max_tokens,
            "stream": False,
        }
        if tools:
            payload["tools"] = tools

        resp_data = await self._post_http(self.endpoint_url, payload, headers)
        choices = resp_data.get("choices") or [{}]
        msg = choices[0].get("message") or {}
        raw_content = msg.get("content") or ""
        reasoning_content = msg.get("reasoning_content") or ""
        tool_calls = msg.get("tool_calls") or []

        clean_content, thinking = extract_thinking(raw_content, reasoning_delta=reasoning_content)
        return ProviderResponse(
            content=clean_content,
            thinking=thinking or None,
            tool_calls=tool_calls,
            system_banners=kwargs.get("system_banners", []),
            usage=resp_data.get("usage") or {},
        )
