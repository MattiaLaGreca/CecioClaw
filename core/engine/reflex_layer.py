"""Reflex Layer (System 1) powered by Laya.

Provides ultra-fast non-autoregressive tool recommendations (~35ms)
before LLM generation, preserving the System Prompt byte-for-byte to maintain
100% KV cache hits.
"""

import asyncio
import logging
from typing import Dict, Any, List, Optional, Tuple
from core.config import get_store

logger = logging.getLogger("cecioclaw.reflex")

# Dynamic caches for tool reflex criteria and parameter questions
_DYNAMIC_TOOL_CRITERIA_CACHE: Dict[str, str] = {}
_DYNAMIC_TOOL_QUESTIONS_CACHE: Dict[str, Dict[str, Any]] = {}


def _resolve_tool_reflex_metadata(tool_name: str) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
    """Dynamically resolve reflex criteria and parameter questions from loaded tools or tool plugins."""
    if not tool_name:
        return None, None
    name_clean = str(tool_name).strip().lower()
    if name_clean in _DYNAMIC_TOOL_CRITERIA_CACHE or name_clean in _DYNAMIC_TOOL_QUESTIONS_CACHE:
        return _DYNAMIC_TOOL_CRITERIA_CACHE.get(name_clean), _DYNAMIC_TOOL_QUESTIONS_CACHE.get(name_clean)

    # 1. Search in sys.modules
    import sys
    for mod_name, mod in list(sys.modules.items()):
        if mod and (mod_name.startswith("core.system_tools.") or mod_name.startswith("tools.")):
            for attr_name in dir(mod):
                attr = getattr(mod, attr_name, None)
                if isinstance(attr, type) and hasattr(attr, "execute"):
                    t_name = getattr(attr, "name", "") or attr.__name__.lower().replace("tool", "")
                    aliases = getattr(attr, "aliases", []) or []
                    alias = getattr(attr, "alias", None)
                    all_names = {t_name.lower()}
                    if alias:
                        all_names.add(str(alias).lower())
                    for a in aliases:
                        all_names.add(str(a).lower())
                    if name_clean in all_names:
                        try:
                            inst = attr()
                            crit = inst.get_reflex_criteria() if hasattr(inst, "get_reflex_criteria") else None
                            q = inst.get_reflex_parameter_questions() if hasattr(inst, "get_reflex_parameter_questions") else None
                        except Exception:
                            crit = getattr(attr, "reflex_criteria", None) or getattr(attr, "description", None)
                            q = getattr(attr, "reflex_parameter_questions", None)
                        if crit or q:
                            for n in all_names:
                                if crit:
                                    _DYNAMIC_TOOL_CRITERIA_CACHE[n] = crit
                                if q:
                                    _DYNAMIC_TOOL_QUESTIONS_CACHE[n] = q
                            return _DYNAMIC_TOOL_CRITERIA_CACHE.get(name_clean), _DYNAMIC_TOOL_QUESTIONS_CACHE.get(name_clean)

    # 2. Dynamic import fallback
    for prefix in ("tools", "core.system_tools"):
        mod_path = f"{prefix}.{name_clean}.tool"
        try:
            import importlib
            mod = importlib.import_module(mod_path)
            for attr_name in dir(mod):
                attr = getattr(mod, attr_name, None)
                if isinstance(attr, type) and hasattr(attr, "execute"):
                    t_name = getattr(attr, "name", "") or attr.__name__.lower().replace("tool", "")
                    aliases = getattr(attr, "aliases", []) or []
                    alias = getattr(attr, "alias", None)
                    all_names = {t_name.lower()}
                    if alias:
                        all_names.add(str(alias).lower())
                    for a in aliases:
                        all_names.add(str(a).lower())
                    try:
                        inst = attr()
                        crit = inst.get_reflex_criteria() if hasattr(inst, "get_reflex_criteria") else None
                        q = inst.get_reflex_parameter_questions() if hasattr(inst, "get_reflex_parameter_questions") else None
                    except Exception:
                        crit = getattr(attr, "reflex_criteria", None) or getattr(attr, "description", None)
                        q = getattr(attr, "reflex_parameter_questions", None)
                    if crit or q:
                        for n in all_names:
                            if crit:
                                _DYNAMIC_TOOL_CRITERIA_CACHE[n] = crit
                            if q:
                                _DYNAMIC_TOOL_QUESTIONS_CACHE[n] = q
                        return _DYNAMIC_TOOL_CRITERIA_CACHE.get(name_clean), _DYNAMIC_TOOL_QUESTIONS_CACHE.get(name_clean)
        except Exception:
            pass

    # 3. Scan tool directories
    from pathlib import Path
    try:
        from core.common.paths import Paths
        root_dir = Paths.root
    except Exception:
        root_dir = Path(__file__).resolve().parent.parent.parent

    for search_dir in (root_dir / "tools", root_dir / "core" / "system_tools"):
        if not search_dir.exists():
            continue
        for tool_file in search_dir.glob("*/tool.py"):
            folder_name = tool_file.parent.name
            rel_mod = f"{'core.system_tools' if 'system_tools' in tool_file.parts else 'tools'}.{folder_name}.tool"
            try:
                import importlib
                mod = importlib.import_module(rel_mod)
                for attr_name in dir(mod):
                    attr = getattr(mod, attr_name, None)
                    if isinstance(attr, type) and hasattr(attr, "execute"):
                        t_name = getattr(attr, "name", "") or attr.__name__.lower().replace("tool", "")
                        aliases = getattr(attr, "aliases", []) or []
                        alias = getattr(attr, "alias", None)
                        all_names = {t_name.lower()}
                        if alias:
                            all_names.add(str(alias).lower())
                        for a in aliases:
                            all_names.add(str(a).lower())
                        if name_clean in all_names:
                            try:
                                inst = attr()
                                crit = inst.get_reflex_criteria() if hasattr(inst, "get_reflex_criteria") else None
                                q = inst.get_reflex_parameter_questions() if hasattr(inst, "get_reflex_parameter_questions") else None
                            except Exception:
                                crit = getattr(attr, "reflex_criteria", None) or getattr(attr, "description", None)
                                q = getattr(attr, "reflex_parameter_questions", None)
                            if crit or q:
                                for n in all_names:
                                    if crit:
                                        _DYNAMIC_TOOL_CRITERIA_CACHE[n] = crit
                                    if q:
                                        _DYNAMIC_TOOL_QUESTIONS_CACHE[n] = q
                                return _DYNAMIC_TOOL_CRITERIA_CACHE.get(name_clean), _DYNAMIC_TOOL_QUESTIONS_CACHE.get(name_clean)
            except Exception:
                pass

    return None, None


