"""Template generator — creates config.yaml from template preserving comments.

Uses ruamel.yaml round-trip to copy the template structure and replace
placeholder values with validated user data while keeping all comments intact.

Template location: core/config/config_template.yaml
Usage:
    generator = TemplateGenerator(Path("config/config_template.yaml"))
    generator.generate(user_data, output_path=Path("config.yaml"))
"""

import logging
from pathlib import Path
from typing import Any, Dict, Optional
import copy

logger = logging.getLogger(__name__)


class TemplateGenerator:
    """Generates a validated config from template using ruamel.yaml round-trip."""

    def __init__(self, template_path: Path):
        self.template_path = template_path
        self._yaml_obj = None
        self._template_data = None
        self._load_template()

    def _load_template(self) -> None:
        """Load the template YAML with ruamel.yaml for comment preservation."""
        try:
            from ruamel.yaml import YAML
        except ImportError:
            raise ImportError(
                "ruamel.yaml is required. Install with: pip install ruamel.yaml"
            )

        self._yaml_obj = YAML()
        self._yaml_obj.preserve_quotes = True
        self._yaml_obj.width = 120  # Allow wider lines for comments

        try:
            with open(self.template_path, "r", encoding="utf-8") as f:
                self._template_data = self._yaml_obj.load(f)
        except Exception as e:
            raise RuntimeError(
                f"Impossibile caricare il template '{self.template_path}': {e}"
            )

        logger.info(
            f"Template loaded from '{self.template_path}' "
            f"({len(str(self._template_data))} chars)"
        )

    def _is_placeholder(self, value: str) -> bool:
        """Check if a template value is a placeholder that should be replaced."""
        if not isinstance(value, str):
            return False
        
        value = value.strip()
        
        # Known placeholder patterns
        if value.startswith("<") and value.endswith(">"):
            return True  # <model_id>, <context_path>
        if value in ("", "agent_name", "provider_name", "main_agent", "tool_name"):
            return True
        if "/" in value and value.count("/") == 1:
            parts = value.split("/")
            if any(p in ("provider", "model") for p in parts):
                return True
        
        return False

    def _deep_merge_template(
        self, template: Any, data: Any, path_prefix: str = ""
    ) -> None:
        """Merge user data into template, preserving comments.
        
        For each key in data that exists in template (same path), replace value.
        Keys not in template are skipped (strict mode).
        Template structure is preserved — only values change.
        """
        if isinstance(template, dict) and isinstance(data, dict):
            for key in list(template.keys()):
                current_path = f"{path_prefix}.{key}" if path_prefix else key
                
                if key not in data:
                    # Key exists in template but not in user data — keep template value
                    continue

                child_template = template[key]
                child_data = data[key]

                if isinstance(child_template, str):
                    if self._is_placeholder(child_template):
                        # Replace placeholder with actual value
                        logger.debug(
                            "%s: replacing placeholder '%s' -> %r",
                            current_path, child_template, child_data,
                        )
                        template[key] = child_data
                    else:
                        # Not a placeholder — keep as-is (it's already the default)
                        pass
                        
                elif isinstance(child_template, list):
                    if isinstance(child_data, list):
                        # Merge list items by index/structure
                        for idx, item in enumerate(child_data):
                            if idx < len(child_template):
                                self._deep_merge_template(
                                    child_template[idx], item, f"{current_path}[{idx}]"
                                )
                    else:
                        template[key] = child_data
                        
                elif isinstance(child_template, dict):
                    if isinstance(child_data, dict):
                        self._deep_merge_template(
                            child_template, child_data, current_path
                        )
                    else:
                        template[key] = child_data

    def generate(self, user_data: Dict[str, Any], output_path: Path) -> None:
        """Generate the final config file from template + user data.
        
        Args:
            user_data: Validated configuration dict (from ConfigValidator)
            output_path: Where to write the generated config.yaml
        """
        # Deep clone the template data (ruamel.yaml preserves comments in memory)
        result = copy.deepcopy(self._template_data)

        # Merge user values into template structure
        self._deep_merge_template(result, user_data)

        # Write to output path preserving all comments/structure
        try:
            with open(output_path, "w", encoding="utf-8") as f:
                self._yaml_obj.dump(result, f)
            
            logger.info(f"Config generated at '{output_path}' from template")
        except Exception as e:
            raise RuntimeError(
                f"Impossibile scrivere il config in '{output_path}': {e}"
            )
