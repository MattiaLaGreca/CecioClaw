"""Core engine for processing user input and managing AI interactions."""

import asyncio
import json
import time
from pathlib import Path
from typing import List, Dict, Any, Optional, Tuple
from logging import getLogger

from core.config import ConfigStore, get_store
from core.common import EngineError, SessionError

from .commands import CommandRouter
from .session_writer import SessionWriter
from .context_builder import ContextBuilder
from .llm_client import LLMClient
from .executor import EngineExecutor

logger = getLogger("cecioclaw.engine")

class CecioEngine:
    """Main engine for input processing and context management."""
    
    def __init__(self, config: Optional[ConfigStore] = None, client_id: str = "cli", agent_name: Optional[str] = None):
        """Initialize the engine."""
        self.client_id = client_id
        self.config = config or get_store()

        self.exact_context_tokens = 0

        self.fixed_agent = agent_name
        self.current_agent = agent_name or self.config.get("global.default_agent")
        if not self.current_agent:
            agents = self.config.get_dict("agents")
            self.current_agent = next(iter(agents), None)

        if not self.current_agent:
            raise EngineError("No agent configured in config.")

        self._apply_agent_config(self.current_agent)

        self.context_window: List[Dict[str, Any]] = []
        self.session_id = self._generate_session_id()
        self._init_session_state()

        self._router = CommandRouter(self)
        self._session_writer = SessionWriter(self.current_agent, self.session_id)
        self._context_builder = ContextBuilder(self)
        self._llm_client = LLMClient(self)
        self._executor = EngineExecutor(self)

        logger.debug(
            "Engine initialized — agent: %s | model_key: %s | max_context: %d",
            self.current_agent, self.model_key, self.context_max_tokens
        )

    def _apply_agent_config(self, agent_name: str) -> None:
        """Resolve and apply full configuration for the given agent."""
        agent_data = self.config.get_dict(f"agents.{agent_name}")
        if not agent_data:
            raise EngineError(f"Agent '{agent_name}' not found in config.")

        self.agent_config = self._normalize_agent_config(agent_data)
        self.model_key = agent_data.get("model") or self.config.get_default("global.default_model", "")
        self.fallback_model_key = agent_data.get("fallback_model")

        if "/" in self.model_key:
            provider_name, model_name = self.model_key.split("/", 1)
        else:
            provider_name = agent_data.get("provider", "")
            model_name = self.model_key

        self.provider_config = self.config.get_dict(f"providers.{provider_name}") if provider_name else {}
        
        models_dict = self.provider_config.get("models") or {}
        self.model_config = models_dict.get(model_name) or {}
        self.model_name = model_name

        if not self.model_config and models_dict:
            matched_name, matched_config = self._find_model_by_id(models_dict, model_name)
            if matched_config:
                self.model_name = matched_name
                self.model_config = matched_config

        if not self.model_config:
            logger.warning(f"Model config not found for: providers.{provider_name}.models.{model_name}")

        self.context_max_tokens = int(self.model_config.get("max_context_tokens", 8192))

    @staticmethod
    def _find_model_by_id(
        models_dict: Dict[str, Dict[str, Any]],
        model_id: str,
    ) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
        for name, config in models_dict.items():
            if isinstance(config, dict) and str(config.get("id", "")) == model_id:
                return name, config
        return None, None

    def refresh_config(self) -> bool:
        """Refresh cached config-derived state after ConfigStore reload."""
        agents = self.config.get_dict("agents") or {}

        # If engine is fixed to an agent (e.g. Telegram client or explicit agent_name)
        if self.fixed_agent or self.client_id != "cli":
            target_agent = self.fixed_agent or self.current_agent
            if target_agent not in agents:
                logger.error("Bound agent '%s' not found in config for client '%s'", target_agent, self.client_id)
                raise EngineError(f"Bound agent '{target_agent}' not found in config.")
            self.current_agent = target_agent
            self._apply_agent_config(self.current_agent)
            return False

        # CLI engine default behavior
        configured_agent = self.config.get_default("global.default_agent")
        if configured_agent not in agents:
            configured_agent = next(iter(agents), None)

        if not configured_agent:
            raise EngineError("No agent configured in config.")

        if configured_agent != self.current_agent:
            old_agent = self.current_agent
            self.current_agent = configured_agent
            self._apply_agent_config(self.current_agent)
            self._init_session_state()
            self._update_session_writer(self.current_agent, self.session_id)
            logger.warning("Agent changed from config: %s -> %s", old_agent, self.current_agent)
            return True

        self._apply_agent_config(self.current_agent)
        return False
        
    def _init_session_state(self) -> None:
        """Initialize session state, potentially resuming the last session."""
        new_session = self.agent_config.get("new_session_on_startup", True)
        if isinstance(new_session, str):
            new_session = new_session.lower() == "true"
        else:
            new_session = bool(new_session)
            
        sess_dir = Path("sessions") / self.current_agent
        if not new_session and sess_dir.exists():
            files = [f for f in sess_dir.glob("*.jsonl") if not f.name.endswith(".summarized")]
            client_files = [f for f in files if f"_{self.client_id}" in f.stem]
            if client_files:
                latest_file = max(client_files, key=lambda p: p.stat().st_mtime)
                self.session_id = latest_file.stem
                self.context_window = []
                self.exact_context_tokens = 0
                try:
                    with open(latest_file, "r", encoding="utf-8") as f:
                        for line in f:
                            if not line.strip(): continue
                            data = json.loads(line)
                            role = data.get("role")
                            if role == "ai": role = "assistant"
                            
                            if role not in ("system", "user", "assistant", "tool", "user_tool"):
                                continue
                                
                            msg = {"role": role, "content": str(data.get("content", ""))}
                            if "name" in data:
                                msg["name"] = data["name"]
                                
                            if role != "user_tool":
                                self.context_window.append(msg)
                                
                    logger.debug("Resumed session %s with %d messages", self.session_id, len(self.context_window))
                    return
                except Exception as e:
                    logger.error("Failed to resume session %s: %e", latest_file, e)

        self.session_id = self._generate_session_id()
        self.context_window = []
        self.exact_context_tokens = 0
        logger.debug("Started new session %s", self.session_id)

    async def startup_tasks(self, dispatcher, memory_mgr) -> None:
        """Run startup background tasks like summarizing old sessions."""
        do_summarize = self.agent_config.get("summarize_sessions_on_startup", False)
        if isinstance(do_summarize, str):
            do_summarize = do_summarize.lower() == "true"
        else:
            do_summarize = bool(do_summarize)
            
        if not do_summarize:
            return
            
        sess_dir = Path("sessions") / self.current_agent
        if not sess_dir.exists():
            return
            
        files = list(sess_dir.glob("*.jsonl"))
        
        summarized_any = False
        tool_registry_obj = dispatcher.get_tool_config("summarize_session")
        
        for file in files:
            if file.stem == self.session_id:
                continue
                
            try:
                if tool_registry_obj:
                    logger.info(f"Summarizing old session {file.stem} on startup...")
                    import inspect
                    if "agent_name" in inspect.signature(tool_registry_obj.func).parameters:
                        summary_result = await tool_registry_obj.func({"session_id": file.stem}, self.current_agent)
                    else:
                        summary_result = await tool_registry_obj.func({"session_id": file.stem})

                    memory_mgr.append_to_memory(
                        self.current_agent,
                        f"## Session {file.stem}\n{summary_result}",
                        section="Sessioni Chiuse (non promosse a memoria principale)",
                    )
                    file.replace(file.with_suffix(".jsonl.summarized"))
                    logger.info(f"Summarized session {file.stem}")
                    summarized_any = True
                else:
                    logger.debug(f"Skipping summary for {file.stem}: summarize_session tool not found.")
            except Exception as e:
                logger.error(f"Failed to summarize session {file.stem}: {e}")
                
        if summarized_any:
            print()

    @staticmethod
    def _normalize_agent_config(agent_data: Dict[str, Any]) -> Dict[str, Any]:
        raw = dict(agent_data)
        for k in ("models", "tools"):
            raw.pop(k, None)
            
        if "working_dir" in raw and "working_directory" not in raw:
            raw["working_directory"] = raw.pop("working_dir")
        if "shared_dirs" in raw and "shared_directories" not in raw:
            raw["shared_directories"] = raw.pop("shared_dirs")
        return raw

    def _print(self, *args, **kwargs):
        if self.client_id == "cli":
            print(*args, **kwargs)

    def _print_markdown(self, text: str):
        if self.client_id == "cli":
            try:
                from rich.console import Console
                from rich.markdown import Markdown
                console = Console()
                console.print(Markdown(text))
            except ImportError:
                print(text)

    def _generate_session_id(self) -> str:
        return f"{int(time.time())}_{self.client_id}"

    def _get_context_size_info(self) -> Dict[str, int]:
        total_chars = sum(len(str(m.get("content", ""))) for m in self.context_window)
        return {
            "chars": total_chars,
            "tokens": self.exact_context_tokens,
            "messages": len(self.context_window),
            "limit_tokens": self.context_max_tokens,
        }

    async def _check_context_saturation(self, dispatcher, memory_mgr) -> None:
        """Check if context is full and roll session if necessary."""
        stats = self._get_context_size_info()
        if stats["tokens"] >= self.context_max_tokens:
            logger.warning("Context is saturated (%d/%d), auto-rolling session", stats["tokens"], self.context_max_tokens)
            await self._auto_roll_session(dispatcher, memory_mgr)

    async def process_input(self, raw_text: str, dispatcher, memory_mgr, reply_callback=None) -> None:
        if raw_text.startswith("/"):
            handled = await self._router.route(raw_text, dispatcher, memory_mgr, reply_callback)
            if handled:
                return
                
        await self._executor.process_input(raw_text, dispatcher, memory_mgr, reply_callback)

    async def _auto_roll_session(self, dispatcher, memory_mgr) -> None:
        try:
            logger.info(f"Rolling session {self.session_id}")
            
            tool_registry_obj = dispatcher.get_tool_config("summarize_session")
            if tool_registry_obj:
                import inspect
                if "agent_name" in inspect.signature(tool_registry_obj.func).parameters:
                    summary_result = await tool_registry_obj.func({"session_id": self.session_id}, self.current_agent)
                else:
                    summary_result = await tool_registry_obj.func({"session_id": self.session_id})
                    
                memory_mgr.append_to_memory(
                    self.current_agent,
                    f"## Session {self.session_id}\n{summary_result}",
                    section="Sessioni Chiuse (non promosse)",
                )
            else:
                logger.debug("summarize_session tool not available, rolling without summary.")
                
            self.context_window = []
            self.session_id = self._generate_session_id()
            self._update_session_writer(self.current_agent, self.session_id)
            self.exact_context_tokens = 0 
            logger.info(f"New session started: {self.session_id}")
            self._print(f"✅ Session rolled. New ID: {self.session_id}")
        except Exception as e:
            logger.error(f"Session rollover failed: {e}")
            raise SessionError(str(e))

    async def _append_session(self, entry: Dict[str, Any]) -> None:
        self._session_writer.append(entry)

    def _update_session_writer(self, agent: str, session_id: str) -> None:
        self._session_writer = SessionWriter(agent, session_id)