class _StandardToolCriteriaDict(dict):
    """Dictionary mapping tool names to semantic criteria with dynamic plugin resolution."""

    def __getitem__(self, key: str) -> Any:
        if super().__contains__(key):
            return super().__getitem__(key)
        crit, _ = _resolve_tool_reflex_metadata(str(key))
        if crit:
            return crit
        return super().__getitem__(key)

    def __contains__(self, key: object) -> bool:
        if super().__contains__(key):
            return True
        if isinstance(key, str):
            crit, _ = _resolve_tool_reflex_metadata(key)
            if crit:
                return True
        return False

    def get(self, key: str, default: Any = None) -> Any:
        try:
            return self[key]
        except KeyError:
            return default


# Dynamically populated from registered BaseTool subclasses
STANDARD_TOOL_CRITERIA: Dict[str, str] = _StandardToolCriteriaDict({})


class _ToolParameterQuestionsDict(dict):
    """Dictionary mapping tool names to parameter specs, with flat question key lookup fallback and dynamic plugin resolution."""

    def __getitem__(self, key: str) -> Any:
        if super().__contains__(key):
            return super().__getitem__(key)
        for tool, params in self.items():
            for param, spec in params.items():
                if f"{tool}_{param}" == key:
                    return spec
        if isinstance(key, str):
            _, q = _resolve_tool_reflex_metadata(key)
            if q:
                return q
            if "_" in key:
                parts = key.split("_")
                for i in range(1, len(parts)):
                    t_name = "_".join(parts[:i])
                    p_name = "_".join(parts[i:])
                    _, q_candidate = _resolve_tool_reflex_metadata(t_name)
                    if q_candidate and p_name in q_candidate:
                        return q_candidate[p_name]
        return super().__getitem__(key)

    def __contains__(self, key: object) -> bool:
        if super().__contains__(key):
            return True
        if isinstance(key, str):
            for tool, params in self.items():
                for param in params:
                    if f"{tool}_{param}" == key:
                        return True
            _, q = _resolve_tool_reflex_metadata(key)
            if q:
                return True
            if "_" in key:
                parts = key.split("_")
                for i in range(1, len(parts)):
                    t_name = "_".join(parts[:i])
                    p_name = "_".join(parts[i:])
                    _, q_candidate = _resolve_tool_reflex_metadata(t_name)
                    if q_candidate and p_name in q_candidate:
                        return True
        return False

    def get(self, key: str, default: Any = None) -> Any:
        try:
            return self[key]
        except KeyError:
            return default


