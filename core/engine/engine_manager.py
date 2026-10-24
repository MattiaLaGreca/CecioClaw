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
from .token_estimator import TokenEstimator
from .telemetry import GenerationMetrics
from .concurrency import AgentConcurrencyQueue

logger = getLogger("cecioclaw.engine")

class CecioEngine:
    """Main engine for input processing and context management."""
    
    def __init__(
        self,
        config: Optional[ConfigStore] = None,
        client_id: str = "cli",
        agent_name: Optional[str] = None,
        sessions_dir: Optional[Path] = None,
        parent_agent: Optional[str] = None,
        parent_session_id: Optional[str] = None,
    ) -> None:
        """Initialize the CecioEngine.

        Args:
            config: Optional ConfigStore instance (defaults to global store).
            client_id: Identifier of the invoking client/channel (e.g. 'cli', 'telegram').
            agent_name: Optional initial agent name to bind.
            sessions_dir: Optional custom base directory for session persistence.
        """
        self.client_id = client_id
        self.config = config or get_store()
        self._sessions_dir = Path(sessions_dir) if sessions_dir is not None else None
        self.parent_agent = parent_agent
        self.parent_session_id = parent_session_id

        self.token_estimator = TokenEstimator()
        self.exact_context_tokens = 0
        self.estimated_context_tokens = 0
        self.last_generation_metrics: Optional[GenerationMetrics] = None
        self._turn_lock = asyncio.Lock()
        self._current_task: Optional[asyncio.Task] = None
        self._abort_requested: bool = False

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
        self._session_writer = SessionWriter(self.current_agent, self.session_id, base_dir=self._sessions_dir, parent_agent=self.parent_agent, parent_session_id=self.parent_session_id)
        self._context_builder = ContextBuilder(self)
        self._llm_client = LLMClient(self)
        self._executor = EngineExecutor(self)
        from core.engine.reflex_layer import ReflexLayer
        self.reflex_layer = ReflexLayer.get_instance()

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
        raw_model = agent_data.get("model")
        if not raw_model or (isinstance(raw_model, str) and raw_model.strip().startswith("<") and raw_model.strip().endswith(">")):
            self.model_key = self.config.get_default("global.default_model", "")
        else:
            self.model_key = raw_model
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
        if hasattr(self, "reflex_layer") and self.reflex_layer:
            self.reflex_layer._refresh_settings()
        return False

    async def async_refresh_config(self) -> bool:
        """Refresh cached config-derived state safely under the turn lock."""
        async with self._turn_lock:
            return self.refresh_config()
        
    def _init_session_state(self) -> None:
        """Initialize session state, potentially resuming the last session."""
        is_ephemeral = self.agent_config.get("ephemeral", False)
        if isinstance(is_ephemeral, str):
            is_ephemeral = is_ephemeral.lower() in ("true", "1", "yes", "on")
        else:
            is_ephemeral = bool(is_ephemeral)

        if is_ephemeral:
            new_session = True
        else:
            new_session = self.agent_config.get("new_session_on_startup", True)
            if isinstance(new_session, str):
                new_session = new_session.lower() == "true"
            else:
                new_session = bool(new_session)
            
        sess_dir = (self._sessions_dir / self.current_agent) if self._sessions_dir is not None else (Path("sessions") / self.current_agent)
        if not new_session and sess_dir.exists():
            files = [f for f in sess_dir.glob("*.jsonl") if not f.name.endswith(".summarized")]
            client_files = [f for f in files if f"_{self.client_id}" in f.stem]
            if client_files:
                latest_file = max(client_files, key=lambda p: p.stat().st_mtime)
                self.session_id = latest_file.stem
                self.context_window = []
                self.exact_context_tokens = 0
                self.estimated_context_tokens = 0
                try:
                    with open(latest_file, "r", encoding="utf-8") as f:
                        for line in f:
                            if not line.strip(): continue
                            data = json.loads(line)
                            if data.get("_type") == "metadata":
                                continue
                            role = data.get("role")
                            if role == "ai": role = "assistant"
                            
                            if role not in ("system", "user", "assistant", "tool", "user_tool"):
                                continue
                                
                            raw_content = data.get("content")
                            content_str = "" if (raw_content is None or str(raw_content).strip() == "None") else str(raw_content)
                            msg = {"role": role, "content": content_str}
                            if "name" in data:
                                msg["name"] = data["name"]
                            if "tool_calls" in data:
                                msg["tool_calls"] = data["tool_calls"]
                            if "tool_call_id" in data:
                                msg["tool_call_id"] = data["tool_call_id"]
                            if "reasoning" in data and data["reasoning"]:
                                msg["reasoning"] = data["reasoning"]
                                raw_pth = self.agent_config.get("preserve_thinking_in_history")
                                if raw_pth is None:
                                    raw_pth = self.config.get_default("global.preserve_thinking_in_history", True)
                                preserve_pth = raw_pth.lower() in ("true", "1", "yes", "on") if isinstance(raw_pth, str) else bool(raw_pth)
                                if preserve_pth and "<think>" not in content_str and "<thought>" not in content_str:
                                    r_text = data["reasoning"]
                                    msg["content"] = f"<think>\n{r_text}\n</think>\n\n{content_str}" if content_str else f"<think>\n{r_text}\n</think>"
                                
                            if role != "user_tool":
                                self.context_window.append(msg)
                                
                    logger.debug("Resumed session %s with %d messages", self.session_id, len(self.context_window))
                    return
                except Exception as e:
                    logger.error("Failed to resume session %s: %e", latest_file, e)

        self.session_id = self._generate_session_id()
        self.context_window = []
        self.exact_context_tokens = 0
        self.estimated_context_tokens = 0
        logger.debug("Started new session %s", self.session_id)

    async def startup_tasks(self, dispatcher: Any, memory_mgr: Any) -> int:
        """Run startup background tasks like summarizing old sessions.

        Args:
            dispatcher: ToolDispatcher instance.
            memory_mgr: MemoryManager instance.

        Returns:
            Count of sessions successfully summarized.
        """
        async with self._turn_lock:
            is_ephemeral = self.agent_config.get("ephemeral", False)
            if isinstance(is_ephemeral, str):
                is_ephemeral = is_ephemeral.lower() in ("true", "1", "yes", "on")
            else:
                is_ephemeral = bool(is_ephemeral)

            if is_ephemeral:
                logger.debug("Agent '%s' is ephemeral: bypassing startup session summarization.", self.current_agent)
                return 0

            do_summarize = self.agent_config.get("summarize_sessions_on_startup", False)
            if isinstance(do_summarize, str):
                do_summarize = do_summarize.lower() == "true"
            else:
                do_summarize = bool(do_summarize)
                
            if not do_summarize:
                return 0
                
            sess_dir = (self._sessions_dir / self.current_agent) if self._sessions_dir is not None else (Path("sessions") / self.current_agent)
            if not sess_dir.exists():
                return 0
                
            files = list(sess_dir.glob("*.jsonl"))
            
            summarized_count = 0
            tool_registry_obj = dispatcher.get_tool_config("summarize_session")
            
            for file in files:
                if file.stem == self.session_id:
                    continue
                if file.stem.startswith(("test_", "tmp_")):
                    continue

                # Check for empty or unanswered session (<= 1 message or no assistant response)
                try:
                    lines = [l.strip() for l in file.read_text(encoding="utf-8").splitlines() if l.strip()]
                    parsed_msgs = []
                    for l in lines:
                        try:
                            parsed_msgs.append(json.loads(l))
                        except Exception:
                            pass
                    parsed_msgs = [m for m in parsed_msgs if m.get("_type") != "metadata"]
                    has_assistant = any(m.get("role") in ("assistant", "ai") for m in parsed_msgs)
                    if len(parsed_msgs) <= 1 and not has_assistant:
                        logger.info(f"Discarding empty/unanswered session on startup: {file.name}")
                        file.unlink(missing_ok=True)
                        file.with_suffix(".summary.md").unlink(missing_ok=True)
                        continue
                except Exception as e:
                    logger.warning(f"Error checking session {file.name}: {e}")

                try:
                    if tool_registry_obj:
                        logger.info(f"Summarizing old session {file.stem} on startup...")
                        import inspect
                        summary_args = {"session_id": file.stem, "update_memory": False}
                        if "agent_name" in inspect.signature(tool_registry_obj.func).parameters:
                            summary_result = await tool_registry_obj.func(summary_args, self.current_agent)
                        else:
                            summary_result = await tool_registry_obj.func(summary_args)

                        is_success = True
                        if hasattr(summary_result, "success"):
                            is_success = bool(summary_result.success)
                            summary_text = str(getattr(summary_result, "output", ""))
                        else:
                            summary_text = str(summary_result)
                            if summary_text.startswith("❌"):
                                is_success = False

                        if is_success and summary_text.strip():
                            memory_mgr.append_session_summary(
                                self.current_agent,
                                file.stem,
                                summary_text,
                                max_rolling=3
                            )
                            try:
                                file.replace(file.with_suffix(".jsonl.summarized"))
                            except FileNotFoundError:
                                pass
                            logger.info(f"Summarized session {file.stem}")
                            summarized_count += 1
                        else:
                            logger.warning(
                                f"Skipping memory append for {file.stem}: summarization failed or produced error: {summary_text}"
                            )
                    else:
                        logger.debug(f"Skipping summary for {file.stem}: summarize_session tool not found.")
                except Exception as e:
                    logger.error(f"Failed to summarize session {file.stem}: {e}")
                    
            if summarized_count > 0:
                print()
            return summarized_count

    @staticmethod
    def _normalize_agent_config(agent_data: Dict[str, Any]) -> Dict[str, Any]:
        raw = dict(agent_data)
        for k in ("models", "tools"):
            raw.pop(k, None)
            
        work_dir = raw.get("working_dir") or raw.get("working_directory")
        if work_dir:
            raw["working_dir"] = work_dir
            raw["working_directory"] = work_dir

        raw_ephemeral = raw.get("ephemeral", False)
        if isinstance(raw_ephemeral, str):
            raw["ephemeral"] = raw_ephemeral.lower() in ("true", "1", "yes", "on")
        else:
            raw["ephemeral"] = bool(raw_ephemeral)

        return raw

    def _print(self, *args: Any, **kwargs: Any) -> None:
        """Print output only if the active client is CLI.

        Args:
            *args: Positional arguments forwarded to print().
            **kwargs: Keyword arguments forwarded to print().
        """
        if self.client_id == "cli":
            print(*args, **kwargs)

    def _print_markdown(self, text: str) -> None:
        """Render markdown only if the active client is CLI.

        Args:
            text: Markdown text to display.
        """
        if self.client_id == "cli":
            try:
                from rich.console import Console
                from rich.markdown import Markdown
                console = Console()
                console.print(Markdown(text))
            except ImportError:
                print(text)

    def _generate_session_id(self) -> str:
        cand = f"{int(time.time())}_{self.client_id}"
        if hasattr(self, "session_id") and self.session_id == cand:
            cand = f"{int(time.time() * 1000)}_{self.client_id}"
        return cand

    def _get_context_size_info(
        self,
        extra_messages: Optional[List[Dict[str, Any]]] = None,
        tools: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """Return context sizing statistics combining exact and estimated tokens."""
        all_messages = self.context_window + (extra_messages or [])
        total_chars = sum(len(str(m.get("content", ""))) for m in all_messages)
        estimated = self.token_estimator.estimate_context(all_messages, tools_schemas=tools)
        self.estimated_context_tokens = estimated
        effective_tokens = max(self.exact_context_tokens, estimated)
        return {
            "chars": total_chars,
            "tokens": effective_tokens,
            "estimated_tokens": estimated,
            "exact_tokens": self.exact_context_tokens,
            "messages": len(all_messages),
            "limit_tokens": self.context_max_tokens,
        }

    def fast_prune_past_turns(self) -> bool:
        """Phase 1 Fast Pruning in RAM: prune old <think> blocks and truncate past tool results to 200 chars.

        CRITICAL RULE: All reasoning blocks and tool results of the CURRENT ACTIVE TURN
        (from the latest user prompt onward) MUST REMAIN 100% INTACT AND UNTOUCHED.
        """
        if not self.context_window:
            return False

        user_indices = [i for i, m in enumerate(self.context_window) if m.get("role") == "user"]
        latest_user_idx = user_indices[-1] if user_indices else len(self.context_window)
        if latest_user_idx == 0:
            return False

        raw_pth = self.agent_config.get("preserve_thinking_in_history")
        if raw_pth is None:
            raw_pth = self.config.get_default("global.preserve_thinking_in_history", True)
        if isinstance(raw_pth, str):
            preserve_pth = raw_pth.lower() in ("true", "1", "yes", "on")
        else:
            preserve_pth = bool(raw_pth)

        pruned_anything = False
        from core.engine.llm_client import extract_thinking

        for msg in self.context_window[:latest_user_idx]:
            # 1. Prune thinking from past assistant messages during saturation
            if msg.get("role") == "assistant" and msg.get("content"):
                clean_c, had_think = extract_thinking(msg["content"])
                if had_think or clean_c != msg["content"]:
                    msg["content"] = clean_c
                    pruned_anything = True

            # 2. Truncate past tool results to 200 chars
            if msg.get("role") == "tool" and msg.get("content"):
                c = str(msg["content"])
                if len(c) > 200:
                    half = (200 - 25) // 2
                    msg["content"] = c[:half] + "\n... [TRUNCATED] ...\n" + c[-half:]
                    pruned_anything = True

        if pruned_anything:
            self.exact_context_tokens = 0
            logger.debug("Fast RAM pruning executed on %d past messages.", latest_user_idx)

        return pruned_anything

    async def _check_context_saturation(
        self,
        dispatcher,
        memory_mgr,
        estimated_tokens: Optional[int] = None,
        threshold_ratio: float = 0.75,
        roll_threshold_ratio: float = 0.90,
    ) -> bool:
        """Check context saturation using the two-phase ladder:
        Phase 1: Instant RAM pruning at saturation threshold (75-80%).
        Phase 2: LLM summarization / rollover if context remains >90% after Phase 1.
        
        Returns:
            bool: True if session was rolled, False otherwise.
        """
        if estimated_tokens is not None:
            current_tokens = estimated_tokens
        else:
            stats = self._get_context_size_info()
            current_tokens = stats["tokens"]

        saturation_threshold = int(self.context_max_tokens * threshold_ratio)
        roll_threshold = int(self.context_max_tokens * roll_threshold_ratio)

        if current_tokens >= saturation_threshold:
            logger.warning(
                "Context saturation reached (%d/%d tokens, %.1f%% >= %.1f%%). Triggering Phase 1 Fast RAM Pruning.",
                current_tokens,
                self.context_max_tokens,
                (current_tokens / max(1, self.context_max_tokens)) * 100,
                threshold_ratio * 100,
            )
            pruned = self.fast_prune_past_turns()
            if pruned:
                stats = self._get_context_size_info()
                current_tokens = stats["tokens"]

            if current_tokens >= roll_threshold:
                logger.warning(
                    "Context remains saturated after Phase 1 (%d/%d tokens, %.1f%% >= %.1f%%). Triggering Phase 2 rollover.",
                    current_tokens,
                    self.context_max_tokens,
                    (current_tokens / max(1, self.context_max_tokens)) * 100,
                    roll_threshold_ratio * 100,
                )
                await self._auto_roll_session(dispatcher, memory_mgr)
                return True

        return False

    async def abort_current_turn(self) -> bool:
        """Abort the currently executing turn if active.
        
        Returns:
            bool: True if an active turn was cancelled, False otherwise.
        """
        task = self._current_task
        if task is not None and not task.done():
            self._abort_requested = True
            task.cancel()
            if task != asyncio.current_task():
                try:
                    await asyncio.sleep(0)
                except asyncio.CancelledError:
                    pass
            return True
        return False

    async def process_input(
        self,
        raw_text: str,
        dispatcher: Any,
        memory_mgr: Any,
        reply_callback: Optional[Any] = None,
        gate_callback: Optional[Any] = None,
    ) -> None:
        """Process user input through command routing or the agentic REACT loop.

        Args:
            raw_text: Raw input text from the channel or user prompt.
            dispatcher: ToolDispatcher instance for tool execution.
            memory_mgr: MemoryManager for turn context and sessions.
            reply_callback: Optional async callback for streaming response tokens.
            gate_callback: Optional approval gate callback for dangerous operations.
        """
        target_agent = self.current_agent or self.fixed_agent or "default"
        async with AgentConcurrencyQueue.acquire(target_agent):
            async with self._turn_lock:
                self._current_task = asyncio.current_task()
                self._abort_requested = False
                try:
                    if raw_text.startswith("/"):
                        handled = await self._router.route(raw_text, dispatcher, memory_mgr, reply_callback)
                        if handled:
                            return
                            
                    await self._executor.process_input(
                        raw_text,
                        dispatcher,
                        memory_mgr,
                        reply_callback=reply_callback,
                        gate_callback=gate_callback,
                    )
                finally:
                    self._current_task = None
                    self._abort_requested = False

    async def _auto_roll_session(self, dispatcher, memory_mgr) -> None:
        try:
            logger.info(f"Rolling session {self.session_id}")

            is_ephemeral = self.agent_config.get("ephemeral", False)
            if isinstance(is_ephemeral, str):
                is_ephemeral = is_ephemeral.lower() in ("true", "1", "yes", "on")
            else:
                is_ephemeral = bool(is_ephemeral)

            if is_ephemeral:
                logger.info("Agent '%s' is ephemeral: auto-rolling session without summarization or memory update.", self.current_agent)
                self.context_window = []
                self.session_id = self._generate_session_id()
                self._update_session_writer(self.current_agent, self.session_id)
                self.exact_context_tokens = 0 
                self.estimated_context_tokens = 0
                logger.info(f"New session started: {self.session_id}")
                self._print(f"✅ Session rolled (ephemeral agent). New ID: {self.session_id}")
                return

            # Check if session has <= 1 message or no assistant response
            has_assistant = any(m.get("role") == "assistant" for m in self.context_window)
            if len(self.context_window) <= 1 and not has_assistant:
                logger.info(
                    f"Session {self.session_id} has {len(self.context_window)} message(s) without assistant response. Discarding without summarization."
                )
                sess_dir = (self._sessions_dir / self.current_agent) if self._sessions_dir is not None else (Path("sessions") / self.current_agent)
                target_file = sess_dir / f"{self.session_id}.jsonl"
                if target_file.exists():
                    try:
                        target_file.unlink()
                        logger.info(f"Deleted discarded session file: {target_file}")
                    except Exception as e:
                        logger.warning(f"Could not delete session file {target_file}: {e}")

                stale_summary = sess_dir / f"{self.session_id}.summary.md"
                if stale_summary.exists():
                    stale_summary.unlink(missing_ok=True)

                self.context_window = []
                self.session_id = self._generate_session_id()
                self._update_session_writer(self.current_agent, self.session_id)
                self.exact_context_tokens = 0 
                self.estimated_context_tokens = 0
                logger.info(f"New session started: {self.session_id}")
                self._print(f"✅ Session rolled (discarded empty/unanswered). New ID: {self.session_id}")
                return

            tool_registry_obj = dispatcher.get_tool_config("summarize_session")
            if tool_registry_obj:
                import inspect
                roll_args = {"session_id": self.session_id, "context_messages": self.context_window, "update_memory": False}
                if "agent_name" in inspect.signature(tool_registry_obj.func).parameters:
                    summary_result = await tool_registry_obj.func(roll_args, self.current_agent)
                else:
                    summary_result = await tool_registry_obj.func(roll_args)

                is_success = True
                if hasattr(summary_result, "success"):
                    is_success = bool(summary_result.success)
                    summary_text = str(getattr(summary_result, "output", ""))
                else:
                    summary_text = str(summary_result)
                    if summary_text.startswith("❌"):
                        is_success = False

                if is_success and summary_text.strip():
                    memory_mgr.append_session_summary(
                        self.current_agent,
                        self.session_id,
                        summary_text,
                        max_rolling=3
                    )
                else:
                    logger.warning(
                        f"Auto-roll summarization failed for {self.session_id}: {summary_text}. Skipping memory append."
                    )
            else:
                logger.debug("summarize_session tool not available, rolling without summary.")
                
            self.context_window = []
            self.session_id = self._generate_session_id()
            self._update_session_writer(self.current_agent, self.session_id)
            self.exact_context_tokens = 0 
            self.estimated_context_tokens = 0
            logger.info(f"New session started: {self.session_id}")
            self._print(f"✅ Session rolled. New ID: {self.session_id}")
        except Exception as e:
            logger.error(f"Session rollover failed: {e}")
            raise SessionError(str(e))

    async def _append_session(self, entry: Dict[str, Any]) -> None:
        if hasattr(self._session_writer, "append_async"):
            await self._session_writer.append_async(entry)
        else:
            await asyncio.to_thread(self._session_writer.append, entry)

    def _update_session_writer(self, agent: str, session_id: str) -> None:
        self._session_writer = SessionWriter(agent, session_id, base_dir=self._sessions_dir, parent_agent=self.parent_agent, parent_session_id=self.parent_session_id)


    def initialize_session(self) -> None:
        """Initialize session state (explicit alias for _init_session_state)."""
        self._init_session_state()

    async def summarize_past_sessions(self, dispatcher: Any, memory_mgr: Any) -> int:
        """Summarize past sessions on startup (explicit alias for startup_tasks)."""
        return await self.startup_tasks(dispatcher, memory_mgr)

    async def roll_session(self, dispatcher: Any, memory_mgr: Any) -> None:
        """Roll current session into a new one (explicit alias for _auto_roll_session)."""
        await self._auto_roll_session(dispatcher, memory_mgr)

    async def close(self) -> None:
        """Close engine resources including persistent HTTP client."""
        if hasattr(self, "_llm_client") and self._llm_client is not None:
            await self._llm_client.close()

