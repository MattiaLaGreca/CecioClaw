"""Central Event Router for CecioClaw headless daemon and modular channels."""

import asyncio
import inspect
import logging
from typing import Any, Dict, List, Optional, Tuple

from core.engine import CecioEngine

logger = logging.getLogger("cecioclaw.router")


def resolve_agent_model_summary(config: Any, agent_name: str) -> Tuple[str, int]:
    """Read-only lookup of (model_id, max_context_tokens) for an agent from config."""
    if config is None or not hasattr(config, "get_dict"):
        return "?", 8192
    agent_data = config.get_dict(f"agents.{agent_name}") or {}
    raw_model = agent_data.get("model")
    if not raw_model or (isinstance(raw_model, str) and raw_model.strip().startswith("<") and raw_model.strip().endswith(">")):
        model_key = config.get_default("global.default_model", "") if hasattr(config, "get_default") else ""
    else:
        model_key = str(raw_model)

    if "/" in model_key:
        provider_name, model_name = model_key.split("/", 1)
    else:
        provider_name = agent_data.get("provider", "")
        model_name = model_key

    provider_cfg = config.get_dict(f"providers.{provider_name}") if provider_name else {}
    models_dict = (provider_cfg or {}).get("models") or {}
    model_cfg = models_dict.get(model_name) or {}
    if not model_cfg and models_dict:
        for cfg in models_dict.values():
            if isinstance(cfg, dict) and str(cfg.get("id", "")) == model_name:
                model_cfg = cfg
                break

    model_id = str(model_cfg.get("id") or "?") if isinstance(model_cfg, dict) else "?"
    try:
        ctx_tokens = int(model_cfg.get("max_context_tokens", 8192)) if isinstance(model_cfg, dict) else 8192
    except (TypeError, ValueError):
        ctx_tokens = 8192
    return model_id, ctx_tokens


