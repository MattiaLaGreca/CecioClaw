"""Local llama.cpp inference provider with on-demand boot, hot-swap, and thinking extraction."""

from __future__ import annotations

import logging
import re
import time
from typing import Any, Dict, List, Optional, Tuple

import httpx
from .base import BaseInferenceProvider, ProviderResponse, SamplingProfile

logger = logging.getLogger("cecioclaw.providers.local_llama")


class LocalLlamaProvider(BaseInferenceProvider):
    """Driver for local llama-server.exe instances (supporting Vulkan & D-Spark backends)."""

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:8080",
        supervisor: Optional[Any] = None,
        model_name: Optional[str] = None,
        timeout: float = 120.0,
        slot_id: Optional[Any] = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.supervisor = supervisor
        self.model_name = model_name
        self.timeout = timeout
        self.slot_id = slot_id

    async def _post_http(
        self,
        url: str,
        payload: Dict[str, Any],
        headers: Dict[str, str],
    ) -> Dict[str, Any]:
        """Internal HTTP POST handler, isolated for testing and mocking."""
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(url, json=payload, headers=headers)
            resp.raise_for_status()
            return resp.json()

    def _extract_thinking(self, text: str) -> Tuple[str, Optional[str]]:
        """Extract clean content and thinking block from generated text."""
        match = re.search(r"<(think|thought)>(.*?)</\1>", text, flags=re.DOTALL | re.IGNORECASE)
        if match:
            thinking = match.group(2).strip()
            clean = text[:match.start()] + text[match.end():]
            clean = re.sub(r"</?(?:think|thought)>", "", clean, flags=re.IGNORECASE).strip()
            return clean, thinking

        # Check for unclosed <think> tag
        unclosed = re.search(r"<(think|thought)>", text, flags=re.IGNORECASE)
        if unclosed:
            clean = text[:unclosed.start()].strip()
            clean = re.sub(r"</?(?:think|thought)>", "", clean, flags=re.IGNORECASE).strip()
            thinking = text[unclosed.end():].strip()
            return clean, thinking

        return text.strip(), None

    async def complete(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        profile: Optional[SamplingProfile] = None,
        **kwargs: Any,
    ) -> ProviderResponse:
        """Execute inference against local llama-server instance."""
        banners: List[str] = []
        prof = profile or SamplingProfile()

        # 1. On-Demand Boot & Hot-Swap via Supervisor
        if self.supervisor:
            target_key = kwargs.get("model_key") or self.model_name or "spark-x2.6-4b"
            status = await self.supervisor.ensure_running(model_key=target_key)
            if getattr(status, "just_started", False):
                banners.append(self.format_banner("Avvio on-demand del motore di inferenza locale in corso...", level="info"))
            if getattr(status, "just_hotswapped", False):
                m_name = getattr(status, "model_name", None) or getattr(status, "active_model", None) or target_key
                banners.append(self.format_banner(f"Modello caricato: {m_name}", level="info"))

        # 2. Build Payload
        url = f"{self.base_url}/v1/chat/completions"
        headers = {"Content-Type": "application/json"}

        payload: Dict[str, Any] = {
            "model": self.model_name or "local_model",
            "messages": messages,
            "temperature": prof.temperature,
            "top_p": prof.top_p,
            "top_k": prof.top_k,
            "max_tokens": prof.max_tokens,
            "repeat_penalty": prof.repeat_penalty,
            "stream": False,
        }
        if tools:
            payload["tools"] = tools
        if self.slot_id is not None:
            payload["id_slot"] = self.slot_id

        # 3. HTTP Request & Timing
        start_time = time.perf_counter()
        try:
            resp_data = await self._post_http(url, payload, headers)
        except (httpx.ConnectError, httpx.ConnectTimeout) as e:
            logger.error("Local llama.cpp connection refused/timeout on %s: %s", url, e)
            raise ConnectionError(f"Local engine offline at {self.base_url}: {e}") from e
        except Exception as e:
            logger.error("Local llama.cpp error on %s: %s", url, e)
            raise

        elapsed = max(0.001, time.perf_counter() - start_time)

        # 4. Parse Response
        choices = resp_data.get("choices") or [{}]
        msg = choices[0].get("message") or {}
        raw_content = msg.get("content") or ""
        raw_tool_calls = msg.get("tool_calls") or []
        usage = resp_data.get("usage") or {}

        # Check for native reasoning_content delta/field (DeepSeek / Spark format)
        if "reasoning_content" in msg and msg["reasoning_content"]:
            clean_content = raw_content.strip()
            thinking = str(msg["reasoning_content"]).strip()
        else:
            clean_content, thinking = self._extract_thinking(raw_content)

        # Thinking duration & tokens calculation
        thinking_duration_s = 0.0
        thinking_tokens = 0
        if thinking:
            thinking_tokens = max(1, len(thinking.split()))
            total_toks = usage.get("completion_tokens") or (len(clean_content.split()) + thinking_tokens)
            if total_toks > 0:
                thinking_duration_s = round(elapsed * (thinking_tokens / total_toks), 2)
            else:
                thinking_duration_s = round(elapsed * 0.5, 2)

        return ProviderResponse(
            content=clean_content,
            thinking=thinking,
            thinking_duration_s=thinking_duration_s,
            thinking_tokens=thinking_tokens,
            tool_calls=raw_tool_calls,
            system_banners=banners,
            usage=usage or {"prompt_tokens": 0, "completion_tokens": len(clean_content.split())},
        )
