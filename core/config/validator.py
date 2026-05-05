"""Configuration validator for CecioClaw.

Validates config.yaml against template.yaml and fills missing optional fields from defaults.yaml.
Reports errors and warnings to console.
"""

from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import yaml


class ValidationError:
    """Represents a validation error or warning."""

    def __init__(self, message: str, field: str = None, severity: str = "error"):
        self.message = message
        self.field = field
        self.severity = severity  # "error" or "warning"


class ConfigValidator:
    """Validates configuration against template and defaults."""

    def __init__(self, config_path):
        self.config_path = Path(config_path)
        self.template_path = Path(__file__).parent / "template.yaml"
        self.defaults_path = Path(__file__).parent / "defauts.yaml"
        self.errors: List[ValidationError] = []
        self.data: Dict[str, Any] = {}
        self._config_raw: Dict[str, Any] = {}
        self._template: Dict[str, Any] = {}
        self._defaults: Dict[str, Any] = {}

    def load_all(self) -> Dict[str, Any]:
        """Load and parse config, template, and defaults files."""
        try:
            with open(self.config_path, "r", encoding="utf-8") as f:
                raw = yaml.safe_load(f)
            self._config_raw = raw if isinstance(raw, dict) else {}
        except yaml.YAMLError as e:
            raise Exception(
                f"Invalid YAML syntax in config file: {e}"
            )

        try:
            with open(self.template_path, "r", encoding="utf-8") as f:
                self._template = yaml.safe_load(f) or {}
        except Exception as e:
            raise Exception(
                f"Failed to load template: {e}"
            )

        try:
            with open(self.defaults_path, "r", encoding="utf-8") as f:
                self._defaults = yaml.safe_load(f) or {}
        except Exception as e:
            raise Exception(
                f"Failed to load defaults: {e}"
            )

        return self._config_raw

    def validate(self, config_data):
        """Run full validation pipeline.

        Returns (is_valid, list_of_errors).
        Warnings are included but don't invalidate the config.
        """
        self.errors = []
        self.data = dict(config_data)

        # Phase 1: Check structural placeholders
        self._validate_required_sections()

        # Phase 2: Validate providers
        self._validate_providers()

        # Phase 3: Validate agents
        self._validate_agents()

        # Phase 4: Check for unknown fields (against defaults)
        self._check_unknown_fields()

        # Phase 5: Cross-reference references
        self._cross_reference()

        is_valid = not any(e.severity == "error" for e in self.errors)
        return is_valid, self.errors

    def fill_defaults(self):
        """Fill missing optional fields with defaults. Modifies self.data in place."""
        data = self.data
        defaults = self._defaults

        # Fill global defaults (none expected, but safe to have)
        if "global" in data and isinstance(data["global"], dict):
            for key, value in defaults.get("global", {}).items():
                if key not in data["global"]:
                    data["global"][key] = value

        # Fill provider defaults
        providers = data.get("providers", {})
        provider_defaults = defaults.get("providers._defaults_", {})

        for provider_name, provider_data in providers.items():
            if isinstance(provider_data, dict):
                self._fill_dict_defaults(provider_data, provider_defaults)

                # Fill model defaults
                models = provider_data.get("models", {})
                model_defaults = defaults.get("providers.models._defaults_", defaults.get("models", {}))

                for model_name, model_data in models.items():
                    if isinstance(model_data, dict):
                        self._fill_dict_defaults(model_data, model_defaults)

        # Fill agent defaults
        agents = data.get("agents", {})
        agent_defaults = defaults.get("agents._defaults_", {})

        for agent_name, agent_data in agents.items():
            if isinstance(agent_data, dict):
                self._fill_dict_defaults(agent_data, agent_defaults)

                # Fill tool defaults
                tools = agent_data.get("tools", {})
                tool_defaults = defaults.get("agents.tools._defaults_", defaults.get("tools", {}))

                for tool_name, tool_data in tools.items():
                    if isinstance(tool_data, dict):
                        self._fill_dict_defaults(tool_data, tool_defaults)

        return self.data

    def _validate_required_sections(self):
        """Check that required top-level sections exist."""
        data = self.data

        # Check global section with required fields
        if "global" not in data or not isinstance(data.get("global"), dict):
            self.errors.append(ValidationError(
                message="Missing 'global' section in config",
                field="global",
                severity="error"
            ))
            return

        global_data = data["global"]

        # Check required global fields
        template_global = self._template.get("global", {})
        for key, value in template_global.items():
            if isinstance(value, str) and self._is_placeholder(value):
                if key not in global_data:
                    self.errors.append(ValidationError(
                        message=f"Missing required field 'global.{key}'",
                        field=f"global.{key}",
                        severity="error"
                    ))

    def _validate_providers(self):
        """Validate providers section against template."""
        data = self.data
        providers = data.get("providers", {})

        if not isinstance(providers, dict):
            self.errors.append(ValidationError(
                message="'providers' must be a mapping",
                field="providers",
                severity="error"
            ))
            return

        # Template requires at least one provider (<_provider_name_>)
        template_providers = self._template.get("providers", {})
        has_repeatable_slot = any(
            isinstance(k, str) and self._is_repeatable_placeholder(k) for k in template_providers.keys()
        )

        if has_repeatable_slot and not providers:
            self.errors.append(ValidationError(
                message="At least one provider must be declared",
                field="providers",
                severity="error"
            ))
            return

        # Get template provider structure from the repeatable slot
        template_provider = {}
        for key, value in template_providers.items():
            if isinstance(key, str) and self._is_repeatable_placeholder(key):
                template_provider = value
                break

        provider_defaults = self._defaults.get("providers._defaults_", {})

        for name, provider_data in providers.items():
            prefix = f"providers.{name}"

            if not isinstance(provider_data, dict):
                self.errors.append(ValidationError(
                    message=f"Provider '{name}' must be a mapping",
                    field=prefix,
                    severity="error"
                ))
                continue

            # Check required fields from template
            for key, value in template_provider.items():
                if isinstance(value, str) and self._is_placeholder(value):
                    if key not in provider_data:
                        self.errors.append(ValidationError(
                            message=f"Missing required field '{prefix}.{key}'",
                            field=f"{prefix}.{key}",
                            severity="error"
                        ))

            # Check models section (required to have at least one)
            template_models = template_provider.get("models", {})
            has_model_slot = any(
                isinstance(k, str) and self._is_repeatable_placeholder(k)
                for k in template_models.keys()
            )

            if "models" not in provider_data:
                self.errors.append(ValidationError(
                    message=f"Provider '{name}' missing 'models' section",
                    field=f"{prefix}.models",
                    severity="error"
                ))
            elif has_model_slot:
                models = provider_data["models"]
                if not isinstance(models, dict) or len(models) == 0:
                    self.errors.append(ValidationError(
                        message=f"Provider '{name}' must have at least one model",
                        field=f"{prefix}.models",
                        severity="error"
                    ))

                # Get template model structure
                template_model = {}
                for k, v in template_models.items():
                    if self._is_repeatable_placeholder(k) and isinstance(v, dict):
                        template_model = v
                        break

                # Validate each model
                for model_name, model_data in models.items():
                    model_prefix = f"{prefix}.models.{model_name}"

                    if not isinstance(model_data, dict):
                        self.errors.append(ValidationError(
                            message=f"Model '{model_name}' must be a mapping",
                            field=model_prefix,
                            severity="error"
                        ))
                        continue

                    # Check required model fields
                    for key, value in template_model.items():
                        if isinstance(value, str) and self._is_placeholder(key):
                            if key not in model_data:
                                self.errors.append(ValidationError(
                                    message=f"Missing required field '{model_prefix}.{key}'",
                                    field=f"{model_prefix}.{key}",
                                    severity="error"
                                ))

    def _validate_agents(self):
        """Validate agents section against template."""
        data = self.data
        agents = data.get("agents", {})

        if not isinstance(agents, dict):
            self.errors.append(ValidationError(
                message="'agents' must be a mapping",
                field="agents",
                severity="error"
            ))
            return

        # Template requires at least one agent (<_agent_name_>)
        template_agents = self._template.get("agents", {})

        if not agents:
            self.errors.append(ValidationError(
                message="At least one agent must be declared",
                field="agents",
                severity="error"
            ))
            return

        # Get template agent structure
        template_agent = {}
        for key, value in template_agents.items():
            if isinstance(key, str) and self._is_repeatable_placeholder(key):
                template_agent = value
                break

        agent_defaults = self._defaults.get("agents._defaults_", {})

        for name, agent_data in agents.items():
            prefix = f"agents.{name}"

            if not isinstance(agent_data, dict):
                self.errors.append(ValidationError(
                    message=f"Agent '{name}' must be a mapping",
                    field=prefix,
                    severity="error"
                ))
                continue

            # Validate tools section structure (if present)
            template_tools = template_agent.get("tools", {})
            if "tools" in agent_data:
                tools = agent_data["tools"]
                if not isinstance(tools, dict):
                    self.errors.append(ValidationError(
                        message=f"Agent '{name}' tools must be a mapping",
                        field=f"{prefix}.tools",
                        severity="error"
                    ))

    def _check_unknown_fields(self):
        """Check for fields that don't exist in template or defaults."""
        self._check_section_unknowns(
            path="",
            config_data=self.data,
            known_keys=set(self._template.keys()),
            defaults_path=None
        )

    def _check_section_unknowns(self, path, config_data,
                                 known_keys, defaults_path):
        """Recursively check for unknown fields."""
        if not isinstance(config_data, dict):
            return

        available_defaults = self._get_available_defaults(defaults_path) if defaults_path else {}

        for key in config_data.keys():
            current_path = f"{path}.{key}" if path else key

            # Check if key is known from template or has a default
            if key not in known_keys and key not in available_defaults:
                self.errors.append(ValidationError(
                    message=f"Unknown field '{current_path}' - not in template or defaults",
                    field=current_path,
                    severity="warning"
                ))

    def _cross_reference(self):
        """Cross-reference references between config sections."""
        data = self.data
        global_data = data.get("global", {})

        # Check default_agent exists in agents section
        default_agent = global_data.get("default_agent")
        if default_agent:
            agents = data.get("agents", {})
            if default_agent not in agents:
                self.errors.append(ValidationError(
                    message=f"Default agent '{default_agent}' not found in agents section",
                    field="global.default_agent",
                    severity="error"
                ))

        # Check default_model references valid provider/model
        default_model = global_data.get("default_model")
        if default_model:
            self._validate_model_ref(default_model, "global.default_model")

        # Check agent model references
        agents = data.get("agents", {})
        for name, agent_data in agents.items():
            if isinstance(agent_data, dict):
                model = agent_data.get("model")
                if model:
                    self._validate_model_ref(model, f"agents.{name}.model")

                fallback = agent_data.get("fallback_model")
                if fallback:
                    self._validate_model_ref(fallback, f"agents.{name}.fallback_model")

    def _validate_model_ref(self, ref, field_path):
        """Validate that a model reference (provider/model) exists."""
        parts = ref.split("/", 1)
        if len(parts) != 2:
            self.errors.append(ValidationError(
                message=f"Invalid model reference '{ref}' - expected format 'provider_name/model_name'",
                field=field_path,
                severity="error"
            ))
            return

        provider_name, model_name = parts
        providers = self.data.get("providers", {})

        if provider_name not in providers:
            self.errors.append(ValidationError(
                message=f"Provider '{provider_name}' not found for model reference '{ref}'",
                field=field_path,
                severity="error"
            ))
            return

        models = providers[provider_name].get("models", {})
        if model_name not in models:
            self.errors.append(ValidationError(
                message=f"Model '{model_name}' not found in provider '{provider_name}'",
                field=field_path,
                severity="error"
            ))

    def _fill_dict_defaults(self, target, defaults):
        """Fill missing keys in target with values from defaults."""
        for key, value in defaults.items():
            if key not in target:
                target[key] = value

    def _get_available_defaults(self, path):
        """Get all available default field names at a given path."""
        result = set()
        parts = path.split(".")
        current = self._defaults

        for part in parts:
            if isinstance(current, dict) and part in current:
                current = current[part]
            else:
                return result

        if isinstance(current, dict):
            result.update(current.keys())

        return result

    def _is_placeholder(self, value):
        """Check if a value is a placeholder."""
        return (
            isinstance(value, str) and
            value.startswith("<") and
            value.endswith(">")
        )

    def _is_repeatable_placeholder(self, value):
        """Check if a string is a repeatable placeholder (<_slot_> pattern)."""
        inner = value[1:-1]  # Strip < >
        return inner.startswith("_") and inner.endswith("_")


