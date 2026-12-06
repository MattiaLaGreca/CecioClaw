"""Context management and prompt building."""

import time
import logging
from pathlib import Path
from typing import List, Dict, Any, Tuple, Optional
from core.common.file_io import safe_read_text

logger = logging.getLogger("cecioclaw.engine.context")


class ContextBuilder:
    """Handles building the system prompt and fetching context files."""
    
    def __init__(self, engine: Any) -> None:
        """Initialize ContextBuilder.

        Args:
            engine: The parent CecioEngine instance.
        """
        self._engine = engine
        self._file_cache: Dict[Path, Tuple[float, str]] = {}
        self._frozen_prompt: Optional[str] = None
        self._frozen_session_id: Optional[str] = None

    def invalidate_frozen_prompt(self) -> None:
        """Invalidate the cached frozen system prompt when agent or session changes."""
        self._frozen_prompt = None
        self._frozen_session_id = None

    async def _read_file_cached(self, file_path: Path) -> str:
        """Read a file using mtime-based in-memory cache to avoid repeated disk I/O."""
        file_path = Path(file_path)
        stat = file_path.stat()
        mtime = stat.st_mtime
        cached = self._file_cache.get(file_path)
        if cached is not None and cached[0] == mtime:
            return cached[1]
        content = await safe_read_text(file_path)
        self._file_cache[file_path] = (mtime, content)
        return content

    def get_agent_dir(self) -> Path:
        """Resolve current agent working directory based on config."""
        agent_config = getattr(self._engine, "agent_config", {}) or {}
        current_agent = getattr(self._engine, "current_agent", "default")
        raw_workdir = agent_config.get("working_dir") or agent_config.get("working_directory") or f"agents/{current_agent}"
        return Path(raw_workdir)

    async def build_system_prompt(self, memory_mgr: Any, force_refresh: bool = False) -> str:
        """Construct the system prompt dynamically based on config and directories.

        Once constructed for the session, the prompt remains frozen to guarantee 100% KV cache hits.

        Args:
            memory_mgr: MemoryManager instance providing access to agent memory files.
            force_refresh: Whether to ignore the frozen prompt and re-read from disk.

        Returns:
            Formatted full system prompt string.
        """
        session_id = getattr(self._engine, "session_id", None)
        if not force_refresh and self._frozen_prompt is not None:
            if isinstance(session_id, str):
                if self._frozen_session_id == session_id:
                    return self._frozen_prompt
            else:
                return self._frozen_prompt

        agent_config = getattr(self._engine, "agent_config", {}) or {}
        current_agent = getattr(self._engine, "current_agent", "default")
        agent_dir = self.get_agent_dir()
        
        load_optional_context = agent_config.get("load_optional_context", [])
        if isinstance(load_optional_context, str):
            load_optional_context = [load_optional_context]
        elif not load_optional_context:
            load_optional_context = []
            
        shared_dirs = agent_config.get("shared_dirs") or agent_config.get("shared_directories") or []
        if isinstance(shared_dirs, str):
            shared_dirs = [shared_dirs]

        try:
            parts: List[str] = []

            # 1. Temporal grounding (Current Date at the very top)
            days_it = ["Lunedì", "Martedì", "Mercoledì", "Giovedì", "Venerdì", "Sabato", "Domenica"]
            day_name = days_it[time.localtime().tm_wday]
            current_date = f"{time.strftime('%Y-%m-%d')} ({day_name})"
            parts.append(f"### Current Date\n{current_date}")

            # 2. Agent identity & role files (Who am I?)
            for filename in ("identity.md", "agent.md"):
                file_path = agent_dir / filename
                if file_path.exists():
                    try:
                        content = await self._read_file_cached(file_path)
                        parts.append(f"### {filename}\n{content}")
                    except Exception as e:
                        logger.warning(f"Failed to read {filename}: {e}")

            # 3. User profile (Who is the user?)
            user_file = Path("main_workspace/_context/minimal/user.md")
            if user_file.exists() and user_file.is_file():
                try:
                    content = await self._read_file_cached(user_file)
                    parts.append(f"### main_workspace/_context/minimal/user.md\n{content}")
                except Exception as e:
                    logger.warning(f"Failed to read user.md: {e}")

            # 4. Instructions & Behavioral Rules (How do I work?)
            instr_file = agent_dir / "instructions.md"
            if instr_file.exists():
                try:
                    content = await self._read_file_cached(instr_file)
                    parts.append(f"### instructions.md\n{content}")
                except Exception as e:
                    logger.warning(f"Failed to read instructions.md: {e}")

            # 4b. Direttiva Terminazione e <no_output> (Zero-Token ReAct)
            no_output_directive = (
                "### Direttiva Terminazione e <no_output>\n"
                "Se hai completato l'azione richiesta dall'utente tramite i tool e l'output dei tool "
                "è esaustivo (o l'operazione non richiede ulteriore testo conversazionale per l'utente), "
                "rispondi tassativamente ed esclusivamente con il tag `<no_output>`.\n"
                "Non aggiungere convenevoli, saluti o conferme ridondanti se l'azione è già completata."
            )
            parts.append(no_output_directive)

            # 5. Environment & Shared Context
            # 5a. Minimal context files (e.g. blackboard.md, excluding user.md already loaded above)
            minimal_dir = Path("main_workspace/_context/minimal")
            if minimal_dir.exists():
                for file_path in sorted(minimal_dir.iterdir()):
                    if file_path.name == "user.md":
                        continue
                    if file_path.is_file() and file_path.suffix.lower() in (".md", ".txt"):
                        try:
                            content = await self._read_file_cached(file_path)
                            parts.append(f"### main_workspace/_context/minimal/{file_path.name}\n{content}")
                        except Exception as e:
                            logger.warning(f"Failed to read {file_path.name}: {e}")

            # 5b. Optional context
            optional_dir = Path("main_workspace/_context/optional")
            if optional_dir.exists():
                for filename in load_optional_context:
                    if not filename:
                        continue
                    file_path = optional_dir / filename
                    if file_path.exists() and file_path.is_file():
                        try:
                            content = await self._read_file_cached(file_path)
                            parts.append(f"### main_workspace/_context/optional/{file_path.name}\n{content}")
                        except Exception as e:
                            logger.warning(f"Failed to read {filename}: {e}")

            # 5c. Perimetro Filesystem Esplicito e Dichiarativo (FIX-33)
            # Standardized declarative section for ALL agents listing working_dir, shared_dirs, scoped_files
            raw_workdir = agent_config.get("working_dir") or agent_config.get("working_directory") or f"agents/{current_agent}"
            scoped_files = agent_config.get("scoped_files", [])
            if isinstance(scoped_files, str):
                scoped_files = [scoped_files]
            elif not isinstance(scoped_files, list):
                scoped_files = []

            fs_lines: List[str] = [
                "### Cartelle di Lavoro Condivise (shared_dirs)",
                f"- **working_dir:** `{raw_workdir}`",
            ]
            if shared_dirs:
                fs_lines.append("- **shared_dirs:**")
                for sd in shared_dirs:
                    fs_lines.append(f"- `{sd}`")
            else:
                fs_lines.append("- **shared_dirs:** *(nessuna)*")

            if scoped_files:
                fs_lines.append("- **scoped_files:**")
                for sf in scoped_files:
                    fs_lines.append(f"- `{sf}`")

            parts.append("\n".join(fs_lines))

            # 6. Long-term Memory (Knowledge base & lessons learned - placed at the end before conversation)
            # Automatic exclusion for ephemeral agents (FIX-48)
            is_ephemeral = agent_config.get("ephemeral", False)
            if isinstance(is_ephemeral, str):
                is_ephemeral = is_ephemeral.lower() in ("true", "1", "yes", "on")
            else:
                is_ephemeral = bool(is_ephemeral)

            if not is_ephemeral:
                try:
                    memory_content = memory_mgr.read_agent_file(current_agent, "memory.md")
                    parts.append(f"\n### memory.md\n{memory_content}")
                except Exception as e:
                    logger.debug(f"No memory file for {current_agent}: {e}")

                try:
                    rolling_summaries = (
                        memory_mgr.get_rolling_summaries(current_agent)
                        if hasattr(memory_mgr, "get_rolling_summaries")
                        else memory_mgr.get_closed_sessions(current_agent)
                    )
                    if rolling_summaries:
                        formatted_summaries = []
                        for s in rolling_summaries:
                            cnt = s.get("content") or s.get("summary") or ""
                            sid = s.get("session_id", "")
                            if not cnt.startswith("### Session") and not cnt.startswith(f"### {sid}"):
                                formatted_summaries.append(f"### Session {sid}\n{cnt}")
                            else:
                                formatted_summaries.append(cnt)
                        if formatted_summaries:
                            parts.append("\n### Recent Session Summaries\n" + "\n\n".join(formatted_summaries))
                except Exception as e:
                    logger.debug(f"No rolling summaries for {current_agent}: {e}")

            prompt = "\n\n".join(parts)
            if not prompt:
                prompt = f"You are {current_agent}. Be helpful."

            # FIX-49: Guardrail check warning on system prompt token length (>20,000 tokens)
            token_count = len(prompt) // 4
            estimator = getattr(self._engine, "token_estimator", None)
            if estimator and hasattr(estimator, "estimate_text"):
                try:
                    raw_est = estimator.estimate_text(prompt)
                    if isinstance(raw_est, (int, float)):
                        token_count = int(raw_est)
                except Exception:
                    token_count = len(prompt) // 4

            if token_count > 20000:
                logger.warning(
                    "System prompt exceeds defensive limit of 20,000 tokens (%d tokens). Defensively truncating.",
                    token_count,
                )
                max_chars = 80000
                prompt = prompt[:max_chars] + "\n\n[WARNING: System prompt truncated - exceeded 20,000 tokens limit]"

            if isinstance(session_id, str):
                self._frozen_session_id = session_id
                self._frozen_prompt = prompt
            logger.debug(f"System prompt built and frozen ({len(prompt)} chars, ~{token_count} tokens)")
            return prompt
        except Exception as e:
            logger.error(f"Failed to build system prompt: {e}")
            fallback = f"You are {current_agent}. Be helpful."
            self._frozen_prompt = fallback
            return fallback
