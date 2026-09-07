"""LLM Client for API interactions."""

import json
import time
import httpx
import logging
from typing import List, Dict, Any, Tuple, Optional
from core.common import LMStudioError, Paths, LoggerManager

logger = logging.getLogger("cecioclaw.engine.llm")

class LLMClient:
    """Handles communication with the LM Studio / OpenAI compatible API."""
    
    _SENSITIVE_LOG_KEYS = {"api_key", "token", "password", "secret"}
    
    def __init__(self, engine):
        self._engine = engine

    @classmethod
    def _redact_for_log(cls, value: Any) -> Any:
        """Return a copy safe to write in logs."""
        if isinstance(value, dict):
            redacted = {}
            for k, v in value.items():
                key = str(k).lower()
                if any(sec in key for sec in cls._SENSITIVE_LOG_KEYS):
                    redacted[k] = "***redacted***"
                else:
                    redacted[k] = cls._redact_for_log(v)
            return redacted
        if isinstance(value, list):
            return [cls._redact_for_log(v) for v in value]
        return value

    @staticmethod
    def _summarize_messages_for_log(messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        summary = []
        for idx, msg in enumerate(messages):
            content = msg.get("content", "")
            summary.append({
                "index": idx,
                "role": msg.get("role"),
                "name": msg.get("name"),
                "content_chars": len(str(content)),
            })
        return summary

    @staticmethod
    def _summarize_tools_for_log(tools: Any) -> Tuple[int, List[str]]:
        if not isinstance(tools, list):
            return 0, []

        names = []
        for tool in tools:
            if not isinstance(tool, dict):
                continue
            function_data = tool.get("function", {})
            if isinstance(function_data, dict) and function_data.get("name"):
                names.append(str(function_data["name"]))
            elif tool.get("name"):
                names.append(str(tool["name"]))
        return len(tools), names

    def _build_api_log_snapshot(
        self,
        payload: Dict[str, Any],
        headers: Dict[str, str],
    ) -> Dict[str, Any]:
        params = {
            k: v
            for k, v in payload.items()
            if k not in {"messages", "tools"}
        }
        tool_count, tool_names = self._summarize_tools_for_log(payload.get("tools"))
        return {
            "url": self._engine.provider_config.get("base_url", ""),
            "provider": self._engine.provider_config.get("name"),
            "provider_type": self._engine.provider_config.get("type"),
            "agent": self._engine.current_agent,
            "model_key": self._engine.model_key,
            "model_name": self._engine.model_name,
            "params": self._redact_for_log(params),
            "headers": self._redact_for_log(headers),
            "messages": self._summarize_messages_for_log(payload.get("messages", [])),
            "tools": {
                "count": tool_count,
                "names": tool_names,
            },
        }

    async def call_lmstudio(
        self,
        messages: List[Dict[str, Any]],
        dispatcher,
        suppress_output: bool = False,
    ) -> Tuple[str, Optional[Dict[str, Any]]]:
        """Call the LM Studio API with the given messages and tools."""
        m = self._engine.model_config
        p = self._engine.provider_config

        url = p.get("base_url", "")
        if not url:
            raise LMStudioError(f"Provider '{p.get('name')}' has no base_url configured.")

        model_id = str(m.get("id", "")).strip()
        if not model_id:
            raise LMStudioError(
                f"Model '{self._engine.model_key}' is not configured. "
                "Use Provider/ModelName from providers.<provider>.models or a matching model id."
            )

        raw_et = m.get("enable_thinking", False)
        if isinstance(raw_et, str):
            show_thinking = raw_et.lower() in ("true", "1", "yes", "y", "on")
        else:
            show_thinking = bool(raw_et)

        payload: Dict[str, Any] = {
            "model": model_id,
            "messages": messages,
            "stream": True,
            "stream_options": {"include_usage": True, "enable_thinking": show_thinking},
            "chat_template_kwargs": {"enable_thinking": show_thinking},
            "lmstudio": {"enable_thinking": show_thinking},
            "enable_thinking": show_thinking
        }

        param_types = {
            "temperature": float,
            "max_tokens": int,
            "top_p": float,
            "top_k": int,
            "presence_penalty": float,
            "frequency_penalty": float,
            "repeat_penalty": float, 
            "seed": int,
            "n": int
        }

        repetition_val = m.get("repetition_penalty")
        if repetition_val is not None and "repeat_penalty" not in m:
            param_types["repeat_penalty"] = float  

        for param, caster in param_types.items():
            val = m.get(param)
            if val is not None:
                try:
                    payload[param] = caster(val)
                except (ValueError, TypeError):
                    logger.debug(f"Param {param} ignored: cannot cast '{val}' to {caster.__name__}")

        for param in ["stop", "logit_bias", "response_format", "tool_choice", "reasoning_effort", "reasoning"]:
            val = m.get(param)
            if val is not None:
                payload[param] = val

        payload["tools"] = dispatcher.get_tools_schema(self._engine.current_agent)

        headers = {"Content-Type": "application/json"}
        if p.get("api_key"):
            headers["Authorization"] = f"Bearer {p['api_key']}"

        api_call_id = f"{self._engine.session_id}-{int(time.time() * 1000)}"
        api_started_at = time.perf_counter()
        api_snapshot = self._build_api_log_snapshot(payload, headers)
        debug_payload = self._redact_for_log(payload)
        
        api_debug = self._engine.config.get_default("global.api_debug", False)
        if api_debug:
            debug_payload["messages"] = payload.get("messages", [])
        else:
            debug_payload["messages"] = api_snapshot["messages"]
            
        logger.debug(
            "API call %s request: %s",
            api_call_id,
            json.dumps(api_snapshot, ensure_ascii=False, default=str),
        )
        logger.debug(
            "API call %s full payload: %s",
            api_call_id,
            json.dumps(debug_payload, ensure_ascii=False, default=str),
        )
        
        if api_debug:
            try:
                log_file = LoggerManager.get_api_debug_log_path(Paths.logs)
                with open(log_file, "a", encoding="utf-8") as f:
                    log_entry = {
                        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
                        "session_id": self._engine.session_id,
                        "api_call_id": api_call_id,
                        "model": model_id,
                        "payload": payload
                    }
                    separator = "=" * 80
                    f.write(f"{separator}\n")
                    f.write(f"API CALL: {api_call_id} | TIME: {log_entry['timestamp']}\n")
                    f.write(f"{separator}\n")
                    f.write(json.dumps(log_entry, ensure_ascii=False, indent=2) + "\n\n\n")
                
                msg_log_file = LoggerManager.get_api_debug_messages_path(Paths.logs)
                with open(msg_log_file, "a", encoding="utf-8") as f:
                    separator = "=" * 80
                    f.write(f"\n{separator}\n")
                    f.write(f"# 🚀 API CALL: {api_call_id}\n")
                    f.write(f"**🕒 Time:** {time.strftime('%Y-%m-%d %H:%M:%S')} | **🤖 Model:** {model_id} | **🔑 Session:** {self._engine.session_id}\n")
                    f.write(f"{separator}\n\n")
                    for idx, msg in enumerate(payload.get("messages", [])):
                        role = str(msg.get("role", "unknown")).upper()
                        content = msg.get("content", "")
                        f.write(f"### 💬 [{idx}] {role}\n")
                        f.write(f"{content}\n\n")
                        f.write("---\n\n")
            except Exception as e:
                logger.error(f"Failed to write to api_debug.log or api_debug_messages.md: {e}")

        try:
            full_text = ""
            tool_calls_dict: Dict[int, Dict[str, Any]] = {}

            in_think_implicit = False
            in_think_explicit = False
            
            is_streaming = self._engine.agent_config.get("streaming", True)
            if isinstance(is_streaming, str):
                is_streaming = is_streaming.lower() == "true"
            else:
                is_streaming = bool(is_streaming)

            live_display = None
            console = None
            streaming_buffer = ""

            if is_streaming and self._engine.client_id == "cli" and not suppress_output:
                try:
                    from rich.live import Live
                    from rich.console import Console
                    console = Console()
                    live_display = Live(console=console, auto_refresh=False)
                    live_display.start()
                    console.print("\n🤖 ")
                except ImportError:
                    pass
            elif is_streaming and not suppress_output:
                self._engine._print("\n🤖 ", end="", flush=True)

            def _update_stream(raw_chunk: str):
                nonlocal streaming_buffer
                if suppress_output:
                    return
                if live_display:
                    from rich.markdown import Markdown
                    streaming_buffer += raw_chunk
                    
                    parts = streaming_buffer.split("\n\n")
                    if len(parts) > 1:
                        for p in parts[:-1]:
                            dt = p
                            if show_thinking:
                                dt = dt.replace("<think>", "> *Thinking...*\n> ").replace("</think>", "\n")
                            console.print(Markdown(dt))
                        streaming_buffer = parts[-1]
                    
                    dt = streaming_buffer
                    if show_thinking:
                        dt = dt.replace("<think>", "> *Thinking...*\n> ").replace("</think>", "\n")
                    live_display.update(Markdown(dt), refresh=True)
                else:
                    self._engine._print(raw_chunk, end="", flush=True)

            async with httpx.AsyncClient(timeout=1800.0) as client:
                async with client.stream("POST", url, json=payload, headers=headers) as resp:
                    logger.debug("API call %s response status: %s", api_call_id, resp.status_code)
                    if resp.status_code != 200:
                        body = await resp.aread()
                        self._engine._print() 
                        body_text = body.decode(errors='ignore')
                        logger.warning("API call %s error body: %s", api_call_id, body_text[:2000])
                        raise LMStudioError(f"API returned {resp.status_code}: {body_text}")

                    async for line in resp.aiter_lines():
                        if not line.startswith("data: "):
                            continue
                        data_str = line[6:].strip()
                        if data_str == "[DONE]":
                            break
                        
                        try:
                            data = json.loads(data_str)

                            if "usage" in data and data["usage"]:
                                self._engine.exact_context_tokens = data["usage"].get("total_tokens", self._engine.exact_context_tokens)

                            delta = data.get("choices", [{}])[0].get("delta", {}) if data.get("choices") else {}
                            
                            if "reasoning_content" in delta and delta["reasoning_content"]:
                                rc = delta["reasoning_content"]
                                if not in_think_implicit:
                                    if is_streaming:
                                        _update_stream("\033[90m\n[Thinking...]\n")
                                    in_think_implicit = True
                                    full_text += "<think>\n"
                                if is_streaming:
                                    _update_stream(f"\033[90m{rc}\033[0m")
                                full_text += rc
                                
                            if "content" in delta and delta["content"]:
                                if in_think_implicit:
                                    _update_stream("\033[0m\n\n")
                                    full_text += "\n</think>\n\n"
                                    in_think_implicit = False
                                    
                                chunk = delta["content"]
                                full_text += chunk
                                display_chunk = chunk
                                
                                if is_streaming:
                                    if "<think>" in display_chunk:
                                        display_chunk = display_chunk.replace("<think>", "\033[90m\n[Thinking...]\n")
                                    if "</think>" in display_chunk:
                                        display_chunk = display_chunk.replace("</think>", "\033[0m\n\n")
                                        
                                    if in_think_explicit and "\033[90m" not in display_chunk:
                                        _update_stream(f"\033[90m{display_chunk}\033[0m")
                                    else:
                                        _update_stream(display_chunk)
                                else:
                                    if "<think>" in display_chunk:
                                        in_think_explicit = True
                                    if "</think>" in display_chunk:
                                        in_think_explicit = False

                            choices = data.get("choices") or []
                            raw_tool_calls = delta.get("tool_calls") or (choices[0].get("message", {}).get("tool_calls") if choices else None)
                            if raw_tool_calls:
                                for tc_delta in raw_tool_calls:
                                    idx = tc_delta.get("index")
                                    if idx is None:
                                        idx = len(tool_calls_dict)
                                    
                                    if idx not in tool_calls_dict:
                                        tool_calls_dict[idx] = {
                                            "id": tc_delta.get("id", ""),
                                            "type": tc_delta.get("type", "function"),
                                            "function": {
                                                "name": tc_delta.get("function", {}).get("name", ""),
                                                "arguments": tc_delta.get("function", {}).get("arguments", "")
                                            }
                                        }
                                    else:
                                        if tc_delta.get("id"):
                                            tool_calls_dict[idx]["id"] = tc_delta["id"]
                                        if tc_delta.get("type"):
                                            tool_calls_dict[idx]["type"] = tc_delta["type"]
                                            
                                        if "function" in tc_delta:
                                            func_delta = tc_delta["function"]
                                            if "name" in func_delta:
                                                incoming_name = func_delta["name"]
                                                curr_name = tool_calls_dict[idx]["function"]["name"]
                                                if curr_name and incoming_name.startswith(curr_name):
                                                    tool_calls_dict[idx]["function"]["name"] = incoming_name
                                                elif incoming_name and curr_name.startswith(incoming_name):
                                                    pass
                                                else:
                                                    tool_calls_dict[idx]["function"]["name"] += incoming_name
                                                    
                                            if "arguments" in func_delta:
                                                incoming_args = func_delta["arguments"]
                                                curr_args = tool_calls_dict[idx]["function"]["arguments"]
                                                if curr_args and incoming_args.startswith(curr_args):
                                                    tool_calls_dict[idx]["function"]["arguments"] = incoming_args
                                                elif incoming_args and curr_args.startswith(incoming_args):
                                                    pass
                                                else:
                                                    tool_calls_dict[idx]["function"]["arguments"] += incoming_args

                        except json.JSONDecodeError:
                            logger.debug(f"Invalid JSON chunk: {data_str}")

            if in_think_implicit or in_think_explicit:
                if show_thinking:
                    if is_streaming:
                        _update_stream("\033[0m")
                    if not full_text.endswith("</think>") and not full_text.endswith("</think>\n"):
                         full_text += "\n</think>"

            parsed_tool_calls: List[Dict[str, Any]] = []
            if tool_calls_dict:
                for idx in sorted(tool_calls_dict.keys()):
                    tc_item = tool_calls_dict[idx]
                    func = tc_item.get("function", {})
                    tool_name = func.get("name", "").strip()
                    if not tool_name:
                        continue
                    args_str = func.get("arguments", "{}") or "{}"
                    args_str = args_str.strip()
                    if args_str.startswith("```json"): args_str = args_str.split("```json", 1)[1]
                    if args_str.startswith("```"): args_str = args_str.split("```", 1)[1]
                    if args_str.endswith("```"): args_str = args_str.rsplit("```", 1)[0]
                    args_str = args_str.strip()
                    while args_str.startswith("{}") and len(args_str) > 2: args_str = args_str[2:].strip()

                    try:
                        args_obj = json.loads(args_str) if args_str else {}
                    except Exception as e:
                        logger.warning(f"Failed to parse tool call index {idx} ({tool_name}): {e} | Raw args: {repr(args_str)}")
                        args_obj = {}

                    parsed_tool_calls.append({
                        "id": tc_item.get("id") or f"call_{idx}_{int(time.time()*1000)}",
                        "name": tool_name,
                        "arguments": args_obj,
                    })

            if not suppress_output:
                if not is_streaming and not parsed_tool_calls:
                    self._engine._print("\n🤖 ", end="")
                    if show_thinking:
                        formatted_text = full_text.replace("<think>", "\033[90m\n[Thinking...]\n").replace("</think>", "\033[0m\n")
                        self._engine._print_markdown(formatted_text)
                    else:
                        self._engine._print_markdown(full_text)
                elif is_streaming:
                    if live_display:
                        from rich.markdown import Markdown
                        dt = streaming_buffer
                        if show_thinking:
                            dt = dt.replace("<think>", "> *Thinking...*\n> ").replace("</think>", "\n")
                        live_display.update(Markdown(dt), refresh=True)
                        live_display.stop()
                    else:
                        self._engine._print()

            if api_debug:
                try:
                    msg_log_file = LoggerManager.get_api_debug_messages_path(Paths.logs)
                    with open(msg_log_file, "a", encoding="utf-8") as f:
                        f.write(f"### 🤖 ASSISTANT RESPONSE\n")
                        f.write(f"{full_text.strip()}\n\n")
                        if parsed_tool_calls:
                            for tc in parsed_tool_calls:
                                f.write(f"**Tool Call:** {tc.get('name')}\n")
                                f.write(f"**Arguments:** {json.dumps(tc.get('arguments', {}))}\n\n")
                        f.write("---\n\n")
                except Exception as e:
                    logger.error(f"Failed to append assistant response to api_debug_messages.md: {e}")

            logger.debug(
                "API call %s completed: duration=%.2fs response_chars=%d total_tokens=%d tool_calls_count=%d",
                api_call_id,
                time.perf_counter() - api_started_at,
                len(full_text),
                self._engine.exact_context_tokens,
                len(parsed_tool_calls),
            )
            return full_text.strip(), parsed_tool_calls

        except httpx.RequestError as e:
            logger.error(
                "API call %s connection failed after %.2fs: %s",
                api_call_id,
                time.perf_counter() - api_started_at,
                e,
            )
            raise LMStudioError(f"Connection failed ({url}): {e}")
        except Exception as e:
            logger.error(
                "API call %s failed after %.2fs: %s",
                api_call_id,
                time.perf_counter() - api_started_at,
                e,
            )
            raise LMStudioError(f"Unexpected error: {e}")
