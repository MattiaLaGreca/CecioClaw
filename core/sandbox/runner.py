"""Sandbox Agent Runner for CecioClaw.

Executes multi-turn REACT loops within air-gapped sandboxes on top of the shared
core `EngineExecutor`, enforcing ToolExecutionContext confinement and security gates
without acquiring production AgentConcurrencyQueue locks or mutating production state.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from core.common.file_io import atomic_write_json
from core.dispatcher.dispatcher import ToolDispatcher
from core.engine.executor import EngineExecutor
from core.providers.base import ProviderResponse, SamplingProfile
from core.providers.router import ProviderRouter
from core.sandbox.manager import SandboxInstance
from core.security.context import ToolExecutionContext

logger = logging.getLogger("cecioclaw.sandbox.runner")


class _SandboxConfigView:
    """Isolated read-only config adapter exposing sandbox tools and execution limits."""

    def __init__(self, sandbox: SandboxInstance, max_iterations: int) -> None:
        self._sandbox_agent = sandbox.sandbox_id
        self._allowed_tools: List[str] = list(sandbox.meta.tools or [])
        raw_tools_cfg = (sandbox.meta.agent_profile or {}).get("tools_config")
        self._tools_cfg: Dict[str, Any] = dict(raw_tools_cfg) if isinstance(raw_tools_cfg, dict) else {}
        self._max_iterations = max_iterations

    def get_dict(self, path: str, default: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        if path == f"agents.{self._sandbox_agent}.tools":
            result: Dict[str, Any] = {}
            for tool_name in self._allowed_tools:
                per_tool = self._tools_cfg.get(tool_name)
                result[tool_name] = dict(per_tool) if isinstance(per_tool, dict) else {}
            return result
        return dict(default) if isinstance(default, dict) else {}

    def get_default(self, path: str, default: Any = None) -> Any:
        if path == "global.max_iterations":
            return self._max_iterations
        if path == "global.preserve_thinking_in_history":
            return True
        if path == "global.show_thinking":
            return False
        return default


class _SandboxContextBuilder:
    """System prompt builder adapter serving the sandbox system prompt."""

    def __init__(self, system_prompt: str) -> None:
        self._system_prompt = system_prompt

    async def build_system_prompt(self, memory_mgr: Any = None) -> str:
        return self._system_prompt


class _SandboxLLMClientAdapter:
    """Adapts ProviderRouter.route_and_complete to the EngineExecutor LLM interface."""

    def __init__(
        self,
        provider_router: ProviderRouter,
        target_model: str,
        tools_to_pass: Optional[List[Dict[str, Any]]],
        profile: SamplingProfile,
        ctx: ToolExecutionContext,
    ) -> None:
        self._provider_router = provider_router
        self._target_model = target_model
        self._tools_to_pass = tools_to_pass
        self._profile = profile
        self._ctx = ctx

        self.iterations_done: int = 0
        self.last_response_text: str = ""
        self.partial_text: str = ""
        self.had_error: bool = False
        self.last_error: str = ""

    @staticmethod
    def _normalize_provider_tool_calls(
        raw_tool_calls: Optional[List[Dict[str, Any]]],
        iteration: int,
    ) -> Optional[List[Dict[str, Any]]]:
        """Convert provider tool call records to EngineExecutor's expected structure."""
        if not raw_tool_calls:
            return None

        normalized: List[Dict[str, Any]] = []
        for idx, tc in enumerate(raw_tool_calls):
            if not isinstance(tc, dict):
                continue
            func_dict = tc.get("function") if isinstance(tc.get("function"), dict) else {}
            tc_name = tc.get("name") or func_dict.get("name", "")
            if "arguments" in tc and tc["arguments"] is not None:
                raw_args = tc["arguments"]
            elif "arguments" in func_dict and func_dict["arguments"] is not None:
                raw_args = func_dict["arguments"]
            else:
                raw_args = {}
            call_id = tc.get("id") or f"call_{iteration}_{idx}_{int(time.time() * 1000)}"
            normalized.append({
                "id": call_id,
                "name": tc_name,
                "arguments": raw_args,
            })
        return normalized or None

    async def call_lmstudio(
        self,
        full_context: List[Dict[str, Any]],
        dispatcher: Any,
        suppress_output: bool = False,
        reply_callback: Optional[Any] = None,
    ) -> tuple[str, Optional[List[Dict[str, Any]]], str]:
        iteration_idx = self.iterations_done
        self.iterations_done += 1
        logger.info("Sandbox REACT iteration %d", self.iterations_done)

        messages_to_send = [dict(m) for m in full_context]
        if (
            messages_to_send
            and messages_to_send[0].get("role") == "system"
            and not messages_to_send[0].get("content")
        ):
            messages_to_send.pop(0)

        try:
            resp: ProviderResponse = await self._provider_router.route_and_complete(
                model_key=self._target_model,
                messages=messages_to_send,
                tools=self._tools_to_pass,
                profile=self._profile,
                execution_context=self._ctx,
            )
        except Exception as exc:
            self.had_error = True
            self.last_error = str(exc)
            raise

        self.last_response_text = resp.content or ""
        norm_tcs = self._normalize_provider_tool_calls(resp.tool_calls, iteration_idx)
        return (resp.content or "", norm_tcs, resp.thinking or "")


