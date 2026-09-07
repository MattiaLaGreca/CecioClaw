"""Dynamic tool loading logic."""

import re
import sys
import inspect
from importlib import util
from logging import getLogger
from typing import TYPE_CHECKING

from core.common import ToolExecutionError, Paths

if TYPE_CHECKING:
    from .dispatcher import ToolDispatcher

logger = getLogger("cecioclaw.tools.loader")

async def load_all_tools(dispatcher: "ToolDispatcher") -> None:
    """Load and register tools from the tools directory into the dispatcher."""
    try:
        tools_dir = Paths.root / "tools"
        
        tool_files = list(tools_dir.rglob("tool.py")) if tools_dir.exists() else []
        
        for tool_py in tool_files:
            try:
                tool_name = tool_py.parent.name
                # Build absolute module name
                rel_path = tool_py.relative_to(Paths.root)
                module_name = ".".join(rel_path.with_suffix("").parts)
                
                spec = util.spec_from_file_location(module_name, tool_py)
                if not spec or not spec.loader:
                    continue
                module = util.module_from_spec(spec)
                sys.modules[module_name] = module
                spec.loader.exec_module(module)
                
                tool_class = None
                for name, obj in inspect.getmembers(module, inspect.isclass):
                    if obj.__module__ == module.__name__ and name.endswith("Tool"):
                        tool_class = obj
                        break
                
                if not tool_class:
                    logger.warning(f"No Tool class found in {tool_py}")
                    continue
                    
                tool_instance = tool_class()
                description = (tool_class.__doc__ or f"{tool_name} tool").strip()
                # Try to get explicitly defined parameters, otherwise default to a single 'command' string
                parameters = getattr(tool_class, "parameters", {
                    "type": "object",
                    "properties": {
                        "command": {
                            "type": "string",
                            "description": "The arguments to pass to this tool, formatted as a single string."
                        }
                    }
                })
                
                expects_dict = getattr(tool_class, "expects_dict", False)

                # Create a captured scope for the wrapper
                async def make_wrapper(instance, expects_dict=expects_dict):
                    async def wrapper(args, agent_name):
                        parsed_args = args
                        if not expects_dict:
                            if isinstance(args, dict):
                                cmd_str = str(args.get("command", ""))
                                if not cmd_str and args:
                                    cmd_str = " ".join(str(v) for v in args.values())
                                import shlex
                                try:
                                    parsed_args = shlex.split(cmd_str) if cmd_str else []
                                except ValueError:
                                    parsed_args = cmd_str.split()
                            elif isinstance(args, str):
                                import shlex
                                try:
                                    parsed_args = shlex.split(args) if args else []
                                except ValueError:
                                    parsed_args = args.split()
                        return await instance.execute(parsed_args, agent_name)
                    return wrapper
                
                tool_wrapper = await make_wrapper(tool_instance)
                
                is_native = "native" in tool_py.parts
                
                await dispatcher.register_tool(
                    name=tool_name,
                    func=tool_wrapper,
                    description=description,
                    parameters=parameters,
                    is_native=is_native
                )
                logger.info(f"Loaded tool: {tool_name}")
                
            except Exception as e:
                logger.warning(f"Could not load tool {tool_py}: {e}")
                continue
        
        # Register command aliases
        dispatcher.command_aliases = {
            "search": "web_search",
            "summarize": "summarize_session",
        }
        
        for t_name in list(dispatcher.tools_registry.keys()):
            s_name_under = re.sub(r'[^a-z0-9_]', '_', t_name.lower())[:32]
            if s_name_under and s_name_under != t_name:
                dispatcher.command_aliases[s_name_under] = t_name
                
            s_name_strip = re.sub(r'[^a-z0-9_]', '', t_name.lower())[:32]
            if s_name_strip and s_name_strip != t_name:
                dispatcher.command_aliases[s_name_strip] = t_name
        
        logger.info(f"Loaded {len(dispatcher.tools_registry)} tools")
        
    except Exception as e:
        raise ToolExecutionError(f"Failed to load tools: {e}")
