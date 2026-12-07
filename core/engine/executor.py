"""Execution loop and tool orchestration."""

import time
import json
import re
import asyncio
import inspect
import logging
from typing import Optional, Any, Callable, Dict, List
from core.common import Paths
from core.common.actions import InteractiveAction, format_cli_actions_hint, normalize_actions
from core.common.file_io import safe_read_text, atomic_write_text
from core.dispatcher import normalize_tool_arguments
from core.dispatcher.base_tool import ToolResult
from core.security import SecurityEscalationRequired, SecurityService

logger = logging.getLogger("cecioclaw.engine.executor")


class EngineExecutor:
    """Manages the main REACT loop and tool orchestration flow."""
    
    def __init__(self, engine: Any) -> None:
        """Initialize EngineExecutor.

        Args:
            engine: The parent CecioEngine instance.
        """
        self._engine = engine

    def _notify_tool_executed(
        self,
        tool_name: Any,
        tool_args: Any,
        output: str,
        success: bool,
        tool_call_id: str,
    ) -> None:
        """Invoke optional engine hook when a tool attempt completes, fails, or is blocked."""
        hook = getattr(self._engine, "on_tool_executed", None)
        if callable(hook):
            hook(tool_name, tool_args, output, success, tool_call_id)

    @staticmethod
    def _evaluate_legacy_tool_success(tool_result_str: str) -> bool:
        """Robust heuristic to evaluate success of legacy string tool outputs."""
        lower_res = tool_result_str.lower()
        has_error_word = any(w in lower_res for w in ("errore", "error", "failed"))
        is_negated_error = any(
            phrase in lower_res
            for phrase in (
                "nessun errore", "senza errore", "zero errori", "0 errori",
                "zero errors", "0 errors", "zero error", "0 error",
                "no error", "no errors", "nessun error"
            )
        )
        return not (lower_res.startswith("❌") or (has_error_word and not is_negated_error))

    async def process_input(
        self,
        raw_text: str,
        dispatcher: Any,
        memory_mgr: Any,
        reply_callback: Optional[Any] = None,
        gate_callback: Optional[Any] = None,
    ) -> None:
        """Process user input through the REACT agent loop.

        Args:
            raw_text: The user input text.
            dispatcher: ToolDispatcher instance for tool execution.
            memory_mgr: MemoryManager for turn and session persistence.
            reply_callback: Optional async callback for streaming response chunks.
            gate_callback: Optional approval gate callback for dangerous operations.
        """
        if not raw_text or not raw_text.strip():
            logger.debug("Ignoring empty input")
            return
            
        try:
            if raw_text.startswith("/"):
                self._engine._print(f"❌ Unrecognized command or tool: {raw_text.split()[0]}")
                return
            await self._react_loop(
                raw_text,
                dispatcher,
                memory_mgr,
                reply_callback=reply_callback,
                gate_callback=gate_callback,
            )
        except asyncio.CancelledError:
            logger.info("Turn cancelled by user via abort signal.")
            raise
        except Exception as e:
            logger.error(f"Input processing failed: {e}")
            from core.common import EngineError
            raise EngineError(str(e))

    async def _react_loop(
        self,
        user_input: str,
        dispatcher,
        memory_mgr,
        reply_callback=None,
        gate_callback=None,
    ) -> None:
        if hasattr(self._engine, "_check_context_saturation"):
            sat_res = self._engine._check_context_saturation(dispatcher, memory_mgr)
            if inspect.isawaitable(sat_res):
                await sat_res

        session_user_message = user_input
        channel = getattr(self._engine, "current_turn_channel", "cli") or "cli"
        await self._engine._append_session({"role": "user", "content": session_user_message, "channel": channel})

        self._engine.context_window.append({
            "role": "user",
            "content": session_user_message,
        })

        try:
            await self._run_react_iterations(
                dispatcher,
                memory_mgr,
                reply_callback=reply_callback,
                gate_callback=gate_callback,
            )
            # Post-turn Two-Phase Compaction (Lotto 4)
            if hasattr(self._engine, "post_turn_compaction"):
                try:
                    res = self._engine.post_turn_compaction(dispatcher, memory_mgr)
                    if inspect.isawaitable(res):
                        await res
                except Exception as comp_err:
                    logger.warning("Post-turn compaction failed: %s", comp_err)
        except asyncio.CancelledError:
            logger.info("Turn cancelled by user via abort signal.")
            partial = getattr(getattr(self._engine, "_llm_client", None), "partial_text", "")
            if partial and str(partial).strip():
                from core.engine.llm_client import extract_thinking
                clean_partial, _ = extract_thinking(str(partial))
                if clean_partial.strip():
                    interrupted_text = f"{clean_partial.strip()} [Interrotto dall'utente]"
                else:
                    interrupted_text = "[Interrotto dall'utente]"
            else:
                interrupted_text = "[Interrotto dall'utente]"

            last_msg = self._engine.context_window[-1] if self._engine.context_window else None
            if not (last_msg and last_msg.get("role") == "assistant" and "[Interrotto dall'utente]" in last_msg.get("content", "")):
                self._engine.context_window.append({"role": "assistant", "content": interrupted_text})
                await self._engine._append_session({"role": "ai", "content": interrupted_text})
            raise
        finally:
            # Clean up ephemeral messages
            for msg in self._engine.context_window:
                if msg.get("_cecio_ephemeral"):
                    content = msg.get("content", "")
                    max_eph_len = 300
                    if len(content) > max_eph_len:
                        half = (max_eph_len - 30) // 2
                        msg["content"] = content[:half] + "\n... [TRUNCATED OUTPUT] ...\n" + content[-half:]
                    del msg["_cecio_ephemeral"]


            # Anti-leak pruning: strip all <think>...</think> blocks across context_window if not preserve_thinking_in_history
            raw_pth = self._engine.agent_config.get("preserve_thinking_in_history")
            if raw_pth is None:
                raw_pth = self._engine.config.get_default("global.preserve_thinking_in_history", True)
            if isinstance(raw_pth, str):
                preserve_pth = raw_pth.lower() in ("true", "1", "yes", "on")
            else:
                preserve_pth = bool(raw_pth)

            if not preserve_pth:
                from core.engine.llm_client import extract_thinking
                for msg in self._engine.context_window:
                    if msg.get("role") == "assistant" and msg.get("content"):
                        clean_c, _ = extract_thinking(msg["content"])
                        msg["content"] = clean_c

    async def _run_react_iterations(
        self,
        dispatcher,
        memory_mgr,
        reply_callback=None,
        gate_callback=None,
    ) -> None:
        gated_tool_name = None
        suppress_next_text = False

        max_iterations = int(self._engine.agent_config.get("max_iterations") or self._engine.config.get_default("global.max_iterations", 25))
        raw_max_tc = self._engine.agent_config.get("max_tool_calls_per_turn")
        if not isinstance(raw_max_tc, (int, float, str)) or isinstance(raw_max_tc, bool):
            raw_max_tc = self._engine.config.get_default("global.max_tool_calls_per_turn", 10)
        if not isinstance(raw_max_tc, (int, float, str)) or isinstance(raw_max_tc, bool):
            raw_max_tc = 10
        max_tool_calls_per_turn = int(raw_max_tc)
        for iteration in range(max_iterations):
            if getattr(self._engine, "_abort_requested", False) is True:
                logger.info("Abort signal detected before iteration %d, cancelling.", iteration + 1)
                raise asyncio.CancelledError("Turn cancelled by user via abort signal.")
            try:
                system_prompt = await self._engine._context_builder.build_system_prompt(memory_mgr)

                raw_st = getattr(self._engine, "show_thinking_override", None)
                if raw_st is None:
                    raw_st = self._engine.agent_config.get("show_thinking")
                if raw_st is None:
                    raw_st = self._engine.config.get_default("global.show_thinking", None)
                if raw_st is None:
                    raw_st = self._engine.model_config.get("show_thinking")
                if raw_st is None:
                    raw_st = self._engine.model_config.get("enable_thinking", False)
                if isinstance(raw_st, str):
                    show_thinking = raw_st.lower() in ("true", "1", "yes", "on")
                else:
                    show_thinking = bool(raw_st)

                full_context_window = [dict(m) for m in self._engine.context_window]
                if gated_tool_name and full_context_window:
                    gate_warn = f"\n\n[SYSTEM WARNING: A security gate is active. You can ONLY use the '{gated_tool_name}' tool. All other tools are blocked until the user replies. You can also reply directly to the user without using tools.]"
                    full_context_window[-1]["content"] = f"{full_context_window[-1].get('content', '')}{gate_warn}"


                full_context = [{"role": "system", "content": system_prompt}] + full_context_window

                # Pre-flight context token saturation check (95% safety threshold)
                tools_schema = None
                if hasattr(dispatcher, "get_tools_schema"):
                    try:
                        tools_schema = dispatcher.get_tools_schema(self._engine.current_agent)
                    except Exception as e:
                        logger.debug("Failed to retrieve tools schema for pre-flight check: %s", e)

                token_est_obj = getattr(self._engine, "token_estimator", None)
                preflight_tokens = None
                if token_est_obj and hasattr(token_est_obj, "estimate_context"):
                    try:
                        raw_est = token_est_obj.estimate_context(full_context, tools_schemas=tools_schema)
                        preflight_tokens = int(raw_est)
                    except (TypeError, ValueError):
                        preflight_tokens = None

                if preflight_tokens is None:
                    ctx_info = self._engine._get_context_size_info()
                    if isinstance(ctx_info, dict) and isinstance(ctx_info.get("tokens"), (int, float)):
                        preflight_tokens = int(ctx_info["tokens"])
                    else:
                        preflight_tokens = 0

                saturation_threshold = int(self._engine.context_max_tokens * 0.75)
                roll_threshold = int(self._engine.context_max_tokens * 0.90)
                if preflight_tokens >= saturation_threshold:
                    pruned = self._engine.fast_prune_past_turns()
                    if pruned:
                        full_context_window = [dict(m) for m in self._engine.context_window]
                        full_context = [{"role": "system", "content": system_prompt}] + full_context_window
                        if token_est_obj and hasattr(token_est_obj, "estimate_context"):
                            try:
                                raw_est = token_est_obj.estimate_context(full_context, tools_schemas=tools_schema)
                                preflight_tokens = int(raw_est)
                            except Exception:
                                pass

                    if preflight_tokens >= roll_threshold:
                        logger.warning(
                            "Pre-flight saturation guard triggered: estimated %d tokens exceeds 90%% limit (%d). Rolling session.",
                            preflight_tokens,
                            roll_threshold,
                        )
                        await self._engine._auto_roll_session(dispatcher, memory_mgr)
                        ctx_limit_notice = "⚠️ Limite massimo di token di contesto raggiunto: sessione archiviata e resettata. Rinvia il messaggio se necessario."
                        self._engine._print(f"\n{ctx_limit_notice}")
                        if reply_callback:
                            await reply_callback(ctx_limit_notice)
                        break

                raw_pt = self._engine.agent_config.get("preserve_thinking_in_loop")
                if raw_pt is None:
                    raw_pt = self._engine.model_config.get("preserve_thinking_in_loop", False)
                if isinstance(raw_pt, str):
                    preserve_thinking = raw_pt.lower() in ("true", "1", "yes", "on")
                else:
                    preserve_thinking = bool(raw_pt)

                # Generate human-readable context snapshot and clear console summary
                snap_path = None
                if not getattr(self._engine, "is_sandbox", False):
                    try:
                        from core.engine.context_inspector import ContextInspector
                        snap_path, console_summary = ContextInspector.dump_turn_context(
                            agent_name=str(getattr(self._engine, "current_agent", "default")),
                            session_id=str(getattr(self._engine, "session_id", "session")),
                            iteration=iteration,
                            system_prompt=system_prompt,
                            context_window=self._engine.context_window,
                            tools_schema=tools_schema,
                            model_name=str(getattr(self._engine, "model_name", getattr(self._engine, "model_key", "default_model"))),
                            reflex_info=None,
                        )
                        logger.info(console_summary)
                    except Exception as insp_err:
                        logger.debug("ContextInspector snapshot skipped: %s", insp_err)

                llm_res = await self._engine._llm_client.call_lmstudio(
                    full_context, dispatcher, suppress_output=suppress_next_text, reply_callback=reply_callback
                )
                if isinstance(llm_res, (tuple, list)) and len(llm_res) >= 3:
                    ai_response, tool_calls, reasoning_content = llm_res[0], llm_res[1], llm_res[2]
                elif isinstance(llm_res, (tuple, list)) and len(llm_res) == 2:
                    ai_response, tool_calls = llm_res[0], llm_res[1]
                    reasoning_content = ""
                else:
                    ai_response = str(llm_res)
                    tool_calls = None
                    reasoning_content = ""

                if max_tool_calls_per_turn > 0 and tool_calls and len(tool_calls) > max_tool_calls_per_turn:
                    logger.warning(
                        "LLM requested %d tool calls in a single turn; capping at %d",
                        len(tool_calls),
                        max_tool_calls_per_turn,
                    )
                    tool_calls = tool_calls[:max_tool_calls_per_turn]

                last_finish_reason = getattr(self._engine, "last_finish_reason", None)
                self._engine.last_finish_reason = None
                hit_max_tokens = (
                    isinstance(last_finish_reason, str)
                    and last_finish_reason.strip().lower() in ("length", "max_tokens")
                )
                token_limit_notice = "⚠️ Limite massimo di token raggiunto: la risposta potrebbe essere incompleta."
                if hit_max_tokens:
                    logger.warning("LLM generation hit max_tokens limit (finish_reason=%s)", last_finish_reason)

                if snap_path:
                    try:
                        ContextInspector.append_llm_response(
                            snapshot_file=snap_path,
                            thinking=reasoning_content,
                            content=ai_response or "",
                            tool_calls=tool_calls or [],
                        )
                    except Exception:
                        pass

                has_no_output = False
                has_done_marker = False
                raw_ai_text = ai_response or ""
                if ai_response:
                    # Detect <no_output> strictly in visible text (ai_response is already free of <think> blocks)
                    has_no_output = bool(re.search(r'<\s*/?\s*no_output\s*/?\s*>', ai_response, flags=re.IGNORECASE))
                    if has_no_output:
                        ai_response = re.sub(r'<\s*/?\s*no_output\s*/?\s*>', '', ai_response, flags=re.IGNORECASE).strip()

                    # Retain backward compatibility for <done>
                    has_done_marker = bool(re.search(r'<\s*/?\s*done\s*/?\s*>|\[\s*/?\s*done\s*/?\s*\]', ai_response, flags=re.IGNORECASE))
                    if has_done_marker:
                        ai_response = re.sub(r'<\s*/?\s*done\s*/?\s*>|\[\s*/?\s*done\s*/?\s*\]', '', ai_response, flags=re.IGNORECASE).strip()

                has_silent_tool = False
                if tool_calls:
                    agent_tools_config = self._engine.config.get_dict(f"agents.{self._engine.current_agent}.tools") or {}
                    for tc in tool_calls:
                        t_name = tc.get("name")
                        t_reg = dispatcher.get_tool_config(t_name) if dispatcher else None
                        can_name = t_reg.name if t_reg else t_name
                        yaml_settings = agent_tools_config.get(can_name) or agent_tools_config.get(t_name) or {}
                        if not isinstance(yaml_settings, dict):
                            yaml_settings = {}
                        merged = {**(t_reg.default_settings if t_reg else {}), **yaml_settings}
                        nar = merged.get("no_agent_response", False)
                        if isinstance(nar, str):
                            nar = nar.lower() in ("true", "1", "yes", "on")
                        else:
                            nar = bool(nar)
                        if nar:
                            has_silent_tool = True
                            break

                should_suppress_output = suppress_next_text or has_silent_tool or has_no_output

                if has_no_output and not getattr(self._engine, "is_sandbox", False):
                    try:
                        from core.common.debug_channel import get_debug_channel
                        agent_name = getattr(self._engine, "current_agent", "default")
                        await get_debug_channel().send(
                            f"🔇 [{agent_name}] Output utente soppresso (<no_output>)"
                        )
                    except Exception as dbg_err:
                        logger.debug("Failed to send <no_output> notification to debug channel: %s", dbg_err)

                # Format tool calls for context and session persistence
                formatted_tool_calls = None
                if tool_calls:
                    formatted_tool_calls = []
                    for i, tc in enumerate(tool_calls):
                        call_id = tc.get("id") or f"call_{i}_{int(time.time()*1000)}"
                        tc["id"] = call_id
                        formatted_tool_calls.append({
                            "id": call_id,
                            "type": "function",
                            "function": {
                                "name": tc["name"],
                                "arguments": json.dumps(normalize_tool_arguments(tc.get("arguments", {}), tool_name=tc.get("name")))
                            }
                        })

                # FIX-58: ALWAYS append assistant message to session via _append_session
                session_entry = {"role": "ai", "content": ai_response or ""}
                if reasoning_content:
                    session_entry["reasoning"] = reasoning_content
                if formatted_tool_calls:
                    session_entry["tool_calls"] = formatted_tool_calls
                await self._engine._append_session(session_entry)

                if ai_response or tool_calls or (preserve_thinking and reasoning_content):
                    if tool_calls and preserve_thinking and reasoning_content:
                        content_for_ctx = f"<think>\n{reasoning_content}\n</think>\n\n{ai_response}" if ai_response else f"<think>\n{reasoning_content}\n</think>"
                    else:
                        content_for_ctx = ai_response or ""

                    if content_for_ctx or formatted_tool_calls:
                        asst_msg = {"role": "assistant", "content": content_for_ctx}
                        if formatted_tool_calls:
                            asst_msg["tool_calls"] = formatted_tool_calls
                        self._engine.context_window.append(asst_msg)

                    if not should_suppress_output and (not (has_done_marker and not ai_response) or hit_max_tokens):
                        reply_parts: List[str] = []
                        if show_thinking and reasoning_content:
                            reply_parts.append("> 💭 *Thinking...*\n> " + reasoning_content.replace("\n", "\n> "))
                        if ai_response:
                            reply_parts.append(ai_response)
                        if hit_max_tokens:
                            reply_parts.append(token_limit_notice)
                            self._engine._print(f"\n{token_limit_notice}")

                        if reply_callback and reply_parts:
                            await reply_callback("\n\n".join(reply_parts))
                    else:
                        logger.debug("Suppressed agent response display due to suppress_next_text / has_silent_tool / done marker")
                elif hit_max_tokens and not should_suppress_output:
                    self._engine._print(f"\n{token_limit_notice}")
                    if reply_callback:
                        await reply_callback(token_limit_notice)
                
                suppress_next_text = False

                if not tool_calls:
                    break

                for tc_idx, tool_call in enumerate(tool_calls):
                    tool_name = tool_call.get('name')
                    raw_tool_args = tool_call.get('arguments', {})
                    tool_id = tool_call.get('id') or f"call_{tc_idx}_{int(time.time()*1000)}"

                    try:
                        t_cfg = dispatcher.get_tool_config(tool_name) if dispatcher else None
                        t_inst = t_cfg.tool_instance if t_cfg else None
                        t_schema = t_cfg.parameters if t_cfg else None
                        tool_args = normalize_tool_arguments(
                            raw_tool_args,
                            tool_name=tool_name,
                            tool=t_inst,
                            schema=t_schema,
                        )
                    except Exception as e:
                        logger.error(f"Failed to normalize arguments for tool '{tool_name}': {e} | Raw: {repr(raw_tool_args)}")
                        err_content = f"Error: Malformed arguments for tool '{tool_name}': {e}"
                        self._engine.context_window.append({"role": "tool", "name": tool_name, "content": err_content, "tool_call_id": tool_id})
                        await self._engine._append_session({"role": "tool", "name": tool_name, "content": err_content, "tool_call_id": tool_id})
                        self._notify_tool_executed(tool_name, raw_tool_args, err_content, False, tool_id)
                        continue

                    if gated_tool_name and tool_name != gated_tool_name:
                        logger.info(f"Gate pause: blocked tool {tool_name}, waiting for next user input")
                        self._engine._print(f"\n⏸️  Tool '{tool_name}' blocked by gate. Awaiting next instruction...")
                        msg = "Error: Tool execution blocked by gate. Await user input."
                        self._engine.context_window.append({"role": "tool", "name": tool_name, "content": msg, "tool_call_id": tool_id})
                        await self._engine._append_session({"role": "tool", "name": tool_name, "content": msg, "tool_call_id": tool_id})
                        self._notify_tool_executed(tool_name, tool_args, msg, False, tool_id)
                        break

                    # --- TOOL EXECUTION LOGIC MIGRATED FROM DISPATCHER ---
                    agent_tools_config = self._engine.config.get_dict(f"agents.{self._engine.current_agent}.tools") or {}
                    
                    # Fetch raw function and config from dispatcher (acting as registry)
                    tool_registry_obj = dispatcher.get_tool_config(tool_name)
                    
                    if not tool_registry_obj:
                        error_msg = f"Error: Tool '{tool_name}' is not registered."
                        logger.error(error_msg)
                        self._engine.context_window.append({"role": "tool", "name": tool_name, "content": error_msg, "tool_call_id": tool_id})
                        await self._engine._append_session({"role": "tool", "name": tool_name, "content": error_msg, "tool_call_id": tool_id})
                        self._notify_tool_executed(tool_name, tool_args, error_msg, False, tool_id)
                        continue
                        
                    canonical_name = tool_registry_obj.name
                    if tool_name not in agent_tools_config and canonical_name not in agent_tools_config:
                        error_msg = f"Error: Tool '{tool_name}' is not allowed for agent '{self._engine.current_agent}'."
                        logger.error(error_msg)
                        self._engine.context_window.append({"role": "tool", "name": tool_name, "content": error_msg, "tool_call_id": tool_id})
                        await self._engine._append_session({"role": "tool", "name": tool_name, "content": error_msg, "tool_call_id": tool_id})
                        self._notify_tool_executed(tool_name, tool_args, error_msg, False, tool_id)
                        continue
                        
                    # Merge dynamic settings
                    yaml_settings = agent_tools_config.get(canonical_name) or agent_tools_config.get(tool_name) or {}
                    if not isinstance(yaml_settings, dict):
                        yaml_settings = {}
                    tool_settings = {**tool_registry_obj.default_settings, **yaml_settings}
                    
                    gate_before_use = tool_settings.get("gate_before_use", False)
                    gate_after_use = tool_settings.get("gate_after_use", False)
                    keep_to_context = tool_settings.get("keep_to_context", True)
                    no_agent_response = tool_settings.get("no_agent_response", False)
                    if isinstance(no_agent_response, str):
                        no_agent_response = no_agent_response.lower() in ("true", "1", "yes", "on")
                    else:
                        no_agent_response = bool(no_agent_response)
                    show_output_chars = int(tool_settings.get("show_output_chars", 0))

                    if gate_before_use:
                        approved = True
                        if gate_callback:
                            try:
                                approved = await gate_callback(tool_name, tool_args)
                            except asyncio.CancelledError:
                                raise
                            except Exception as e:
                                logger.error("Error in gate_callback for tool '%s': %s", tool_name, e)
                                approved = False
                        elif getattr(self._engine, "client_id", "") == "cli":
                            self._engine._print(f"\n⏸️  L'agente vuole usare il tool '{tool_name}'.")
                            loop = asyncio.get_running_loop()
                            user_resp = await loop.run_in_executor(None, input, "  Procedere? [Y/n]: ")
                            approved = user_resp.strip().lower() in ("", "y", "yes")
                        else:
                            approved = False

                        if not approved:
                            msg = f"User denied execution of tool '{tool_name}'."
                            logger.info(msg)
                            self._engine.context_window.append({
                                "role": "tool",
                                "name": tool_name,
                                "content": msg,
                                "tool_call_id": tool_id,
                            })
                            await self._engine._append_session({"role": "tool", "name": tool_name, "content": msg, "tool_call_id": tool_id})
                            self._notify_tool_executed(tool_name, tool_args, msg, False, tool_id)
                            continue

                    logger.info(f"Iteration {iteration + 1} [{tc_idx + 1}/{len(tool_calls)}]: executing tool {tool_name}")
                    
                    # Execute the tool safely
                    success = False
                    tool_args_to_pass = dict(tool_args)

                    from core.security.context import ToolExecutionContext
                    exec_ctx = getattr(self._engine, "execution_context", None)
                    caller_client_id = getattr(self._engine, "client_id", "unknown")
                    if not isinstance(exec_ctx, ToolExecutionContext):
                        exec_ctx = ToolExecutionContext(
                            is_sandbox=bool(getattr(self._engine, "is_sandbox", False)),
                            sandbox_id=getattr(self._engine, "sandbox_id", None),
                            workspace_dir=getattr(self._engine, "workspace_dir", None),
                            agent_id=getattr(self._engine, "current_agent", None),
                            client_id=caller_client_id,
                        )
                    elif not exec_ctx.client_id:
                        exec_ctx.client_id = caller_client_id
                    try:
                        func_sig = inspect.signature(tool_registry_obj.func)
                        call_kwargs = {}
                        if "agent_name" in func_sig.parameters:
                            call_kwargs["agent_name"] = self._engine.current_agent
                        if "execution_context" in func_sig.parameters:
                            call_kwargs["execution_context"] = exec_ctx

                        tool_res_raw = await tool_registry_obj.func(tool_args_to_pass, **call_kwargs)
                        
                        if not isinstance(tool_res_raw, ToolResult):
                            tool_res_raw = ToolResult(success=True, output=str(tool_res_raw))
                        success = tool_res_raw.success
                        tool_result_str = tool_res_raw.output or ""
                        tool_error = tool_res_raw.error
                        if not success and not tool_result_str and tool_error:
                            tool_result_str = f"Error: {tool_error}"
                        if not success and tool_res_raw.data and tool_res_raw.data.get("escalation_required"):
                            raise SecurityEscalationRequired(
                                path=tool_res_raw.data["path"],
                                operation=tool_res_raw.data.get("operation", "write"),
                                reason=tool_res_raw.data.get("reason", tool_error or "")
                            )
                    except SecurityEscalationRequired as e:
                        logger.warning(f"Privilege escalation required for tool '{tool_name}' on '{e.path}': {e.reason}")
                        approved = False
                        if gate_callback:
                            try:
                                approved = await gate_callback(
                                    f"escalation:{tool_name}",
                                    {"path": str(e.path), "operation": e.operation, "reason": e.reason}
                                )
                            except Exception as g_err:
                                logger.error("Error in gate_callback during escalation: %s", g_err)
                                approved = False
                        elif getattr(self._engine, "client_id", "") == "cli":
                            self._engine._print(f"\n🔐 RICHIESTA DI PRIVILEGE ESCALATION:")
                            self._engine._print(f"   Tool: {tool_name} | Operazione: {e.operation}")
                            self._engine._print(f"   Percorso: {e.path}")
                            self._engine._print(f"   Motivo: {e.reason}")
                            loop = asyncio.get_running_loop()
                            user_resp = await loop.run_in_executor(None, input, "   Autorizzare con backup preventivo? [y/N]: ")
                            approved = user_resp.strip().lower() in ("y", "yes")

                        if approved:
                            # Auto-backup pre-edit
                            if e.operation in ("write", "edit", "append"):
                                try:
                                    backup_file = SecurityService.create_pre_edit_backup(e.path, max_backups=100)
                                    if backup_file:
                                        logger.info(f"Auto-backup pre-edit creato: {backup_file}")






                                except Exception as bkp_err:
                                    logger.error(f"Failed to create pre-edit backup: {bkp_err}")

                            # Riesegui con allow_escalation=True
                            tool_args["allow_escalation"] = True
                            func_sig = inspect.signature(tool_registry_obj.func)
                            call_kwargs = {}
                            if "agent_name" in func_sig.parameters:
                                call_kwargs["agent_name"] = self._engine.current_agent
                            if "execution_context" in func_sig.parameters:
                                call_kwargs["execution_context"] = exec_ctx

                            tool_res_raw = await tool_registry_obj.func(tool_args, **call_kwargs)

                            if not isinstance(tool_res_raw, ToolResult):
                                tool_res_raw = ToolResult(success=True, output=str(tool_res_raw))
                            success = tool_res_raw.success
                            tool_result_str = tool_res_raw.output or ""
                            tool_error = tool_res_raw.error
                            if not success and not tool_result_str and tool_error:
                                tool_result_str = f"Error: {tool_error}"
                        else:
                            success = False
                            tool_error = "EscalationDenied"
                            tool_result_str = f"⛔ Operazione '{e.operation}' su '{e.path}' bloccata: privilege escalation negata dall'utente."
                    except asyncio.CancelledError:
                        logger.info(f"Tool execution for '{tool_name}' cancelled by user abort.")
                        tool_cancel_msg = f"[Interrotto dall'utente: tool '{tool_name}' interrotto]"
                        self._engine.context_window.append({"role": "tool", "name": tool_name, "content": tool_cancel_msg, "tool_call_id": tool_id})
                        await self._engine._append_session({"role": "tool", "name": tool_name, "content": tool_cancel_msg, "tool_call_id": tool_id})
                        raise
                    except Exception as e:
                        logger.error(f"Tool {tool_name} error: {e}", exc_info=True)
                        tool_result_str = f"Error executing {tool_name}: {e}"
                        tool_error = str(e)
                        success = False

                    # Giant tool output protection (50% context window threshold)
                    tool_token_budget = int(self._engine.context_max_tokens * 0.50)
                    token_est_obj = getattr(self._engine, "token_estimator", None)
                    if token_est_obj and hasattr(token_est_obj, "truncate_tool_output"):
                        try:
                            trunc_res = token_est_obj.truncate_tool_output(
                                tool_result_str, max_tokens=tool_token_budget
                            )
                            if isinstance(trunc_res, tuple) and len(trunc_res) == 2:
                                tool_result_str, was_truncated = trunc_res
                                if was_truncated:
                                    logger.warning(
                                        "Tool '%s' output exceeded 50%% context budget (%d tokens). Truncated.",
                                        tool_name,
                                        tool_token_budget,
                                    )
                        except Exception as e:
                            logger.debug("Failed to truncate tool output: %s", e)

                    self._notify_tool_executed(tool_name, tool_args, tool_result_str, success, tool_id)

                    if not success:
                        # Error display: always show failed tool calls truncated in the middle
                        max_err_len = 350
                        err_text = tool_result_str
                        if len(err_text) > max_err_len:
                            half = (max_err_len - 30) // 2
                            err_text = err_text[:half] + "\n... [TRONCATO] ...\n" + err_text[-half:]
                        error_banner = f"❌ **[Errore Tool: `{tool_name}`]**\n{err_text}"
                        self._engine._print_markdown(error_banner)
                        if reply_callback:
                            await reply_callback(error_banner)
                    elif show_output_chars != 0:
                        display_text = tool_result_str
                        if show_output_chars > 0 and len(display_text) > show_output_chars:
                            if show_output_chars <= 5:
                                display_text = display_text[:show_output_chars]
                            else:
                                half = (show_output_chars - 5) // 2
                                display_text = display_text[:half] + " ... " + display_text[-half:]
                        
                        tool_banner = f"🔧 **[Tool: `{tool_name}`]**\n{display_text}"
                        self._engine._print_markdown(tool_banner)
                        if reply_callback:
                            await reply_callback(tool_banner)
                    elif getattr(self._engine, "show_tools", False) is True:
                        minimal_tool_msg = f"🔧 `{tool_name}`"
                        self._engine._print_markdown(minimal_tool_msg)
                        if reply_callback:
                            await reply_callback(minimal_tool_msg)

                    should_keep = True
                    is_ephemeral = False
                    
                    if str(keep_to_context).lower() == "on_failure":
                        should_keep = not success
                    elif str(keep_to_context).lower() == "ephemeral":
                        should_keep = True
                        is_ephemeral = True
                    elif keep_to_context in [False, "false", "False", 0]:
                        should_keep = False
                    
                    if should_keep:
                        ctx_content = tool_result_str
                        msg_for_context = {
                            "role": "tool",
                            "name": tool_name,
                            "content": ctx_content,
                            "tool_call_id": tool_id
                        }
                        if is_ephemeral:
                            msg_for_context["_cecio_ephemeral"] = True
                        self._engine.context_window.append(msg_for_context)
                        
                        if is_ephemeral:
                            content_for_disk = tool_result_str
                            max_eph_len = 300
                            if len(content_for_disk) > max_eph_len:
                                half = (max_eph_len - 30) // 2
                                content_for_disk = content_for_disk[:half] + "\n... [TRUNCATED OUTPUT] ...\n" + content_for_disk[-half:]
                            await self._engine._append_session({
                                "role": "tool",
                                "name": tool_name,
                                "content": content_for_disk,
                                "tool_call_id": tool_id
                            })
                        else:
                            await self._engine._append_session({
                                "role": "tool",
                                "name": tool_name,
                                "content": tool_result_str,
                                "tool_call_id": tool_id
                            })
                    else:
                        status_msg = "Action completed successfully" if success else "Action failed"
                        hidden_msg = f"[SYSTEM: {status_msg}. Output omitted to save context.]"
                        self._engine.context_window.append({
                            "role": "tool",
                            "name": tool_name,
                            "content": hidden_msg,
                            "tool_call_id": tool_id
                        })
                        await self._engine._append_session({
                            "role": "tool",
                            "name": tool_name,
                            "content": hidden_msg,
                            "tool_call_id": tool_id
                        })
                    
                    if gate_after_use:
                        gated_tool_name = tool_name
                        
                    if no_agent_response:
                        if success:
                            suppress_next_text = True
                        else:
                            logger.debug("Tool returned an error, allowing agent to respond despite no_agent_response flag.")



            except Exception as e:
                logger.error(f"REACT iteration {iteration + 1} failed: {e}")
                error_msg = f"❌ Errore: {e}\nUsa /riprova per rinviare il messaggio."
                retry_actions = [
                    InteractiveAction(
                        id="retry_last",
                        label="🔁 Riprova",
                        command="/riprova",
                        row=0,
                    ).to_dict()
                ]
                if reply_callback:
                    try:
                        sig = inspect.signature(reply_callback)
                        has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
                        cb_kwargs: Dict[str, Any] = {}
                        if "actions" in sig.parameters or has_varkw:
                            cb_kwargs["actions"] = retry_actions
                        cb_res = reply_callback(error_msg, **cb_kwargs)
                        if inspect.isawaitable(cb_res):
                            await cb_res
                    except Exception as cb_err:
                        logger.debug("Failed to deliver retry error notification via reply_callback: %s", cb_err)
                else:
                    self._engine._print(error_msg)
                    self._engine._last_actions = normalize_actions(retry_actions)
                    hint = format_cli_actions_hint(retry_actions)
                    if hint:
                        self._engine._print(hint)
                break