class _SandboxEngineAdapter:
    """In-memory engine adapter allowing EngineExecutor to run air-gapped sandbox turns."""

    def __init__(
        self,
        sandbox: SandboxInstance,
        ctx: ToolExecutionContext,
        target_model: str,
        benchmark_name: str,
        max_iterations: int,
        llm_client: _SandboxLLMClientAdapter,
    ) -> None:
        self.current_agent = sandbox.sandbox_id
        self.client_id = f"sandbox:{sandbox.sandbox_id}"
        self.current_turn_channel = "sandbox"
        self.is_sandbox = True
        self.sandbox_id = sandbox.sandbox_id
        self.workspace_dir = sandbox.workspace_dir
        self.execution_context = ctx
        self.session_id = benchmark_name
        self.model_key = target_model
        self.model_name = target_model

        self.config = _SandboxConfigView(sandbox, max_iterations=max_iterations)
        self.agent_config: Dict[str, Any] = {
            "max_iterations": max_iterations,
            "show_thinking": False,
            "preserve_thinking_in_history": True,
            "preserve_thinking_in_loop": False,
        }
        self.model_config: Dict[str, Any] = {}
        self.context_window: List[Dict[str, Any]] = []
        self.context_max_tokens: int = 1_000_000
        self.show_thinking_override: Optional[bool] = False
        self.show_tools: bool = False
        self._abort_requested: bool = False
        self._last_actions: List[Any] = []
        self.token_estimator: Optional[Any] = None

        self._context_builder = _SandboxContextBuilder(sandbox.meta.system_prompt or "")
        self._llm_client = llm_client

        self.transcription: List[Dict[str, Any]] = []
        self.tool_calls_record: List[Dict[str, Any]] = []
        self.final_response: Optional[str] = None
        self.overall_success: bool = True

    def _print(self, text: str) -> None:
        logger.debug("[Sandbox:%s] %s", self.sandbox_id, text)

    def _print_markdown(self, text: str) -> None:
        logger.debug("[Sandbox:%s] %s", self.sandbox_id, text)

    def _get_context_size_info(self) -> Dict[str, int]:
        return {"tokens": 0}

    def fast_prune_past_turns(self) -> bool:
        return False

    async def _check_context_saturation(self, dispatcher: Any, memory_mgr: Any) -> None:
        return None

    async def _auto_roll_session(self, dispatcher: Any, memory_mgr: Any) -> None:
        return None

    async def post_turn_compaction(self, dispatcher: Any, memory_mgr: Any) -> None:
        return None

    async def _append_session(self, entry: Dict[str, Any]) -> None:
        role = entry.get("role")
        if role == "user":
            self.transcription.append({
                "role": "user",
                "content": entry.get("content", ""),
            })
        elif role == "ai":
            asst_record: Dict[str, Any] = {
                "role": "assistant",
                "content": entry.get("content", ""),
            }
            if entry.get("reasoning"):
                asst_record["thinking"] = entry["reasoning"]
            if entry.get("tool_calls"):
                asst_record["tool_calls"] = entry["tool_calls"]
            self.transcription.append(asst_record)
            if not entry.get("tool_calls"):
                self.final_response = entry.get("content", "")

    def on_tool_executed(
        self,
        tool_name: Any,
        tool_args: Any,
        output: str,
        success: bool,
        tool_call_id: str,
    ) -> None:
        if not success:
            self.overall_success = False
        self.tool_calls_record.append({
            "name": tool_name,
            "arguments": tool_args,
            "output": output,
            "success": success,
            "tool_call_id": tool_call_id,
        })
        self.transcription.append({
            "role": "tool",
            "name": tool_name,
            "content": output,
            "tool_call_id": tool_call_id,
            "success": success,
        })


