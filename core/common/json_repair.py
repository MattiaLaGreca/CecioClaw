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


def _infer_default_key(tool_name: Optional[str], text: str) -> str:
    """Infer the default argument key for free-text fallback."""
    if tool_name:
        name_lower = tool_name.lower()
        if any(w in name_lower for w in ("search", "find", "query", "lookup", "google", "ddg")):
            return "query"
        if any(w in name_lower for w in ("finance", "finanza", "exec", "cmd", "bash", "shell", "run")):
            return "command"

    text_lower = text.strip().lower()
    if text_lower.startswith(("search ", "find ", "query ", "lookup ")):
        return "query"

    return "command"


def normalize_tool_arguments(
    raw_args: Any,
    tool_name: Optional[str] = None,
    default_key: Optional[str] = None,
) -> Dict[str, Any]:
    """Normalize tool arguments into a clean and valid Python dictionary.

    Guarantees that the returned object is always a valid dict, preventing
    crashes in tools expecting dict inputs even when the LLM outputs
    malformed JSON, scalar strings, or free text.

    Args:
        raw_args: Any input (dict, str, list, scalar, or None).
        tool_name: Optional name of the target tool to infer the appropriate key.
        default_key: Optional explicit key to use if free-text encapsulation is required.

    Returns:
        Dict[str, Any]: Valid argument dictionary.
    """
    if raw_args is None:
        return {}

    if isinstance(raw_args, dict):
        return dict(raw_args)

    if isinstance(raw_args, list):
        if not raw_args:
            return {}
        key = default_key or _infer_default_key(tool_name, "")
        return {key: " ".join(str(x) for x in raw_args)}

    if not isinstance(raw_args, str):
        key = default_key or _infer_default_key(tool_name, str(raw_args))
        return {key: raw_args}

    text = raw_args.strip()
    if not text:
        return {}

    parsed = repair_json(text)

    if isinstance(parsed, dict):
        return parsed

    if isinstance(parsed, list):
        if not parsed:
            return {}
        key = default_key or _infer_default_key(tool_name, "")
        return {key: " ".join(str(x) for x in parsed)}

    # Free text fallback: encapsulate string into dict
    val = str(parsed) if parsed is not None else text
    key = default_key or _infer_default_key(tool_name, val)
    return {key: val}
