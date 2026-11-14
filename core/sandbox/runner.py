"""Sandbox Agent Runner for CecioClaw.

Executes real multi-turn REACT loops within air-gapped sandboxes, intercepting
and physically executing allowed tools via ToolDispatcher with ToolExecutionContext
and strict SecurityGuard confinement, persisting execution sessions to benchmark JSON.
"""

from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Union

from core.common.async_io import atomic_write_json
from core.dispatcher.base_tool import ToolResult
from core.dispatcher.dispatcher import ToolDispatcher
from core.providers.base import ProviderResponse, SamplingProfile
from core.providers.router import ProviderRouter
from core.sandbox.manager import SandboxInstance
from core.security.context import ToolExecutionContext

logger = logging.getLogger("cecioclaw.sandbox.runner")


class SandboxAgentRunner:
    """Agentic REACT runner executing within an air-gapped sandbox environment."""

    def __init__(
        self,
        sandbox: SandboxInstance,
        dispatcher: ToolDispatcher,
        provider_router: ProviderRouter,
        max_iterations: int = 25,
    ) -> None:
        self.sandbox = sandbox
        self.dispatcher = dispatcher
        self.provider_router = provider_router
        self.max_iterations = max_iterations
        self.ctx: ToolExecutionContext = sandbox.get_execution_context()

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
        # Resolve model
        target_model = model or self.sandbox.meta.agent_profile.get("model_key") or "LMStudio/default"

        # Resolve sampling profile
        if profile is None:
            profile = SamplingProfile.from_dict(self.sandbox.meta.parameters or {})

        # Construct OpenAI tool schemas from sandbox.meta.tools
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

        tools_to_pass = tools_schemas if tools_schemas else None

        # Build initial messages and transcription
        messages: List[Dict[str, Any]] = []
        if self.sandbox.meta.system_prompt:
            messages.append({"role": "system", "content": self.sandbox.meta.system_prompt})
        messages.append({"role": "user", "content": prompt})

        transcription: List[Dict[str, Any]] = [
            {"role": "user", "content": prompt}
        ]
        tool_calls_record: List[Dict[str, Any]] = []

        final_response: str = ""
        iterations_done: int = 0
        overall_success: bool = True
        last_resp: Optional[ProviderResponse] = None

        logger.info(
            "Starting SandboxAgentRunner for '%s' (sandbox: %s, model: %s, max_iterations: %d)",
            benchmark_name,
            self.sandbox.sandbox_id,
            target_model,
            self.max_iterations,
        )

        for iteration in range(self.max_iterations):
            iterations_done = iteration + 1
            logger.info("Sandbox REACT iteration %d/%d", iterations_done, self.max_iterations)

            resp: ProviderResponse = await self.provider_router.route_and_complete(
                model_key=target_model,
                messages=messages,
                tools=tools_to_pass,
                profile=profile,
                execution_context=self.ctx,
            )
            last_resp = resp

            # Record assistant turn in transcription
            asst_record: Dict[str, Any] = {
                "role": "assistant",
                "content": resp.content or "",
            }
            if resp.thinking:
                asst_record["thinking"] = resp.thinking
            if resp.tool_calls:
                asst_record["tool_calls"] = resp.tool_calls
            transcription.append(asst_record)

            # Record assistant message in context history
            asst_msg: Dict[str, Any] = {
                "role": "assistant",
                "content": resp.content or "",
            }
            if resp.tool_calls:
                formatted_tcs = []
                for i, tc in enumerate(resp.tool_calls):
                    call_id = tc.get("id") or f"call_{iteration}_{i}_{int(time.time()*1000)}"
                    tc_name = tc.get("name") or (tc.get("function", {}).get("name") if isinstance(tc.get("function"), dict) else "")
                    raw_args = tc.get("arguments") or (tc.get("function", {}).get("arguments") if isinstance(tc.get("function"), dict) else {})
                    args_str = json.dumps(raw_args) if isinstance(raw_args, dict) else str(raw_args)
                    formatted_tcs.append({
                        "id": call_id,
                        "type": "function",
                        "function": {
                            "name": tc_name,
                            "arguments": args_str,
                        },
                    })
                asst_msg["tool_calls"] = formatted_tcs
            messages.append(asst_msg)

            # If no tool calls requested, the agent finished its reasoning
            if not resp.tool_calls:
                final_response = resp.content or ""
                break

            # Process each requested tool call
            for tc_idx, tc in enumerate(resp.tool_calls):
                tool_name = tc.get("name") or (tc.get("function", {}).get("name") if isinstance(tc.get("function"), dict) else "")
                raw_args = tc.get("arguments") or (tc.get("function", {}).get("arguments") if isinstance(tc.get("function"), dict) else {})
                tool_call_id = tc.get("id") or f"call_{iteration}_{tc_idx}_{int(time.time()*1000)}"

                # Parse arguments if passed as JSON string
                if isinstance(raw_args, str):
                    try:
                        tool_args = json.loads(raw_args)
                    except Exception:
                        tool_args = {"command": raw_args}
                elif isinstance(raw_args, dict):
                    tool_args = dict(raw_args)
                else:
                    tool_args = {"command": str(raw_args)}

                logger.info("Executing sandbox tool '%s' with args: %s", tool_name, tool_args)

                # Check if tool is allowed in sandbox
                if tool_name not in allowed_tools:
                    success = False
                    output_str = f"Error: Tool '{tool_name}' is not allowed in sandbox '{self.sandbox.sandbox_id}'."
                else:
                    t_cfg = self.dispatcher.get_tool_config(tool_name)
                    if t_cfg:
                        try:
                            tool_res = await t_cfg.func(
                                tool_args,
                                agent_name=self.sandbox.sandbox_id,
                                execution_context=self.ctx,
                            )
                            if isinstance(tool_res, ToolResult):
                                success = tool_res.success
                                output_str = tool_res.output or (f"Error: {tool_res.error}" if tool_res.error else "")
                            else:
                                success = True
                                output_str = str(tool_res)
                        except Exception as e:
                            logger.error("Error executing tool '%s': %s", tool_name, e)
                            success = False
                            output_str = f"Error executing tool '{tool_name}': {e}"
                    else:
                        success = False
                        output_str = f"Error: Tool '{tool_name}' not registered in dispatcher."

                if not success:
                    overall_success = False

                # Record tool execution
                tool_calls_record.append({
                    "name": tool_name,
                    "arguments": tool_args,
                    "output": output_str,
                    "success": success,
                    "tool_call_id": tool_call_id,
                })

                transcription.append({
                    "role": "tool",
                    "name": tool_name,
                    "content": output_str,
                    "tool_call_id": tool_call_id,
                    "success": success,
                })

                # Invalidate/append tool message for next iteration
                messages.append({
                    "role": "tool",
                    "name": tool_name,
                    "content": output_str,
                    "tool_call_id": tool_call_id,
                })

        if not final_response and last_resp:
            final_response = last_resp.content or ""

        # Normalize benchmark name (strip .json if present, extract basename)
        clean_name = benchmark_name[:-5] if benchmark_name.endswith(".json") else benchmark_name
        clean_name = Path(clean_name).name

        now_iso = datetime.now(timezone.utc).isoformat()
        session_data: Dict[str, Any] = {
            "sandbox_id": self.sandbox.sandbox_id,
            "benchmark_name": clean_name,
            "model": target_model,
            "system_prompt": self.sandbox.meta.system_prompt,
            "prompt": prompt,
            "final_response": final_response,
            "iterations": iterations_done,
            "status": "completed" if overall_success else "failed",
            "success": overall_success,
            "tool_calls": tool_calls_record,
            "transcription": transcription,
            "created_at": now_iso,
        }

        # Persist complete session to sandboxes/<sandbox_id>/sessions/<benchmark_name>.json
        self.sandbox.sessions_dir.mkdir(parents=True, exist_ok=True)
        session_file = self.sandbox.sessions_dir / f"{clean_name}.json"
        await atomic_write_json(session_file, session_data)
        logger.info("Persisted sandbox session to %s", session_file)

        return session_data