def print_validation_results(is_valid, errors):
    """Print validation results to console."""
    prefix_color_red = "\033[91m"   # ANSI red
    prefix_color_yellow = "\033[93m"  # ANSI yellow
    reset = "\033[0m"

    print("\n" + "=" * 60)
    print("CONFIG VALIDATION RESULTS")
    print("=" * 60)

    if not errors:
        print(f"{reset}No issues found.")
        return

    error_count = sum(1 for e in errors if e.severity == "error")
    warning_count = sum(1 for e in errors if e.severity == "warning")

    for error in errors:
        severity_marker = f"[ERROR] {prefix_color_red}" if error.severity == "error" else f"[WARNING] {prefix_color_yellow}"
        field_info = f" (field: {error.field})" if error.field else ""
        print(f"{severity_marker}{error.message}{field_info}{reset}")

    print("\n" + "-" * 60)
    status = "VALID OK" if is_valid else "INVALID X"
    print(f"Status: {status} ({error_count} errors, {warning_count} warnings)")
    print("-" * 60 + "\n")


def lookup_value(config_data, defaults, path):
    """Hierarchical lookup for a configuration value.

    Searches in order:
    1) Exact match in config
    2) Default from _defaults_ sections
    3) Legacy flat defaults

    Raises KeyError if not found.
    """
    parts = path.split(".")

    # Navigate through config first
    current = config_data
    for part in parts:
        if isinstance(current, dict) and part in current:
            current = current[part]
        else:
            break

    # If we reached a leaf but it's None/missing, try defaults
    if not current or (isinstance(current, dict) and len(parts) > 1):
        # Try hierarchical defaults
        default_value = _lookup_in_defaults(defaults, path)

        if default_value is not None:
            return default_value

    raise KeyError(f"No value found at path '{path}'")


def _lookup_in_defaults(defaults, path):
    """Search for a value in the defaults hierarchy."""
    parts = path.split(".")

    # Try exact hierarchical match with _defaults_ support
    current = defaults
    for part in parts:
        if isinstance(current, dict):
            # Check direct key
            if part in current:
                current = current[part]
            else:
                return None

    if not isinstance(current, dict) and current is not None:
        return current

    return None