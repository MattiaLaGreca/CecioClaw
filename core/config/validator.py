"""Configuration validator for CecioClaw.

Validates a config.yaml file against the template schema.
The validator dynamically reads required fields, defaults, and dynamic key patterns
from the template — no code changes needed when adding new config fields.

Validation levels:
  Level 1 (structural): YAML syntax, required fields present, type correctness
  Level 2 (referential): model references valid providers, agent exists in agents section
  Level 3 (semantic): handled by downstream layers (engine, dispatcher)
"""

import copy
from pathlib import Path

from .exceptions import ValidationError


class ConfigValidator:
    """Validates config.yaml against the template schema."""

    def __init__(self, template_parser):
        """Initialize with a parsed TemplateParser.

        Args:
            template_parser: An instantiated and already-parsed TemplateParser
        """
        self._parser = template_parser
        self._required_fields = template_parser.required_fields
        self._defaults = template_parser.default_values

    # ── Main entry points ──────────────────────────────

    def validate(self, config_data: dict) -> tuple[bool, list[str]]:
        """Run all validation levels on the given config data.

        Args:
            config_data: Parsed YAML dict from ruamel.yaml or PyYAML

        Returns:
            (is_valid, error_messages)
        """
        errors = []

        # Level 1 — Structural checks
        struct_errors = self._validate_structural(config_data)
        errors.extend(struct_errors)

        if not struct_errors:
            # Level 2 — Referential checks (only if structural is OK)
            ref_errors = self._validate_referential(config_data)
            errors.extend(ref_errors)

        return len(errors) == 0, errors

    def validate_structural(self, config_data: dict) -> tuple[bool, list[str]]:
        """Run only Level 1 structural validation.

        Args:
            config_data: Parsed YAML dict

        Returns:
            (is_valid, error_messages)
        """
        errors = self._validate_structural(config_data)
        return len(errors) == 0, errors

    # ── Level 1: Structural validation ──────────────────────

    def _validate_structural(self, config_data: dict) -> list[str]:
        """Check required fields and basic type correctness."""
        errors = []

        if not isinstance(config_data, dict):
            return ["Config must be a YAML mapping (dict), got empty or invalid file"]

        # Check each required field from template
        for req_field in self._required_fields:
            value = _resolve_dotted_path(config_data, req_field)
            if value is None:
                errors.append(f"Missing required field: '{req_field}'")

        # Validate known sections exist with correct types
        if 'global' in config_data and not isinstance(config_data['global'], dict):
            errors.append("'global' section must be a mapping (dict)")
        if 'providers' in config_data and not isinstance(config_data.get('providers'), dict):
            errors.append("'providers' section must be a mapping (dict)")
        if 'agents' in config_data and not isinstance(config_data.get('agents'), dict):
            errors.append("'agents' section must be a mapping (dict)")

        # Validate provider models have required fields
        providers = config_data.get('providers', {})
        if isinstance(providers, dict):
            for prov_name, prov_conf in providers.items():
                if not isinstance(prov_conf, dict):
                    errors.append(f"Provider '{prov_name}' must be a mapping (dict)")
                    continue

                # Check provider-level required fields
                for req_field in ['type', 'base_url']:
                    full_path = f"providers.{prov_name}.{req_field}"
                    if not _resolve_dotted_path(config_data, full_path):
                        errors.append(f"Missing required field: '{full_path}'")

                # Validate model entries
                models = prov_conf.get('models', {})
                if isinstance(models, dict):
                    for model_name, model_conf in models.items():
                        if not isinstance(model_conf, dict):
                            errors.append(
                                f"Model '{prov_name}/{model_name}' must be a mapping (dict)"
                            )
                            continue

                        # Check model-level required fields
                        has_id = _resolve_dotted_path(config_data,
                                                      f"providers.{prov_name}.models.{model_name}.id")
                        if not has_id:
                            errors.append(
                                f"Missing required field: 'providers.{prov_name}.models.{model_name}.id'"
                            )

        # Validate agent entries
        agents = config_data.get('agents', {})
        if isinstance(agents, dict):
            for agent_name, agent_conf in agents.items():
                if not isinstance(agent_conf, dict):
                    errors.append(f"Agent '{agent_name}' must be a mapping (dict)")

        return errors

    # ── Level 2: Referential validation ──────────────────────

    def _validate_referential(self, config_data: dict) -> list[str]:
        """Check cross-references between config sections."""
        errors = []

        # Validate model references in global.default_model
        default_model_ref = _resolve_dotted_path(config_data, 'global.default_model')
        if default_model_ref and isinstance(default_model_ref, str):
            valid, err = self._validate_model_reference(
                config_data, default_model_ref, f"global.default_model"
            )
            if not valid:
                errors.append(err)

        # Validate model references in each agent's 'model' field
        agents = config_data.get('agents', {})
        if isinstance(agents, dict):
            for agent_name, agent_conf in agents.items():
                if not isinstance(agent_conf, dict):
                    continue
                agent_model_ref = _resolve_dotted_path(agent_conf, 'model')
                if agent_model_ref and isinstance(agent_model_ref, str):
                    # Build full path: providers.<provider>.models.<model>
                    valid, err = self._validate_model_reference(
                        config_data, agent_model_ref, f"agents.{agent_name}.model"
                    )
                    if not valid:
                        errors.append(err)

        return errors

    def _validate_model_reference(self, config_data: dict, ref: str, context_path: str):
        """Validate that a model reference like 'provider_name/model_name' exists.

        Args:
            config_data: The full parsed config dict
            ref: Model reference string (e.g., "LMStudio/Qwen3.6-35b-general")
            context_path: Path in config for error messages (e.g., "global.default_model")

        Returns:
            (is_valid, error_message_or_None)
        """
        if not isinstance(ref, str) or '/' not in ref:
            return False, f"'{context_path}' must be 'provider_name/model_name' format"

        parts = ref.split('/', 1)
        provider_name = parts[0]
        model_name = parts[1] if len(parts) > 1 else ''

        providers = config_data.get('providers', {})
        if isinstance(providers, dict):
            if provider_name not in providers:
                return False, f"Provider '{provider_name}' referenced by '{context_path}' is not defined in 'providers'"

            provider_conf = providers[provider_name]
            if isinstance(provider_conf, dict):
                models = provider_conf.get('models', {})
                if isinstance(models, dict) and model_name not in models:
                    return False, f"Model '{model_name}' referenced by '{context_path}' is not defined in provider '{provider_name}'"

        return True, None

    # ── Merge with template (write-back) ──────────────────────

    def merge_config_into_template(self, config_data: dict, template_yaml=None) -> dict:
        """Merge validated config data into the template structure.

        This takes values from the user's config.yaml and places them into
        the template's structure (with comments preserved), producing a clean
        output file that matches the template format exactly.

        Args:
            config_data: The parsed user config dict
            template_yaml: Optional pre-parsed template YAML for reference

        Returns:
            New dict with template structure + config values merged in
        """
        from ruamel.yaml import YAML as RuYAML

        if template_yaml is None:
            yaml_r = RuYAML()
            yaml_r.preserve_quotes = True
            yaml_r.width = 120
            with open(self._parser.template_path, 'r', encoding='utf-8') as f:
                template_yaml = yaml_r.load(f)

        # Deep copy the template (we'll modify it)
        result = _deep_copy_dict(template_yaml or {})

        # Merge global values
        if isinstance(config_data.get('global'), dict):
            if 'global' not in result or not isinstance(result['global'], dict):
                result['global'] = {}
            for key, value in config_data['global'].items():
                result['global'][key] = value

        # Merge providers — preserve template structure but accept user values
        if isinstance(config_data.get('providers'), dict):
            if 'providers' not in result or not isinstance(result['providers'], dict):
                result['providers'] = {}
            result['providers'] = self._merge_providers(
                config_data['providers'],
                template_yaml.get('providers', {}) if template_yaml else {},
            )

        # Merge agents — preserve template structure but accept user values
        if isinstance(config_data.get('agents'), dict):
            if 'agents' not in result or not isinstance(result['agents'], dict):
                result['agents'] = {}
            result['agents'] = self._merge_agents(
                config_data['agents'],
                template_yaml.get('agents', {}) if template_yaml else {},
            )

        return result

    def _merge_providers(self, user_providers: dict, template_providers: dict) -> dict:
        """Merge user providers into template provider structure."""
        merged = {}

        # Start with all template provider keys (for structure preservation)
        for prov_key in (template_providers or {}):
            if isinstance(prov_key, str) and self._parser.DYNAMIC_KEY_PATTERN.match(prov_key):
                continue  # Skip placeholder keys — handled below
            merged[prov_key] = _deep_copy_dict(template_providers.get(prov_key, {}))

        # Merge user provider values into template structure
        for prov_name, prov_conf in (user_providers or {}).items():
            if not isinstance(prov_conf, dict):
                continue

            if prov_name in merged:
                # Existing template entry — update with user values
                target = merged[prov_name]
                self._deep_merge(target, prov_conf)
            else:
                # New provider from user config — create fresh structure with defaults
                new_entry = {}
                new_entry['type'] = prov_conf.get('type', '')
                new_entry['base_url'] = prov_conf.get('base_url', '')
                new_entry['api_key'] = prov_conf.get('api_key', '')

                # Merge model configs
                models = prov_conf.get('models', {})
                if isinstance(models, dict):
                    merged_models = {}
                    for mod_name, mod_conf in models.items():
                        if not isinstance(mod_conf, dict):
                            continue
                        merged_models[mod_name] = _deep_copy_dict(mod_conf)
                    new_entry['models'] = merged_models

                merged[prov_name] = new_entry

        return merged

    def _merge_agents(self, user_agents: dict, template_agents: dict) -> dict:
        """Merge user agents into template agent structure."""
        merged = {}

        # Start with template entries for structure
        for agent_key in (template_agents or {}):
            if isinstance(agent_key, str) and self._parser.DYNAMIC_KEY_PATTERN.match(agent_key):
                continue
            merged[agent_key] = _deep_copy_dict(template_agents.get(agent_key, {}))

        # Merge user agent values into template structure  
        for agent_name, agent_conf in (user_agents or {}).items():
            if not isinstance(agent_conf, dict):
                continue

            if agent_name in merged:
                target = merged[agent_name]
                self._deep_merge(target, agent_conf)
            else:
                # New agent — build with defaults from template + user values
                new_entry = {
                    'model': agent_conf.get('model', ''),
                    'fallback_model': agent_conf.get('fallback_model', ''),
                    'working_dir': agent_conf.get('working_dir', f'agents/{agent_name}'),
                    'load_shared_context': agent_conf.get('load_shared_context', True),
                    'telegram_token': agent_conf.get('telegram_token', ''),
                    'streaming': agent_conf.get('streaming', True),
                    'new_session_on_startup': agent_conf.get('new_session_on_startup', False),
                    'summarize_sessions_on_startup': agent_conf.get(
                        'summarize_sessions_on_startup', False
                    ),
                }

                # Merge tools if present
                tools = agent_conf.get('tools', {})
                if isinstance(tools, dict):
                    new_entry['tools'] = tools
                elif isinstance(tools, list):
                    # Convert list format to dict format
                    tool_dict = {}
                    for t in tools:
                        if isinstance(t, dict) and 'name' in t:
                            tool_dict[t['name']] = {
                                'gate_before_use': False,
                                'gate_after_use': False,
                                'keep_to_context': True,
                                'show_output': False,
                                'no_agent_response': False,
                            }
                        elif isinstance(t, str):
                            tool_dict[t] = {
                                'gate_before_use': False,
                                'gate_after_use': False,
                                'keep_to_context': True,
                                'show_output': False,
                                'no_agent_response': False,
                            }
                    new_entry['tools'] = tool_dict

                merged[agent_name] = new_entry

        return merged

    def _deep_merge(self, target: dict, source: dict):
        """Deep merge source into target in-place."""
        for key, value in source.items():
            if key in target and isinstance(target[key], dict) and isinstance(value, dict):
                self._deep_merge(target[key], value)
            else:
                target[key] = copy.deepcopy(value)


# ── Helpers ──────────────────────────────────────────────

def _resolve_dotted_path(data: dict, dotted_path: str) -> any:
    """Resolve a dotted path like 'providers.openai.models.gpt4' in a dict.

    Args:
        data: Nested dict to search
        dotted_path: Dot-separated path string

    Returns:
        Value at the path, or None if not found
    """
    parts = dotted_path.split('.')
    current = data
    for part in parts:
        if isinstance(current, dict) and part in current:
            current = current[part]
        else:
            return None
    return current


def _deep_copy_dict(data):
    """Deep copy a potentially nested dict/list structure (handles ruamel CommentedMap etc)."""
    import copy

    if isinstance(data, dict):
        result = {}
        for k, v in data.items():
            result[k] = _deep_copy_dict(v)
        return result
    elif isinstance(data, list):
        return [_deep_copy_dict(item) for item in data]
    else:
        try:
            return copy.deepcopy(data)
        except (TypeError, ValueError):
            return data
