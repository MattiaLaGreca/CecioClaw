"""LLM Client for API interactions with fallback model support and thinking stream handling."""

import re
import json
import time
import asyncio
import httpx
import logging
from typing import List, Dict, Any, Tuple, Optional
from contextlib import asynccontextmanager, nullcontext
from core.common import LMStudioError, Paths, LoggerManager, normalize_tool_arguments, repair_json
from .telemetry import GenerationMetrics

logger = logging.getLogger("cecioclaw.engine.llm")



def normalize_endpoint(url: str) -> str:
    """Ensure the base URL ends with /chat/completions.

    Args:
        url: Raw base or endpoint URL.

    Returns:
        Normalized chat completions endpoint URL string.
    """
    clean = url.strip().rstrip("/")
    if not clean.endswith("/chat/completions"):
        clean = f"{clean}/chat/completions"
    return clean


def extract_thinking(text: str, reasoning_delta: str = "", strip_done: bool = True) -> Tuple[str, str]:
    """Extract clean content and reasoning content from text and/or reasoning delta.

    Supports both <think> and <thought> tag variants.

    Args:
        text: Raw generated text containing potential <think> or <thought> tags.
        reasoning_delta: Separate reasoning delta streamed from the provider.
        strip_done: Whether to strip <done> tags from the returned clean text (default True).

    Returns:
        Tuple of (clean_content, reasoning_content).
    """
    think_blocks = [m[1] for m in re.findall(r"<(think|thought)>(.*?)</\1>", text, flags=re.DOTALL | re.IGNORECASE)]
    clean_text = re.sub(r"<(think|thought)>.*?</\1>", "", text, flags=re.DOTALL | re.IGNORECASE)

    # Check for unclosed <think> or <thought> tag
    unclosed_match = re.search(r"<(think|thought)>", clean_text, flags=re.IGNORECASE)
    if unclosed_match:
        prefix = clean_text[:unclosed_match.start()]
        suffix = clean_text[unclosed_match.end():]
        clean_text = prefix
        think_blocks.append(suffix)

    extracted_reasoning = "\n".join(b.strip() for b in think_blocks if b.strip())

    delta_clean = reasoning_delta.strip() if reasoning_delta else ""
    if delta_clean and extracted_reasoning:
        if delta_clean == extracted_reasoning or delta_clean in extracted_reasoning:
            combined_reasoning = extracted_reasoning
        elif extracted_reasoning in delta_clean:
            combined_reasoning = delta_clean
        else:
            combined_reasoning = f"{delta_clean}\n{extracted_reasoning}"
    elif delta_clean:
        combined_reasoning = delta_clean
    else:
        combined_reasoning = extracted_reasoning

    if strip_done:
        # Strip any residual <done> / [done] termination markers emitted by models
        clean_text = re.sub(r'<\s*/?\s*done\s*/?\s*>|\[\s*/?\s*done\s*/?\s*\]', '', clean_text, flags=re.IGNORECASE)

    return clean_text.strip(), combined_reasoning.strip()


