"""Context management and prompt building."""

import time
import logging
from pathlib import Path
from typing import List, Dict, Any, Tuple
from core.common.async_io import safe_read_text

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

    async def build_system_prompt(self, memory_mgr: Any) -> str:
        """Construct the system prompt dynamically based on config and directories.

        Args:
            memory_mgr: MemoryManager instance providing access to agent memory files.

        Returns:
            Formatted full system prompt string.
        """
        agent_config = self._engine.agent_config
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

            # 1. Date (Static for 24h to enable KV cache prefix hits)
            days_it = ["Lunedì", "Martedì", "Mercoledì", "Giovedì", "Venerdì", "Sabato", "Domenica"]
            day_name = days_it[time.localtime().tm_wday]
            current_date = f"{time.strftime('%Y-%m-%d')} ({day_name})"
            parts.append(f"### Current Date\n{current_date}")

            # 2. Minimal context
            minimal_dir = Path("main_workspace/_context/minimal")
            if minimal_dir.exists():
                for file_path in sorted(minimal_dir.iterdir()):
                    if file_path.is_file() and file_path.suffix.lower() in (".md", ".txt"):
                        try:
                            content = await self._read_file_cached(file_path)
                            parts.append(f"### main_workspace/_context/minimal/{file_path.name}\n{content}")
                        except Exception as e:
                            logger.warning(f"Failed to read {file_path.name}: {e}")
                            
            # 3. Optional context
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

            # 4. Agent identity files
            for filename in ("identity.md", "agent.md", "instructions.md"):
                file_path = agent_dir / filename
                if file_path.exists():
                    try:
                        content = await self._read_file_cached(file_path)
                        parts.append(f"### {filename}\n{content}")
                    except Exception as e:
                        logger.warning(f"Failed to read {filename}: {e}")
                        
            # 5. Shared directories
            for sd in shared_dirs:
                sd_path = Path(sd)
                if sd_path.exists() and sd_path.is_dir():
                    for file_path in sorted(sd_path.iterdir()):
                        if file_path.is_file() and file_path.suffix.lower() in (".md", ".txt"):
                            try:
                                content = await self._read_file_cached(file_path)
                                parts.append(f"### {sd}/{file_path.name}\n{content}")
                            except Exception as e:
                                logger.warning(f"Failed to read {file_path}: {e}")

            # 6. Memory
            try:
                memory_content = memory_mgr.read_agent_file(current_agent, "memory.md")
                parts.append(f"\n### memory.md\n{memory_content}")
            except Exception as e:
                logger.debug(f"No memory file for {current_agent}: {e}")

            prompt = "\n\n".join(parts)
            logger.debug(f"System prompt built ({len(prompt)} chars)")
            return prompt if prompt else f"You are {current_agent}. Be helpful."
        except Exception as e:
            logger.error(f"Failed to build system prompt: {e}")
            return f"You are {current_agent}. Be helpful."
