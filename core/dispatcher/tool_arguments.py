"""Tool argument normalization and primary parameter resolution.

Normalizes malformed LLM tool call outputs into valid argument dictionaries,
resolving primary parameter keys dynamically from registered BaseTool schemas
or tool modules.
"""

from __future__ import annotations

import importlib
import sys
from logging import getLogger
from pathlib import Path
from typing import Any, Dict, Optional

from core.common.json_repair import repair_json
from core.common.paths import Paths

logger = getLogger("cecioclaw.dispatcher.tool_arguments")

_TOOL_PRIMARY_PARAM_CACHE: Dict[str, str] = {}


def _get_primary_param_from_tool(tool: Any) -> Optional[str]:
    """Extract primary parameter from a tool instance or class."""
    if hasattr(tool, "get_primary_parameter") and callable(tool.get_primary_parameter):
        try:
            param = tool.get_primary_parameter()
            if param:
                return str(param)
        except Exception:
            pass
    params = getattr(tool, "parameters", None)
    if isinstance(params, dict):
        required = params.get("required", [])
        if required and isinstance(required, (list, tuple)) and len(required) > 0:
            return str(required[0])
        props = params.get("properties", {})
        if "command" in props:
            return "command"
        if len(props) == 1:
            return str(next(iter(props.keys())))
    return None


def _extract_tool_names(cls_obj: type) -> set[str]:
    """Extract canonical tool name and aliases from a tool class."""
    t_name = getattr(cls_obj, "name", "") or cls_obj.__name__.lower().replace("tool", "")
    aliases = getattr(cls_obj, "aliases", []) or []
    alias = getattr(cls_obj, "alias", None)
    names = {t_name.lower()}
    if alias:
        names.add(str(alias).lower())
    for a in aliases:
        names.add(str(a).lower())
    return names


def _register_from_module(mod: Any, target_name: Optional[str] = None) -> Optional[str]:
    """Inspect a module for BaseTool-like classes and cache primary parameter keys."""
    for attr_name in dir(mod):
        attr = getattr(mod, attr_name, None)
        if not (isinstance(attr, type) and hasattr(attr, "execute")):
            continue
        all_names = _extract_tool_names(attr)
        if target_name is not None and target_name not in all_names:
            continue
        try:
            inst = attr()
            param = _get_primary_param_from_tool(inst)
        except Exception:
            param = _get_primary_param_from_tool(attr)
        if param:
            for n in all_names:
                if target_name is not None or n not in _TOOL_PRIMARY_PARAM_CACHE:
                    _TOOL_PRIMARY_PARAM_CACHE[n] = param
            if target_name is not None:
                return param
    return None


def _populate_tool_param_cache() -> None:
    """Populate primary parameter cache for all discovered tools and aliases without hardcoding."""
    root_dir = Paths.root
    for search_dir in (root_dir / "core" / "system_tools", root_dir / "tools"):
        if not search_dir.exists():
            continue
        for tool_file in search_dir.glob("*/tool.py"):
            folder_name = tool_file.parent.name
            rel_mod = f"{'core.system_tools' if 'system_tools' in tool_file.parts else 'tools'}.{folder_name}.tool"
            try:
                mod = importlib.import_module(rel_mod)
                _register_from_module(mod)
            except Exception:
                pass


def _resolve_tool_primary_param(tool_name: Optional[str]) -> Optional[str]:
    """Dynamically resolve primary parameter for a tool name or alias without hardcoding."""
    if not tool_name:
        return None
    name_clean = str(tool_name).strip().lower()
    if name_clean in _TOOL_PRIMARY_PARAM_CACHE:
        return _TOOL_PRIMARY_PARAM_CACHE[name_clean]

    # Try resolving from already loaded modules in sys.modules
    for mod_name, mod in list(sys.modules.items()):
        if mod and (mod_name.startswith("core.system_tools.") or mod_name.startswith("tools.")):
            param = _register_from_module(mod, target_name=name_clean)
            if param:
                return param

    # Populate cache from tool directories
    _populate_tool_param_cache()
    if name_clean in _TOOL_PRIMARY_PARAM_CACHE:
        return _TOOL_PRIMARY_PARAM_CACHE[name_clean]

    # Dynamic import fallback
    for prefix in ("core.system_tools", "tools"):
        mod_path = f"{prefix}.{name_clean}.tool"
        try:
            mod = importlib.import_module(mod_path)
            param = _register_from_module(mod, target_name=name_clean)
            if param:
                return param
        except Exception:
            pass

    return None


