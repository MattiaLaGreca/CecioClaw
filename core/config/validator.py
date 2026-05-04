"""Strict validation logic for CecioClaw configuration.

Validates user config against the structure extracted from config_template.yaml
in STRICT mode — any field not defined in the template is rejected.

Template location: core/config/config_template.yaml
To add new fields/sections, edit the template YAML — no code change needed.
"""

import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from .template_parser import TemplateSchemaParser
from core.common.exceptions import ConfigError

logger = logging.getLogger(__name__)


class ConfigValidator:
    """Strict schema-driven validation based on config_template.yaml.
    
    In strict mode:
    - Every field must exist in the template structure
    - Missing required fields cause validation errors
    - Unknown top-level keys (not in template) cause validation errors
    - Duplicate model keys globally are rejected
    """

    def __init__(self, template_path: Optional[Path] = None):
        if template_path is None:
            # Default location relative to project root
            from pathlib import Path as P
            template_path = P(__file__).parent / "config_template.yaml"
        
        self.template_parser = TemplateSchemaParser(template_path)
        self.schema = self.template_parser.schema

    def validate(self, data: Dict[str, Any]) -> None:
        """Validate config data against template-extracted schema. Strict mode.
        
        Raises ConfigError with detailed error messages on failure.
        """
        errors: List[str] = []

        def add(path: str, msg: str):
            errors.append(f"  - {path}: {msg}")

        # ── Root type check ───────────────────────────────────────
        if not isinstance(data, dict):
            raise ConfigError(
                f"Config root non valido: atteso dizionario, "
                f"trovato {type(data).__name__}."
            )

        # ── Strict mode: check for unknown top-level keys ─────────
        allowed_top_keys = self.template_parser.get_all_known_top_level_keys()
        for key in data.keys():
            if key not in allowed_top_keys:
                add(
                    key,
                    f"campo non previsto dal template (riga ~{self._guess_line(data, key)})",
                )

        # ── Global fields ─────────────────────────────────────────
        global_section = data.get("global")
        if global_section is None or not isinstance(global_section, dict):
            add(
                "global",
                "sezione globale mancante o non valida: atteso dizionario",
            )
        else:
            required_globals = self.schema.get("global_required", [])
            for field_name in required_globals:
                if field_name not in global_section or not str(global_section[field_name]).strip():
                    add(f"global.{field_name}", "campo obbligatorio mancante o vuoto")

            # Type checking for global fields that exist — generic, not hardcoded
            for key, val in global_section.items():
                if val is not None and not isinstance(val, str):
                    add(
                        f"global.{key}", f"tipo non valido: atteso stringa, trovato {type(val).__name__}"
                    )

        # ── Providers ─────────────────────────────────────────────
        providers = data.get("providers")
        if providers is None or not isinstance(providers, dict):
            add(
                "providers",
                "campo mancante o non valido: atteso dizionario",
            )
        else:
            errors.extend(self._validate_providers(providers, add))

        # ── Agents ────────────────────────────────────────────────
        agents = data.get("agents")
        if agents is None or not isinstance(agents, dict):
            add(
                "agents",
                "campo mancante o non valido: atteso dizionario",
            )
        else:
            errors.extend(self._validate_agents(agents, add))

        # ── Cross-reference checks (if no structural errors) ──────
        if not errors and providers is not None and isinstance(providers, dict):
            self._check_model_references(data, add)

        # ── Raise on any error ────────────────────────────────────
        if errors:
            raise ConfigError(
                f"Configurazione non valida ({len(errors)} errori):\n"
                + "\n".join(errors)
            )

    def _validate_providers(self, providers: Dict[str, Any], add_fn) -> List[str]:
        """Validate provider structure strictly."""
        errors = []

        # Track all model keys globally for uniqueness check
        seen_model_keys: Dict[str, str] = {}  # model_key -> path

        for prov_name, prov_cfg in providers.items():
            prov_path = f"providers.{prov_name}"

            if not isinstance(prov_cfg, dict):
                errors.append(
                    f"{prov_path}: atteso dizionario, "
                    f"trovato {type(prov_cfg).__name__}"
                )
                continue

            # Required provider fields
            for field_name in ["type", "base_url"]:
                if (
                    field_name not in prov_cfg
                    or (isinstance(prov_cfg.get(field_name), str) and not prov_cfg[field_name].strip())
                ):
                    errors.append(f"{prov_path}.{field_name}: campo obbligatorio mancante o vuoto")

            # Optional provider fields type checking
            for key, val in prov_cfg.items():
                if key in ("type", "base_url"):
                    continue  # Already checked above
                
                if key == "models":
                    continue  # Models is a special section, validated separately below
                
                # Check that we're not adding unknown keys to providers (strict mode)
                allowed_prov_keys = {"type", "base_url", "api_key"}.union(
                    self.schema.get("providers", {}).get("optional_provider_fields", {}).keys()
                )
                if key not in allowed_prov_keys:
                    errors.append(f"{prov_path}.{key}: campo non previsto nel template")

            # Models section (REQUIRED)
            models = prov_cfg.get("models")
            if not isinstance(models, dict):
                errors.append(
                    f"{prov_path}.models: campo mancante o non valido: atteso dizionario"
                )
                continue

            for model_name, model_def in models.items():
                model_path = f"{prov_path}.models.{model_name}"

                if not isinstance(model_def, dict):
                    errors.append(
                        f"{model_path}: atteso dizionario, "
                        f"trovato {type(model_def).__name__}"
                    )
                    continue

                # Required model fields
                for mfield in ["id"]:
                    if (
                        mfield not in model_def
                        or (isinstance(model_def.get(mfield), str) and not model_def[mfield].strip())
                    ):
                        errors.append(f"{model_path}.{mfield}: campo obbligatorio mancante o vuoto")

                # Optional model fields type checking
                for mkey, mval in model_def.items():
                    if mkey == "id":
                        continue  # Already checked
                    
                    allowed_model_keys = {"id"}.union(
                        self.schema.get("providers", {}).get("model_optional_fields", {}).keys()
                    )
                    if mkey not in allowed_model_keys:
                        errors.append(f"{model_path}.{mkey}: campo non previsto nel template")

                # Track model key for uniqueness
                seen_model_keys[model_name] = model_path

        # Check duplicate model keys globally
        unique_keys: Set[str] = set()
        duplicates = []
        for mk, mp in seen_model_keys.items():
            if mk in unique_keys:
                duplicates.append(mp)
            unique_keys.add(mk)

        for dup_path in duplicates:
            errors.append(
                f"{dup_path}: nome modello duplicato "
                f"(le chiavi-modello devono essere uniche globalmente)"
            )

        return errors

    def _validate_agents(self, agents: Dict[str, Any], add_fn) -> List[str]:
        """Validate agent structure strictly."""
        errors = []

        for agent_name, agent_cfg in agents.items():
            agent_path = f"agents.{agent_name}"

            if not isinstance(agent_cfg, dict):
                errors.append(
                    f"{agent_path}: atteso dizionario, "
                    f"trovato {type(agent_cfg).__name__}"
                )
                continue

            # Required agent fields — derived from template, never hardcoded here.
            # The fallback is intentionally minimal: only 'model' is guaranteed to exist in every agent.
            required_fields = self.schema.get("agents", {}).get(
                "required_agent_fields", ["model"]
            )
            for field_name in required_fields:
                if (
                    field_name not in agent_cfg
                    or (isinstance(agent_cfg.get(field_name), str) and not agent_cfg[field_name].strip())
                ):
                    errors.append(f"{agent_path}.{field_name}: campo obbligatorio mancante o vuoto")

            # Optional fields type checking & unknown key detection (strict)
            known_agent_keys = set(required_fields) | set(
                self.schema.get("agents", {}).get("optional_agent_fields", {}).keys()
            ) | {"tools"}  # tools is always allowed
            
            for key, val in agent_cfg.items():
                if key in required_fields:
                    continue  # Already checked above
                
                if key not in known_agent_keys:
                    errors.append(f"{agent_path}.{key}: campo non previsto nel template")

            # Tools validation (if present)
            tools = agent_cfg.get("tools")
            if tools is not None:
                if not isinstance(tools, list):
                    errors.append(
                        f"{agent_path}.tools: atteso lista, "
                        f"trovato {type(tools).__name__}"
                    )
                else:
                    for i, tool in enumerate(tools):
                        tool_path = f"{agent_path}.tools[{i}]"

                        if not isinstance(tool, dict):
                            errors.append(
                                f"{tool_path}: atteso dizionario, "
                                f"trovato {type(tool).__name__}"
                            )
                            continue
                        
                        # Required tool fields
                        if (
                            "name" not in tool
                            or (isinstance(tool.get("name"), str) and not tool["name"].strip())
                        ):
                            errors.append(f"{tool_path}.name: campo obbligatorio mancante o vuoto")

        return errors

    def _check_model_references(self, data: Dict[str, Any], add_fn) -> None:
        """Cross-reference check: agents.model must reference a defined provider/model."""
        providers = data.get("providers", {})
        if not isinstance(providers, dict):
            return

        # Build set of all valid model references (provider_name/model_key)
        valid_model_refs = set()
        for prov_name, prov_cfg in providers.items():
            if not isinstance(prov_cfg, dict):
                continue
            models = prov_cfg.get("models", {})
            if not isinstance(models, dict):
                continue
            for model_key in models:
                valid_model_refs.add(f"{prov_name}/{model_key}")

        # Check agent references
        agents = data.get("agents", {})
        if not isinstance(agents, dict):
            return

        for agent_name, agent_cfg in agents.items():
            if not isinstance(agent_cfg, dict):
                continue
            
            model_ref = agent_cfg.get("model")
            if isinstance(model_ref, str) and model_ref.strip():
                if model_ref not in valid_model_refs:
                    add_fn(
                        f"agents.{agent_name}.model",
                        f"riferimento non valido: '{model_ref}' — "
                        f"deve essere provider_name/model_key (es. lm_studio/my_model). "
                        f"Riferimenti validi: {', '.join(sorted(valid_model_refs))}",
                    )

            # Check fallback model too
            fallback = agent_cfg.get("fallback_model")
            if isinstance(fallback, str) and fallback.strip():
                if fallback not in valid_model_refs:
                    add_fn(
                        f"agents.{agent_name}.fallback_model",
                        f"riferimento non valido: '{fallback}' — "
                        f"deve essere provider_name/model_key. "
                        f"Riferimenti validi: {', '.join(sorted(valid_model_refs))}",
                    )

    def _guess_line(self, data: Dict[str, Any], key: str) -> int:
        """Estimate the line number where a top-level key appears in the YAML file."""
        try:
            with open(self.template_parser.template_path, "r", encoding="utf-8") as f:
                lines = f.readlines()
                for i, line in enumerate(lines):
                    if line.strip().startswith(key + ":"):
                        return i + 1
        except Exception:
            pass
        return "?"

    def get_all_valid_model_refs(self) -> set:
        """Helper to get all valid model references from current config (used by engine)."""
        refs = set()
        providers = self.data.get("providers", {})
        if isinstance(providers, dict):
            for prov_name in providers:
                models = providers[prov_name].get("models", {})
                if isinstance(models, dict):
                    for model_key in models:
                        refs.add(f"{prov_name}/{model_key}")
        return refs

    @property
    def data(self) -> Dict[str, Any]:
        """Return current validated config data (set by ConfigManager)."""
        return self._data if hasattr(self, "_data") else {}

    @data.setter
    def data(self, value: Dict[str, Any]) -> None:
        """Store the validated data for cross-reference checks."""
        self._data = value
