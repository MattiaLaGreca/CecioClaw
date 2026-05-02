"""Core engine for processing user input and managing AI interactions."""

import json
import time
import re
import httpx
import asyncio
from pathlib import Path
from datetime import datetime
from typing import List, Dict, Any, Optional, Tuple
from logging import getLogger

from core.config import ConfigManager
from core.common.exceptions import EngineError, LMStudioError, SessionError, ValidationError

logger = getLogger("cecioclaw.engine")


class CecioEngine:
    """Main engine for input processing and context management."""
    
    # Token estimation (conservative: 1 token ≈ 4 characters)
    TOKEN_ESTIMATE_RATIO = 0.25
    
    def __init__(self, config: ConfigManager):
        """
        Initialize the engine.
        
        Args:
            config: Config instance
            
        Raises:
            EngineError: If config validation fails
        """
        self.config = config
        self.config.validate()
        
        self.context_max_tokens = self.config.get_int("context_max_tokens")
        self.context_window: List[Dict[str, Any]] = []
        self.current_agent = self.config.get_str("default_agent")
        self.session_id = self._generate_session_id()
        
        logger.info(f"Engine initialized with agent: {self.current_agent}, session: {self.session_id}")
    
    @staticmethod
    def _generate_session_id() -> str:
        """Generate unique session ID."""
        return str(int(time.time()))
    
    def _estimate_tokens(self, text: str) -> int:
        """Estimate token count from text."""
        return max(1, int(len(text) * self.TOKEN_ESTIMATE_RATIO))
    
    def _get_context_size_info(self) -> Dict[str, int]:
        """Get current context size statistics."""
        total_chars = sum(len(str(m.get("content", ""))) for m in self.context_window)
        tokens = self._estimate_tokens(str(self.context_window))
        return {
            "chars": total_chars,
            "tokens": tokens,
            "messages": len(self.context_window),
            "limit_tokens": self.context_max_tokens
        }


    async def process_input(
        self,
        raw_text: str,
        dispatcher,
        memory_mgr
    ) -> None:
        """
        Route input through global commands, direct tools, or AI processing.
        
        Args:
            raw_text: User input text
            dispatcher: ToolDispatcher instance
            memory_mgr: MemoryManager instance
            
        Raises:
            EngineError: If processing fails
        """
        if not raw_text or not raw_text.strip():
            logger.debug("Ignoring empty input")
            return
        
        try:
            # ── 1. GLOBAL COMMANDS ──────────────────────────────────
            if raw_text.startswith("/"):
                await self._handle_global_command(raw_text, dispatcher, memory_mgr)
                return
            
            # ── 2. REACT FLOW ───────────────────────────────────────
            await self._react_loop(raw_text, dispatcher, memory_mgr)
            
        except Exception as e:
            logger.error(f"Input processing failed: {e}")
            raise EngineError(str(e))
    
    async def _handle_global_command(
        self,
        raw_text: str,
        dispatcher,
        memory_mgr
    ) -> None:
        """Handle global system commands."""
        parts = raw_text.split(None, 1)
        cmd = parts[0][1:]  # Remove /
        args = parts[1] if len(parts) > 1 else ""
        
        # Global system commands
        if cmd == "agent" and args:
            self.current_agent = args.strip()
            logger.info(f"Agent focus set to: {self.current_agent}")
            print(f"🎯 Focus on agent: {self.current_agent}")
            return
        
        elif cmd == "new-session":
            await self._auto_roll_session(dispatcher, memory_mgr)
            return
        
        elif cmd == "status":
            stats = self._get_context_size_info()
            print(f"📊 Agent: {self.current_agent} | Session: {self.session_id}")
            print(f"   Context: {stats['chars']}/{stats['limit_chars']} chars, "
                  f"~{stats['tokens']} tokens, {stats['messages']} messages")
            return
        
        # Direct tool execution
        try:
            result = await dispatcher.execute_direct(raw_text, self.current_agent)
            no_ctx = dispatcher.parse_no_ctx_flag(raw_text)
            
            await self._append_session({
                "role": "user_tool",
                "content": raw_text,
                "output": str(result)
            })
            
            if not no_ctx:
                self.context_window.append({
                    "role": "assistant",
                    "content": f"[Direct Tool]: {result}"
                })
            
            print(f"📝 {result}")
            
        except Exception as e:
            logger.error(f"Tool execution failed: {e}")
            print(f"❌ Error: {e}")
    
    async def _react_loop(
        self,
        user_input: str,
        dispatcher,
        memory_mgr
    ) -> None:
        """Standard REACT loop: input → system prompt → LM Studio → tool execution."""
        # Check context before processing
        await self._check_context_saturation(dispatcher, memory_mgr)
        
        # Add user message to context
        self.context_window.append({
            "role": "user",
            "content": user_input
        })
        
        await self._append_session({
            "role": "user",
            "content": user_input
        })
        
        # REACT loop
        max_iterations = 5
        for iteration in range(max_iterations):
            try:
                system_prompt = await self._build_system_prompt(memory_mgr)
                full_context = [{"role": "system", "content": system_prompt}] + self.context_window
                
                # Check saturation before calling LM
                if self._get_context_size_info()["tokens"] > self.context_max_tokens:
                    await self._auto_roll_session(dispatcher, memory_mgr)
                    break
                
                ai_response, tool_call = await self._call_lmstudio(full_context, dispatcher)
                
                if not tool_call:
                    # No tool call: add response to context and finish
                    self.context_window.append({
                        "role": "assistant",
                        "content": ai_response
                    })
                    
                    await self._append_session({
                        "role": "ai",
                        "content": ai_response
                    })
                    
                    print(f"\n🤖 {ai_response}")
                    break
                
                # Tool call: execute and continue loop
                logger.info(f"Iteration {iteration + 1}: executing tool {tool_call.get('name')}")
                tool_result = await dispatcher.execute_tool(tool_call, self.current_agent)
                
                self.context_window.append({
                    "role": "tool",
                    "name": tool_call.get("name"),
                    "content": str(tool_result)
                })
                
                await self._append_session({
                    "role": "tool",
                    "content": str(tool_result)
                })
                
                # Check for gate pause
                if tool_call.get("gate_pause", False):
                    logger.info("Gate pause: waiting for next user input")
                    print(f"⏸️ Tool completed. Awaiting next instruction...")
                    break
                    
            except Exception as e:
                logger.error(f"REACT iteration {iteration + 1} failed: {e}")
                print(f"❌ Error: {e}")
                break
    
    async def _check_context_saturation(
        self,
        dispatcher,
        memory_mgr
    ) -> None:
        """Check if context needs rollover."""
        stats = self._get_context_size_info()
        if stats["chars"] > self.context_max_tokens:
            await self._auto_roll_session(dispatcher, memory_mgr)
    
    async def _build_system_prompt(self, memory_mgr) -> str:
        """Build system prompt from agent files."""
        try:
            agent_dir = Path("agents") / self.current_agent
            parts = []
            
            # Load shared context files (e.g., user.md)
            shared_dir = Path("shared")
            if shared_dir.exists():
                for file_path in sorted(shared_dir.iterdir()):
                    if file_path.is_file() and file_path.suffix.lower() in [".md", ".txt"]:
                        try:
                            content = file_path.read_text(encoding="utf-8")
                            parts.append(f"### shared/{file_path.name}\n{content}")
                        except Exception as e:
                            logger.warning(f"Failed to read {file_path.name}: {e}")
            
            # Load agent system files
            for filename in ["identity.md", "agent.md", "instructions.md"]:
                file_path = agent_dir / filename
                if file_path.exists():
                    try:
                        content = file_path.read_text(encoding="utf-8")
                        parts.append(f"### {filename}\n{content}")
                    except Exception as e:
                        logger.warning(f"Failed to read {filename}: {e}")
            
            # Load agent memory
            try:
                memory_content = memory_mgr.read_agent_file(
                    self.current_agent,
                    "memory.md"
                )
                parts.append(f"\n### memory.md\n{memory_content}")
            except Exception as e:
                logger.debug(f"No memory file found for {self.current_agent}: {e}")
            
            prompt = "\n".join(parts)
            logger.debug(f"System prompt built ({len(prompt)} chars)")
            return prompt if prompt else f"You are {self.current_agent}. Be helpful."
            
        except Exception as e:
            logger.error(f"Failed to build system prompt: {e}")
            return f"You are {self.current_agent}. Be helpful."
    
    async def _call_lmstudio(
        self,
        messages: List[Dict[str, Any]],
        dispatcher
    ) -> Tuple[str, Optional[Dict[str, Any]]]:
        """Call LM Studio API with streaming support."""
        
        # Resolve full model config for the current agent (provider + model + overrides)
        model_cfg = self.config.resolve_model_for_agent(self.current_agent)
        
        url = model_cfg["base_url"]
        temperature = float(model_cfg.get("temperature", 0.2))
        max_tokens = int(model_cfg.get("max_tokens", 4096))
        top_p = float(model_cfg.get("top_p", 1.0))
        enable_thinking = bool(model_cfg.get("enable_thinking", False))
        
        payload: Dict[str, Any] = {
            "model": str(model_cfg.get("model", "")),
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "top_p": top_p,
            "stream": True,
        }

        # Optional: pass provider-specific parameters
        for param in ["top_k", "min_p", "presence_penalty", "repetition_penalty"]:
            if param in model_cfg:
                payload[param] = model_cfg[param]

        # Disable thinking if configured (globally or per-agent)
        if not enable_thinking:
            payload["thinking"] = {"budget_tokens": 0}

        # Add tools schema if enabled
        payload["tools"] = dispatcher.get_tools_schema()
        
        try:
            full_text = ""
            tool_call_data = None
            
            async with httpx.AsyncClient(timeout=1800.0) as client:
                async with client.stream(
                    "POST",
                    url,
                    json=payload,
                    headers={"Content-Type": "application/json"}
                ) as resp:
                    if resp.status_code != 200:
                        raise LMStudioError(f"API returned {resp.status_code}: {resp.text}")
                    
                    async for line in resp.aiter_lines():
                        if not line.startswith("data: "):
                            continue
                        
                        data_str = line[6:].strip()
                        if data_str == "[DONE]":
                            break
                        
                        try:
                            data = json.loads(data_str)
                            delta = data.get("choices", [{}])[0].get("delta", {})
                            
                            # Accumulate text
                            if "content" in delta:
                                full_text += delta["content"]
                            
                            # Check for tool calls
                            if "tool_calls" in delta:
                                tool_call_data = delta["tool_calls"][0]
                                
                        except json.JSONDecodeError:
                            logger.debug(f"Invalid JSON chunk: {data_str}")
            
            # Parse tool call if present
            if tool_call_data:
                try:
                    tool_call = {
                        "name": tool_call_data.get("function", {}).get("name", ""),
                        "arguments": json.loads(tool_call_data.get("function", {}).get("arguments", "{}")),
                        "gate_pause": True
                    }
                    logger.info(f"Tool call detected: {tool_call['name']}")
                    return "", tool_call
                except Exception as e:
                    logger.warning(f"Failed to parse tool call: {e}")
            
            return full_text.strip(), None
            
        except httpx.RequestError as e:
            raise LMStudioError(f"LM Studio connection failed: {e}")
        except json.JSONDecodeError as e:
            raise LMStudioError(f"Invalid JSON response: {e}")
        except Exception as e:
            raise LMStudioError(f"Unexpected error: {e}")
    
    async def _auto_roll_session(
        self,
        dispatcher,
        memory_mgr
    ) -> None:
        """Roll session when context is saturated."""
        try:
            logger.info(f"Rolling session {self.session_id}")
            
            # Summarize current session
            summary_result = await dispatcher.execute_tool(
                {"name": "_summarize_session", "arguments": {}},
                self.current_agent
            )
            
            # Save to memory
            memory_mgr.append_to_memory(
                self.current_agent,
                f"## Session {self.session_id}\n{summary_result}",
                section="Sessioni Chiuse (non promosse)"
            )
            
            # Reset context
            self.context_window = []
            self.session_id = self._generate_session_id()
            
            logger.info(f"New session started: {self.session_id}")
            print(f"✅ Session rolled. New ID: {self.session_id}")
            
        except Exception as e:
            logger.error(f"Session rollover failed: {e}")
            raise SessionError(str(e))
    
    async def _append_session(self, entry: Dict[str, Any]) -> None:
        """
        Append entry to session JSONL and MD files atomically.
        
        Args:
            entry: Session entry dict
        """
        try:
            sess_dir = Path("sessions") / self.current_agent
            sess_dir.mkdir(parents=True, exist_ok=True)
            
            jsonl_path = sess_dir / f"{self.session_id}.jsonl"
            md_path = sess_dir / f"{self.session_id}.md"
            
            # Append to JSONL
            with open(jsonl_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
            
            # Append to MD
            role_map = {
                "user": "[USER]",
                "ai": "[AI]",
                "tool": "[TOOL]",
                "user_tool": "[DIRECT TOOL]",
                "system": "[SYSTEM]"
            }
            
            prefix = role_map.get(entry.get("role"), "[LOG]")
            content = entry.get("content", "")[:150]
            
            with open(md_path, "a", encoding="utf-8") as f:
                f.write(f"\n{prefix} {content}...\n")
            
        except Exception as e:
            logger.error(f"Failed to append to session: {e}")


