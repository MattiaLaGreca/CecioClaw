"""Robust JSON repair and tool argument normalization module.

Specially designed to handle typical quirks and malformations produced by
local LLMs (e.g. quantized models in LM Studio / Ollama):
- Markdown code fences (```json ... ```, ``` ... ```)
- Single quotes instead of double quotes ('key': 'value')
- Python literals (True, False, None) mixed with JSON
- Trailing commas before closing braces/brackets
- Double-escaped / stringified JSON
- Surround conversational text around JSON payloads
- Free-text fallback into structured tool argument dictionaries
"""

import ast
import json
import re
import sys
from logging import getLogger
from typing import Any, Dict, List, Optional, Union

logger = getLogger("cecioclaw.common.json_repair")


def _replace_single_quotes(s: str) -> str:
    """Safely convert single-quoted strings to double-quoted strings."""
    def repl(m: re.Match) -> str:
        content = m.group(1)
        content = content.replace('"', '\\"')
        content = content.replace(r"\'", "'")
        return f'"{content}"'

    return re.sub(r"'([^'\\]*(?:\\.[^'\\]*)*)'", repl, s)


def repair_json(raw: Any) -> Any:
    """Repair and parse potentially malformed JSON payloads from LLMs.

    Args:
        raw: Raw input which may be already parsed, a string, or scalar.

    Returns:
        Any: Parsed Python object (dict, list, primitive) or cleaned string if unparseable.
    """
    if raw is None:
        return {}

    if isinstance(raw, (dict, list)):
        return raw

    if not isinstance(raw, str):
        return raw

    text = raw.strip()
    if not text:
        return {}

    # 1. Fast path: standard json.loads
    try:
        val = json.loads(text)
        # Check if the result is itself a JSON-encoded string (double escaping)
        if isinstance(val, str):
            val_stripped = val.strip()
            if (
                (val_stripped.startswith("{") and val_stripped.endswith("}"))
                or (val_stripped.startswith("[") and val_stripped.endswith("]"))
                or (val_stripped.startswith('"') and val_stripped.endswith('"'))
            ):
                try:
                    return repair_json(val_stripped)
                except Exception:
                    pass
        return val
    except Exception:
        pass

    cleaned = text

    # 2. Strip markdown fences: ```json ... ``` or ``` ... ```
    fence_pattern = r"^\s*```(?:json)?\s*(.*?)\s*```\s*$"
    match = re.search(fence_pattern, cleaned, re.IGNORECASE | re.DOTALL)
    if match:
        cleaned = match.group(1).strip()
    else:
        if cleaned.startswith("```json"):
            cleaned = cleaned[7:].strip()
        elif cleaned.startswith("```"):
            cleaned = cleaned[3:].strip()
        if cleaned.endswith("```"):
            cleaned = cleaned[:-3].strip()

    # Strip empty {} prefix artifact (known local LLM delta bug)
    while cleaned.startswith("{}") and len(cleaned) > 2:
        cleaned = cleaned[2:].strip()

    # 3. Check for wrapping quotes with escaped interior: e.g. "\"{\\\"query\\\": \\\"test\\\"}\""
    if (cleaned.startswith('"') and cleaned.endswith('"')) or (cleaned.startswith("'") and cleaned.endswith("'")):
        try:
            unquoted = json.loads(cleaned)
            if isinstance(unquoted, str):
                return repair_json(unquoted)
            return unquoted
        except Exception:
            try:
                unquoted = ast.literal_eval(cleaned)
                if isinstance(unquoted, str):
                    return repair_json(unquoted)
                return unquoted
            except Exception:
                pass

    # Try json.loads after fence & artifact stripping
    try:
        return json.loads(cleaned)
    except Exception:
        pass

    # 4. Strip trailing commas before closing braces or brackets: e.g. ", }" -> "}"
    cleaned_no_commas = re.sub(r",\s*([\]}])", r"\1", cleaned)
    try:
        return json.loads(cleaned_no_commas)
    except Exception:
        pass

    # 5. Try ast.literal_eval for native Python structures ({'key': 'val', 'active': True})
    try:
        val = ast.literal_eval(cleaned_no_commas)
        if isinstance(val, (dict, list)):
            return val
    except Exception:
        pass

    try:
        val = ast.literal_eval(cleaned)
        if isinstance(val, (dict, list)):
            return val
    except Exception:
        pass

    # 6. Normalize Python constants to uppercase for ast.literal_eval (true -> True, false -> False, null -> None)
    py_text = re.sub(r"\btrue\b", "True", cleaned_no_commas)
    py_text = re.sub(r"\bfalse\b", "False", py_text)
    py_text = re.sub(r"\bnull\b", "None", py_text)
    try:
        val = ast.literal_eval(py_text)
        if isinstance(val, (dict, list)):
            return val
    except Exception:
        pass

    # 7. Convert Python syntax to strict JSON:
    # Convert True/False/None to true/false/null and single quotes to double quotes
    json_text = cleaned_no_commas
    json_text = re.sub(r"\bTrue\b", "true", json_text)
    json_text = re.sub(r"\bFalse\b", "false", json_text)
    json_text = re.sub(r"\bNone\b", "null", json_text)
    json_cand = _replace_single_quotes(json_text)
    try:
        return json.loads(json_cand)
    except Exception:
        pass

    # 8. Try extracting JSON object {...} or array [...] if surrounded by text
    first_brace = cleaned.find("{")
    last_brace = cleaned.rfind("}")
    if first_brace != -1 and last_brace > first_brace:
        candidate = cleaned[first_brace : last_brace + 1]
        try:
            res = repair_json(candidate)
            if isinstance(res, (dict, list)):
                return res
        except Exception:
            pass

    first_bracket = cleaned.find("[")
    last_bracket = cleaned.rfind("]")
    if first_bracket != -1 and last_bracket > first_bracket:
        candidate = cleaned[first_bracket : last_bracket + 1]
        try:
            res = repair_json(candidate)
            if isinstance(res, (dict, list)):
                return res
        except Exception:
            pass

    # Return cleaned string when no structured JSON can be extracted
    return cleaned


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


