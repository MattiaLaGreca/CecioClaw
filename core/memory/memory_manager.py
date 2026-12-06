"""Agent and user memory management with persistence and validation."""

import asyncio
import json
import shutil
import re
from pathlib import Path
from datetime import datetime
from typing import Tuple, Optional, List, Dict, Any
from logging import getLogger

from core.common import MemoryStoreError, ValidationError
from core.common import Paths
from core.config import ConfigStore, get_store

logger = getLogger("cecioclaw.memory")

# Memory file structure constants
MEMORY_TEMPLATE = """# Memoria Agenti

## Generale

## Lezioni Apprese
"""

MEMORY_SECTIONS = {"Generale", "Lezioni Apprese", "Sessioni Chiuse (non promosse a memoria principale)"}


class MemoryManager:
    """Manage agent memory and system files with atomic operations."""
    
    ALLOWED_SYSTEM_FILES = {"agent.md", "identity.md", "instructions.md"}
    
    def __init__(self, config: Optional[ConfigStore] = None):
        """
        Initialize memory manager.
        
        Args:
            config: ConfigStore instance
            
        Raises:
            MemoryStoreError: If agent directory doesn't exist
        """
        self.config = config or get_store()
        self._agent_locks: Dict[str, asyncio.Lock] = {}
        logger.info("Memory manager initialized")

    def get_agent_lock(self, agent_name: str) -> asyncio.Lock:
        """Get or create an asyncio.Lock for the specified agent to serialize memory writes.

        Args:
            agent_name: Name of the agent.

        Returns:
            An asyncio.Lock dedicated to the specified agent.
        """
        if agent_name not in self._agent_locks:
            self._agent_locks[agent_name] = asyncio.Lock()
        return self._agent_locks[agent_name]

    def _agent_path(self, agent_name: str) -> Path:
        agent_config = self.config.get_dict(f"agents.{agent_name}") or {}
        raw_workdir = agent_config.get("working_dir") or agent_config.get("working_directory") or f"agents/{agent_name}"
        agent_path = Paths.resolve(raw_workdir)
        if not agent_path.exists():
            raise MemoryStoreError(f"Agent directory not found: {agent_path}")
        return agent_path

    async def append_to_memory_async(self, agent_name: str, content: str, section: str = "Generale") -> None:
        """Append content to agent memory file asynchronously, serialized by agent lock."""
        async with self.get_agent_lock(agent_name):
            await asyncio.to_thread(self.append_to_memory, agent_name, content, section)
    
    def append_to_memory(self, agent_name: str, content: str, section: str = "Generale") -> None:
        """
        Append content to agent memory file atomically.
        
        Args:
            agent_name: Name of agent
            content: Content to append
            section: Memory section (default: "Generale")
            
        Raises:
            MemoryStoreError: If operation fails
            ValidationError: If section invalid
        """
        if not content or not content.strip():
            raise ValidationError("Cannot append empty content to memory")
        
        if section not in MEMORY_SECTIONS:
            raise ValidationError(f"Invalid section '{section}'. Valid: {MEMORY_SECTIONS}")
        
        agent_path = self._agent_path(agent_name)
        mem_path = agent_path / "memory.md"
        
        # Ensure agent directory exists
        if not agent_path.exists():
            raise MemoryStoreError(f"Agent directory not found: {agent_path}")
        
        try:
            # Initialize memory file if doesn't exist
            if not mem_path.exists():
                mem_path.write_text(MEMORY_TEMPLATE, encoding="utf-8")
                logger.info(f"Created memory file for agent: {agent_name}")
            
            # Read current content
            current = mem_path.read_text(encoding="utf-8")
            
            # Find insertion point for section
            section_pattern = rf"^## {re.escape(section)}\s*$"
            match = re.search(section_pattern, current, re.MULTILINE)
            
            if not match:
                raise MemoryStoreError(f"Memory section '{section}' not found in {agent_name}")
            
            # Insert content after section header
            insert_pos = match.end()
            next_section = re.search(r"^##\s+", current[insert_pos:], re.MULTILINE)
            
            if next_section:
                insert_pos += next_section.start()
            else:
                insert_pos = len(current)
            
            # Atomic write
            timestamp = datetime.now().isoformat()
            entry = f"\n\n### {timestamp}\n{content}"
            new_content = current[:insert_pos] + entry + current[insert_pos:]
            
            mem_path.write_text(new_content, encoding="utf-8")
            logger.debug(f"Appended to memory for agent '{agent_name}' in section '{section}'")
            
        except MemoryStoreError:
            raise
        except ValidationError:
            raise
        except Exception as e:
            raise MemoryStoreError(f"Failed to append to memory for '{agent_name}': {e}")
    
    def safe_edit_system_file(
        self,
        agent_name: str,
        filename: str,
        new_content: str
    ) -> Tuple[bool, str]:
        """
        Safely edit system files with automatic backup and rollback.
        
        Args:
            agent_name: Name of agent
            filename: File to edit (must be in ALLOWED_SYSTEM_FILES)
            new_content: New file content
            
        Returns:
            Tuple of (success: bool, message: str)
        """
        # Validate filename
        if filename not in self.ALLOWED_SYSTEM_FILES:
            return False, f"File '{filename}' not editable. Allowed: {self.ALLOWED_SYSTEM_FILES}"
        
        agent_path = self._agent_path(agent_name)
        path = agent_path / filename
        
        # Validate existence
        if not path.exists():
            return False, f"File not found: {path}"
        
        try:
            # Create backup
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            bak_path = path.with_stem(f"{path.stem}.bak.{timestamp}")
            shutil.copy2(path, bak_path)
            logger.info(f"Created backup: {bak_path.name}")
            
            # Write new content
            path.write_text(new_content, encoding="utf-8")
            logger.info(f"Updated file: {path.relative_to(agent_path)}")
            
            return True, f"File modified. Backup: {bak_path.name}"
            
        except Exception as e:
            # Attempt rollback
            try:
                if bak_path.exists():
                    shutil.copy2(bak_path, path)
                    logger.warning(f"Rolled back {filename} from backup")
            except Exception as rollback_error:
                logger.error(f"Rollback failed: {rollback_error}")
            
            return False, f"Edit failed: {e}"
    
    def read_agent_file(self, agent_name: str, filename: str) -> str:
        """
        Read agent system file content.
        
        Args:
            agent_name: Name of agent
            filename: File to read
            
        Returns:
            File content
            
        Raises:
            MemoryStoreError: If file not found or read fails
        """
        path = self._agent_path(agent_name) / filename
        
        if not path.exists():
            raise MemoryStoreError(f"Agent file not found: {path}")
        
        try:
            return path.read_text(encoding="utf-8")
        except Exception as e:
            raise MemoryStoreError(f"Failed to read {path}: {e}")

    def _rolling_buffer_path(self, agent_name: str) -> Path:
        """Return the path to the dedicated rolling summaries JSON file."""
        sess_dir = Paths.resolve(f"sessions/{agent_name}")
        sess_dir.mkdir(parents=True, exist_ok=True)
        return sess_dir / "rolling_summaries.json"

    def bonify_memory_file(self, agent_name: str) -> bool:
        """Strip '## Sessioni Chiuse' from memory.md, preserving Generale and Lezioni Apprese.

        Returns True if memory.md was modified.
        """
        try:
            agent_path = self._agent_path(agent_name)
            mem_path = agent_path / "memory.md"
            if not mem_path.exists():
                return False
            content = mem_path.read_text(encoding="utf-8")
            section_title = "Sessioni Chiuse (non promosse a memoria principale)"
            section_pattern = rf"\n*## {re.escape(section_title)}\s*([\s\S]*?)(?=\n## |\Z)"
            match = re.search(section_pattern, content)
            if match:
                body = match.group(1).strip()
                if body:
                    buf_path = self._rolling_buffer_path(agent_name)
                    if not buf_path.exists() or buf_path.stat().st_size <= 2:
                        raw_parts = re.split(r"(?=^###\s+)", body, flags=re.MULTILINE)
                        migrated = []
                        for part in raw_parts:
                            part_str = part.strip()
                            if not part_str:
                                continue
                            first_line = part_str.split("\n", 1)[0]
                            m_id = re.search(r"###\s+(?:Session\s+)?([^\s\n]+)", first_line)
                            sid = m_id.group(1) if m_id else "unknown"
                            migrated.append({
                                "session_id": sid,
                                "summary": part_str,
                                "content": part_str,
                                "timestamp": datetime.now().isoformat(),
                            })
                        if migrated:
                            buf_path.write_text(json.dumps(migrated, ensure_ascii=False, indent=2), encoding="utf-8")
                cleaned = re.sub(section_pattern, "", content).rstrip() + "\n"
                mem_path.write_text(cleaned, encoding="utf-8")
                logger.info("Bonified memory.md for agent '%s': stripped '## Sessioni Chiuse'", agent_name)
                return True
            return False
        except Exception as e:
            logger.warning("Could not bonify memory file for %s: %s", agent_name, e)
            return False

    def get_rolling_summaries(self, agent_name: str) -> List[Dict[str, Any]]:
        """Return list of closed session summaries currently in the dedicated rolling buffer."""
        buf_path = self._rolling_buffer_path(agent_name)
        if buf_path.exists():
            try:
                raw_text = buf_path.read_text(encoding="utf-8").strip()
                if raw_text:
                    data = json.loads(raw_text)
                    if isinstance(data, list) and data:
                        res: List[Dict[str, Any]] = []
                        for item in data:
                            if isinstance(item, dict):
                                sid = str(item.get("session_id", "unknown"))
                                cnt = item.get("content") or item.get("summary") or ""
                                if not cnt.startswith("### Session") and not cnt.startswith(f"### {sid}"):
                                    formatted_content = f"### Session {sid}\n{cnt}"
                                else:
                                    formatted_content = cnt
                                res.append({
                                    "session_id": sid,
                                    "summary": item.get("summary") or cnt,
                                    "content": formatted_content,
                                    "timestamp": item.get("timestamp", ""),
                                })
                        return res
            except Exception as e:
                logger.warning("Error reading rolling summaries for %s: %s", agent_name, e)

        # Fallback to checking memory.md for legacy section
        try:
            agent_path = self._agent_path(agent_name)
            mem_path = agent_path / "memory.md"
            if mem_path.exists():
                current = mem_path.read_text(encoding="utf-8")
                section_title = "Sessioni Chiuse (non promosse a memoria principale)"
                section_pattern = rf"^## {re.escape(section_title)}\s*$([\s\S]*?)(?=^## |\Z)"
                match = re.search(section_pattern, current, re.MULTILINE)
                if match:
                    section_body = match.group(1).strip()
                    if section_body:
                        raw_parts = re.split(r"(?=^###\s+)", section_body, flags=re.MULTILINE)
                        legacy_results: List[Dict[str, Any]] = []
                        for part in raw_parts:
                            part_str = part.strip()
                            if not part_str:
                                continue
                            first_line = part_str.split("\n", 1)[0]
                            m_id = re.search(r"###\s+(?:Session\s+)?([^\s\n]+)", first_line)
                            sid = m_id.group(1) if m_id else "unknown"
                            legacy_results.append({
                                "session_id": sid,
                                "summary": part_str,
                                "content": part_str,
                                "timestamp": datetime.now().isoformat(),
                            })
                        return legacy_results
        except Exception:
            pass
        return []

    def get_closed_sessions(self, agent_name: str) -> List[Dict[str, str]]:
        """Return list of closed session summaries currently in the rolling buffer (for backward compatibility)."""
        return self.get_rolling_summaries(agent_name)

    def append_session_summary(
        self,
        agent_name: str,
        session_id: str,
        summary: Any,
        max_rolling: Optional[int] = None,
    ) -> None:
        """
        Append or update a session summary in the dedicated rolling buffer.
        
        Maintains at most max_rolling recent closed sessions (default from config.yaml
        memory.rolling_buffer_size or 3), dropping older sessions from the buffer
        (the full raw transcripts remain safely archived on disk in sessions/<agent>/<session_id>.jsonl).
        
        Also bonifies memory.md by stripping any legacy ## Sessioni Chiuse section.
        """
        if hasattr(summary, "success") and not summary.success:
            raise ValidationError(f"Cannot append failed summary to memory: {getattr(summary, 'error', summary)}")

        summary_clean = str(summary.output if hasattr(summary, "output") else summary).strip()
        if not summary_clean:
            raise ValidationError("Cannot append empty summary to memory")

        if summary_clean.startswith("❌"):
            raise ValidationError(f"Cannot append failed summary to memory: {summary_clean}")

        if max_rolling is None:
            if hasattr(self.config, "get_default"):
                max_rolling = int(self.config.get_default("memory.rolling_buffer_size", 3))
            elif hasattr(self.config, "get"):
                val = self.config.get("memory.rolling_buffer_size")
                max_rolling = int(val) if val is not None else 3
            else:
                max_rolling = 3

        # Ensure agent directory and memory.md exist
        agent_path = self._agent_path(agent_name)
        mem_path = agent_path / "memory.md"
        if not mem_path.exists():
            mem_path.write_text(MEMORY_TEMPLATE, encoding="utf-8")
        else:
            self.bonify_memory_file(agent_name)

        # Retrieve current rolling summaries
        current_summaries = self.get_rolling_summaries(agent_name)

        if not summary_clean.startswith(f"### Session {session_id}") and not summary_clean.startswith(f"### {session_id}"):
            formatted_content = f"### Session {session_id}\n{summary_clean}"
        else:
            formatted_content = summary_clean

        new_entry = {
            "session_id": str(session_id),
            "summary": summary_clean,
            "content": formatted_content,
            "timestamp": datetime.now().isoformat(),
        }

        updated = False
        new_list: List[Dict[str, Any]] = []
        for item in current_summaries:
            if str(item.get("session_id")) == str(session_id):
                new_list.append(new_entry)
                updated = True
            else:
                new_list.append(item)
        if not updated:
            new_list.append(new_entry)

        if max_rolling > 0 and len(new_list) > max_rolling:
            new_list = new_list[-max_rolling:]
        elif max_rolling == 0:
            new_list = []

        buf_path = self._rolling_buffer_path(agent_name)
        buf_path.write_text(json.dumps(new_list, ensure_ascii=False, indent=2), encoding="utf-8")
        logger.debug(f"Appended session summary for {agent_name} in rolling buffer (retained {len(new_list)}/{max_rolling})")

    def consolidate_memory(
        self,
        agent_name: str,
        distilled_general: Optional[List[str]] = None,
        distilled_lessons: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """
        Consolidate memory: promotes stable facts into 'Generale' and 'Lezioni Apprese'
        in memory.md and clears the promoted entries from the rolling summary buffer.
        """
        agent_path = self._agent_path(agent_name)
        mem_path = agent_path / "memory.md"
        if not mem_path.exists():
            mem_path.write_text(MEMORY_TEMPLATE, encoding="utf-8")

        self.bonify_memory_file(agent_name)
        current = mem_path.read_text(encoding="utf-8")
        closed_sessions = self.get_rolling_summaries(agent_name)

        if distilled_general is None and distilled_lessons is None:
            if not closed_sessions:
                return {
                    "status": "empty",
                    "message": "Nessuna sessione chiusa da consolidare.",
                    "added_general": [],
                    "added_lessons": [],
                    "cleared_sessions_count": 0,
                }
            distilled_general = []
            distilled_lessons = []
            for s in closed_sessions:
                cnt = s.get("content") or s.get("summary") or ""
                lines = cnt.split("\n")
                for line in lines:
                    line_s = line.strip()
                    if line_s.startswith(("-", "*")) and len(line_s) > 3:
                        clean_bullet = line_s.lstrip("-* ").strip()
                        if any(w in clean_bullet.lower() for w in ("lezione", "errore", "attenzione", "evitare", "regola")):
                            distilled_lessons.append(clean_bullet)
                        elif not clean_bullet.startswith(("Turni Utente", "Tool Eseguiti", "Esito")):
                            distilled_general.append(clean_bullet)

        distilled_general = list(distilled_general or [])
        distilled_lessons = list(distilled_lessons or [])

        def _add_to_section(content: str, section_name: str, items: List[str]) -> Tuple[str, List[str]]:
            if not items:
                return content, []
            pattern = rf"(^## {re.escape(section_name)}\s*$)([\s\S]*?)(?=^## |\Z)"
            m = re.search(pattern, content, re.MULTILINE)
            if not m:
                content = content.rstrip() + f"\n\n## {section_name}\n"
                m = re.search(pattern, content, re.MULTILINE)
            hdr = m.group(1)
            body = m.group(2)
            existing_lines = set(line.strip().lower() for line in body.split("\n") if line.strip())
            added = []
            new_lines = []
            for it in items:
                it_clean = it.strip().lstrip("-* ").strip()
                if it_clean and f"- {it_clean.lower()}" not in existing_lines and it_clean.lower() not in existing_lines:
                    new_lines.append(f"- {it_clean}")
                    added.append(it_clean)
                    existing_lines.add(f"- {it_clean.lower()}")
            if new_lines:
                if not body.strip():
                    new_body = "\n" + "\n".join(new_lines) + "\n\n"
                else:
                    new_body = body.rstrip() + "\n" + "\n".join(new_lines) + "\n\n"
                content = content[:m.start()] + hdr + new_body + content[m.end():]
            return content, added

        current, added_gen = _add_to_section(current, "Generale", distilled_general)
        current, added_les = _add_to_section(current, "Lezioni Apprese", distilled_lessons)

        # Clear rolling summary buffer
        buf_path = self._rolling_buffer_path(agent_name)
        buf_path.write_text("[]", encoding="utf-8")

        # Strip any legacy section if still present
        closed_title = "Sessioni Chiuse (non promosse a memoria principale)"
        closed_pattern = rf"(^## {re.escape(closed_title)}\s*$)([\s\S]*?)(?=^## |\Z)"
        current = re.sub(closed_pattern, "", current, flags=re.MULTILINE).rstrip() + "\n"

        mem_path.write_text(current, encoding="utf-8")
        logger.info(
            "Consolidated memory for %s: +%d general, +%d lessons, cleared %d sessions from rolling buffer",
            agent_name, len(added_gen), len(added_les), len(closed_sessions)
        )

        return {
            "status": "success",
            "added_general": added_gen,
            "added_lessons": added_les,
            "cleared_sessions_count": len(closed_sessions),
        }


    async def consolidate_memory_async(
        self,
        agent_name: str,
        distilled_general: Optional[List[str]] = None,
        distilled_lessons: Optional[List[str]] = None
    ) -> Dict[str, Any]:
        """Consolidate agent memory asynchronously, serialized by agent lock."""
        async with self.get_agent_lock(agent_name):
            return await asyncio.to_thread(self.consolidate_memory, agent_name, distilled_general, distilled_lessons)

    async def append_session_summary_async(
        self,
        agent_name: str,
        session_id: str,
        summary: Any,
        max_rolling: int = 3
    ) -> None:
        """Append session summary to agent memory asynchronously, serialized by agent lock."""
        async with self.get_agent_lock(agent_name):
            await asyncio.to_thread(self.append_session_summary, agent_name, session_id, summary, max_rolling)

    def get_memory_status(self, agent_name: str) -> Dict[str, Any]:
        """Inspect and return comprehensive status of agent's memory and sessions.

        Args:
            agent_name: Name of the agent.

        Returns:
            Dictionary with breakdown of memory.md, sections, rolling buffer, and disk archives.
        """
        agent_path = self._agent_path(agent_name)
        mem_path = agent_path / "memory.md"
        exists = mem_path.exists()
        content = mem_path.read_text(encoding="utf-8") if exists else ""
        char_count = len(content)
        est_tokens = max(1, char_count // 4) if char_count > 0 else 0

        def _extract_bullet_items(section_name: str) -> List[str]:
            pattern = rf"^## {re.escape(section_name)}\s*$([\s\S]*?)(?=^## |\Z)"
            m = re.search(pattern, content, re.MULTILINE)
            if not m:
                return []
            body = m.group(1).strip()
            items: List[str] = []
            for line in body.splitlines():
                s = line.strip()
                if s.startswith(("-", "*")) and len(s) > 2:
                    items.append(s.lstrip("-* ").strip())
            return items

        general_items = _extract_bullet_items("Generale")
        lessons_items = _extract_bullet_items("Lezioni Apprese")
        closed_sessions = self.get_closed_sessions(agent_name)

        # Inspect sessions directory: sessions/<agent_name>/
        sess_dir = Paths.resolve(f"sessions/{agent_name}")
        summaries_count = 0
        summarized_logs_count = 0
        pending_sessions: List[str] = []

        if sess_dir.exists():
            for p in sess_dir.iterdir():
                if not p.is_file():
                    continue
                if p.name.endswith(".summary.md"):
                    summaries_count += 1
                elif p.name.endswith(".jsonl.summarized"):
                    summarized_logs_count += 1
                elif p.name.endswith(".jsonl"):
                    if not p.stem.startswith(("test_", "tmp_")):
                        pending_sessions.append(p.stem)

        return {
            "agent_name": agent_name,
            "memory_path": str(mem_path),
            "exists": exists,
            "char_count": char_count,
            "estimated_tokens": est_tokens,
            "general_count": len(general_items),
            "general_items": general_items,
            "lessons_count": len(lessons_items),
            "lessons_items": lessons_items,
            "closed_sessions_count": len(closed_sessions),
            "closed_sessions": closed_sessions,
            "archived_summaries_count": summaries_count,
            "archived_logs_count": summarized_logs_count,
            "pending_sessions_count": len(pending_sessions),
            "pending_sessions": sorted(pending_sessions, reverse=True),
        }

    async def get_memory_status_async(self, agent_name: str) -> Dict[str, Any]:
        """Inspect and return comprehensive status of agent's memory asynchronously."""
        async with self.get_agent_lock(agent_name):
            return await asyncio.to_thread(self.get_memory_status, agent_name)

    async def search_memory(
        self,
        agent_name: str,
        query: str,
        limit: int = 3,
    ) -> Any:
        """Search historical sessions and consolidated memory for the given agent."""
        from .memory_search import search_agent_memory

        return await search_agent_memory(query=query, agent_name=agent_name, limit=limit)

    async def summarize_session(
        self,
        agent_name: str,
        session_id: Optional[str] = None,
        mode: str = "auto",
        model: Optional[str] = None,
        active_session_id: Optional[str] = None,
        context_messages: Optional[List[Dict[str, Any]]] = None,
        update_memory: bool = True,
        sessions_dir: Optional[Path] = None,
    ) -> Any:
        """Summarize an active or archived session for the given agent."""
        from .session_summarizer import SessionSummarizer

        return await SessionSummarizer.summarize_session(
            agent_name=agent_name,
            session_id=session_id,
            mode=mode,
            model=model,
            active_session_id=active_session_id,
            context_messages=context_messages,
            update_memory=update_memory,
            sessions_dir=sessions_dir,
            memory_mgr=self,
            config_store=self.config,
        )

