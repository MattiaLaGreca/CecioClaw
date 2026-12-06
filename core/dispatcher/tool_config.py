from dataclasses import dataclass, field
from typing import Callable, Dict, Optional, Any

@dataclass
class ToolConfig:
    """Configuration for a registered tool."""
    name: str
    func: Callable
    description: str = ""
    parameters: Optional[Dict[str, Any]] = None
    is_native: bool = False
    tool_instance: Optional[Any] = None
    user_command: bool = True
    allow_in_subagents: bool = True
    
    # Arbitrary default behavior flags (can be overridden in agent's config)
    default_settings: Dict[str, Any] = field(default_factory=dict)