# Dynamically populated from registered BaseTool subclasses
TOOL_PARAMETER_QUESTIONS: Dict[str, Dict[str, Dict[str, Any]]] = _ToolParameterQuestionsDict({})


class ReflexLayer:
    """System 1 Reflex Classifier using Laya multilingual encoder."""

    _instance: Optional["ReflexLayer"] = None

    @classmethod
    def get_instance(cls, config: Optional[Dict[str, Any]] = None) -> "ReflexLayer":
        """Get or create singleton instance of ReflexLayer."""
        if cls._instance is None:
            cls._instance = ReflexLayer(config)
        return cls._instance

    @classmethod
    def register_tool_metadata(
        cls,
        name: str,
        criteria: Optional[str] = None,
        questions: Optional[Dict[str, Any]] = None,
    ) -> None:
        """Register reflex metadata for a tool dynamically."""
        if not name:
            return
        n = str(name).strip().lower()
        if criteria:
            _DYNAMIC_TOOL_CRITERIA_CACHE[n] = str(criteria).strip()
        if questions:
            _DYNAMIC_TOOL_QUESTIONS_CACHE[n] = questions

    def __init__(self, config: Optional[Dict[str, Any]] = None) -> None:
        """Initialize the ReflexLayer with optional config overrides.

        Args:
            config: Optional configuration dictionary. If None, reads from ConfigStore.
        """
        self._cfg_store = get_store()
        self._custom_config = config
        self._agent: Optional[Any] = None
        self._load_lock = asyncio.Lock()
        self._load_failed = False

        self._refresh_settings()

    async def warmup(self) -> bool:
        """Pre-load the Laya model asynchronously during system startup and warm up JIT kernels.

        Returns:
            bool: True if model is loaded and ready, False otherwise.
        """
        if not self.is_enabled():
            return False
        async with self._load_lock:
            if self._agent is None:
                ready = await asyncio.to_thread(self._ensure_model_sync)
                if not ready:
                    return False
            # Warm up GPU/PyTorch kernel compilation with a fast dummy predict
            def _jit_warmup():
                try:
                    self._agent.predict(
                        "warmup",
                        {"ping": {"type": "choice", "instructions": "ping", "criteria": {"ping": "pong"}}}
                    )
                except Exception as e:
                    logger.debug("Laya JIT warmup non-fatal exception: %s", e)
            await asyncio.to_thread(_jit_warmup)
            return True

    def _refresh_settings(self) -> None:
        """Refresh configuration settings from store or custom dictionary."""
        cfg = self._custom_config
        if not cfg:
            try:
                cfg = self._cfg_store.get_dict("reflex")
            except Exception:
                cfg = {}
        cfg = cfg or {}
        self.enabled: bool = bool(cfg.get("enabled", True))
        self.model_id: str = str(cfg.get("model", "convaiinnovations/laya"))
        self.subfolder: str = str(cfg.get("subfolder", "multilingual"))
        self.threshold: float = float(cfg.get("threshold", 0.50))
        self.top_k: int = max(1, min(5, int(cfg.get("top_k", 3))))


    def is_enabled(self) -> bool:
        """Check if reflex suggestions are enabled and available.

        Returns:
            bool: True if enabled and not permanently failed.
        """
        return self.enabled and not self._load_failed

    def _ensure_model_sync(self) -> bool:
        """Ensure the Laya model is loaded synchronously.

        Returns:
            bool: True if model is loaded and ready, False otherwise.
        """
        if not self.is_enabled():
            return False
        if self._agent is not None:
            return True

        try:
            import laya  # type: ignore
            logger.info("Initializing Laya Reflex Model (%s, subfolder=%s)...", self.model_id, self.subfolder)
            self._agent = laya.load(self.model_id, subfolder=self.subfolder)
            logger.info("Laya Reflex Model successfully loaded.")
            return True
        except ImportError:
            logger.warning("[ReflexLayer] 'laya' package is not installed. Disabling reflex layer.")
            self._load_failed = True
            return False
        except Exception as e:
            logger.warning("[ReflexLayer] Failed to load Laya model (%s): %s. Disabling reflex layer.", self.model_id, e)
            self._load_failed = True
            return False

    @staticmethod
    def _get_agent_profile(agent_name: str) -> str:
        """Extract a 1-line semantic role summary for the agent to anchor Laya's decisions."""
        if not agent_name:
            return ""
        try:
            from core.common import Paths
            ident_path = Paths.root / "agents" / agent_name / "identity.md"
            if ident_path.exists():
                text = ident_path.read_text(encoding="utf-8")
                for line in text.splitlines():
                    clean = line.strip().lstrip("-*#").strip()
                    if clean and len(clean) > 15:
                        return clean[:120]
        except Exception:
            pass
        return f"Assistente AI {agent_name}"

    @staticmethod
    def _is_trivial_greeting(text: str) -> bool:
        """Check if a text is merely a trivial greeting/pleasantry, not an actionable goal."""
        import re
        clean = re.sub(r"[^\w\s]", "", text.strip().lower())
        if not clean or len(clean) > 35:
            return False
        greeting_phrases = {
            "ciao", "salve", "buongiorno", "buonasera", "buondi", "buondì", "ehi", "hey",
            "hello", "hi", "ola", "grazie", "grazie mille", "arrivederci", "addio",
            "come va", "come stai", "ciao come va", "ciao come stai", "ok", "va bene", "perfetto"
        }
        if clean in greeting_phrases:
            return True
        words = clean.split()
        single_tokens = {"ciao", "salve", "buongiorno", "buonasera", "ehi", "hey", "hello", "hi", "grazie"}
        return len(words) <= 3 and all(w in single_tokens for w in words)

    def build_state(
        self,
        current_input: str,
        context_window: Optional[List[Dict[str, Any]]] = None,
        agent_name: str = "",
        max_chars: int = 3500,
    ) -> str:
        """Build rich semantic context state for Laya.

        Preserves the agent identity, role, recent user/assistant turns, and tool outputs
        to provide deep contextual understanding without sacrificing sub-50ms latency.

        Args:
            current_input: The current user message text.
            context_window: Current session context window messages.
            agent_name: Name of the active agent.
            max_chars: Maximum characters allowed for state.

        Returns:
            Rich state string formatted for Laya inference.
        """
        import re
        current_clean = current_input.strip()
        # Clean potential timestamp [HH:MM] from input
        if current_clean.startswith("[") and "]" in current_clean[:10]:
            current_clean = current_clean.split("]", 1)[1].strip()

        agent_profile = self._get_agent_profile(agent_name)
        parts = []
        if agent_name:
            if agent_profile:
                parts.append(f"agent: {agent_name} ({agent_profile})")
            else:
                parts.append(f"agent: {agent_name}")

        # Rich multi-turn context (last turns including user, assistant, and tool executions)
        if context_window:
            recent_exchanges = []
            for msg in reversed(context_window[-10:]):
                role = msg.get("role")
                raw_c = str(msg.get("content") or "").strip()
                if not raw_c or raw_c.startswith("[SYSTEM"):
                    continue

                # Strip timestamp if present
                if raw_c.startswith("[") and "]" in raw_c[:10]:
                    raw_c = raw_c.split("]", 1)[1].strip()

                if role == "user":
                    # Remove any injected reflex suggestion from past user turns
                    raw_c = re.sub(r"\[System Reflex:.*?\]", "", raw_c, flags=re.DOTALL).strip()
                    if raw_c and not self._is_trivial_greeting(raw_c):
                        snippet = raw_c[:300].replace("\n", " ")
                        recent_exchanges.append(f"user: {snippet}")
                elif role == "assistant":
                    # Strip <think>...</think> blocks
                    clean_asst = re.sub(r"<think>.*?</think>", "", raw_c, flags=re.DOTALL).strip()
                    if clean_asst:
                        snippet = clean_asst[:300].replace("\n", " ")
                        recent_exchanges.append(f"assistant: {snippet}")
                elif role == "tool":
                    tool_name = msg.get("name") or "tool"
                    snippet = raw_c[:250].replace("\n", " ")
                    recent_exchanges.append(f"tool ({tool_name}): {snippet}")

                if len(recent_exchanges) >= 6:
                    break

            if recent_exchanges:
                recent_exchanges.reverse()
                parts.append("context:\n" + "\n".join(recent_exchanges))

        parts.append(f"request: {current_clean}")
        state = "\n".join(parts)
        if len(state) > max_chars:
            state = state[-max_chars:]
        return state

    def build_questions(self, available_tools: Dict[str, str]) -> Dict[str, Any]:
        """Build Laya question payload using choice across candidate tools and discrete parameters.

        Args:
            available_tools: Mapping of tool_name -> description.

        Returns:
            Dictionary with questions definition for Laya.predict.
        """
        criteria: Dict[str, str] = {}
        for name, raw_desc in available_tools.items():
            desc = STANDARD_TOOL_CRITERIA.get(name) or (raw_desc.strip().split("\n")[0] if raw_desc else name)
            criteria[name] = desc[:250]

        questions: Dict[str, Any] = {
            "recommended_tool": {
                "type": "choice",
                "instructions": "Quale strumento o tool è più rilevante o potenzialmente utile per gestire la richiesta dell'utente nel contesto fornito?",
                "criteria": criteria,
            }
        }

        # Sub-questions for categorical parameters of candidate tools
        for tool_name in available_tools:
            tool_params = TOOL_PARAMETER_QUESTIONS.get(tool_name)
            if tool_params and isinstance(tool_params, dict):
                for param_name, param_spec in tool_params.items():
                    q_key = f"{tool_name}_{param_name}"
                    questions[q_key] = {
                        "type": param_spec["type"],
                        "instructions": param_spec.get(
                            "instructions",
                            f"Quale valore del parametro {param_name} per il tool {tool_name} è richiesto?",
                        ),
                        "criteria": dict(param_spec["criteria"]),
                    }

        return questions

    async def suggest_tools(
        self,
        current_input: str,
        available_tools: Dict[str, str],
        context_window: Optional[List[Dict[str, Any]]] = None,
        agent_name: str = "",
        top_k: Optional[int] = None,
    ) -> Tuple[List[Tuple[str, float]], Dict[str, Tuple[str, float]]]:
        """Evaluate current input and return ranked list of top candidate tools and estimated parameters.

        Runs inference asynchronously in a worker thread to keep the event loop non-blocking.

        Args:
            current_input: Current user query.
            available_tools: Mapping of candidate tool_name -> description.
            context_window: Current conversation history.
            agent_name: Name of the active agent.
            top_k: Optional override for number of top tools to return (default: self.top_k).

        Returns:
            Tuple containing:
                - List of (tool_name, confidence_score) tuples, sorted descending.
                - Dict of estimated parameters for the top-ranked tool: {param_name: (param_value, confidence)}.
        """
        if not self.is_enabled() or not available_tools:
            return [], {}

        # Ensure model is ready (thread-safe async wrapper)
        async with self._load_lock:
            if self._agent is None:
                ready = await asyncio.to_thread(self._ensure_model_sync)
                if not ready:
                    return [], {}

        k = top_k if top_k is not None else self.top_k
        state = self.build_state(current_input, context_window, agent_name=agent_name)
        questions = self.build_questions(available_tools)

        logger.info(
            "[ReflexLayer] 🧠 Valutazione System 1 (Laya) | Agente: '%s' | Input: %r | Candidate tools (%d): %s",
            agent_name,
            current_input[:80],
            len(available_tools),
            list(available_tools.keys()),
        )
        logger.info("[ReflexLayer] 📥 Contesto inviato a Laya (%d caratteri):\n%s", len(state), state)

        def _infer() -> Tuple[List[Tuple[str, float]], Dict[str, Tuple[str, float]]]:
            try:
                import time
                t0 = time.perf_counter()
                res = self._agent.predict(state, questions)
                elapsed_ms = (time.perf_counter() - t0) * 1000
                answers = res.get("answers", {})
                rec = answers.get("recommended_tool", {})
                choice = rec.get("choice")
                confidence = float(rec.get("answer_confidence") or rec.get("confidence", 0.0))
                probabilities = rec.get("probabilities", {})

                # Estrai tutti i tool candidati registrati e ordina per probabilità decrescente
                ranked: List[Tuple[str, float]] = []
                for t_name in available_tools:
                    p = float(probabilities.get(t_name, confidence if t_name == choice else 0.0))
                    ranked.append((t_name, p))
                ranked.sort(key=lambda x: x[1], reverse=True)

                # Seleziona sempre i primi k tool candidati (default top_k=3)
                top_candidates = ranked[:k]

                # Estrai i parametri stimati per il top tool (#1)
                estimated_params: Dict[str, Tuple[str, float]] = {}
                if top_candidates:
                    top_tool = top_candidates[0][0]
                    tool_params = TOOL_PARAMETER_QUESTIONS.get(top_tool)
                    if tool_params and isinstance(tool_params, dict):
                        for param_name, param_spec in tool_params.items():
                            q_key = f"{top_tool}_{param_name}"
                            sub_ans = answers.get(q_key, {})
                            sub_choice = sub_ans.get("choice")
                            if sub_choice is None:
                                sub_choice = sub_ans.get("answer")
                            sub_conf = float(sub_ans.get("answer_confidence") or sub_ans.get("confidence") or 0.0)

                            if sub_choice is None and "probabilities" in sub_ans and sub_ans["probabilities"]:
                                sub_probs = sub_ans["probabilities"]
                                best_val, best_p = max(sub_probs.items(), key=lambda x: x[1])
                                sub_choice = best_val
                                sub_conf = float(best_p)

                            if sub_choice is not None:
                                sub_choice_str = str(sub_choice).lower() if isinstance(sub_choice, bool) else str(sub_choice)
                                if sub_choice_str != "none" and sub_choice_str in param_spec["criteria"]:
                                    estimated_params[param_name] = (sub_choice_str, sub_conf)

                logger.info(
                    "[ReflexLayer] ⏱️ Inferenza Laya in %.1f ms | Scelta top: '%s' (%.1f%%) | 🎯 Top %d tool suggeriti: %s | Parametri: %s",
                    elapsed_ms,
                    choice,
                    confidence * 100,
                    len(top_candidates),
                    [f"{t} ({p*100:.2f}%)" for t, p in top_candidates],
                    estimated_params,
                )
                if probabilities:
                    logger.debug("[ReflexLayer] 📊 Distribuzione probabilità completa: %s", probabilities)

                return top_candidates, estimated_params
            except Exception as e:
                logger.error("[ReflexLayer] Errore inferenza Laya: %s", e)
                return [], {}

        return await asyncio.to_thread(_infer)

    @staticmethod
    def _format_pct(conf: float) -> str:
        pct = conf * 100.0
        if pct <= 0:
            return "0%"
        elif pct < 0.01:
            return "<0.01%"
        elif round(pct, 1).is_integer() and pct >= 1.0:
            return f"{int(round(pct))}%"
        elif pct >= 1.0 or round(pct, 1) == round(pct, 2):
            return f"{pct:.1f}%"
        else:
            return f"{pct:.2f}%"

    def format_suggestion_text(
        self,
        suggestions: List[Tuple[str, float]],
        estimated_params: Optional[Dict[str, Tuple[str, float]]] = None,
    ) -> str:
        """Format tool suggestions and estimated parameters as a prompt epilogue.

        Args:
            suggestions: List of (tool_name, confidence) tuples.
            estimated_params: Optional mapping of param_name -> (param_value, confidence).

        Returns:
            Clean suggestion string, or empty string if no suggestions.
        """
        if not suggestions:
            return ""

        formatted_items = []
        for tool_name, conf in suggestions:
            pct_str = self._format_pct(conf)
            formatted_items.append(f"`{tool_name}` ({pct_str})")

        tools_str = ", ".join(formatted_items)

        if estimated_params:
            top_tool = suggestions[0][0]
            param_items = [
                f"{p}='{v}' ({self._format_pct(c)})"
                for p, (v, c) in estimated_params.items()
            ]
            params_str = ", ".join(param_items)
            return (
                f"[System Reflex: possibili tool suggeriti: {tools_str}.\n"
                f" Parametri consigliati per {top_tool}: {params_str}.\n"
                f" Nota: indicazioni orientative basate sul contesto. "
                f"Non sei obbligato a chiamarli se la richiesta non necessita di tool o se preferisci adattare i parametri.]"
            )

        return (
            f"[System Reflex: possibili tool suggeriti: {tools_str}. "
            f"Nota: sono indicazioni di orientamento basate sul contesto. "
            f"Non sei obbligato a chiamarli se la richiesta non necessita di tool o se preferisci rispondere direttamente.]"
        )

    async def check_post_tool_relevance(self, tool_output: str, assistant_text: str) -> str:
        """Classify whether the assistant's post-tool response is useful or superfluous/obvious.

        Returns:
            "superfluo/ovvio" or "utile"
        """
        if not self.is_enabled():
            return "utile"

        async with self._load_lock:
            if self._agent is None:
                ready = await asyncio.to_thread(self._ensure_model_sync)
                if not ready:
                    return "utile"

        state = f"tool_output: {tool_output[:1200]}\nassistant_message: {assistant_text[:1000]}"
        questions = {
            "relevance": {
                "type": "choice",
                "instructions": (
                    "L'assistente ha scritto questo messaggio dopo aver eseguito un'azione di cui l'utente ha già visto il riscontro. "
                    "Il messaggio contiene un'osservazione utile, un avviso o una deduzione rilevante, oppure è una mera conferma ovvia di completamento o un convenevole superfluo?"
                ),
                "criteria": {
                    "superfluo/ovvio": "è una mera conferma ovvia di completamento, una ripetizione di quanto già mostrato o un convenevole superfluo (es. 'Ho fatto', 'Operazione completata con successo', 'Ecco fatto')",
                    "utile": "contiene un'osservazione utile, un'analisi approfondita, un avviso importante, un errore o una deduzione rilevante non immediatamente ovvia dal solo output",
                },
            }
        }

        def _infer() -> str:
            try:
                res = self._agent.predict(state, questions)
                answers = res.get("answers", {})
                rel = answers.get("relevance", {})
                choice = rel.get("choice")
                if choice == "superfluo/ovvio":
                    return "superfluo/ovvio"
                return "utile"
            except Exception as e:
                logger.debug("[ReflexLayer] Post-tool relevance check error: %s", e)
                return "utile"

        return await asyncio.to_thread(_infer)




