"""Core engine for processing user input and managing AI interactions."""

import asyncio
from contextlib import nullcontext
import json
import time
from pathlib import Path
from typing import List, Dict, Any, Optional, Tuple
from logging import getLogger

from core.config import ConfigStore, get_store
from core.common import EngineError, Paths, SessionError
from core.common.file_io import sync_atomic_write_json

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
        use_agent_queue: Optional[bool] = None,
    ) -> None:
        """Initialize the CecioEngine.

        Args:
            config: Optional ConfigStore instance (defaults to global store).
            client_id: Identifier of the invoking client/channel (e.g. 'cli', 'telegram').
            agent_name: Optional initial agent name to bind.
            sessions_dir: Optional custom base directory for session persistence.
            use_agent_queue: Whether turns serialize on the persistent agent's shared queue.
                Defaults to False for isolated subagent runs (`sub_*`) and True otherwise.
        """
        self.client_id = client_id
        self.config = config or get_store()
        self._sessions_dir = Path(sessions_dir) if sessions_dir is not None else None
        self.parent_agent = parent_agent
        self.parent_session_id = parent_session_id
        self._use_agent_queue: bool = (
            (not str(client_id).startswith("sub_"))
            if use_agent_queue is None
            else bool(use_agent_queue)
        )

        self.token_estimator = TokenEstimator()
        self.exact_context_tokens = 0
        self.estimated_context_tokens = 0
        self.last_generation_metrics: Optional[GenerationMetrics] = None
        self.last_user_message: Optional[str] = None
        self._turn_lock = asyncio.Lock()
        self._current_task: Optional[asyncio.Task] = None
        self._abort_requested: bool = False
        self.show_thinking_override: Optional[bool] = None
        self.show_tools: bool = False
        self.last_finish_reason: Optional[str] = None

        self.fixed_agent = agent_name
        self.current_agent = agent_name or self.config.get("global.default_agent")
        if not self.current_agent:
            agents = self.config.get_dict("agents")
            self.current_agent = next(iter(agents), None)

        if not self.current_agent:
            raise EngineError("No agent configured in config.")

        self._apply_agent_config(self.current_agent)
        self._load_agent_preferences()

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
            self._load_agent_preferences()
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
        
    def _preferences_path(self) -> Path:
        """Return path to per-agent persisted UI/display preferences."""
        sess_dir = (self._sessions_dir / self.current_agent) if self._sessions_dir is not None else (Paths.sessions / self.current_agent)
        return sess_dir / "preferences.json"

    def _load_agent_preferences(self) -> None:
        """Load per-agent persisted display preferences (show_thinking_override, show_tools)."""
        self.show_thinking_override = None
        self.show_tools = False
        if getattr(self, "is_sandbox", False):
            return
        pref_path = self._preferences_path()
        if not pref_path.exists():
            return
        try:
            raw = pref_path.read_text(encoding="utf-8").strip()
            if not raw:
                return
            data = json.loads(raw)
            if not isinstance(data, dict):
                return
            if "show_thinking_override" in data:
                val = data["show_thinking_override"]
                if val is None or isinstance(val, bool):
                    self.show_thinking_override = val
            if "show_tools" in data and isinstance(data["show_tools"], bool):
                self.show_tools = data["show_tools"]
        except Exception as e:
            logger.debug("Failed to load preferences from %s: %s", pref_path, e)

    def save_agent_preferences(self) -> None:
        """Persist per-agent display preferences atomically."""
        if getattr(self, "is_sandbox", False) or str(getattr(self, "client_id", "")).startswith("sub_"):
            return
        pref_path = self._preferences_path()
        payload = {
            "show_thinking_override": self.show_thinking_override,
            "show_tools": bool(self.show_tools),
        }
        try:
            sync_atomic_write_json(pref_path, payload)
        except Exception as e:
            logger.warning("Failed to save preferences to %s: %s", pref_path, e)

    def _init_session_state(self) -> None:
        """Initialize session state, potentially resuming the last session."""
        self.last_user_message = None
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
            
        sess_dir = (self._sessions_dir / self.current_agent) if self._sessions_dir is not None else (Paths.sessions / self.current_agent)
        if not new_session and sess_dir.exists():
            files = [f for f in sess_dir.glob("*.jsonl") if not f.name.endswith(".summarized")]
            if files:
                latest_file = max(files, key=lambda p: p.stat().st_mtime)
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

                    for msg in reversed(self.context_window):
                        if msg.get("role") == "user" and str(msg.get("content", "")).strip():
                            self.last_user_message = str(msg["content"])
                            break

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
                
            sess_dir = (self._sessions_dir / self.current_agent) if self._sessions_dir is not None else (Paths.sessions / self.current_agent)
            if not sess_dir.exists():
                return 0
                
            files = list(sess_dir.glob("*.jsonl"))
            
            summarized_count = 0
            from core.memory.session_summarizer import SessionSummarizer
            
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
                    logger.info(f"Summarizing old session {file.stem} on startup...")
                    summary_result = await SessionSummarizer.summarize_session(
                        agent_name=self.current_agent,
                        session_id=file.stem,
                        update_memory=False,
                        sessions_dir=self._sessions_dir,
                        memory_mgr=memory_mgr,
                        config_store=self.config,
                    )

                    is_success = bool(summary_result.success)
                    summary_text = str(getattr(summary_result, "output", ""))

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
        cand = f"{int(time.time())}"
        if hasattr(self, "session_id") and self.session_id == cand:
            cand = f"{int(time.time() * 1000)}"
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

    async def post_turn_compaction(
        self,
        dispatcher: Any = None,
        memory_mgr: Any = None,
    ) -> bool:
        """Execute post-turn Two-Phase Compaction based on global.compaction settings.

        Phase 1: Mechanical in-RAM trim at zero token cost.
                 Removes <think> blocks from prior turns if cut_thinking is True.
                 Crops past intermediate tool outputs to max_tool_output_chars (100).
                 Calculates proportional token estimation:
                 estimated_tokens = int(prior_tokens * (chars_after / max(1, chars_before)))
                 If estimated_tokens <= context_max_tokens * target_ratio (0.60):
                     Updates exact_context_tokens and continues in RAM (zero LLM calls).

        Phase 2: If estimated_tokens > target_ratio (0.60):
                 Invokes LLM summary utilizing hot KV cache in VRAM.
                 Archives raw uncompacted session to sessions/<agent>/<session_id>.jsonl + summary.
                 Initializes new active session with the summary.

        Returns:
            bool: True if compaction (Phase 1 or Phase 2) was performed, False if below trigger.
        """
        if not self.context_window:
            return False

        # Read compaction config with hierarchical fallback (agent -> global -> defaults)
        merged_comp = self._get_compaction_settings()

        trigger_ratio = float(merged_comp.get("trigger_ratio", 0.85))
        target_ratio = float(merged_comp.get("target_ratio", 0.60))

        raw_cut = merged_comp.get("cut_thinking", True)
        if isinstance(raw_cut, str):
            cut_thinking = raw_cut.lower() in ("true", "1", "yes", "on")
        else:
            cut_thinking = bool(raw_cut)

        max_tool_chars = int(merged_comp.get("max_tool_output_chars", 100))

        max_tokens = self.context_max_tokens or 8192
        current_tokens = self.exact_context_tokens if self.exact_context_tokens > 0 else self._get_context_size_info()["tokens"]
        trigger_tokens = int(max_tokens * trigger_ratio)
        target_tokens = int(max_tokens * target_ratio)

        if current_tokens <= trigger_tokens:
            return False

        logger.info(
            "Context tokens (%d) exceed compaction trigger (%.2f * %d = %d). Triggering Phase 1 RAM trim.",
            current_tokens, trigger_ratio, max_tokens, trigger_tokens
        )

        # -------------------------------------------------------------
        # Phase 1: Mechanical in-RAM trim (zero token cost)
        # -------------------------------------------------------------
        user_indices = [i for i, m in enumerate(self.context_window) if m.get("role") == "user"]
        latest_user_idx = user_indices[-1] if user_indices else len(self.context_window)

        chars_before = sum(len(str(m.get("content", ""))) for m in self.context_window)
        prior_tokens = current_tokens

        from core.engine.llm_client import extract_thinking

        # Apply trimming exclusively to prior turns (leave active turn intact)
        for msg in self.context_window[:latest_user_idx]:
            # Strip <think> from past assistant messages
            if cut_thinking and msg.get("role") == "assistant" and msg.get("content"):
                clean_c, _ = extract_thinking(msg["content"])
                msg["content"] = clean_c

            # Crop past tool outputs to max_tool_output_chars (100)
            if msg.get("role") == "tool" and msg.get("content"):
                c = str(msg["content"])
                if len(c) > max_tool_chars:
                    msg["content"] = c[:max_tool_chars]

        chars_after = sum(len(str(m.get("content", ""))) for m in self.context_window)

        # Proportional token estimation formula:
        estimated_tokens = int(prior_tokens * (chars_after / max(1, chars_before)))

        if estimated_tokens <= target_tokens:
            self.exact_context_tokens = estimated_tokens
            self.estimated_context_tokens = estimated_tokens
            logger.info(
                "Phase 1 RAM trim successful: reduced from %d to %d tokens (<= target %d). Continuing in RAM without LLM call.",
                prior_tokens, estimated_tokens, target_tokens
            )
            return True

        # -------------------------------------------------------------
        # Phase 2: Hot KV-Cache VRAM Summary & Session Archiving/Rollover
        # -------------------------------------------------------------
        logger.warning(
            "Phase 1 RAM trim insufficient: estimated %d tokens > target %d tokens. Triggering Phase 2 Hot KV-Cache summary.",
            estimated_tokens, target_tokens
        )

        is_ephemeral = self.agent_config.get("ephemeral", False)
        if isinstance(is_ephemeral, str):
            is_ephemeral = is_ephemeral.lower() in ("true", "1", "yes", "on")
        else:
            is_ephemeral = bool(is_ephemeral)

        if is_ephemeral:
            self.context_window = []
            self.session_id = self._generate_session_id()
            self._update_session_writer(self.current_agent, self.session_id)
            self.exact_context_tokens = 0
            self.estimated_context_tokens = 0
            return True

        summary_text = ""
        # 1. Primary: call active LLM client directly on the warm KV-cache context
        if hasattr(self, "_llm_client") and self._llm_client:
            try:
                summary_messages = [
                    *self.context_window,
                    {
                        "role": "user",
                        "content": (
                            "[SYSTEM DIRECTIVE: Genera un riassunto conciso ed efficace "
                            "(4-6 punti salienti) della sessione di lavoro svolta finora.]"
                        ),
                    },
                ]
                llm_res = await self._llm_client.call_lmstudio(summary_messages, dispatcher, suppress_output=True)
                raw_s = llm_res[0] if isinstance(llm_res, (tuple, list)) else str(llm_res)
                summary_text, _ = extract_thinking(raw_s)
            except Exception as e:
                logger.warning("Direct LLM hot-cache summary failed: %s", e)

        # 2. Fallback: core SessionSummarizer (HTTP or structural)
        if not summary_text or summary_text.startswith("❌"):
            try:
                from core.memory.session_summarizer import SessionSummarizer

                res = await SessionSummarizer.summarize_session(
                    agent_name=self.current_agent,
                    session_id=self.session_id,
                    context_messages=self.context_window,
                    update_memory=False,
                    sessions_dir=self._sessions_dir,
                    memory_mgr=memory_mgr,
                    config_store=self.config,
                )
                if res.success:
                    summary_text = str(res.output or "")
            except Exception as e:
                logger.warning("Core SessionSummarizer failed during Phase 2: %s", e)

        # 3. Structural fallback if LLM is offline/unavailable
        if not summary_text or summary_text.startswith("❌"):
            user_queries = [m.get("content", "")[:80] for m in self.context_window if m.get("role") == "user"]
            summary_text = f"Riassunto automatico sessione {self.session_id}:\n" + "\n".join(f"- {q}" for q in user_queries[:5])

        # 4. Archive raw uncompacted session & summary file to sessions/<agent>/
        sess_dir = (self._sessions_dir / self.current_agent) if self._sessions_dir is not None else (Paths.sessions / self.current_agent)
        sess_dir.mkdir(parents=True, exist_ok=True)
        raw_session_file = sess_dir / f"{self.session_id}.jsonl"
        if not raw_session_file.exists():
            try:
                with open(raw_session_file, "w", encoding="utf-8") as f:
                    meta = {
                        "_type": "metadata",
                        "session_id": self.session_id,
                        "agent": self.current_agent,
                        "created_at": time.time(),
                        "parent_agent": None,
                        "parent_session_id": None,
                    }
                    f.write(json.dumps(meta) + "\n")
                    for m in self.context_window:
                        f.write(json.dumps(m) + "\n")
            except Exception as se_err:
                logger.debug("Failed writing raw session file fallback: %s", se_err)

        summary_file = sess_dir / f"{self.session_id}.summary.md"
        try:
            from core.common.atomic import atomic_write_text
            await atomic_write_text(summary_file, summary_text, encoding="utf-8")
        except Exception:
            try:
                summary_file.write_text(summary_text, encoding="utf-8")
            except Exception as e:
                logger.error("Failed to write summary file %s: %s", summary_file, e)

        # 5. Update memory manager if present
        if memory_mgr and hasattr(memory_mgr, "append_session_summary"):
            try:
                memory_mgr.append_session_summary(
                    self.current_agent,
                    self.session_id,
                    summary_text,
                    max_rolling=3,
                )
            except Exception as mem_err:
                logger.debug("Failed to append summary to memory: %s", mem_err)

        # 6. Initialize new active session with summary
        old_session_id = self.session_id
        new_session_id = self._generate_session_id()
        self.session_id = new_session_id
        self._update_session_writer(self.current_agent, new_session_id)

        summary_content = f"[Riassunto sessione precedente {old_session_id}]:\n{summary_text}"
        summary_entry = {"role": "user", "content": summary_content}
        assistant_ack = {"role": "assistant", "content": "Ho recepito il riassunto della sessione precedente. Sono pronto a continuare."}
        self.context_window = [summary_entry, assistant_ack]

        await self._append_session({"role": "user", "content": summary_content})
        await self._append_session({"role": "ai", "content": assistant_ack["content"]})

        self.exact_context_tokens = 0
        if hasattr(self, "token_estimator") and hasattr(self.token_estimator, "estimate_context"):
            try:
                self.estimated_context_tokens = self.token_estimator.estimate_context(self.context_window)
            except Exception:
                self.estimated_context_tokens = 0
        else:
            self.estimated_context_tokens = 0

        logger.info(
            "Phase 2 rollover completed. New session %s initialized with summary (%d estimated tokens).",
            new_session_id, self.estimated_context_tokens
        )
        return True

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
        channel: Optional[str] = None,
    ) -> None:
        """Process user input through command routing or the agentic REACT loop.

        Args:
            raw_text: Raw input text from the channel or user prompt.
            dispatcher: ToolDispatcher instance for tool execution.
            memory_mgr: MemoryManager for turn context and sessions.
            reply_callback: Optional async callback for streaming response tokens.
            gate_callback: Optional approval gate callback for dangerous operations.
            channel: Originating channel name (e.g. 'cli', 'telegram', 'web', 'scheduler').
        """
        if raw_text.startswith("/") and hasattr(self, "_router") and self._router.can_run_during_turn(raw_text):
            effective_channel = channel or ("telegram" if reply_callback is not None else "cli")
            handled = await self._router.route(
                raw_text,
                dispatcher,
                memory_mgr,
                reply_callback,
                channel=effective_channel,
                gate_callback=gate_callback,
            )
            if handled:
                return

        target_agent = self.current_agent or self.fixed_agent or "default"
        queue_ctx = AgentConcurrencyQueue.acquire(target_agent) if self._use_agent_queue else nullcontext()
        async with queue_ctx:
            async with self._turn_lock:
                self.current_turn_channel = channel or ("telegram" if reply_callback is not None else "cli")
                self._current_task = asyncio.current_task()
                self._abort_requested = False
                try:
                    if raw_text.startswith("/"):
                        handled = await self._router.route(
                            raw_text,
                            dispatcher,
                            memory_mgr,
                            reply_callback,
                            channel=self.current_turn_channel,
                            gate_callback=gate_callback,
                        )
                        if handled:
                            return

                    if raw_text and raw_text.strip():
                        self.last_user_message = raw_text
                    await self._executor.process_input(
                        raw_text,
                        dispatcher,
                        memory_mgr,
                        reply_callback=reply_callback,
                        gate_callback=gate_callback,
                    )
                    await self.post_turn_compaction(dispatcher, memory_mgr)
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
                self.last_user_message = None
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
                sess_dir = (self._sessions_dir / self.current_agent) if self._sessions_dir is not None else (Paths.sessions / self.current_agent)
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
                self.last_user_message = None
                self.session_id = self._generate_session_id()
                self._update_session_writer(self.current_agent, self.session_id)
                self.exact_context_tokens = 0 
                self.estimated_context_tokens = 0
                logger.info(f"New session started: {self.session_id}")
                self._print(f"✅ Session rolled (discarded empty/unanswered). New ID: {self.session_id}")
                return

            try:
                from core.memory.session_summarizer import SessionSummarizer

                summary_result = await SessionSummarizer.summarize_session(
                    agent_name=self.current_agent,
                    session_id=self.session_id,
                    context_messages=self.context_window,
                    update_memory=False,
                    sessions_dir=self._sessions_dir,
                    memory_mgr=memory_mgr,
                    config_store=self.config,
                )
                is_success = bool(summary_result.success)
                summary_text = str(getattr(summary_result, "output", ""))

                if is_success and summary_text.strip() and memory_mgr:
                    memory_mgr.append_session_summary(
                        self.current_agent,
                        self.session_id,
                        summary_text,
                        max_rolling=3,
                    )
                else:
                    logger.warning(
                        f"Auto-roll summarization failed for {self.session_id}: {summary_text}. Skipping memory append."
                    )
            except Exception as sum_err:
                logger.warning(f"Auto-roll summarization error for {self.session_id}: {sum_err}")
                
            self.context_window = []
            self.last_user_message = None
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
        entry_copy = dict(entry)
        if "channel" not in entry_copy:
            entry_copy["channel"] = getattr(self, "current_turn_channel", "cli") or "cli"
        if hasattr(self._session_writer, "append_async"):
            await self._session_writer.append_async(entry_copy)
        else:
            await asyncio.to_thread(self._session_writer.append, entry_copy)

    def _update_session_writer(self, agent: str, session_id: str) -> None:
        self._session_writer = SessionWriter(agent, session_id, base_dir=self._sessions_dir, parent_agent=self.parent_agent, parent_session_id=self.parent_session_id)


    def list_available_models(self) -> List[str]:
        """Return all configured models formatted as 'provider/model'."""
        providers = self.config.get_dict("providers") or {}
        models: List[str] = []
        for p_name, p_cfg in providers.items():
            if not isinstance(p_cfg, dict):
                continue
            p_models = p_cfg.get("models") or {}
            if isinstance(p_models, dict):
                for m_name in p_models.keys():
                    models.append(f"{p_name}/{m_name}")
        return models

    def apply_runtime_model(self, model_key: str) -> str:
        """Switch the active model at runtime in RAM without modifying config.yaml."""
        clean_key = str(model_key or "").strip()
        if not clean_key:
            raise EngineError("Specificare un modello nel formato 'provider/modello'.")

        if "/" in clean_key:
            provider_name, model_name = clean_key.split("/", 1)
        else:
            # Try matching bare model name across configured providers
            providers = self.config.get_dict("providers") or {}
            matched = []
            for p_name, p_cfg in providers.items():
                p_models = (p_cfg or {}).get("models") or {}
                if clean_key in p_models:
                    matched.append((p_name, clean_key))
            if len(matched) == 1:
                provider_name, model_name = matched[0]
                clean_key = f"{provider_name}/{model_name}"
            else:
                raise EngineError(
                    f"Modello '{clean_key}' non trovato o ambiguo. Usa il formato 'provider/modello'."
                )

        provider_config = self.config.get_dict(f"providers.{provider_name}")
        if not provider_config:
            raise EngineError(f"Provider '{provider_name}' non trovato in configurazione.")

        models_dict = provider_config.get("models") or {}
        model_config = models_dict.get(model_name)
        if not model_config and models_dict:
            matched_name, matched_cfg = self._find_model_by_id(models_dict, model_name)
            if matched_cfg:
                model_name = matched_name or model_name
                model_config = matched_cfg
                clean_key = f"{provider_name}/{model_name}"

        if not model_config:
            raise EngineError(f"Modello '{model_name}' non configurato sotto provider '{provider_name}'.")

        self.model_key = clean_key
        self.provider_config = provider_config
        self.model_config = model_config
        self.model_name = model_name
        self.context_max_tokens = int(model_config.get("max_context_tokens") or model_config.get("context_window") or 8192)
        return clean_key

    def _get_compaction_settings(self) -> Dict[str, Any]:
        """Resolve compaction settings with agent -> global -> safe default fallback."""
        comp_cfg = self.agent_config.get("compaction") if isinstance(self.agent_config.get("compaction"), dict) else {}
        global_comp: Dict[str, Any] = {}
        if self.config is not None:
            try:
                raw_global = self.config.get_dict("global.compaction")
                if isinstance(raw_global, dict):
                    global_comp = raw_global
            except Exception:
                if hasattr(self.config, "get_default"):
                    raw_def = self.config.get_default("global.compaction", {})
                    if isinstance(raw_def, dict):
                        global_comp = raw_def
        return {**global_comp, **comp_cfg}

    def manual_compact_ram(self) -> Dict[str, Any]:
        """Run Phase 1 mechanical RAM compaction (<think> removal + tool output cropping) on prior turns."""
        if not self.context_window:
            return {
                "compacted": False,
                "chars_before": 0,
                "chars_after": 0,
                "tokens_before": 0,
                "tokens_after": 0,
                "saved_tokens": 0,
                "think_stripped": 0,
                "tool_cropped": 0,
            }

        merged_comp = self._get_compaction_settings()
        max_tool_chars = int(merged_comp.get("max_tool_output_chars", 100))

        chars_before = sum(len(str(m.get("content", ""))) for m in self.context_window)
        tokens_before = (
            self.exact_context_tokens
            if self.exact_context_tokens > 0
            else self._get_context_size_info()["tokens"]
        )

        from core.engine.llm_client import extract_thinking

        user_indices = [i for i, m in enumerate(self.context_window) if m.get("role") == "user"]
        latest_user_idx = user_indices[-1] if len(user_indices) > 1 else len(self.context_window)

        think_stripped = 0
        tool_cropped = 0
        for msg in self.context_window[:latest_user_idx]:
            if msg.get("role") == "assistant" and msg.get("content"):
                clean_c, had_think = extract_thinking(str(msg["content"]))
                if had_think or clean_c != msg["content"]:
                    msg["content"] = clean_c
                    think_stripped += 1

            if msg.get("role") == "tool" and msg.get("content"):
                c = str(msg["content"])
                if len(c) > max_tool_chars:
                    msg["content"] = c[:max_tool_chars]
                    tool_cropped += 1

        chars_after = sum(len(str(m.get("content", ""))) for m in self.context_window)
        compacted = think_stripped > 0 or tool_cropped > 0
        if compacted:
            tokens_after = int(tokens_before * (chars_after / max(1, chars_before)))
            self.exact_context_tokens = tokens_after
            self.estimated_context_tokens = tokens_after
        else:
            tokens_after = tokens_before

        return {
            "compacted": compacted,
            "chars_before": chars_before,
            "chars_after": chars_after,
            "tokens_before": tokens_before,
            "tokens_after": tokens_after,
            "saved_tokens": max(0, tokens_before - tokens_after),
            "think_stripped": think_stripped,
            "tool_cropped": tool_cropped,
        }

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

