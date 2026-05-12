"""Core engine for processing user input and managing AI interactions."""

import json
import time
import httpx
from pathlib import Path
from typing import List, Dict, Any, Optional, Tuple
from logging import getLogger

from core.config import ConfigStoreAdapter
from core.common import EngineError, LMStudioError, SessionError, ValidationError
from .commands import CommandRouter
from .session_writer import SessionWriter

logger = getLogger("cecioclaw.engine")


class CecioEngine:
    """Main engine for input processing and context management."""

    # 1 token ≈ 4 caratteri (stima conservativa)
    TOKEN_ESTIMATE_RATIO = 0.25

    def __init__(self, config: ConfigStoreAdapter):
        """Initialize the engine."""
        self.config = config
        self.config.validate()

        # ── Agente attivo ────────────────────────────────────────
        # L'adapter gestisce i valori di default a monte
        self.current_agent = self.config.get("global.default_agent")
        if not self.current_agent:
            # Fallback di sicurezza se l'adapter non ha fornito un default globale
            agents = self.config.get_dict("agents")
            self.current_agent = next(iter(agents), None)

        if not self.current_agent:
            raise EngineError("No agent configured in config.")

        # ── Carico la configurazione completa per l'agente ──────
        self._apply_agent_config(self.current_agent)

        # ── Stato sessione ──────────────────────────────────────
        self.context_window: List[Dict[str, Any]] = []
        self.session_id = self._generate_session_id()

        # ── Sub-modules ─────────────────────────────────────────
        self._router = CommandRouter(self)
        self._session_writer = SessionWriter(self.current_agent, self.session_id)

        logger.info(
            "Engine initialized — agent: %s | model_key: %s | model_id: %s | context_tokens: %d",
            self.current_agent,
            self.model_key,
            self.model_config.get("id", "?"),
            self.context_max_tokens,
        )

    # ────────────────────────────────────────────────────────────
    # Configurazione agente
    # ────────────────────────────────────────────────────────────
    def _apply_agent_config(self, agent_name: str) -> None:
        """Resolve and apply full configuration for the given agent using the adapter."""
        agent_data = self.config.get_dict(f"agents.{agent_name}")
        if not agent_data:
            raise EngineError(f"Agent '{agent_name}' not found in config.")

        self.agent_config = self._normalize_agent_config(agent_data)

        self.model_key = agent_data.get("model")
        self.fallback_model_key = agent_data.get("fallback_model")

        # ── MODIFICA QUI ──
        # Sostituiamo l'eventuale slash con un punto per rispettare la dot-notation dell'adapter
        model_path = self.model_key.replace("/", ".") if self.model_key else ""

        try:
            # Ora il percorso sarà "models.LMStudio.Qwen3.6-35b-general"
            self.model_config = self.config.get_dict(f"models.{model_path}")
        except Exception as e:
            logger.warning(f"Could not load model config from adapter for {self.model_key}: {e}")
            self.model_config = {}

        if not self.model_config:
            self.model_config = {}

        provider_name = self.model_config.get("provider") or agent_data.get("provider")
        # Fallback: estraggo il provider dal model_key (formato: ProviderName/ModelName)
        if not provider_name and self.model_key and "/" in self.model_key:
            provider_name = self.model_key.split("/")[0]
        self.provider_config = self.config.get_dict(f"providers.{provider_name}") if provider_name else {}

        self.context_max_tokens = int(self.model_config.get("context_tokens", 8192))

    @staticmethod
    def _normalize_agent_config(agent_data: Dict[str, Any]) -> Dict[str, Any]:
        """Normalize agent config keys from config format to engine expected names."""
        raw = dict(agent_data)
        # Rimuoviamo i tool dalla configurazione engine poiché gestiti dal tool_dispatcher
        for k in ("models", "tools"):
            raw.pop(k, None)
            
        if "working_dir" in raw and "working_directory" not in raw:
            raw["working_directory"] = raw.pop("working_dir")
        if "shared_dirs" in raw and "shared_directories" not in raw:
            raw["shared_directories"] = raw.pop("shared_dirs")
        return raw

    # ────────────────────────────────────────────────────────────
    # Utility
    # ────────────────────────────────────────────────────────────
    @staticmethod
    def _generate_session_id() -> str:
        return str(int(time.time()))

    def _estimate_tokens(self, text: str) -> int:
        return max(1, int(len(text) * self.TOKEN_ESTIMATE_RATIO))

    def _get_context_size_info(self) -> Dict[str, int]:
        total_chars = sum(len(str(m.get("content", ""))) for m in self.context_window)
        tokens = self._estimate_tokens(str(self.context_window))
        return {
            "chars": total_chars,
            "tokens": tokens,
            "messages": len(self.context_window),
            "limit_tokens": self.context_max_tokens,
        }

    # ────────────────────────────────────────────────────────────
    # Input routing
    # ────────────────────────────────────────────────────────────
    async def process_input(self, raw_text: str, dispatcher, memory_mgr) -> None:
        if not raw_text or not raw_text.strip():
            logger.debug("Ignoring empty input")
            return
        try:
            if raw_text.startswith("/"):
                await self._handle_global_command(raw_text, dispatcher, memory_mgr)
                return
            await self._react_loop(raw_text, dispatcher, memory_mgr)
        except Exception as e:
            logger.error(f"Input processing failed: {e}")
            raise EngineError(str(e))

    async def _handle_global_command(self, raw_text: str, dispatcher, memory_mgr) -> None:
        parts = raw_text.split(None, 1)
        cmd = parts[0][1:] if parts[0].startswith("/") else ""

        if cmd == "agent":
            agent_name = parts[1].strip() if len(parts) > 1 else ""
            if not agent_name:
                print("❌ Usage: /agent <agent_name>")
                return
            try:
                self._apply_agent_config(agent_name)
                self.current_agent = agent_name
                self._update_session_writer(self.current_agent, self.session_id)
                logger.info(f"Agent focus set to: {self.current_agent}")
                print(f"🎯 Focus on agent: {self.current_agent} "
                      f"(model: {self.model_config.get('id', '?')}, "
                      f"ctx: {self.context_max_tokens})")
            except EngineError as e:
                print(f"❌ {e}")
            return

        if cmd == "new-session":
            await self._auto_roll_session(dispatcher, memory_mgr)
            return

        if cmd == "status":
            stats = self._get_context_size_info()
            print(f"📊 Agent: {self.current_agent} | Session: {self.session_id}")
            print(f"   Model: {self.model_key} → {self.model_config.get('id', '?')}")
            print(f"   Provider: {self.provider_config.get('name')} "
                  f"({self.provider_config.get('base_url')})")
            print(f"   Context: ~{stats['tokens']}/{self.context_max_tokens} tokens, "
                  f"{stats['messages']} messages")
            return

        if cmd == "help":
            print("Available commands:")
            print("  /agent <name>    Switch active agent")
            print("  /new-session     Start a new session (summarizes current)")
            print("  /status          Show context statistics")
            print("  /help            Show this help message")
            return

        try:
            result = await dispatcher.execute_direct(raw_text, self.current_agent)
            no_ctx = dispatcher.parse_no_ctx_flag(raw_text)
            await self._append_session({"role": "user_tool", "content": raw_text, "output": str(result)})
            if not no_ctx:
                self.context_window.append({"role": "assistant", "content": f"[Direct Tool]: {result}"})
            print(f"📝 {result}")
        except Exception as e:
            logger.error(f"Tool execution failed: {e}")
            print(f"❌ Error: {e}")

    # ────────────────────────────────────────────────────────────
    # REACT loop
    # ────────────────────────────────────────────────────────────
    async def _react_loop(self, user_input: str, dispatcher, memory_mgr) -> None:
        await self._check_context_saturation(dispatcher, memory_mgr)

        self.context_window.append({"role": "user", "content": user_input})
        await self._append_session({"role": "user", "content": user_input})

        max_iterations = 5
        for iteration in range(max_iterations):
            try:
                system_prompt = await self._build_system_prompt(memory_mgr)
                full_context = [{"role": "system", "content": system_prompt}] + self.context_window

                if self._get_context_size_info()["tokens"] > self.context_max_tokens:
                    await self._auto_roll_session(dispatcher, memory_mgr)
                    break

                ai_response, tool_call = await self._call_lmstudio(full_context, dispatcher)

                # Gestione dell'output testuale (già stampato in streaming tramite _call_lmstudio)
                if ai_response:
                    self.context_window.append({"role": "assistant", "content": ai_response})
                    await self._append_session({"role": "ai", "content": ai_response})

                if not tool_call:
                    break

                logger.info(f"Iteration {iteration + 1}: executing tool {tool_call.get('name')}")
                tool_result = await dispatcher.execute_tool(tool_call, self.current_agent)

                self.context_window.append({
                    "role": "tool",
                    "name": tool_call.get("name"),
                    "content": str(tool_result),
                })
                await self._append_session({"role": "tool", "content": str(tool_result)})

                if tool_call.get("gate_pause", False):
                    logger.info("Gate pause: waiting for next user input")
                    print("⏸️ Tool completed. Awaiting next instruction...")
                    break

            except Exception as e:
                logger.error(f"REACT iteration {iteration + 1} failed: {e}")
                print(f"❌ Error: {e}")
                break

    async def _check_context_saturation(self, dispatcher, memory_mgr) -> None:
        stats = self._get_context_size_info()
        if stats["tokens"] > self.context_max_tokens * 0.85:
            logger.info(
                "Context approaching saturation: %d/%d tokens (%.0f%%)",
                stats["tokens"], self.context_max_tokens,
                (stats["tokens"] / max(self.context_max_tokens, 1)) * 100,
            )
            await self._auto_roll_session(dispatcher, memory_mgr)

    # ────────────────────────────────────────────────────────────
    # System prompt
    # ────────────────────────────────────────────────────────────
    async def _build_system_prompt(self, memory_mgr) -> str:
        work_dir_name = self.agent_config.get("working_directory") or f"agents/{self.current_agent}"
        agent_dir = Path(work_dir_name)
        load_shared_context = bool(self.agent_config.get("load_shared_context", False))
        shared_directories = self.agent_config.get("shared_directories", []) or []
        if isinstance(shared_directories, str):
            shared_directories = [shared_directories]

        try:
            parts: List[str] = []

            if load_shared_context:
                shared_dir = Path("shared")
                if shared_dir.exists():
                    for file_path in sorted(shared_dir.iterdir()):
                        if file_path.is_file() and file_path.suffix.lower() in (".md", ".txt"):
                            try:
                                parts.append(f"### shared/{file_path.name}\n{file_path.read_text(encoding='utf-8')}")
                            except Exception as e:
                                logger.warning(f"Failed to read {file_path.name}: {e}")

            for sd in shared_directories:
                sd_path = Path(sd)
                if sd_path.exists() and sd_path.is_dir():
                    for file_path in sorted(sd_path.iterdir()):
                        if file_path.is_file() and file_path.suffix.lower() in (".md", ".txt"):
                            try:
                                parts.append(f"### {sd}/{file_path.name}\n{file_path.read_text(encoding='utf-8')}")
                            except Exception as e:
                                logger.warning(f"Failed to read {file_path}: {e}")

            for filename in ("identity.md", "agent.md", "instructions.md"):
                file_path = agent_dir / filename
                if file_path.exists():
                    try:
                        parts.append(f"### {filename}\n{file_path.read_text(encoding='utf-8')}")
                    except Exception as e:
                        logger.warning(f"Failed to read {filename}: {e}")

            try:
                memory_content = memory_mgr.read_agent_file(self.current_agent, "memory.md")
                parts.append(f"\n### memory.md\n{memory_content}")
            except Exception as e:
                logger.debug(f"No memory file for {self.current_agent}: {e}")

            prompt = "\n".join(parts)
            logger.debug(f"System prompt built ({len(prompt)} chars)")
            return prompt if prompt else f"You are {self.current_agent}. Be helpful."

        except Exception as e:
            logger.error(f"Failed to build system prompt: {e}")
            return f"You are {self.current_agent}. Be helpful."

    # ────────────────────────────────────────────────────────────
    # LM call
    # ────────────────────────────────────────────────────────────
    async def _call_lmstudio(
        self,
        messages: List[Dict[str, Any]],
        dispatcher,
    ) -> Tuple[str, Optional[Dict[str, Any]]]:
        m = self.model_config
        p = self.provider_config

        url = p.get("base_url", "")
        if not url:
            raise LMStudioError(f"Provider '{p.get('name')}' has no base_url configured.")

        # L'adapter garantisce che i valori di default siano già popolati nei dizionari
        payload: Dict[str, Any] = {
            "model":       str(m.get("id", "")),
            "messages":    messages,
            "temperature": float(m.get("temperature", 0.7)), # Fallback inline di sicurezza
            "max_tokens":  int(m.get("max_tokens", 4096)),
            "top_p":       float(m.get("top_p", 1.0)),
            "stream":      True,
        }

        for param in ("top_k", "min_p", "presence_penalty", "repetition_penalty"):
            if param in m:
                payload[param] = m[param]

        if not bool(m.get("enable_thinking", False)):
            payload["thinking"] = {"budget_tokens": 0}

        # La disponibilità e gli schemi dei tool sono interamente delegati al dispatcher
        payload["tools"] = dispatcher.get_tools_schema()

        headers = {"Content-Type": "application/json"}
        if p.get("api_key"):
            headers["Authorization"] = f"Bearer {p['api_key']}"

        try:
            full_text = ""
            tool_call_data = None
            
            # Indicatori di stato per i tag di pensiero
            in_think_implicit = False
            in_think_explicit = False

            print("\n🤖 ", end="", flush=True)

            async with httpx.AsyncClient(timeout=1800.0) as client:
                async with client.stream("POST", url, json=payload, headers=headers) as resp:
                    if resp.status_code != 200:
                        body = await resp.aread()
                        print() # Newline in caso di errore
                        raise LMStudioError(f"API returned {resp.status_code}: {body.decode(errors='ignore')}")

                    async for line in resp.aiter_lines():
                        if not line.startswith("data: "):
                            continue
                        data_str = line[6:].strip()
                        if data_str == "[DONE]":
                            break
                        
                        try:
                            data = json.loads(data_str)
                            delta = data.get("choices", [{}])[0].get("delta", {})
                            
                            # 1. Reasoning supportato esplicitamente dall'API (Ollama/LMStudio nativo)
                            if "reasoning_content" in delta and delta["reasoning_content"]:
                                rc = delta["reasoning_content"]
                                if not in_think_implicit:
                                    print("\033[90m\n[Thinking...]\n", end="", flush=True)
                                    in_think_implicit = True
                                    full_text += "<think>\n"
                                print(f"\033[90m{rc}\033[0m", end="", flush=True)
                                full_text += rc
                                
                            # 2. Transizione e Contenuto Standard (può contenere i tag testuali inline)
                            if "content" in delta and delta["content"]:
                                # Chiudiamo il reasoning block implicito se passiamo al content puro
                                if in_think_implicit:
                                    print("\033[0m", end="", flush=True)
                                    in_think_implicit = False
                                    full_text += "\n</think>\n"
                                    
                                chunk = delta["content"]
                                full_text += chunk
                                display_chunk = chunk
                                
                                # Parsing inline dei tag <think>
                                if "<think>" in display_chunk:
                                    display_chunk = display_chunk.replace("<think>", "\033[90m\n[Thinking...]\n")
                                    in_think_explicit = True
                                if "</think>" in display_chunk:
                                    display_chunk = display_chunk.replace("</think>", "\033[0m\n")
                                    in_think_explicit = False
                                
                                # Stampa applicando il colore corretto in tempo reale
                                if in_think_explicit and "\033[90m" not in display_chunk:
                                    print(f"\033[90m{display_chunk}\033[0m", end="", flush=True)
                                else:
                                    print(display_chunk, end="", flush=True)

                            # 3. Aggregazione dei Tool Call chunk per chunk
                            if "tool_calls" in delta and delta["tool_calls"]:
                                tc_delta = delta["tool_calls"][0]
                                if not tool_call_data:
                                    tool_call_data = {
                                        "id": tc_delta.get("id", ""),
                                        "type": tc_delta.get("type", "function"),
                                        "function": {
                                            "name": tc_delta.get("function", {}).get("name", ""),
                                            "arguments": tc_delta.get("function", {}).get("arguments", "")
                                        }
                                    }
                                else:
                                    if "function" in tc_delta:
                                        func_delta = tc_delta["function"]
                                        if "name" in func_delta:
                                            tool_call_data["function"]["name"] += func_delta["name"]
                                        if "arguments" in func_delta:
                                            tool_call_data["function"]["arguments"] += func_delta["arguments"]

                        except json.JSONDecodeError:
                            logger.debug(f"Invalid JSON chunk: {data_str}")

            # Reset dello styling in caso il ragionamento si interrompesse bruscamente
            if in_think_implicit or in_think_explicit:
                print("\033[0m", end="", flush=True)
                if not full_text.endswith("</think>") and not full_text.endswith("</think>\n"):
                     full_text += "\n</think>"
            print() # A capo finale a conclusione della risposta in streaming

            # Ricostruiamo il formato atteso per i tool call a fine streaming
            if tool_call_data:
                try:
                    func = tool_call_data.get("function", {})
                    return full_text.strip(), {
                        "name":       func.get("name", ""),
                        "arguments":  json.loads(func.get("arguments", "{}") or "{}"),
                        "gate_pause": True,
                    }
                except Exception as e:
                    logger.warning(f"Failed to parse tool call: {e}")

            return full_text.strip(), None

        except httpx.RequestError as e:
            raise LMStudioError(f"Connection failed ({url}): {e}")
        except Exception as e:
            raise LMStudioError(f"Unexpected error: {e}")

    # ────────────────────────────────────────────────────────────
    # Session lifecycle
    # ────────────────────────────────────────────────────────────
    async def _auto_roll_session(self, dispatcher, memory_mgr) -> None:
        try:
            logger.info(f"Rolling session {self.session_id}")
            summary_result = await dispatcher.execute_tool(
                {"name": "_summarize_session", "arguments": {}},
                self.current_agent,
            )
            memory_mgr.append_to_memory(
                self.current_agent,
                f"## Session {self.session_id}\n{summary_result}",
                section="Sessioni Chiuse (non promosse)",
            )
            self.context_window = []
            self.session_id = self._generate_session_id()
            self._update_session_writer(self.current_agent, self.session_id)
            logger.info(f"New session started: {self.session_id}")
            print(f"✅ Session rolled. New ID: {self.session_id}")
        except Exception as e:
            logger.error(f"Session rollover failed: {e}")
            raise SessionError(str(e))

    async def _append_session(self, entry: Dict[str, Any]) -> None:
        self._session_writer.append(entry)

    def _update_session_writer(self, agent: str, session_id: str) -> None:
        self._session_writer = SessionWriter(agent, session_id)