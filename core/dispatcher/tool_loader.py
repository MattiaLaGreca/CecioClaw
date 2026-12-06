"""Dynamic tool loading logic."""

import re
import sys
import inspect
from importlib import util
from logging import getLogger
from typing import TYPE_CHECKING, Any, Callable, Union
from core.common import ToolExecutionError, Paths
from .base_tool import BaseTool, ToolResult

if TYPE_CHECKING:
    from .dispatcher import ToolDispatcher

logger = getLogger("cecioclaw.tools.loader")

async def load_all_tools(dispatcher: "ToolDispatcher") -> None:
    """Load and register tools from system_tools and tools directories into the dispatcher.

    Discovers all tool.py modules recursively under core/system_tools/ and tools/,
    instantiates BaseTool subclasses, wraps execution with CLI argument parsing,
    and registers schemas and aliases.

    Args:
        dispatcher: The ToolDispatcher instance to register tools with.

    Raises:
        ToolExecutionError: If discovery or registration fails unexpectedly.
    """
    try:
        search_dirs = [
            Paths.root / "core" / "system_tools",
            Paths.root / "tools",
        ]
        
        tool_files = []
        for s_dir in search_dirs:
            if s_dir.exists():
                tool_files.extend(list(s_dir.rglob("tool.py")))
        
        for tool_py in tool_files:
            try:
                tool_name = tool_py.parent.name
                if tool_name in dispatcher.tools_registry:
                    # Already registered (system tools take precedence over backward-compatibility shims)
                    continue

                # Build absolute module name
                rel_path = tool_py.relative_to(Paths.root)
                module_name = ".".join(rel_path.with_suffix("").parts)
                
                if module_name in sys.modules:
                    module = sys.modules[module_name]
                else:
                    try:
                        import importlib
                        module = importlib.import_module(module_name)
                    except Exception:
                        spec = util.spec_from_file_location(module_name, tool_py)
                        if not spec or not spec.loader:
                            continue
                        module = util.module_from_spec(spec)
                        sys.modules[module_name] = module
                        spec.loader.exec_module(module)
                
                tool_class = None
                # Prioritize BaseTool subclasses
                for name, obj in inspect.getmembers(module, inspect.isclass):
                    if obj.__module__ == module.__name__ and issubclass(obj, BaseTool) and obj is not BaseTool:
                        tool_class = obj
                        break

                # Fallback: legacy class ending with Tool
                if not tool_class:
                    for name, obj in inspect.getmembers(module, inspect.isclass):
                        if obj.__module__ == module.__name__ and name.endswith("Tool"):
                            tool_class = obj
                            break
                
                if not tool_class:
                    logger.warning(f"No Tool class found in {tool_py}")
                    continue
                    
                tool_instance = tool_class()
                description = getattr(tool_instance, "description", "") or (tool_class.__doc__ or f"{tool_name} tool").strip()
                parameters = getattr(tool_instance, "parameters", None) or getattr(tool_class, "parameters", {
                    "type": "object",
                    "properties": {
                        "command": {
                            "type": "string",
                            "description": "The arguments to pass to this tool, formatted as a single string."
                        }
                    }
                })

                # Create a captured scope for the wrapper guaranteeing a dictionary is always passed
                async def make_wrapper(instance: Any) -> Callable[..., Any]:
                    async def wrapper(
                        args: Any,
                        agent_name: str = "default",
                        execution_context: Any = None,
                    ) -> Union[ToolResult, str]:
                        if not isinstance(args, dict):
                            if hasattr(instance, "parse_cli_args"):
                                args = instance.parse_cli_args(args)
                            else:
                                args = {"command": args if isinstance(args, str) else " ".join(str(x) for x in args)}

                        exec_ctx = execution_context or (args.get("_execution_context") if isinstance(args, dict) else None)
                        inst_sig = inspect.signature(instance.execute)
                        has_varargs = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in inst_sig.parameters.values())
                        has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in inst_sig.parameters.values())

                        call_args = [args]
                        if "agent_name" in inst_sig.parameters or has_varargs or len(inst_sig.parameters) >= 2:
                            call_args.append(agent_name)

                        inst_kwargs = {}
                        if "execution_context" in inst_sig.parameters or has_varkw:
                            if exec_ctx is not None:
                                inst_kwargs["execution_context"] = exec_ctx

                        return await instance.execute(*call_args, **inst_kwargs)
                    return wrapper
                
                tool_wrapper = await make_wrapper(tool_instance)
                
                is_native = "system_tools" in tool_py.parts
                user_command = getattr(tool_instance, "user_command", True)
                allow_in_subagents = getattr(tool_instance, "allow_in_subagents", True)
                
                await dispatcher.register_tool(
                    name=tool_name,
                    func=tool_wrapper,
                    description=description,
                    parameters=parameters,
                    is_native=is_native,
                    tool_instance=tool_instance,
                    user_command=user_command,
                    allow_in_subagents=allow_in_subagents,
                )
                # Dynamically register aliases from tool instance
                tool_aliases = []
                inst_alias = getattr(tool_instance, "alias", None)
                if inst_alias:
                    if isinstance(inst_alias, str):
                        tool_aliases.append(inst_alias)
                    elif isinstance(inst_alias, (list, tuple, set)):
                        tool_aliases.extend(inst_alias)
                inst_aliases = getattr(tool_instance, "aliases", None)
                if inst_aliases:
                    if isinstance(inst_aliases, str):
                        tool_aliases.append(inst_aliases)
                    elif isinstance(inst_aliases, (list, tuple, set)):
                        tool_aliases.extend(inst_aliases)
                for alias in tool_aliases:
                    if alias and isinstance(alias, str):
                        dispatcher.command_aliases[alias] = tool_name

                # Dynamically register tool reflex criteria and primary param
                try:
                    from .tool_arguments import register_tool_primary_param
                    p_param = tool_instance.get_primary_parameter() if hasattr(tool_instance, "get_primary_parameter") else None
                    if p_param:
                        register_tool_primary_param(tool_name, p_param)
                        for alias in tool_aliases:
                            if alias and isinstance(alias, str):
                                register_tool_primary_param(alias, p_param)
                except Exception:
                    pass

                try:
                    from core.engine.reflex_layer import ReflexLayer
                    tool_crit = tool_instance.get_reflex_criteria() if hasattr(tool_instance, "get_reflex_criteria") else None
                    tool_q = tool_instance.get_reflex_parameter_questions() if hasattr(tool_instance, "get_reflex_parameter_questions") else None
                    ReflexLayer.register_tool_metadata(tool_name, criteria=tool_crit, questions=tool_q)
                    for alias in tool_aliases:
                        if alias and isinstance(alias, str):
                            ReflexLayer.register_tool_metadata(alias, criteria=tool_crit, questions=tool_q)
                except Exception:
                    pass

                logger.info(f"Loaded tool: {tool_name}")
                
            except Exception as e:
                logger.warning(f"Could not load tool {tool_py}: {e}")
                continue
        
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
