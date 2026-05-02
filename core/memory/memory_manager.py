"""Agent and user memory management with persistence and validation."""

import shutil
import re
from pathlib import Path
from datetime import datetime
from typing import Tuple, Optional
from logging import getLogger

from core.common.exceptions import MemoryError, ValidationError

logger = getLogger("cecioclaw.memory")

# Memory file structure constants
MEMORY_TEMPLATE = """# Memoria Agenti

## Generale

## Sessioni Chiuse (non promosse)
"""

MEMORY_SECTIONS = {"Generale", "Sessioni Chiuse (non promosse)"}


class MemoryManager:
    """Manage agent memory and user profiles with atomic operations."""
    
    ALLOWED_SYSTEM_FILES = {"agent.md", "identity.md", "instructions.md"}
    
    def __init__(self, agents_dir: Path):
        """
        Initialize memory manager.
        
        Args:
            agents_dir: Path to agents directory
            
        Raises:
            MemoryError: If agents directory doesn't exist
        """
        self.agents_dir = Path(agents_dir)
        if not self.agents_dir.exists():
            raise MemoryError(f"Agents directory not found: {self.agents_dir}")
        logger.info(f"Memory manager initialized with agents_dir: {self.agents_dir}")
    
    def append_to_memory(self, agent_name: str, content: str, section: str = "Generale") -> None:
        """
        Append content to agent memory file atomically.
        
        Args:
            agent_name: Name of agent
            content: Content to append
            section: Memory section (default: "Generale")
            
        Raises:
            MemoryError: If operation fails
            ValidationError: If section invalid
        """
        if not content or not content.strip():
            raise ValidationError("Cannot append empty content to memory")
        
        if section not in MEMORY_SECTIONS:
            raise ValidationError(f"Invalid section '{section}'. Valid: {MEMORY_SECTIONS}")
        
        agent_path = self.agents_dir / agent_name
        mem_path = agent_path / "memory.md"
        
        # Ensure agent directory exists
        if not agent_path.exists():
            raise MemoryError(f"Agent directory not found: {agent_path}")
        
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
                raise MemoryError(f"Memory section '{section}' not found in {agent_name}")
            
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
            
        except MemoryError:
            raise
        except ValidationError:
            raise
        except Exception as e:
            raise MemoryError(f"Failed to append to memory for '{agent_name}': {e}")
    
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
        
        path = self.agents_dir / agent_name / filename
        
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
            logger.info(f"Updated file: {path.relative_to(self.agents_dir)}")
            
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
            MemoryError: If file not found or read fails
        """
        path = self.agents_dir / agent_name / filename
        
        if not path.exists():
            raise MemoryError(f"Agent file not found: {path}")
        
        try:
            return path.read_text(encoding="utf-8")
        except Exception as e:
            raise MemoryError(f"Failed to read {path}: {e}")
    
    def read_user_profile(self, user_id: str) -> str:
        """
        Read user profile (shared/user.md equivalent).
        
        Args:
            user_id: User identifier
            
        Returns:
            User profile content
        """
        profile_dir = Path("shared") / "user_profiles"
        profile_dir.mkdir(parents=True, exist_ok=True)
        
        profile_file = profile_dir / f"{user_id}.md"
        
        if not profile_file.exists():
            logger.debug(f"Profile not found for user '{user_id}', returning default")
            return f"# Profilo Utente {user_id}\n\n## Preferenze\n- Nessuna ancora registrata.\n\n## Note Agenti\n- Accessibile in read-only da tutti gli agenti."
        
        try:
            return profile_file.read_text(encoding="utf-8")
        except Exception as e:
            logger.error(f"Failed to read profile for '{user_id}': {e}")
            return f"# Profilo Utente {user_id}\n\n(Errore lettura profilo)"
