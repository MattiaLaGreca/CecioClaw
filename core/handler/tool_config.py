from dataclasses import dataclass
from typing import Callable, Dict, Optional, Any

@dataclass
class ToolConfig:
    """Configuration for a registered tool."""
    name: str
    func: Callable
    gate_pause: bool = False
    description: str = ""
    parameters: Optional[Dict[str, Any]] = None