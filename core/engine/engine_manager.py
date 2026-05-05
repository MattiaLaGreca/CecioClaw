"""Core engine for processing user input and managing AI interactions."""

import json
import time
import httpx
from pathlib import Path
from typing import List, Dict, Any, Optional, Tuple
from logging import getLogger

from core.config import ConfigManager
from core.common import EngineError, LMStudioError, SessionError, ValidationError
from .commands import CommandRouter
from .session_writer import SessionWriter

logger = getLogger("cecioclaw.engine")


class CecioEngine:
    """Main engine for input processing and context management."""

    # 1 token ≈ 4 caratteri (stima conservativa)
    TOKEN_ESTIMATE_RATIO = 0.25

    # Default usati quando un campo non è presente nel config
    DEFAULT_CONTEXT_TOKENS = 8192
    DEFAULT_MAX_TOKENS = 4096
    DEFAULT_TEMPERATURE = 0.7
    DEFAULT_TOP_P = 1.0

    def __init__(self, config: ConfigManager):
        """Initialize the engine."""
        self.config = config
        self.config.validate()

        # ── Agente attivo ────────────────────────────────────────
        # Priorità: default_agent dal config → primo agente definito
        self.current_agent = (
            self.config.data.get("default_agent")
            or next(iter(self.config.data.get("agents", {})), None)
        )
        if not self.current_agent:
            raise EngineError("No agent configured in config.yaml (missing 'default_agent' and empty 'agents').")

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
        """Resolve and apply full configuration for the given agent."""
        agent_cfg = self.resolve_agent_config(agent_name)

        self.agent_config: Dict[str, Any] = agent_cfg["agent_config"]
        self.model_config: Dict[str, Any] = agent_cfg["model"]
        self.provider_config: Dict[str, Any] = agent_cfg["provider"]
        self.tools_config: List[Dict[str, Any]] = agent_cfg["tools"]
        self.model_key: str = agent_cfg["model_key"]
        self.fallback_model_key: Optional[str] = agent_cfg["fallback_model_key"]

        self.context_max_tokens = int(
            self.model_config.get("context_tokens", self.DEFAULT_CONTEXT_TOKENS)
        )

    def resolve_agent_config(self, agent_name: str) -> Dict[str, Any]:
        """
        Resolve full configuration for an agent by walking config.yaml.

        Returns:
            {
                "current_agent":       str,
                "model_key":           str,                # es. "lm_studio_default"
                "fallback_model_key":  Optional[str],
                "model":   { id, temperature, max_tokens, context_tokens, top_p, ... },
                "provider":{ name, type, base_url, api_key },
                "agent_config": { working_directory, streaming, telegram_token, ... },
                "tools":   [ {name, gate_after_use, ...}, ... ],
            }
        """
        data = self.config.data
        agents = data.get("agents", {})
        providers = data.get("providers", {})

        if agent_name not in agents:
            raise EngineError(f"Agent '{agent_name}' not found in config.yaml")

        agent_data = agents[agent_name] or {}
        agent_models = agent_data.get("models", {}) or {}

        # ── Model keys ──
        model_key = agent_models.get("model") or data.get("model") or agent_data.get("model") or "lm_studio_default"
        fallback_key = agent_models.get("fallback_model") or agent_data.get("fallback_model")

        # ── Risolvo il modello cercando in tutti i providers ──
        model_params, provider_name = self._find_model(model_key, providers)
        if model_params is None:
            raise EngineError(
                f"Model '{model_key}' (agent '{agent_name}') not found in any provider."
            )

        # ── Risolvo il provider ──
        provider_data = providers.get(provider_name, {}) or {}
        provider_resolved = {
            "name":     provider_name,
            "type":     provider_data.get("type", "openai_compatible"),
            "base_url": provider_data.get("base_url", ""),
            "api_key":  provider_data.get("api_key", ""),
        }

        return {
            "current_agent":      agent_name,
            "model_key":          model_key,
            "fallback_model_key": fallback_key,
            "model":              dict(model_params),         # copia difensiva
            "provider":           provider_resolved,
            "agent_config":       self._normalize_agent_config(agent_data),
            "tools":              agent_data.get("tools", []) or [],
        }

    @staticmethod
    def _normalize_agent_config(agent_data: Dict[str, Any]) -> Dict[str, Any]:
        """Normalize agent config keys from config.yaml format to engine expected names."""
        raw = dict(agent_data)
        for k in ("models", "tools"):
            raw.pop(k, None)
        if "working_dir" in raw and "working_directory" not in raw:
            raw["working_directory"] = raw.pop("working_dir")
        if "shared_dirs" in raw and "shared_directories" not in raw:
            raw["shared_directories"] = raw.pop("shared_dirs")
        return raw

    @staticmethod
    def _find_model(
        model_key: str,
        providers: Dict[str, Any],
    ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """Search every provider's `models` dict for `model_key`. Returns (params, provider_name).

        Handles two formats:
          - "ModelKey" — searched in all providers' models dicts.
          - "ProviderName/ModelKey" — searched only in the specified provider.
        """
        if "/" in model_key and not model_key.startswith("/") and not model_key.endswith("/"):
            # Format: "provider_name/model_name"
            prov_name, model_name = model_key.split("/", 1)
            prov_data = (providers or {}).get(prov_name)
            if prov_data is None:
                return None, None
            models = (prov_data or {}).get("models", {}) or {}
            params = models.get(model_name)
            if params is not None:
                resolved_provider = params.get("provider", prov_name)
                return dict(params), resolved_provider
            return None, None

        # Flat lookup across all providers
        for prov_name, prov_data in (providers or {}).items():
            models = (prov_data or {}).get("models", {}) or {}
            if model_key in models:
                params = models[model_key] or {}
                resolved_provider = params.get("provider", prov_name)
                return dict(params), resolved_provider
        return None, None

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
                self._apply_agent_config(agent_name)   # rilegge tutto dal config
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
            print("  /agent <name>     Switch active agent")
            print("  /new-session      Start a new session (summarizes current)")
            print("  /status           Show context statistics")
            print("  /help             Show this help message")
            return

        # Direct tool execution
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

                if not tool_call:
                    self.context_window.append({"role": "assistant", "content": ai_response})
                    await self._append_session({"role": "ai", "content": ai_response})
                    print(f"\n🤖 {ai_response}")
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
        # working_directory dal config dell'agente, fallback a "agents/<name>"
        work_dir_name = self.agent_config.get("working_directory") or f"agents/{self.current_agent}"
        agent_dir = Path(work_dir_name)
        load_shared_context = bool(self.agent_config.get("load_shared_context", False))
        shared_directories = self.agent_config.get("shared_directories", []) or []
        if isinstance(shared_directories, str):
            shared_directories = [shared_directories]

        try:
            parts: List[str] = []

            # Shared globale (cartella "shared/")
            if load_shared_context:
                shared_dir = Path("shared")
                if shared_dir.exists():
                    for file_path in sorted(shared_dir.iterdir()):
                        if file_path.is_file() and file_path.suffix.lower() in (".md", ".txt"):
                            try:
                                parts.append(f"### shared/{file_path.name}\n{file_path.read_text(encoding='utf-8')}")
                            except Exception as e:
                                logger.warning(f"Failed to read {file_path.name}: {e}")

            # Shared directories specifiche dell'agente
            for sd in shared_directories:
                sd_path = Path(sd)
                if sd_path.exists() and sd_path.is_dir():
                    for file_path in sorted(sd_path.iterdir()):
                        if file_path.is_file() and file_path.suffix.lower() in (".md", ".txt"):
                            try:
                                parts.append(f"### {sd}/{file_path.name}\n{file_path.read_text(encoding='utf-8')}")
                            except Exception as e:
                                logger.warning(f"Failed to read {file_path}: {e}")

            # File di sistema dell'agente
            for filename in ("identity.md", "agent.md", "instructions.md"):
                file_path = agent_dir / filename
                if file_path.exists():
                    try:
                        parts.append(f"### {filename}\n{file_path.read_text(encoding='utf-8')}")
                    except Exception as e:
                        logger.warning(f"Failed to read {filename}: {e}")

            # Memory dell'agente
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

        payload: Dict[str, Any] = {
            "model":       str(m.get("id", "")),
            "messages":    messages,
            "temperature": float(m.get("temperature", self.DEFAULT_TEMPERATURE)),
            "max_tokens":  int(m.get("max_tokens", self.DEFAULT_MAX_TOKENS)),
            "top_p":       float(m.get("top_p", self.DEFAULT_TOP_P)),
            "stream":      bool(self.agent_config.get("streaming", True)),
        }

        # Parametri opzionali pass-through
        for param in ("top_k", "min_p", "presence_penalty", "repetition_penalty"):
            if param in m:
                payload[param] = m[param]

        if not bool(m.get("enable_thinking", False)):
            payload["thinking"] = {"budget_tokens": 0}

        payload["tools"] = dispatcher.get_tools_schema()

        headers = {"Content-Type": "application/json"}
        if p.get("api_key"):
            headers["Authorization"] = f"Bearer {p['api_key']}"

        try:
            full_text = ""
            tool_call_data = None

            async with httpx.AsyncClient(timeout=1800.0) as client:
                async with client.stream("POST", url, json=payload, headers=headers) as resp:
                    if resp.status_code != 200:
                        body = await resp.aread()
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
                            if "content" in delta and delta["content"]:
                                full_text += delta["content"]
                            if "tool_calls" in delta and delta["tool_calls"]:
                                tool_call_data = delta["tool_calls"][0]
                        except json.JSONDecodeError:
                            logger.debug(f"Invalid JSON chunk: {data_str}")

            if tool_call_data:
                try:
                    func = tool_call_data.get("function", {})
                    return "", {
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