class SandboxAgentRunner:
    """Agentic REACT runner executing within an air-gapped sandbox environment."""

    def __init__(
        self,
        sandbox: SandboxInstance,
        dispatcher: ToolDispatcher,
        provider_router: ProviderRouter,
        max_iterations: int = 25,
        gate_callback: Optional[Any] = None,
    ) -> None:
        self.sandbox = sandbox
        self.dispatcher = dispatcher
        self.provider_router = provider_router
        self.max_iterations = max_iterations
        self.gate_callback = gate_callback
        self.ctx: ToolExecutionContext = sandbox.get_execution_context()

    def _build_tools_schemas(self) -> Optional[List[Dict[str, Any]]]:
        """Construct OpenAI tool schemas filtered by sandbox.meta.tools."""
        tools_schemas: List[Dict[str, Any]] = []
        allowed_tools: Set[str] = set(self.sandbox.meta.tools or [])
        for tool_name in allowed_tools:
            t_cfg = self.dispatcher.get_tool_config(tool_name)
            if not t_cfg:
                continue
            schema: Dict[str, Any] = {
                "type": "function",
                "function": {
                    "name": t_cfg.name,
                    "description": t_cfg.description,
                },
            }
            if t_cfg.parameters:
                schema["function"]["parameters"] = t_cfg.parameters
            tools_schemas.append(schema)
        return tools_schemas if tools_schemas else None

    async def run(
        self,
        prompt: str,
        benchmark_name: str,
        model: Optional[str] = None,
        profile: Optional[SamplingProfile] = None,
    ) -> Dict[str, Any]:
        """Execute a multi-turn REACT loop in the sandbox and persist the session.

        Args:
            prompt: User prompt to trigger the agent with.
            benchmark_name: Target benchmark name for session persistence (e.g. 'benchmark_finanza').
            model: Optional model key override (defaults to sandbox agent_profile model_key).
            profile: Optional SamplingProfile override (defaults to sandbox parameters).

        Returns:
            Dictionary containing the complete serialized session.
        """
        target_model = model or self.sandbox.meta.agent_profile.get("model_key") or "LMStudio/default"
        if profile is None:
            profile = SamplingProfile.from_dict(self.sandbox.meta.parameters or {})

        clean_name = benchmark_name[:-5] if benchmark_name.endswith(".json") else benchmark_name
        clean_name = Path(clean_name).name

        tools_to_pass = self._build_tools_schemas()
        llm_adapter = _SandboxLLMClientAdapter(
            provider_router=self.provider_router,
            target_model=target_model,
            tools_to_pass=tools_to_pass,
            profile=profile,
            ctx=self.ctx,
        )
        engine_adapter = _SandboxEngineAdapter(
            sandbox=self.sandbox,
            ctx=self.ctx,
            target_model=target_model,
            benchmark_name=clean_name,
            max_iterations=self.max_iterations,
            llm_client=llm_adapter,
        )

        logger.info(
            "Starting SandboxAgentRunner for '%s' via core EngineExecutor (sandbox: %s, model: %s, max_iterations: %d)",
            benchmark_name,
            self.sandbox.sandbox_id,
            target_model,
            self.max_iterations,
        )

        executor = EngineExecutor(engine_adapter)
        if prompt.lstrip().startswith("/"):
            await executor._react_loop(
                prompt,
                self.dispatcher,
                None,
                reply_callback=None,
                gate_callback=self.gate_callback,
            )
        else:
            await executor.process_input(
                prompt,
                self.dispatcher,
                None,
                reply_callback=None,
                gate_callback=self.gate_callback,
            )

        overall_success = engine_adapter.overall_success and not llm_adapter.had_error
        if llm_adapter.had_error and engine_adapter.final_response is None:
            final_response = f"Error: {llm_adapter.last_error}"
        elif engine_adapter.final_response is not None:
            final_response = engine_adapter.final_response
        else:
            final_response = llm_adapter.last_response_text

        now_iso = datetime.now(timezone.utc).isoformat()
        session_data: Dict[str, Any] = {
            "sandbox_id": self.sandbox.sandbox_id,
            "benchmark_name": clean_name,
            "model": target_model,
            "system_prompt": self.sandbox.meta.system_prompt,
            "prompt": prompt,
            "final_response": final_response,
            "iterations": llm_adapter.iterations_done,
            "status": "completed" if overall_success else "failed",
            "success": overall_success,
            "tool_calls": engine_adapter.tool_calls_record,
            "transcription": engine_adapter.transcription,
            "created_at": now_iso,
        }

        self.sandbox.sessions_dir.mkdir(parents=True, exist_ok=True)
        session_file = self.sandbox.sessions_dir / f"{clean_name}.json"
        await atomic_write_json(session_file, session_data)
        logger.info("Persisted sandbox session to %s", session_file)

        return session_data
