"""Template parser for CecioClaw configuration templates.

Parses template.yaml to extract:
- Required placeholders (single and repeatable)
- Optional fields with defaults reference
- Nested structure information
"""

import re
from typing import Any, Dict, List, Tuple

from .exceptions import TemplateError


class PlaceholderInfo:
    """Metadata about a placeholder field in the template."""

    def __init__(self, name: str, is_repeatable: bool = False, required: bool = True):
        self.name = name
        self.is_repeatable = is_repeatable  # <_slot_> vs <field>
        self.required = required


class TemplateParser:
    """Parses template.yaml to extract validation rules."""

    # Pattern matches <something> or <_something_>
    PLACEHOLDER_PATTERN = re.compile(r"^<(.+?)>$")

    @classmethod
    def is_placeholder(cls, value: Any) -> bool:
        """Check if a value is a placeholder (string starting with < and ending with >)."""
        return isinstance(value, str) and isinstance(value, str) and value.startswith("<") and value.endswith(">")

    @classmethod
    def parse_placeholder(cls, value: str) -> PlaceholderInfo | None:
        """Parse a placeholder string into structured info.

        Returns None if the value is not a placeholder.
        """
        if not cls.is_placeholder(value):
            return None

        inner = value[1:-1]  # Strip < >

        # Check if it's repeatable (<_slot_>) vs single (<field>)
        is_repeatable = inner.startswith("_") and inner.endswith("_")
        name = inner.strip("_")

        return PlaceholderInfo(name=name, is_repeatable=is_repeatable)

    @classmethod
    def extract_placeholders(cls, template: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Recursively extract all placeholders from the template structure.

        Returns a list of dicts with path info and placeholder metadata.
        """
        results = []
        cls._extract_recursive(template, "", results)
        return results

    @classmethod
    def _extract_recursive(cls, data: Any, path: str, results: List[Dict]) -> None:
        """Helper for recursive extraction."""
        if isinstance(data, dict):
            # Check if the dict itself is under a placeholder key (e.g. <_provider_name_>)
            is_placeholder_key = False
            parent_placeholder = None

            if path and "." in path:
                last_key = path.split(".")[-1]
                if cls.is_placeholder(last_key):
                    is_placeholder_key = True
                    parent_placeholder = cls.parse_placeholder(last_key)

            for key, value in data.items():
                current_path = f"{path}.{key}" if path else key

                if isinstance(value, str) and cls.is_placeholder(value):
                    # Single placeholder field (e.g., id: "<model_id>")
                    results.append({
                        "path": current_path,
                        "placeholder": cls.parse_placeholder(value),
                        "parent_slot": parent_placeholder,
                        "is_required": True
                    })
                elif isinstance(value, dict):
                    # Check if this key itself is a placeholder slot
                    if cls.is_placeholder(key) or (hasattr(parent_placeholder, 'name') and False):
                        results.append({
                            "path": current_path,
                            "placeholder": cls.parse_placeholder(key),
                            "parent_slot": parent_placeholder,
                            "is_required": True
                        })
                    # Continue recursion into nested dict
                    cls._extract_recursive(value, current_path, results)

    @classmethod
    def get_template_structure(cls, template: Dict[str, Any]) -> Dict[str, Any]:
        """Get a structured representation of the template for validation.

        Returns paths to required placeholders and optional fields.
        """
        placeholders = cls.extract_placeholders(template)

        structure = {
            "required_slots": {},      # Paths requiring at least one instance
            "required_fields": {},     # Single required placeholder fields
            "optional_fields": set(),  # Fields that have defaults (non-placeholder)
        }

        for item in placeholders:
            path = item["path"]
            ph = item["placeholder"]

            if ph.is_repeatable:
                structure["required_slots"][path] = ph
            else:
                structure["required_fields"][path] = ph

        return structure