def _populate_tool_param_cache() -> None:
    """Populate primary parameter cache for all discovered tools and aliases without hardcoding."""
    import importlib
    from pathlib import Path
    try:
        from core.common.path_resolver import Paths
        root_dir = Paths.root
    except Exception:
        root_dir = Path(__file__).resolve().parent.parent.parent

    for search_dir in (root_dir / "core" / "system_tools", root_dir / "tools"):
        if not search_dir.exists():
            continue
        for tool_file in search_dir.glob("*/tool.py"):
            folder_name = tool_file.parent.name
            rel_mod = f"{'core.system_tools' if 'system_tools' in tool_file.parts else 'tools'}.{folder_name}.tool"
            try:
                mod = importlib.import_module(rel_mod)
                for attr_name in dir(mod):
                    attr = getattr(mod, attr_name, None)
                    if isinstance(attr, type) and hasattr(attr, "execute"):
                        t_name = getattr(attr, "name", "") or attr.__name__.lower().replace("tool", "")
                        aliases = getattr(attr, "aliases", []) or []
                        alias = getattr(attr, "alias", None)
                        all_names = {t_name.lower()}
                        if alias:
                            all_names.add(str(alias).lower())
                        for a in aliases:
                            all_names.add(str(a).lower())
                        try:
                            inst = attr()
                            param = _get_primary_param_from_tool(inst)
                        except Exception:
                            param = _get_primary_param_from_tool(attr)
                        if param:
                            for n in all_names:
                                if n not in _TOOL_PRIMARY_PARAM_CACHE:
                                    _TOOL_PRIMARY_PARAM_CACHE[n] = param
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
            for attr_name in dir(mod):
                attr = getattr(mod, attr_name, None)
                if isinstance(attr, type) and hasattr(attr, "execute"):
                    t_name = getattr(attr, "name", "") or attr.__name__.lower().replace("tool", "")
                    aliases = getattr(attr, "aliases", []) or []
                    alias = getattr(attr, "alias", None)
                    all_names = {t_name.lower()}
                    if alias:
                        all_names.add(str(alias).lower())
                    for a in aliases:
                        all_names.add(str(a).lower())
                    if name_clean in all_names:
                        try:
                            inst = attr()
                            param = _get_primary_param_from_tool(inst)
                        except Exception:
                            param = _get_primary_param_from_tool(attr)
                        if param:
                            for n in all_names:
                                _TOOL_PRIMARY_PARAM_CACHE[n] = param
                            return param

    # Populate cache from tool directories
    _populate_tool_param_cache()
    if name_clean in _TOOL_PRIMARY_PARAM_CACHE:
        return _TOOL_PRIMARY_PARAM_CACHE[name_clean]

    # Dynamic import fallback
    for prefix in ("core.system_tools", "tools"):
        mod_path = f"{prefix}.{name_clean}.tool"
        try:
            import importlib
            mod = importlib.import_module(mod_path)
            for attr_name in dir(mod):
                attr = getattr(mod, attr_name, None)
                if isinstance(attr, type) and hasattr(attr, "execute"):
                    try:
                        inst = attr()
                        param = _get_primary_param_from_tool(inst)
                    except Exception:
                        param = _get_primary_param_from_tool(attr)
                    if param:
                        _TOOL_PRIMARY_PARAM_CACHE[name_clean] = param
                        return param
        except Exception:
            pass

    return None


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