class LLMClient:
    """Handles communication with the LM Studio / OpenAI compatible API with failover and thinking extraction."""
    
    _SENSITIVE_LOG_KEYS = {"api_key", "token", "password", "secret"}
    _local_semaphore: asyncio.Semaphore = asyncio.Semaphore(1)
    _user_turns_active: int = 0
    _slot_locks: Dict[Any, asyncio.Lock] = {}

    @classmethod
    def is_local_endpoint(cls, url: str) -> bool:
        """Check if an endpoint URL targets a local model instance (e.g. LM Studio / Ollama)."""
        low = url.lower()
        return any(h in low for h in ("127.0.0.1", "localhost", "0.0.0.0", ":1234", ":11434"))

    @classmethod
    def get_local_semaphore(cls) -> asyncio.Semaphore:
        return cls._local_semaphore

    @classmethod
    def get_active_user_turns(cls) -> int:
        return cls._user_turns_active

    @classmethod
    def get_slot_lock(cls, slot_id: Any) -> asyncio.Lock:
        """Restituisce il lock dedicato per uno specifico slot di inferenza."""
        if slot_id not in cls._slot_locks:
            cls._slot_locks[slot_id] = asyncio.Lock()
        return cls._slot_locks[slot_id]

    @classmethod
    def reset_inference_state(cls) -> None:
        cls._local_semaphore = asyncio.Semaphore(1)
        cls._user_turns_active = 0
        cls._slot_locks.clear()

    def get_agent_slot_id(self) -> Optional[Any]:
        """Recupera l'inference_slot_id per l'agente corrente da config."""
        if hasattr(self, "_override_slot_id") and self._override_slot_id is not None:
            return self._override_slot_id
        try:
            store = getattr(self._engine, "config", None)
            if store is None:
                from core.config import get_store
                store = get_store()
            current_agent = getattr(self._engine, "current_agent", None)
            if current_agent:
                return store.get_default(f"agents.{current_agent}.inference_slot_id", default=None)
        except Exception:
            pass
        return None

    @asynccontextmanager
    async def inference_lock(self, url: str, is_background: Optional[bool] = None, slot_id: Optional[Any] = None):
        """Context manager enforcing single-inference on local GPU with user precedence and per-slot serialization."""
        is_local = self.is_local_endpoint(url)
        if not is_local:
            yield
            return

        if slot_id is None:
            slot_id = self.get_agent_slot_id()

        slot_lock = self.get_slot_lock(slot_id) if slot_id is not None else None

        if is_background is None:
            is_background = getattr(self._engine, "is_background", False) or getattr(self._engine, "_is_background_turn", False)

        async with slot_lock if slot_lock else nullcontext():
            if is_background:
                has_lock = False
                try:
                    await LLMClient._local_semaphore.acquire()
                    has_lock = True
                    while LLMClient._user_turns_active > 0:
                        LLMClient._local_semaphore.release()
                        has_lock = False
                        await asyncio.sleep(0.05)
                        await LLMClient._local_semaphore.acquire()
                        has_lock = True
                    yield
                finally:
                    if has_lock:
                        LLMClient._local_semaphore.release()
            else:
                # Interactive user turn: takes precedence
                LLMClient._user_turns_active += 1
                try:
                    await LLMClient._local_semaphore.acquire()
                    try:
                        yield
                    finally:
                        LLMClient._local_semaphore.release()
                finally:
                    LLMClient._user_turns_active = max(0, LLMClient._user_turns_active - 1)

    def __init__(self, engine: Any) -> None:
        """Initialize LLMClient bound to the parent CecioEngine.

        Args:
            engine: The parent CecioEngine instance.
        """
        self._engine = engine
        self._client: Optional[httpx.AsyncClient] = None
        self.partial_text: str = ""

    def _get_client(self) -> httpx.AsyncClient:
        """Get or lazily create a persistent AsyncClient for connection pooling."""
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(timeout=1800.0)
        return self._client

    async def close(self) -> None:
        """Gracefully close the persistent HTTP client."""
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
            self._client = None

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
        provider_config: Dict[str, Any],
        model_key: str,
        model_name: str,
    ) -> Dict[str, Any]:
        params = {
            k: v
            for k, v in payload.items()
            if k not in {"messages", "tools"}
        }
        tool_count, tool_names = self._summarize_tools_for_log(payload.get("tools"))
        return {
            "url": provider_config.get("base_url", ""),
            "provider": provider_config.get("name"),
            "provider_type": provider_config.get("type"),
            "agent": self._engine.current_agent,
            "model_key": model_key,
            "model_name": model_name,
            "params": self._redact_for_log(params),
            "headers": self._redact_for_log(headers),
            "messages": self._summarize_messages_for_log(payload.get("messages", [])),
            "tools": {
                "count": tool_count,
                "names": tool_names,
            },
        }

    def _resolve_model_info(self, model_key: str) -> Tuple[str, Dict[str, Any], str, Dict[str, Any]]:
        """Resolve (provider_name, provider_config, model_name, model_config) from a model key."""
        if "/" in model_key:
            provider_name, model_name = model_key.split("/", 1)
        else:
            provider_name = self._engine.agent_config.get("provider", "")
            model_name = model_key

        provider_config = self._engine.config.get_dict(f"providers.{provider_name}") if provider_name else {}
        models_dict = provider_config.get("models") or {}
        model_config = models_dict.get(model_name) or {}

        if not model_config and models_dict and hasattr(self._engine, "_find_model_by_id"):
            matched_name, matched_config = self._engine._find_model_by_id(models_dict, model_name)
            if matched_config:
                model_name = matched_name
                model_config = matched_config

        return provider_name, provider_config, model_name, model_config

    def _build_payload_and_headers(
        self,
        messages: List[Dict[str, Any]],
        dispatcher,
        p_cfg: Dict[str, Any],
        m_cfg: Dict[str, Any],
        m_key: str,
    ) -> Tuple[str, Dict[str, Any], Dict[str, str], str, bool]:
        url = p_cfg.get("base_url", "")
        if not url:
            raise LMStudioError(f"Provider '{p_cfg.get('name', 'unknown')}' has no base_url configured.")
        url = normalize_endpoint(url)

        model_id = str(m_cfg.get("id", "")).strip()
        if not model_id:
            raise LMStudioError(
                f"Model '{m_key}' is not configured with an 'id'. "
                "Use Provider/ModelName from providers.<provider>.models or a matching model id."
            )

        agent_cfg = getattr(self._engine, "agent_config", {}) or {}
        raw_st = agent_cfg.get("show_thinking")
        if raw_st is None:
            raw_st = self._engine.config.get_default("global.show_thinking", None)
        if raw_st is None:
            raw_st = m_cfg.get("show_thinking")
        if raw_st is None:
            raw_st = m_cfg.get("enable_thinking", False)

        if isinstance(raw_st, str):
            show_thinking = raw_st.lower() in ("true", "1", "yes", "y", "on")
        else:
            show_thinking = bool(raw_st)

        # Sanitize messages to guarantee strict schema compliance with OpenAI/Ollama/Anthropic
        clean_messages: List[Dict[str, Any]] = []
        for m in messages:
            clean_m = {"role": m.get("role", "user")}
            content = m.get("content")
            if content is None or str(content).strip() == "None":
                if m.get("role") == "assistant" and m.get("tool_calls"):
                    clean_m["content"] = None
                else:
                    clean_m["content"] = ""
            else:
                clean_m["content"] = str(content)

            if "name" in m and m["name"]:
                clean_m["name"] = m["name"]
            if "tool_calls" in m and m["tool_calls"]:
                clean_m["tool_calls"] = m["tool_calls"]
            if "tool_call_id" in m and m["tool_call_id"]:
                clean_m["tool_call_id"] = m["tool_call_id"]

            clean_messages.append(clean_m)

        payload: Dict[str, Any] = {
            "model": model_id,
            "messages": clean_messages,
            "stream": True,
            "stream_options": {"include_usage": True},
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

        repetition_val = m_cfg.get("repetition_penalty")
        if repetition_val is not None and "repeat_penalty" not in m_cfg:
            param_types["repeat_penalty"] = float  

        for param, caster in param_types.items():
            val = m_cfg.get(param)
            if val is not None:
                try:
                    payload[param] = caster(val)
                except (ValueError, TypeError):
                    logger.debug(f"Param {param} ignored: cannot cast '{val}' to {caster.__name__}")

        for param in ["stop", "logit_bias", "response_format", "tool_choice", "reasoning_effort", "reasoning"]:
            val = m_cfg.get(param)
            if val is not None:
                payload[param] = val

        if dispatcher and hasattr(dispatcher, "get_tools_schema"):
            payload["tools"] = dispatcher.get_tools_schema(self._engine.current_agent)
        else:
            payload["tools"] = []

        if self.is_local_endpoint(url):
            slot_id = self.get_agent_slot_id()
            if slot_id is not None:
                payload["id_slot"] = slot_id
                payload["slot_id"] = slot_id

        headers = {"Content-Type": "application/json"}
        if p_cfg.get("api_key"):
            headers["Authorization"] = f"Bearer {p_cfg['api_key']}"

        return url, payload, headers, model_id, show_thinking

    async def _execute_stream(
        self,
        url: str,
        payload: Dict[str, Any],
        headers: Dict[str, str],
        model_id: str,
        show_thinking: bool,
        suppress_output: bool = False,
        p_cfg: Optional[Dict[str, Any]] = None,
        m_key: str = "",
        m_name: str = "",
    ) -> Tuple[str, List[Dict[str, Any]], str]:
        p_cfg = p_cfg or self._engine.provider_config
        m_key = m_key or self._engine.model_key
        m_name = m_name or getattr(self._engine, "model_name", m_key)

        api_call_id = f"{self._engine.session_id}-{int(time.time() * 1000)}"
        api_started_at = time.perf_counter()
        first_token_at: Optional[float] = None
        server_usage: Optional[Dict[str, Any]] = None
        api_snapshot = self._build_api_log_snapshot(payload, headers, p_cfg, m_key, m_name)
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
                def _write_debug_request():
                    log_file = LoggerManager.get_api_debug_log_path(Paths.logs)
                    log_file.parent.mkdir(parents=True, exist_ok=True)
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
                    msg_log_file.parent.mkdir(parents=True, exist_ok=True)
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

                await asyncio.to_thread(_write_debug_request)
            except Exception as e:
                logger.error(f"Failed to write to api_debug.log or api_debug_messages.md: {e}")

        full_text = ""
        accumulated_reasoning = ""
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
        self.partial_text = ""

        has_printed_robot = False

        if is_streaming and self._engine.client_id == "cli" and not suppress_output:
            try:
                from rich.live import Live
                from rich.console import Console
                console = Console()
                live_display = Live(console=console, auto_refresh=False)
            except ImportError:
                pass

        def _update_stream(raw_chunk: str):
            nonlocal streaming_buffer, has_printed_robot
            if suppress_output:
                return
            if live_display:
                from rich.markdown import Markdown
                streaming_buffer += raw_chunk
                
                check_text = re.sub(r'<\s*/?\s*done\s*/?\s*>|\[\s*/?\s*done\s*/?\s*\]', '', streaming_buffer, flags=re.IGNORECASE).strip()
                if not show_thinking:
                    check_text, _ = extract_thinking(check_text)
                if not check_text:
                    return

                if not has_printed_robot:
                    has_printed_robot = True
                    try:
                        live_display.start()
                        console.print("\n🤖 ")
                    except Exception:
                        pass

                parts = streaming_buffer.split("\n\n")
                if len(parts) > 1:
                    for p in parts[:-1]:
                        dt = p
                        if show_thinking:
                            dt = dt.replace("<think>", "> *Thinking...*\n> ").replace("</think>", "\n")
                        dt = re.sub(r'<\s*/?\s*done\s*/?\s*>|\[\s*/?\s*done\s*/?\s*\]', '', dt, flags=re.IGNORECASE).strip()
                        if dt:
                            console.print(Markdown(dt))
                    streaming_buffer = parts[-1]
                
                dt = streaming_buffer
                if show_thinking:
                    dt = dt.replace("<think>", "> *Thinking...*\n> ").replace("</think>", "\n")
                dt = re.sub(r'<\s*/?\s*done\s*/?\s*>|\[\s*/?\s*done\s*/?\s*\]', '', dt, flags=re.IGNORECASE).strip()
                if dt:
                    live_display.update(Markdown(dt), refresh=True)
            else:
                clean_chunk = re.sub(r'<\s*/?\s*done\s*/?\s*>|\[\s*/?\s*done\s*/?\s*\]', '', raw_chunk, flags=re.IGNORECASE)
                if clean_chunk:
                    if not has_printed_robot:
                        has_printed_robot = True
                        self._engine._print("\n🤖 ", end="", flush=True)
                    self._engine._print(clean_chunk, end="", flush=True)

        client = self._get_client()
        try:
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
                            server_usage = data["usage"]
                            prompt_toks = server_usage.get("prompt_tokens")
                            if prompt_toks is not None:
                                self._engine.exact_context_tokens = int(prompt_toks)
                            elif "total_tokens" in server_usage:
                                self._engine.exact_context_tokens = int(server_usage["total_tokens"])

                        delta = data.get("choices", [{}])[0].get("delta", {}) if data.get("choices") else {}
                        
                        if first_token_at is None:
                            if (
                                ("reasoning_content" in delta and delta["reasoning_content"])
                                or ("content" in delta and delta["content"])
                                or delta.get("tool_calls")
                            ):
                                first_token_at = time.perf_counter()

                        if "reasoning_content" in delta and delta["reasoning_content"]:
                            rc = delta["reasoning_content"]
                            accumulated_reasoning += rc
                            if not in_think_implicit:
                                if is_streaming and show_thinking:
                                    _update_stream("\033[90m\n[Thinking...]\n")
                                in_think_implicit = True
                                full_text += "<think>\n"
                            if is_streaming and show_thinking:
                                _update_stream(f"\033[90m{rc}\033[0m")
                            full_text += rc
                            
                        if "content" in delta and delta["content"]:
                            if in_think_implicit:
                                _update_stream("\033[0m\n\n")
                                full_text += "\n</think>\n\n"
                                in_think_implicit = False
                                
                            chunk = delta["content"]
                            full_text += chunk
                            self.partial_text = full_text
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

        except asyncio.CancelledError:
            logger.info("API call %s cancelled by user abort", api_call_id)
            if live_display:
                try:
                    live_display.stop()
                except Exception:
                    pass
            raise
        except httpx.RequestError as e:
            if live_display:
                try:
                    live_display.stop()
                except Exception:
                    pass
            logger.error(
                "API call %s connection failed after %.2fs: %s",
                api_call_id,
                time.perf_counter() - api_started_at,
                e,
            )
            raise e
        except LMStudioError as e:
            if live_display:
                try:
                    live_display.stop()
                except Exception:
                    pass
            raise e
        except Exception as e:
            if live_display:
                try:
                    live_display.stop()
                except Exception:
                    pass
            logger.error(
                "API call %s unexpected error after %.2fs: %s",
                api_call_id,
                time.perf_counter() - api_started_at,
                e,
            )
            raise LMStudioError(f"Unexpected error: {e}")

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
                try:
                    args_obj = normalize_tool_arguments(args_str, tool_name=tool_name)
                except Exception as e:
                    logger.warning(f"Failed to normalize tool call index {idx} ({tool_name}): {e} | Raw args: {repr(args_str)}")
                    args_obj = {}


                parsed_tool_calls.append({
                    "id": tc_item.get("id") or f"call_{idx}_{int(time.time()*1000)}",
                    "name": tool_name,
                    "arguments": args_obj,
                })

        if not suppress_output:
            if not is_streaming and not parsed_tool_calls:
                clean_display, _ = extract_thinking(full_text)
                clean_display = re.sub(r'<\s*/?\s*done\s*/?\s*>|\[\s*/?\s*done\s*/?\s*\]', '', clean_display, flags=re.IGNORECASE).strip()
                if show_thinking:
                    formatted_text = full_text.replace("<think>", "\033[90m\n[Thinking...]\n").replace("</think>", "\033[0m\n")
                    formatted_text = re.sub(r'<\s*/?\s*done\s*/?\s*>|\[\s*/?\s*done\s*/?\s*\]', '', formatted_text, flags=re.IGNORECASE).strip()
                    if formatted_text:
                        self._engine._print("\n🤖 ", end="")
                        self._engine._print_markdown(formatted_text)
                else:
                    if clean_display:
                        self._engine._print("\n🤖 ", end="")
                        self._engine._print_markdown(clean_display)
            elif is_streaming:
                if live_display:
                    if has_printed_robot:
                        from rich.markdown import Markdown
                        dt = streaming_buffer
                        if show_thinking:
                            dt = dt.replace("<think>", "> *Thinking...*\n> ").replace("</think>", "\n")
                        dt = re.sub(r'<\s*/?\s*done\s*/?\s*>|\[\s*/?\s*done\s*/?\s*\]', '', dt, flags=re.IGNORECASE).strip()
                        if dt:
                            live_display.update(Markdown(dt), refresh=True)
                        else:
                            live_display.update("", refresh=True)
                        try:
                            live_display.stop()
                        except Exception:
                            pass
                else:
                    if has_printed_robot:
                        self._engine._print()

        total_duration_seconds = max(0.0, time.perf_counter() - api_started_at)
        ttft_seconds = max(0.0, first_token_at - api_started_at) if first_token_at is not None else 0.0

        prompt_tokens = 0
        completion_tokens = 0
        total_tokens = 0

        if server_usage and isinstance(server_usage, dict):
            prompt_tokens = int(server_usage.get("prompt_tokens") or 0)
            completion_tokens = int(server_usage.get("completion_tokens") or 0)
            total_tokens = int(server_usage.get("total_tokens") or (prompt_tokens + completion_tokens))

        if completion_tokens <= 0:
            if hasattr(self._engine, "token_estimator") and self._engine.token_estimator:
                completion_tokens = self._engine.token_estimator.estimate_text(full_text)
            else:
                completion_tokens = 0

        if prompt_tokens <= 0:
            if self._engine.exact_context_tokens > 0 and self._engine.exact_context_tokens >= completion_tokens:
                prompt_tokens = self._engine.exact_context_tokens - completion_tokens
            elif hasattr(self._engine, "token_estimator") and self._engine.token_estimator:
                prompt_tokens = self._engine.token_estimator.estimate_messages(payload.get("messages", []))
            else:
                prompt_tokens = 0

        if total_tokens <= 0:
            total_tokens = prompt_tokens + completion_tokens

        metrics = GenerationMetrics.compute(
            total_duration_seconds=total_duration_seconds,
            ttft_seconds=ttft_seconds,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            model_name=m_name or model_id,
        )
        self._engine.last_generation_metrics = metrics

        show_in_cli = self._engine.config.get_default("channels.cli.show_telemetry", None)
        if show_in_cli is None:
            show_in_cli = self._engine.config.get_default("global.telemetry.show_in_cli", True)
        if isinstance(show_in_cli, str):
            show_in_cli = show_in_cli.lower() in ("true", "1", "yes", "on")
        else:
            show_in_cli = bool(show_in_cli)

        if show_in_cli and not suppress_output and self._engine.client_id == "cli":
            self._engine._print(metrics.format_cli())

        clean_content, reasoning_content = extract_thinking(full_text, accumulated_reasoning, strip_done=False)

        if api_debug:
            try:
                def _write_debug_response():
                    msg_log_file = LoggerManager.get_api_debug_messages_path(Paths.logs)
                    msg_log_file.parent.mkdir(parents=True, exist_ok=True)
                    with open(msg_log_file, "a", encoding="utf-8") as f:
                        f.write(f"### 🤖 ASSISTANT RESPONSE\n")
                        if reasoning_content:
                            f.write(f"**Reasoning:**\n{reasoning_content}\n\n")
                        f.write(f"**Content:**\n{clean_content}\n\n")
                        if parsed_tool_calls:
                            for tc in parsed_tool_calls:
                                f.write(f"**Tool Call:** {tc.get('name')}\n")
                                f.write(f"**Arguments:** {json.dumps(tc.get('arguments', {}))}\n\n")
                        f.write("---\n\n")

                await asyncio.to_thread(_write_debug_response)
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
        return clean_content, parsed_tool_calls, reasoning_content

    async def call_api(
        self,
        messages: List[Dict[str, Any]],
        dispatcher: Any,
        suppress_output: bool = False,
        reply_callback: Optional[Any] = None,
        is_background: Optional[bool] = None,
    ) -> Tuple[str, List[Dict[str, Any]], str]:
        """Call the API with automatic failover to fallback_model if primary fails.

        Args:
            messages: Formatted message payload for the LLM.
            dispatcher: ToolDispatcher instance to retrieve available tool schemas.
            suppress_output: Whether to suppress streaming tokens to stdout.
            reply_callback: Optional async callback to stream or notify replies.
            is_background: Whether this inference call is for a background routine/heartbeat.

        Returns:
            Tuple of (clean_text, parsed_tool_calls, reasoning_content).

        Raises:
            LMStudioError: If primary and fallback models fail.
        """
        p_cfg = self._engine.provider_config
        m_cfg = self._engine.model_config
        m_key = self._engine.model_key
        m_name = getattr(self._engine, "model_name", m_key)

        try:
            url, payload, headers, model_id, show_thinking = self._build_payload_and_headers(
                messages, dispatcher, p_cfg, m_cfg, m_key
            )
            async with self.inference_lock(url, is_background):
                return await self._execute_stream(
                    url,
                    payload,
                    headers,
                    model_id,
                    show_thinking,
                    suppress_output=suppress_output,
                    p_cfg=p_cfg,
                    m_key=m_key,
                    m_name=m_name,
                )
        except (httpx.RequestError, LMStudioError) as primary_err:
            # Determine if failover should be attempted
            is_failover_eligible = False
            if isinstance(primary_err, httpx.RequestError):
                is_failover_eligible = True
            elif isinstance(primary_err, LMStudioError):
                err_msg = str(primary_err)
                if any(k in err_msg for k in ("API returned 5", "Connection failed", "Server error")):
                    is_failover_eligible = True

            fallback_key = getattr(self._engine, "fallback_model_key", None)
            if not is_failover_eligible or not fallback_key:
                if isinstance(primary_err, LMStudioError):
                    raise primary_err
                raise LMStudioError(f"Connection failed ({p_cfg.get('base_url', '')}): {primary_err}")

            # Fallback failover
            fallback_notify = (
                f"⚠️ Modello primario '{m_key}' non disponibile ({primary_err}). "
                f"Attivazione automatica fallback: '{fallback_key}'..."
            )
            logger.warning(fallback_notify)
            self._engine._print(f"\n{fallback_notify}")
            if reply_callback:
                try:
                    await reply_callback(fallback_notify)
                except Exception as cb_err:
                    logger.debug(f"Failed to send fallback notification via reply_callback: {cb_err}")

            fb_p_name, fb_p_cfg, fb_m_name, fb_m_cfg = self._resolve_model_info(fallback_key)
            if not fb_p_cfg or not fb_m_cfg:
                raise LMStudioError(
                    f"Primary model '{m_key}' failed ({primary_err}), "
                    f"and fallback model '{fallback_key}' is not properly configured in providers."
                )

            try:
                fb_url, fb_payload, fb_headers, fb_model_id, fb_show_thinking = self._build_payload_and_headers(
                    messages, dispatcher, fb_p_cfg, fb_m_cfg, fallback_key
                )
                async with self.inference_lock(fb_url, is_background):
                    return await self._execute_stream(
                        fb_url,
                        fb_payload,
                        fb_headers,
                        fb_model_id,
                        fb_show_thinking,
                        suppress_output=suppress_output,
                        p_cfg=fb_p_cfg,
                        m_key=fallback_key,
                        m_name=fb_m_name,
                    )
            except Exception as fb_err:
                logger.error(f"Fallback model '{fallback_key}' also failed: {fb_err}")
                raise LMStudioError(
                    f"Primary model '{m_key}' failed ({primary_err}), "
                    f"and fallback model '{fallback_key}' also failed: {fb_err}"
                )

    async def call_lmstudio(
        self,
        messages: List[Dict[str, Any]],
        dispatcher: Any,
        suppress_output: bool = False,
        reply_callback: Optional[Any] = None,
    ) -> Tuple[str, List[Dict[str, Any]], str]:
        """Backward-compatible alias for call_api.

        Args:
            messages: Formatted message payload for the LLM.
            dispatcher: ToolDispatcher instance to retrieve available tool schemas.
            suppress_output: Whether to suppress streaming tokens to stdout.
            reply_callback: Optional async callback to stream or notify replies.

        Returns:
            Tuple of (clean_text, parsed_tool_calls, reasoning_content).
        """
        return await self.call_api(
            messages,
            dispatcher,
            suppress_output=suppress_output,
            reply_callback=reply_callback,
        )
