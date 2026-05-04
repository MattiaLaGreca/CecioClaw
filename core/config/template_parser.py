"""Template parser — extracts validation rules from config_template.yaml.

This module reads the template YAML file and builds a schema structure that
the validator uses to validate user configs in strict mode.

Template location: core/config/config_template.yaml
To add new fields/sections, edit the template YAML — no code change needed.
"""

import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

logger = logging.getLogger(__name__)


class TemplateSchemaParser:
    """Parses config_template.yaml and extracts a validation schema."""

    def __init__(self, template_path: Path):
        self.template_path = template_path
        self._schema: Optional[Dict[str, Any]] = None

    @property
    def schema(self) -> Dict[str, Any]:
        """Returns the parsed schema dict. Loads if not yet loaded."""
        if self._schema is None:
            self._schema = self._parse_template()
        return self._schema

    def _parse_template(self) -> Dict[str, Any]:
        """Parses the template YAML and extracts validation rules."""
        try:
            from ruamel.yaml import YAML
            yaml_obj = YAML()
            yaml_obj.preserve_quotes = True
            
            with open(self.template_path, "r", encoding="utf-8") as f:
                raw = yaml_obj.load(f)
                
            # Convert ruamel CommentedMap/CommentedSeq to standard Python dict/list
            import json
            raw = self._ruamel_to_dict(raw)
        except ImportError:
            raise ImportError(
                "ruamel.yaml is required for template-based validation. "
                "Install it with: pip install ruamel.yaml"
            )
        except Exception as e:
            from core.common.exceptions import ConfigError
            raise ConfigError(f"Impossibile leggere il template '{self.template_path}': {e}")

        if not isinstance(raw, dict):
            from core.common.exceptions import ConfigError
            raise ConfigError("Template root deve essere un dizionario YAML.")

        schema = self._extract_global_fields(raw)
        schema["providers"] = self._extract_providers_schema(raw.get("providers", {}))
        schema["agents"] = self._extract_agents_schema(raw.get("agents", {}))

        logger.info(
            f"Template parsed: {len(schema['global_required'])} global required, "
            f"{schema['providers'].get('has_section', False)} providers section, "
            f"{schema['agents'].get('has_section', False)} agents section"
        )

        return schema

    def _ruamel_to_dict(self, obj) -> Any:
        """Recursively convert ruamel.yaml CommentedMap/CommentedSeq to standard Python dict/list."""
        from ruamel.yaml.comments import CommentedMap, CommentedSeq
        
        if isinstance(obj, CommentedMap):
            return {k: self._ruamel_to_dict(v) for k, v in obj.items()}
        elif isinstance(obj, CommentedSeq):
            return [self._ruamel_to_dict(item) for item in obj]
        else:
            return obj

    def _extract_global_fields(self, raw: Dict[str, Any]) -> Dict[str, Any]:
        """Extract global field rules from root-level or global section.

        Required fields are determined dynamically by checking which fields have
        placeholder values in the template (meaning the user must provide a real value).
        
        No hardcoded field names — everything is derived from the template YAML.
        """
        result = {
            "global_required": [],
            "global_optional": {},
            "known_keys": set(),  # For strict mode unknown-key detection
        }

        known_keys: Set[str] = {"global", "providers", "agents"}
        
        # Check if there's a "global" section
        global_section = raw.get("global")
        if isinstance(global_section, dict):
            for key in list(global_section.keys()):
                result["known_keys"].add(key)
                
                val = global_section[key]
                str_val = str(val) if val is not None else ""
                
                # Placeholder values mean user MUST provide → required
                if self._is_placeholder(str_val):
                    result["global_required"].append(key)
                else:
                    result["global_optional"][key] = {
                        "type": type(val),
                        "default": val,
                    }
        else:
            # Backward compatibility: check root level if no global section.
            # Even here we iterate dynamically over known global field names from template.
            for key in list(raw.keys()):
                if key == "global" or key in ("providers", "agents"):
                    continue
                
                result["known_keys"].add(key)
                val = raw[key]
                
                if self._is_placeholder(str(val) if val is not None else ""):
                    result["global_required"].append(key)
                else:
                    result["global_optional"][key] = {
                        "type": type(val),
                        "default": val,
                    }

        # Add any other top-level keys found in template as optional known keys
        for key in raw.keys():
            if key not in known_keys:
                result["known_keys"].add(key)

        return result

    def _extract_providers_schema(self, providers_data: Any) -> Dict[str, Any]:
        """Extract provider and model field rules from template."""
        if not isinstance(providers_data, dict):
            return {
                "has_section": False,
                "required_provider_fields": ["type", "base_url"],
                "optional_provider_fields": {"api_key": str},
                "model_required_fields": ["id"],
                "model_optional_fields": {},
                "sample_provider_keys": [],
            }

        # Get first provider as template reference
        first_key = list(providers_data.keys())[0]
        sample_prov = providers_data[first_key]
        prov_name = first_key
        
        result = {
            "has_section": True,
            "required_provider_fields": ["type", "base_url"],
            "optional_provider_fields": {},
            "model_required_fields": ["id"],
            "model_optional_fields": {},
            "sample_provider_keys": [prov_name],
        }

        if isinstance(sample_prov, dict):
            for k in list(sample_prov.keys()):
                if k == "models":
                    continue
                
                val = sample_prov[k]
                if self._is_placeholder(str(val) if val is not None else ""):
                    # Check if already required
                    if k not in result["required_provider_fields"]:
                        pass  # Still optional but flagged for review
                else:
                    result["optional_provider_fields"][k] = type(val) if val is not None else str
            
            # Models section
            models_data = sample_prov.get("models", {})
            if isinstance(models_data, dict):
                # Extract all model fields from the first model in the template
                # This will be the template model with placeholder key
                for model_key, model_def in models_data.items():
                    if isinstance(model_def, dict):
                        # Extract all fields except 'id' as optional
                        for mfield, mval in model_def.items():
                            if mfield != "id":
                                result["model_optional_fields"][mfield] = type(mval) if mval is not None else str
                        break  # Only process first model template

        return result

    def _extract_agents_schema(self, agents_data: Any) -> Dict[str, Any]:
        """Extract agent field rules from template.

        Required fields are determined automatically by checking which fields have
        placeholder values (requiring user input). Fields with concrete default values
        are treated as optional.
        
        No hardcoded required_agent_fields — everything is derived from the template.
        """
        if not isinstance(agents_data, dict):
            return {
                "has_section": False,
                "required_agent_fields": ["model"],  # Minimal fallback (only 'model' exists in every agent)
                "optional_agent_fields": {},
                "tool_required_fields": ["name"],
                "sample_agent_keys": [],
            }

        first_item = next(iter(agents_data.items()))
        sample_agent = first_item[1]  # value of the first agent entry
        agent_name = list(agents_data.keys())[0]

        result = {
            "has_section": True,
            "required_agent_fields": [],   # Populated dynamically below
            "optional_agent_fields": {},
            "tool_required_fields": ["name"],
            "sample_agent_keys": [agent_name],
            "sample_tools": [],
        }

        if isinstance(sample_agent, dict):
            for k in list(sample_agent.keys()):
                if k == "tools":
                    # Extract tool field structure — tools are a dict of configs
                    tools_val = sample_agent[k]
                    if isinstance(tools_val, dict):
                        result["optional_agent_fields"][k] = dict
                    elif isinstance(tools_val, list):
                        result["sample_tools"] = tools_val
                    continue
                
                val = sample_agent.get(k)
                
                # Determine if this field is required by checking its value in the template
                str_val = str(val) if val is not None else ""
                
                if self._is_placeholder(str_val):
                    # Placeholder values mean the user MUST provide a real value → required
                    result["required_agent_fields"].append(k)
                else:
                    # Concrete default value → optional
                    result["optional_agent_fields"][k] = type(val) if val is not None else str

        return result

    def _is_placeholder(self, value: Any) -> bool:
        """Check if a template value represents a placeholder that needs user input.

        Only values matching the angle-bracket pattern <...> are placeholders 
        (e.g., '<model_name>', '<provider_type>'). Everything else — including 
        booleans, numbers, regular strings, and empty strings — are concrete 
        default values that make the field optional.
        
        Examples of NOT placeholders:
            - True, False (booleans with explicit defaults)
            - 0.7, 4096 (numbers with explicit defaults)  
            - "default_model", "" (regular strings as defaults)
        
        Examples of placeholders:
            - "<agent_name>", "<model_id>" (must be filled by user)
        """
        # Convert to string first for consistent checking
        str_val = str(value).strip() if value is not None else ""
        
        # Only angle-bracket patterns are placeholders
        return bool(str_val.startswith("<") and str_val.endswith(">"))

    def get_all_known_top_level_keys(self) -> Set[str]:
        """Returns the set of known top-level keys from the template."""
        schema = self.schema
        keys: Set[str] = {"global", "providers", "agents"}
        keys.update(schema.get("global_required", []))
        keys.update(schema.get("global_optional", {}).keys())
        
        if isinstance(schema.get("providers"), dict) and schema["providers"].get("has_section"):
            keys.add("providers")
        
        if isinstance(schema.get("agents"), dict) and schema["agents"].get("has_section"):
            keys.add("agents")
        
        return keys

    def get_model_required_fields(self) -> List[str]:
        """Returns the list of required model fields."""
        providers = self.schema.get("providers", {})
        if isinstance(providers, dict):
            return providers.get("model_required_fields", ["id"])
        return ["id"]
