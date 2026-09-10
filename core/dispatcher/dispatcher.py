"""Tool loader and command dispatching logic."""

import logging
import shlex
import inspect
from typing import Dict, Any, List, Optional
from core.config import get_store

from .tool_config import ToolConfig
from .tool_loader import load_all_tools

logger = logging.getLogger("cecioclaw.dispatcher")

class ToolDispatcher:
    """Discovers, registers, and serves tool configurations (schemas/callables).
    
    The execution flow is handled by the Engine. This class only acts as a registry.
    """

    def __init__(self):
        self.tools_registry: Dict[str, ToolConfig] = {}
        self.command_aliases: Dict[str, str] = {}
        self._config = get_store()

    async def load_tools(self) -> None:
        """Dynamically load and register all tools."""
        await load_all_tools(self)
        logger.info(f"Registered {len(self.tools_registry)} tools.")

    async def register_tool(
        self,
        name: str,
        func: callable,
        description: str = "",
        parameters: Optional[Dict[str, Any]] = None,
        is_native: bool = False,
        tool_instance: Optional[Any] = None,
        **default_settings
    ) -> None:
        """
        Register a tool.
        """
        if name in self.tools_registry:
            logger.warning(f"Overwriting tool '{name}'")
            
        config = ToolConfig(
            name=name,
            func=func,
            description=description,
            parameters=parameters,
            is_native=is_native,
            tool_instance=tool_instance,
            default_settings=default_settings
        )
        
        self.tools_registry[name] = config

    def get_tool_config(self, name: str) -> Optional[ToolConfig]:
        """Fetch the registered ToolConfig for the given name, resolving aliases if necessary."""
        if name in self.tools_registry:
            return self.tools_registry[name]
        canonical_name = self.command_aliases.get(name)
        if canonical_name and canonical_name in self.tools_registry:
            return self.tools_registry[canonical_name]
        return None

    def get_tools_schema(self, agent_name: str, depth: int = 0) -> List[Dict[str, Any]]:
        """Return the list of tool schemas allowed for the given agent."""
        agent_tools = self._config.get_dict(f"agents.{agent_name}.tools")
        if not agent_tools:
            return []
            
        schemas = []
        for t_name in agent_tools.keys():
            t_config = self.get_tool_config(t_name)
            if not t_config:
                continue

            # Anti-recursion guard: subagents (depth >= 1 or sub_ prefix) cannot delegate
            if (depth >= 1 or agent_name.startswith("sub_")) and t_config.name in ("delega", "delega_task"):
                continue

            # System tools and restricted tools are never exposed to LLM function calling
            if (
                t_config.name in ("summarize_session", "summarize")
                or getattr(t_config.tool_instance, "system_only", False)
                or getattr(t_config.tool_instance, "exclude_from_schema", False)
            ):
                continue
                
            schema = {
                "type": "function",
                "function": {
                    "name": t_config.name,
                    "description": t_config.description
                }
            }
            if t_config.parameters:
                schema["function"]["parameters"] = t_config.parameters
                
            schemas.append(schema)
            
        return schemas

    @staticmethod
    def parse_no_ctx_flag(raw_input: str) -> bool:
        return "--no-ctx" in raw_input