def register_tool_primary_param(name: str, param: str) -> None:
    """Register or override the primary parameter for a tool name or alias."""
    if name and param:
        _TOOL_PRIMARY_PARAM_CACHE[str(name).strip().lower()] = str(param).strip()


def determine_tool_parameter_key(
    tool_name: Optional[str] = None,
    tool: Optional[Any] = None,
    schema: Optional[Dict[str, Any]] = None,
    default_key: Optional[str] = None,
) -> str:
    """Determine the parameter key to use for tool arguments without hardcoding.

    Resolution order:
    1. Explicit default_key if provided.
    2. tool.get_primary_parameter() if tool instance or class is provided.
    3. First 'required' parameter from schema (or 'command' if present, or single property).
    4. Dynamically resolved tool parameter by tool_name.
    5. Fallback to 'input'.
    """
    if default_key:
        return default_key

    if tool is not None:
        param = _get_primary_param_from_tool(tool)
        if param:
            return param
        if schema is None:
            schema = getattr(tool, "parameters", None)

    if schema is not None and isinstance(schema, dict):
        required = schema.get("required", [])
        if required and isinstance(required, (list, tuple)) and len(required) > 0:
            return str(required[0])
        props = schema.get("properties", {})
        if "command" in props:
            return "command"
        if len(props) == 1:
            return str(next(iter(props.keys())))

    if tool_name:
        param = _resolve_tool_primary_param(tool_name)
        if param:
            return param

    return "input"


def normalize_tool_arguments(
    raw_args: Any,
    tool_name: Optional[str] = None,
    default_key: Optional[str] = None,
    tool: Optional[Any] = None,
    schema: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Normalize tool arguments into a clean and valid Python dictionary.

    Guarantees that the returned object is always a valid dict, preventing
    crashes in tools expecting dict inputs even when the LLM outputs
    malformed JSON, scalar strings, or free text.

    Args:
        raw_args: Any input (dict, str, list, scalar, or None).
        tool_name: Optional name of the target tool to infer the appropriate key.
        default_key: Optional explicit key to use if free-text encapsulation is required.
        tool: Optional tool instance or class providing get_primary_parameter().
        schema: Optional JSON schema dictionary with properties / required fields.

    Returns:
        Dict[str, Any]: Valid argument dictionary.
    """
    if raw_args is None:
        return {}

    if isinstance(raw_args, dict):
        return dict(raw_args)

    target_key = determine_tool_parameter_key(
        tool_name=tool_name,
        tool=tool,
        schema=schema,
        default_key=default_key,
    )

    if isinstance(raw_args, list):
        if not raw_args:
            return {}
        return {target_key: " ".join(str(x) for x in raw_args)}

    if not isinstance(raw_args, str):
        return {target_key: raw_args}

    text = raw_args.strip()
    if not text:
        return {}

    parsed = repair_json(text)

    if isinstance(parsed, dict):
        return parsed

    if isinstance(parsed, list):
        if not parsed:
            return {}
        return {target_key: " ".join(str(x) for x in parsed)}

    # Free text fallback: encapsulate string into dict using resolved target_key
    val = str(parsed) if parsed is not None else text
    return {target_key: val}


__all__ = [
    "normalize_tool_arguments",
    "determine_tool_parameter_key",
    "register_tool_primary_param",
]
