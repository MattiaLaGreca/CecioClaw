"""Validation logic for CecioClaw configuration."""

import logging
from typing import Any, Dict, List, Optional

from .schema import CONFIG_SCHEMA
from core.common import ConfigError

logger = logging.getLogger(__name__)


class ConfigValidator:
    """Schema-driven validation with uniqueness and reference checks."""

    def __init__(self):
        self.data: Dict[str, Any] = {}

    def validate(self, data: Dict[str, Any]) -> None:
        """Validate config data against CONFIG_SCHEMA. Raises ConfigError on failure."""
        errors: List[str] = []

        def add(path: str, msg: str):
            errors.append(f"  - {path}: {msg}")

        def type_name(t: Any) -> str:
            if isinstance(t, tuple):
                return " | ".join(x.__name__ for x in t)
            return t.__name__

        def check_type(path: str, value: Any, expected_type: Any):
            if expected_type is None:
                return
            if value is None:
                return
            
            # Permetti int dove ci si aspetta float (YAML parserebbe 1.0 come float, ma 1 come int)
            if expected_type in (float,) and isinstance(value, int):
                return  # int è un sotto-tipo accettabile di float qui
            
            if not isinstance(value, expected_type):
                add(
                    path,
                    f"tipo non valido: atteso {type_name(expected_type)}, "
                    f"trovato {type(value).__name__} con valore {value!r}"
                )

        logger.debug("Inizio validazione config.")

        if not isinstance(data, dict):
            raise ConfigError(
                f"Config root non valida: atteso dict, trovato {type(data).__name__}."
            )

        # ------------------------------------------------------------------
        # Global fields: nel tuo template sono top-level, NON sotto "global".
        # ------------------------------------------------------------------
        if isinstance(data.get("global"), dict):
            add(
                "global",
                "sezione non supportata in questo formato: i campi globali "
                "devono stare al root del file, es. default_agent:, provider:, model:"
            )

        for key, field in CONFIG_SCHEMA["global"].items():
            path = key
            required = field.get("required", False)
            expected = field.get("type")

            if required and key not in data:
                add(path, "campo obbligatorio mancante")
                continue

            if key in data:
                check_type(path, data[key], expected)

        # ------------------------------------------------------------------
        # Providers
        # ------------------------------------------------------------------
        providers = data.get("providers")
        if not isinstance(providers, dict):
            add("providers", "campo mancante o non valido: atteso dizionario")
            providers = {}

        seen_model_keys: Dict[str, str] = {}     # chiave-modello (nome) -> path già visto
        available_model_keys = set()

        def _has_valid_id(model_def: Any) -> bool:
            if not isinstance(model_def, dict):
                return False
            mid = model_def.get("id")
            return isinstance(mid, str) and mid.strip() != ""

        for prov_name, prov_cfg in providers.items():
            prov_path = f"providers.{prov_name}"

            if not isinstance(prov_cfg, dict):
                add(prov_path, f"atteso dizionario, trovato {type(prov_cfg).__name__}")
                continue

            for field_name, field in CONFIG_SCHEMA["providers"]["provider_fields"].items():
                field_path = f"{prov_path}.{field_name}"
                required = field.get("required", False)
                expected = field.get("type")

                if required and field_name not in prov_cfg:
                    add(field_path, "campo obbligatorio mancante")
                    continue

                if field_name in prov_cfg:
                    check_type(field_path, prov_cfg[field_name], expected)

            models = prov_cfg.get("models")
            if not isinstance(models, dict):
                add(f"{prov_path}.models", "campo mancante o non valido: atteso dizionario")
                continue

            for model_key, model_def in models.items():
                model_path = f"{prov_path}.models.{model_key}"
                available_model_keys.add(model_key)

                if not isinstance(model_def, dict):
                    add(model_path, f"atteso dizionario, trovato {type(model_def).__name__}")
                    continue

                model_fields = CONFIG_SCHEMA["providers"]["models_section"]["model_fields"]

                for field_name, field in model_fields.items():
                    field_path = f"{model_path}.{field_name}"
                    required = field.get("required", False)
                    expected = field.get("type")

                    if required and field_name not in model_def:
                        add(field_path, "campo obbligatorio mancante")
                        continue

                    if field_name in model_def:
                        check_type(field_path, model_def[field_name], expected)

                declared_provider = model_def.get("provider")
                if declared_provider is not None and declared_provider != prov_name:
                    add(
                        f"{model_path}.provider",
                        f"provider dichiarato {declared_provider!r}, "
                        f"ma il modello è sotto {prov_name!r}"
                    )

                # ── NUOVA LOGICA ──────────────────────────────────────
                if _has_valid_id(model_def):
                    if model_key in seen_model_keys:
                        add(
                            model_path,
                            f"nome modello duplicato {model_key!r}; "
                            f"già definito in {seen_model_keys[model_key]}. "
                            f"Le chiavi-modello devono essere uniche globalmente."
                        )
                    else:
                        seen_model_keys[model_key] = model_path
                # ──────────────────────────────────────────────────────

        # ------------------------------------------------------------------
        # Agents
        # ------------------------------------------------------------------
        agents = data.get("agents")
        if not isinstance(agents, dict):
            add("agents", "campo mancante o non valido: atteso dizionario")
            agents = {}

        for agent_name, agent_cfg in agents.items():
            agent_path = f"agents.{agent_name}"

            if not isinstance(agent_cfg, dict):
                add(agent_path, f"atteso dizionario, trovato {type(agent_cfg).__name__}")
                continue

            config_sec = agent_cfg.get("config")
            if not isinstance(config_sec, dict):
                add(f"{agent_path}.config", "campo mancante o non valido: atteso dizionario")
                config_sec = {}

            for field_name, field in CONFIG_SCHEMA["agents"]["agent_fields"]["config"].items():
                field_path = f"{agent_path}.config.{field_name}"
                required = field.get("required", False)
                expected = field.get("type")

                if required and field_name not in config_sec:
                    add(field_path, "campo obbligatorio mancante")
                    continue

                if field_name in config_sec:
                    value = config_sec[field_name]

                    # Caso speciale: shared_directories può essere stringa perché poi viene normalizzata.
                    if field_name == "shared_directories" and isinstance(value, str):
                        logger.debug(
                            "%s: valore stringa accettato temporaneamente; verrà normalizzato in lista.",
                            field_path
                        )
                        continue

                    # Caso speciale: alcuni bool possono essere None per indicare fallback globale.
                    if value is None and field.get("default") is None:
                        continue

                    check_type(field_path, value, expected)

            models_sec = agent_cfg.get("models")
            if not isinstance(models_sec, dict):
                add(f"{agent_path}.models", "campo mancante o non valido: atteso dizionario")
                models_sec = {}

            for field_name, field in CONFIG_SCHEMA["agents"]["agent_fields"]["models"].items():
                field_path = f"{agent_path}.models.{field_name}"
                required = field.get("required", False)
                expected = field.get("type")

                if required and field_name not in models_sec:
                    add(field_path, "campo obbligatorio mancante")
                    continue

                if field_name in models_sec:
                    value = models_sec[field_name]

                    if value is None and field.get("default") is None:
                        continue

                    check_type(field_path, value, expected)

            model_key = models_sec.get("model")
            if model_key and model_key not in available_model_keys:
                add(
                    f"{agent_path}.models.model",
                    f"modello {model_key!r} non definito in providers.*.models"
                )

            fallback_key = models_sec.get("fallback_model")
            if fallback_key and fallback_key not in available_model_keys:
                add(
                    f"{agent_path}.models.fallback_model",
                    f"modello fallback {fallback_key!r} non definito in providers.*.models"
                )

            tools = agent_cfg.get("tools", [])
            if tools is None:
                tools = []

            if not isinstance(tools, list):
                add(f"{agent_path}.tools", f"atteso lista, trovato {type(tools).__name__}")
            else:
                for idx, tool in enumerate(tools):
                    tool_path = f"{agent_path}.tools[{idx}]"

                    if not isinstance(tool, dict):
                        add(tool_path, f"atteso dizionario, trovato {type(tool).__name__}")
                        continue

                    tool_fields = CONFIG_SCHEMA["agents"]["agent_fields"]["tools"]["tool_fields"]

                    for field_name, field in tool_fields.items():
                        field_path = f"{tool_path}.{field_name}"
                        required = field.get("required", False)
                        expected = field.get("type")

                        if required and field_name not in tool:
                            add(field_path, "campo obbligatorio mancante")
                            continue

                        if field_name in tool:
                            check_type(field_path, tool[field_name], expected)

        if errors:
            logger.debug("Validazione config fallita con %d errore/i.", len(errors))
            raise ConfigError(
                "Configurazione non valida:\n" + "\n".join(errors)
            )

        logger.debug(
            "Validazione config completata con successo. providers=%d, models=%d, agents=%d",
            len(providers),
            len(available_model_keys),
            len(agents),
        )
