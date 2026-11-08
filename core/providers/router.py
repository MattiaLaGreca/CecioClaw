"""Provider router and automatic agnostic fallback orchestrator."""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from .base import BaseInferenceProvider, ProviderResponse, SamplingProfile

logger = logging.getLogger("cecioclaw.providers.router")


class ProviderRouter:
    """Orchestrates model routing, on-demand boot, fallback, and banner injection."""

    def __init__(self, supervisor: Optional[Any] = None) -> None:
        self.supervisor = supervisor
        self._providers: Dict[str, BaseInferenceProvider] = {}

    def register_provider(self, name: str, provider: BaseInferenceProvider) -> None:
        """Register a provider instance under a key name."""
        self._providers[name] = provider

    def get_provider(self, name_or_key: str) -> Optional[BaseInferenceProvider]:
        """Resolve a registered provider by exact name or prefix."""
        if name_or_key in self._providers:
            return self._providers[name_or_key]

        # Check prefix separated by '/' or ':'
        if "/" in name_or_key:
            prefix = name_or_key.split("/")[0]
            if prefix in self._providers:
                return self._providers[prefix]

        if ":" in name_or_key:
            prefix = name_or_key.split(":")[0]
            if prefix in self._providers:
                return self._providers[prefix]

        return None

    def _resolve_target_provider(self, model_key: str) -> BaseInferenceProvider:
        """Determine appropriate provider based on model key."""
        # 1. Exact or prefix match in registry
        provider = self.get_provider(model_key)
        if provider:
            return provider

        # 2. Default fallback to registered local_llama
        if "local_llama" in self._providers:
            return self._providers["local_llama"]

        # 3. First available provider in registry
        if self._providers:
            return next(iter(self._providers.values()))

        raise ValueError(f"No provider registered to handle model_key '{model_key}'")

    async def route_and_complete(
        self,
        model_key: str,
        messages: List[Dict[str, Any]],
        fallback_key: Optional[str] = None,
        tools: Optional[List[Dict[str, Any]]] = None,
        profile: Optional[SamplingProfile] = None,
        model_exists_on_disk: bool = True,
        **kwargs: Any,
    ) -> ProviderResponse:
        """Route turn to the appropriate provider with automatic agnostic fallback and banners."""
        # 1. Check Master Switch (STANDBY Mode)
        if self.supervisor and hasattr(self.supervisor, "state"):
            state = self.supervisor.state
            state_str = getattr(state, "value", str(state))
            if state_str == "STANDBY":
                return await self._execute_fallback(
                    fallback_key=fallback_key,
                    messages=messages,
                    tools=tools,
                    profile=profile,
                    reason="Engine in STANDBY mode",
                    target_model=model_key,
                    **kwargs,
                )

        # 2. Check if local model file is missing on SSD
        if not model_exists_on_disk:
            return await self._execute_fallback(
                fallback_key=fallback_key,
                messages=messages,
                tools=tools,
                profile=profile,
                reason=f"modello locale {model_key} non presente su SSD",
                target_model=model_key,
                **kwargs,
            )

        # 3. Attempt primary provider
        primary_provider = self._resolve_target_provider(model_key)
        try:
            return await primary_provider.complete(
                messages,
                tools=tools,
                profile=profile,
                model_key=model_key,
                **kwargs,
            )
        except Exception as primary_err:
            logger.warning(
                "Primary provider for '%s' failed (%s). Attempting fallback...",
                model_key,
                primary_err,
            )
            if not fallback_key:
                raise primary_err

            return await self._execute_fallback(
                fallback_key=fallback_key,
                messages=messages,
                tools=tools,
                profile=profile,
                reason=str(primary_err),
                target_model=model_key,
                **kwargs,
            )

    async def _execute_fallback(
        self,
        fallback_key: Optional[str],
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]],
        profile: Optional[SamplingProfile],
        reason: str,
        target_model: str,
        **kwargs: Any,
    ) -> ProviderResponse:
        """Execute fallback provider and attach warning banner without duplication."""
        if not fallback_key:
            raise ConnectionError(
                f"Model '{target_model}' unavailable ({reason}) and no fallback_key configured."
            )

        fallback_provider = self.get_provider(fallback_key)
        if not fallback_provider:
            # Fallback to any registered external provider (excluding target_model)
            for name in ("fallback", "gemini", "openai"):
                if name in self._providers and name != target_model:
                    fallback_provider = self._providers[name]
                    break
        if not fallback_provider and self._providers:
            candidates = [p for k, p in self._providers.items() if k != target_model]
            if candidates:
                fallback_provider = candidates[0]
        if not fallback_provider:
            raise ValueError(f"Fallback provider '{fallback_key}' not found in registered providers.")

        banner = BaseInferenceProvider.format_banner(
            f"Fallback attivo su {fallback_key} — Motivo: {reason}",
            level="warning",
        )

        try:
            res = await fallback_provider.complete(
                messages,
                tools=tools,
                profile=profile,
                model_key=fallback_key,
                target_model=target_model,
                reason=reason,
                **kwargs,
            )
        except Exception as fb_err:
            raise ConnectionError(
                f"Double failover failure: Primary '{target_model}' failed ({reason}) and fallback '{fallback_key}' failed ({fb_err})"
            ) from fb_err

        # Prepend fallback warning banner idempotently
        already_has_banner = any(
            ("fallback" in b.lower() or "failover" in b.lower()) and fallback_key in b
            for b in res.system_banners
        )
        if not already_has_banner:
            res.system_banners.insert(0, banner)

        return res

    async def route_turn(
        self,
        model_key: str,
        fallback_key: str,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        model_exists_on_disk: bool = True,
        **kwargs: Any,
    ) -> ProviderResponse:
        """Alias for route_and_complete matching E2E contract adapter naming."""
        return await self.route_and_complete(
            model_key=model_key,
            messages=messages,
            fallback_key=fallback_key,
            tools=tools,
            model_exists_on_disk=model_exists_on_disk,
            **kwargs,
        )