class EventRouter:
    """Central event router managing per-agent CecioEngine instances and dispatching turns across channels."""

    def __init__(
        self,
        config_store: Optional[Any] = None,
        dispatcher: Optional[Any] = None,
        memory_mgr: Optional[Any] = None,
        sessions_dir: Optional[Any] = None,
        channel_manager: Optional[Any] = None,
    ) -> None:
        """Initialize the central Event Router.

        Args:
            config_store: System ConfigStore instance.
            dispatcher: ToolDispatcher instance for tool execution.
            memory_mgr: MemoryManager instance for memory & sessions.
            sessions_dir: Optional base directory override for session storage.
            channel_manager: Optional ChannelManager for proactive notifications.
        """
        self._config_store = config_store
        self._dispatcher = dispatcher
        self._memory_mgr = memory_mgr
        self._sessions_dir = sessions_dir
        self._channel_manager = channel_manager
        self._engines: Dict[str, CecioEngine] = {}
        self._engines_lock = asyncio.Lock()

    @property
    def engines(self) -> Dict[str, CecioEngine]:
        """Access map of active per-agent engine instances."""
        return dict(self._engines)

    def set_channel_manager(self, channel_manager: Any) -> None:
        """Attach channel manager for proactive message routing."""
        self._channel_manager = channel_manager

    def register_engine(self, agent_name: str, engine: CecioEngine) -> None:
        """Explicitly register an engine instance for an agent."""
        self._engines[agent_name] = engine
        logger.debug("Registered engine for agent: %s", agent_name)

    def _resolve_agent_name(self, agent_name: Optional[str]) -> str:
        """Resolve an optional agent name against config defaults without mutating engines."""
        if agent_name:
            return agent_name
        if self._config_store is not None:
            default_agent = None
            if hasattr(self._config_store, "get_default"):
                default_agent = self._config_store.get_default("global.default_agent", None)
            elif hasattr(self._config_store, "get"):
                default_agent = self._config_store.get("global.default_agent", None)
            if default_agent:
                return str(default_agent)
            if hasattr(self._config_store, "get_dict"):
                agents = self._config_store.get_dict("agents") or {}
                first_agent = next(iter(agents), None)
                if first_agent:
                    return str(first_agent)
        return "default"

    def _get_effective_config(self) -> Optional[Any]:
        """Return router config store or fall back to an attached engine config."""
        if self._config_store is not None:
            return self._config_store
        if self._engines:
            return getattr(next(iter(self._engines.values())), "config", None)
        return None

    def list_agents(self) -> Dict[str, Dict[str, Any]]:
        """Return configured agents metadata in read-only form for channel pickers."""
        cfg = self._get_effective_config()
        if cfg is not None and hasattr(cfg, "get_dict"):
            return dict(cfg.get_dict("agents") or {})
        return {}

    def get_agent_summary(self, agent_name: str) -> Tuple[str, int]:
        """Return `(model_id, max_context_tokens)` for an agent without mutating state."""
        eng = self._engines.get(agent_name)
        if eng is not None:
            model_cfg = getattr(eng, "model_config", None) or {}
            model_id = str(model_cfg.get("id", "?"))
            try:
                ctx_tokens = int(getattr(eng, "context_max_tokens", 8192))
            except (TypeError, ValueError):
                ctx_tokens = 8192
            return model_id, ctx_tokens
        return resolve_agent_model_summary(self._get_effective_config(), agent_name)

    def get_engine(self, agent_name: Optional[str]) -> CecioEngine:
        """Retrieve or create the single continuous CecioEngine instance for an agent.

        Args:
            agent_name: Name of the agent.

        Returns:
            The single shared CecioEngine instance for this agent.
        """
        resolved_name = self._resolve_agent_name(agent_name)
        if resolved_name not in self._engines:
            logger.info("EventRouter creating continuous engine instance for agent: %s", resolved_name)
            eng = CecioEngine(
                config=self._config_store,
                agent_name=resolved_name,
                client_id="core",
                sessions_dir=self._sessions_dir,
            )
            self._engines[resolved_name] = eng
        return self._engines[resolved_name]

    async def get_engine_async(self, agent_name: Optional[str]) -> CecioEngine:
        """Thread-safe async retrieval or creation of shared engine instance."""
        async with self._engines_lock:
            return self.get_engine(agent_name)

    async def dispatch_input(
        self,
        agent_name: Optional[str],
        text: str,
        channel: str = "cli",
        reply_callback: Optional[Any] = None,
        gate_callback: Optional[Any] = None,
    ) -> None:
        """Dispatch a user/channel turn to the agent's single active engine.

        Channel-agnostic: the caller/channel selects `agent_name`, and the router
        forwards the turn to that agent's shared CecioEngine and concurrency queue.

        Args:
            agent_name: Target agent name.
            text: Input message text.
            channel: Originating channel identifier (metadata for session logs/gates).
            reply_callback: Optional token/reply streaming callback.
            gate_callback: Optional user approval gate callback.
        """
        effective_agent = self._resolve_agent_name(agent_name)
        engine = await self.get_engine_async(effective_agent)

        target_func = engine.process_input
        if hasattr(target_func, "side_effect") and callable(target_func.side_effect):
            target_func = target_func.side_effect
        proc_params = inspect.signature(target_func).parameters
        accepts_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in proc_params.values())

        kwargs: Dict[str, Any] = {}
        if reply_callback is not None and (accepts_varkw or "reply_callback" in proc_params):
            kwargs["reply_callback"] = reply_callback
        if gate_callback is not None and (accepts_varkw or "gate_callback" in proc_params):
            kwargs["gate_callback"] = gate_callback
        if accepts_varkw or "channel" in proc_params:
            kwargs["channel"] = channel

        try:
            await engine.process_input(
                text,
                self._dispatcher,
                self._memory_mgr,
                **kwargs,
            )
        except TypeError as te:
            if "channel" in str(te) and "channel" in kwargs:
                kwargs.pop("channel", None)
                await engine.process_input(
                    text,
                    self._dispatcher,
                    self._memory_mgr,
                    **kwargs,
                )
            else:
                raise

    async def broadcast_proactive(self, agent_name: str, text: str) -> None:
        """Broadcast a proactive notification across all running channels."""
        if self._channel_manager and hasattr(self._channel_manager, "send_proactive_message"):
            await self._channel_manager.send_proactive_message(agent_name, text)
        else:
            logger.warning("No channel manager attached to EventRouter for proactive broadcast")

    async def close(self) -> None:
        """Close all registered engine instances and release resources."""
        async with self._engines_lock:
            for name, eng in list(self._engines.items()):
                try:
                    await eng.close()
                except Exception as e:
                    logger.debug("Error closing engine for %s: %s", name, e)
            self._engines.clear()
        logger.info("EventRouter closed all active engines")
