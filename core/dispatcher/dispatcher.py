"""Tool loader and command dispatching logic."""

import logging
import shlex
import inspect
from typing import Dict, Any, List, Optional, Callable
from core.config import get_store

from .tool_config import ToolConfig
from .tool_loader import load_all_tools

logger = logging.getLogger("cecioclaw.dispatcher")


class ToolDispatcher:
    """Discovers, registers, and serves tool configurations (schemas/callables).
    
    The execution flow is handled by the Engine. This class acts as the central
    registry and schema generator for tools.
    """

    def __init__(self, config: Optional[Any] = None) -> None:
        """Initialize ToolDispatcher with empty registries and config store."""
        self.tools_registry: Dict[str, ToolConfig] = {}
        self.command_aliases: Dict[str, str] = {}
        try:
            self._config = config if config is not None else get_store()
        except Exception:
            self._config = None

    async def load_tools(self) -> None:
        """Dynamically discover, load, and register all tools from the tools directory."""
        await load_all_tools(self)
        logger.info(f"Registered {len(self.tools_registry)} tools.")

    async def reload_tools(self) -> None:
        """Clear and reload all tools dynamically from system_tools and tools directories."""
        self.tools_registry.clear()
        self.command_aliases.clear()
        await load_all_tools(self)
        logger.info(f"Reloaded {len(self.tools_registry)} tools.")

    async def register_tool(
        self,
        name: str,
        func: Callable[..., Any],
        description: str = "",
        parameters: Optional[Dict[str, Any]] = None,
        is_native: bool = False,
        tool_instance: Optional[Any] = None,
        user_command: Optional[bool] = None,
        allow_in_subagents: Optional[bool] = None,
        **default_settings: Any,
    ) -> None:
        """Register a tool in the registry.

        Args:
            name: Canonical name of the tool.
            func: Callable or wrapper function implementing the tool execution.
            description: Description of the tool for prompts and schema.
            parameters: JSON schema parameters dictionary for function calling.
            is_native: Whether the tool is a native CecioClaw tool.
            tool_instance: Optional reference to the underlying BaseTool instance.
            user_command: Whether this tool should be exposed as a user slash command.
            allow_in_subagents: Whether subagents (depth >= 1) may invoke this tool.
            **default_settings: Arbitrary default configuration settings for the tool.
        """
        if name in self.tools_registry:
            logger.warning(f"Overwriting tool '{name}'")

        eff_user_cmd = user_command
        if eff_user_cmd is None and tool_instance is not None:
            eff_user_cmd = getattr(tool_instance, "user_command", True)
        if eff_user_cmd is None:
            eff_user_cmd = True

        eff_sub = allow_in_subagents
        if eff_sub is None and tool_instance is not None:
            eff_sub = getattr(tool_instance, "allow_in_subagents", True)
        if eff_sub is None:
            eff_sub = True
            
        config = ToolConfig(
            name=name,
            func=func,
            description=description,
            parameters=parameters,
            is_native=is_native,
            tool_instance=tool_instance,
            user_command=eff_user_cmd,
            allow_in_subagents=eff_sub,
            default_settings=default_settings
        )
        
        self.tools_registry[name] = config

    def get_tool_config(self, name: str) -> Optional[ToolConfig]:
        """Fetch the registered ToolConfig for the given name, resolving aliases if necessary.

        Args:
            name: Name or alias of the tool.

        Returns:
            The corresponding ToolConfig if found, or None.
        """
        if name in self.tools_registry:
            return self.tools_registry[name]
        canonical_name = self.command_aliases.get(name)
        if canonical_name and canonical_name in self.tools_registry:
            return self.tools_registry[canonical_name]
        return None

    def get_tools_schema(self, agent_name: str, depth: int = 0) -> List[Dict[str, Any]]:
        """Return the list of tool schemas allowed for the given agent.

        Args:
            agent_name: Name of the agent whose allowed tools to inspect.
            depth: Current subagent delegation depth (depth >= 1 prevents recursive delegation).

        Returns:
            List of OpenAI-compatible function schema dictionaries.
        """
        agent_tools = self._config.get_dict(f"agents.{agent_name}.tools") if self._config else {}
        if not agent_tools:
            return []
            
        schemas = []
        for t_name in agent_tools.keys():
            t_config = self.get_tool_config(t_name)
            if not t_config:
                continue

            # Anti-recursion guard: subagents (depth >= 1 or sub_ prefix) skip tools disallowed in subagents
            if depth >= 1 or agent_name.startswith("sub_"):
                if not getattr(t_config, "allow_in_subagents", True) or not getattr(
                    t_config.tool_instance, "allow_in_subagents", True
                ):
                    continue

            # System tools and restricted tools are never exposed to LLM function calling
            if (
                getattr(t_config.tool_instance, "system_only", False)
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
        """Check whether the input string contains the --no-ctx flag.

        Args:
            raw_input: User input command or prompt string.

        Returns:
            True if '--no-ctx' is present, False otherwise.
        """
        return "--no-ctx" in raw_input
