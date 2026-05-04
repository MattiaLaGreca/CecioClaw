"""Tool dispatcher with validation, error handling, and extensible registry."""

import re
import shlex
import asyncio
from pathlib import Path
from typing import Dict, Any, Callable, Optional, List, Tuple
from logging import getLogger
from dataclasses import dataclass
from importlib import import_module

from core.common import ToolExecutionError, ValidationError
from .tool_config import ToolConfig

logger = getLogger("cecioclaw.tools")

class ToolDispatcher:
    """Register, validate, and execute tools with error handling."""
    
    def __init__(self, engine):
        """
        Initialize tool dispatcher.
        
        Args:
            engine: CecioEngine instance
        """
        self.engine = engine
        self.tools_registry: Dict[str, ToolConfig] = {}
        self.command_aliases: Dict[str, str] = {}
        logger.info("Tool dispatcher initialized")
    
    async def load_tools(self) -> None:
        """Load and register tools from dedicated tool modules."""
        try:
            tools_dir = Path(__file__).parent
            
            # Define tool mappings: (module_path, class_name, tool_name, gate_pause, description)
            tool_configs = [
                ("web_search", "WebSearchTool", "web_search", True, "Search the web for information"),
                ("summarize_session", "SummarizeSessionTool", "_summarize_session", False, "Summarize current session context"),
            ]
            
            for module_name, class_name, tool_name, gate_pause, description in tool_configs:
                try:
                    # Dynamic import: from tools.{module_name} import {class_name}
                    module = import_module(f"tools.{module_name}")
                    tool_class = getattr(module, class_name)
                    tool_instance = tool_class()
                    
                    # Register tool wrapper
                    async def tool_wrapper(args, agent, instance=tool_instance):
                        return await instance.execute(args, agent)
                    
                    await self.register_tool(
                        name=tool_name,
                        func=tool_wrapper,
                        gate_pause=gate_pause,
                        description=description
                    )
                    logger.info(f"Loaded tool: {tool_name}")
                    
                except (ImportError, AttributeError) as e:
                    logger.warning(f"Could not load tool {tool_name}: {e}")
                    continue
            
            # Register command aliases
            self.command_aliases = {
                "search": "web_search",
                "summarize": "_summarize_session",
            }
            
            logger.info(f"Loaded {len(self.tools_registry)} tools")
            
        except Exception as e:
            raise ToolExecutionError(f"Failed to load tools: {e}")
    
    async def register_tool(
        self,
        name: str,
        func: Callable,
        gate_pause: bool = False,
        description: str = "",
        parameters: Optional[Dict[str, Any]] = None
    ) -> None:
        """
        Register a tool.
        
        Args:
            name: Tool name
            func: Async callable that executes the tool
            gate_pause: Whether to pause for user confirmation
            description: Tool description
            parameters: Tool parameters schema
            
        Raises:
            ValidationError: If tool configuration invalid
        """
        if not name or not isinstance(name, str):
            raise ValidationError("Tool name must be non-empty string")
        
        if not asyncio.iscoroutinefunction(func):
            raise ValidationError(f"Tool '{name}' function must be async")
        
        config = ToolConfig(
            name=name,
            func=func,
            gate_pause=gate_pause,
            description=description,
            parameters=parameters
        )
        
        self.tools_registry[name] = config
        logger.debug(f"Registered tool: {name}")
    
    async def execute_direct(self, raw_text: str, agent_name: str) -> str:
        """
        Execute tool directly from user command (e.g., /search query).
        
        Args:
            raw_text: Raw command text starting with /
            agent_name: Agent executing the command
            
        Returns:
            Tool execution result (or error message if execution fails)
            
        Raises:
            ValidationError: If command format is invalid
        """
        if not raw_text.startswith("/"):
            raise ValidationError("Direct execution requires command starting with /")
        
        try:
            parts = raw_text.split(None, 1)
            cmd = parts[0][1:]  # Remove leading /
            args = parts[1] if len(parts) > 1 else ""
            
            # Resolve alias
            actual_cmd = self.command_aliases.get(cmd, cmd)
            
            if actual_cmd not in self.tools_registry:
                available = ", ".join(self.tools_registry.keys())
                return f"⚠️ Tool '{cmd}' not found. Available: {available}"
            
            tool_config = self.tools_registry[actual_cmd]
            
            try:
                result = await tool_config.func([args] if args else [], agent_name)
                logger.info(f"Tool executed: {actual_cmd} by {agent_name}")
                return str(result)
            except Exception as e:
                error_msg = f"⚠️ Error executing '{cmd}': {e}"
                logger.error(error_msg)
                return error_msg
            
        except ValidationError:
            raise
        except Exception as e:
            error_msg = f"⚠️ Command execution error: {e}"
            logger.error(error_msg)
            return error_msg
    
    async def execute_tool(self, tool_call: Dict[str, Any], agent_name: str) -> str:
        """
        Execute tool from AI-generated tool call.
        
        Args:
            tool_call: Tool call dict with 'name' and 'arguments'
            agent_name: Agent executing the tool
            
        Returns:
            Tool execution result
            
        Raises:
            ToolExecutionError: If execution fails
        """
        try:
            if not isinstance(tool_call, dict) or "name" not in tool_call:
                raise ValidationError("Invalid tool_call format: must have 'name' key")
            
            name = tool_call["name"]
            args = tool_call.get("arguments", {})
            
            if name not in self.tools_registry:
                raise ToolExecutionError(f"Tool '{name}' not registered")
            
            tool_config = self.tools_registry[name]
            
            # Convert arguments to list if needed
            args_list = args if isinstance(args, list) else [str(args)] if args else []
            
            result = await tool_config.func(args_list, agent_name)
            
            logger.info(f"Tool executed: {name} by {agent_name}")
            return str(result)
            
        except (ValidationError, ToolExecutionError):
            raise
        except Exception as e:
            error_msg = f"Tool execution failed: {e}"
            logger.error(error_msg)
            raise ToolExecutionError(error_msg)
    
    def get_tools_schema(self) -> List[Dict[str, Any]]:
        """
        Get JSON schema for all registered tools (for LM Studio).
        
        Returns:
            List of OpenAI-compatible tool definitions
        """
        tools = []
        for config in self.tools_registry.values():
            tool_def = {
                "type": "function",
                "function": {
                    "name": config.name,
                    "description": config.description,
                    "parameters": config.parameters or {
                        "type": "object",
                        "properties": {"query": {"type": "string"}},
                        "required": []
                    }
                }
            }
            tools.append(tool_def)
        return tools
    
    @staticmethod
    def parse_no_ctx_flag(raw: str) -> bool:
        """Check if command has --no-ctx or -n flag."""
        return "--no-ctx" in raw or "-n" in raw.split()
    
    
    # ── Tool Implementations ────────────────────────────────────────────
    # Individual tool implementations are located in dedicated modules:
    # - tools/web_search/tool.py
    # - tools/summarize_session/tool.py
    # See load_tools() method for dynamic tool registration.
