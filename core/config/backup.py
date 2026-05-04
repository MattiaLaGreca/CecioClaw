"""Backup, restore and integrity management for CecioClaw configuration.

Uses ruamel.yaml round-trip to preserve template comments when generating configs.
Template location: core/config/config_template.yaml
To add new fields/sections, edit the template YAML — no code change needed.
"""

import yaml
from pathlib import Path
from typing import Any, Dict, Optional
from datetime import datetime
import logging
import shutil
import hashlib
import copy

from .template_generator import TemplateGenerator
from core.common.exceptions import ConfigError

logger = logging.getLogger(__name__)


class ConfigBackupManager:
    """Manages config.yaml with backup chain, auto-restoration and template generation."""

    def __init__(self, config_path: Path):
        self.path = config_path
        self.data: Dict[str, Any] = {}

    # ── Helpers ────────────────────────────────────────

    def _file_debug_info(self, filepath: Path) -> str:
        """Returns useful debug info about a config file."""
        try:
            stat = filepath.stat()
            digest = hashlib.sha256(filepath.read_bytes()).hexdigest()[:16]
            mtime = datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds")
            return (
                f"path={filepath}, "
                f"size={stat.st_size} bytes, "
                f"mtime={mtime}, "
                f"sha256={digest}"
            )
        except Exception as e:
            return f"path={filepath}, debug_info_unavailable={e}"

    def _load_yaml(self, filepath: Path) -> Dict[str, Any]:
        """Attempts to load a YAML file with detailed parsing errors."""
        logger.debug("Caricamento YAML: %s", self._file_debug_info(filepath))

        try:
            with open(filepath, "r", encoding="utf-8") as f:
                loaded = yaml.safe_load(f)

            if loaded is None:
                logger.debug(
                    "YAML vuoto in '%s'; interpretato come dizionario vuoto.", filepath
                )
                return {}

            if not isinstance(loaded, dict):
                raise ConfigError(
                    f"Root YAML non valido in '{filepath}': atteso oggetto/dizionario, "
                    f"trovato {type(loaded).__name__}."
                )

            return loaded

        except yaml.YAMLError as e:
            mark = getattr(e, "problem_mark", None)
            if mark is not None:
                location = f"linea {mark.line + 1}, colonna {mark.column + 1}"
            else:
                location = "posizione sconosciuta"

            raise ConfigError(
                f"Errore YAML in '{filepath}' alla {location}: {e}"
            ) from e

        except OSError as e:
            raise ConfigError(f"Impossibile leggere '{filepath}': {e}") from e

    def _save_backup(self) -> None:
        """Saves a .bak copy of the current valid configuration."""
        bak_path = Path(str(self.path) + ".bak")

        try:
            if self.path.exists():
                shutil.copy2(self.path, bak_path)
                logger.debug(
                    "Backup config creato: '%s' -> '%s'.", self.path, bak_path
                )
            else:
                with open(bak_path, "w", encoding="utf-8") as f:
                    yaml.dump(
                        self.data,
                        f,
                        allow_unicode=True,
                        default_flow_style=False,
                        sort_keys=False,
                    )

                logger.debug("Backup config scritto da self.data in '%s'.", bak_path)

        except Exception as e:
            logger.warning("Failed to create backup at '%s': %s", bak_path, e)

    def _save_discarded_config(
        self,
        filepath: Path,
        data: Any,
        label: str = "incompatible",
        reason: Optional[str] = None,
    ) -> Optional[Path]:
        """Saves a copy of a discarded config file for later inspection."""
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        target_path = Path(f"{filepath}.{label}.{timestamp}")
        reason_path = Path(f"{target_path}.reason.txt")

        try:
            if filepath.exists():
                shutil.copy2(filepath, target_path)
            else:
                with open(target_path, "w", encoding="utf-8") as f:
                    yaml.dump(
                        data,
                        f,
                        allow_unicode=True,
                        default_flow_style=False,
                        sort_keys=False,
                    )

            reason_text = reason or "Motivo non specificato."
            reason_path.write_text(
                "\n".join(
                    [
                        "Config scartata",
                        "================",
                        f"Originale: {filepath}",
                        f"Salvata in: {target_path}",
                        f"Timestamp: {datetime.now().isoformat(timespec='seconds')}",
                        "",
                        "Debug originale:",
                        (
                            self._file_debug_info(filepath)
                            if filepath.exists()
                            else "file originale non esistente"
                        ),
                        "",
                        "Motivo:",
                        reason_text,
                        "",
                    ]
                ),
                encoding="utf-8",
            )

            logger.warning(
                "Config scartata salvata in '%s'. Motivo salvato in '%s'.",
                target_path,
                reason_path,
            )
            return target_path

        except Exception as e:
            logger.warning(
                "Impossibile salvare config scartata da '%s' a '%s': %s",
                filepath,
                target_path,
                e,
            )
            return None

    def try_restore_backup(self, bak_path: Path) -> Optional[Dict[str, Any]]:
        """Tenta di ripristinare il config da un backup.

        Restituisce i dati del backup se il file esiste e il parsing YAML ha successo,
        altrimenti None. La validazione dello schema viene eseguita dal chiamante.
        """
        logger.info("Tentativo di ripristino dal backup '%s'...", bak_path)

        if not bak_path.exists():
            logger.warning("File di backup non trovato: '%s'.", bak_path)
            return None

        logger.debug("Backup trovato: %s", self._file_debug_info(bak_path))

        try:
            restored_data = self._load_yaml(bak_path)
            logger.info(
                "Backup '%s' caricato con successo (%d bytes).",
                bak_path,
                len(yaml.dump(restored_data)),
            )
            return restored_data

        except ConfigError as e:
            reason = (
                f"Backup non caricabile/parsing YAML fallito.\n"
                f"Backup: {bak_path}\nErrore: {e}"
            )
            logger.error(reason)
            self._save_discarded_config(
                bak_path, None, label="incompatible_backup", reason=reason
            )
            return None

    def validate_against_schema(self, data: Dict[str, Any]) -> bool:
        """Valida i dati contro lo schema del template usando ConfigValidator."""
        try:
            from .validator import ConfigValidator
        except ImportError as e:
            logger.error("Impossibile importare ConfigValidator: %s", e)
            return False

        try:
            validator = ConfigValidator()
            validator.validate(data)
            return True
        except ConfigError as e:
            logger.warning("Backup non valido secondo schema: %s", e)
            return False

    def _ensure_integrity(self):
        """Placeholder — l'implementazione completa è in ConfigManager._ensure_integrity()."""
        pass

    def generate_from_template(
        self, template_path: Path, output_path: Optional[Path] = None
    ) -> Dict[str, Any]:
        """Generates a config.yaml from the template preserving comments.

        This is called when no valid config exists — generates one using
        ruamel.yaml round-trip from the template with default placeholder values.

        Args:
            template_path: Path to the config_template.yaml file
            output_path: Where to write the generated config (defaults to self.path)

        Returns:
            The generated configuration data
        """
        if output_path is None:
            output_path = self.path

        try:
            generator = TemplateGenerator(template_path)

            # Load template with ruamel.yaml for comment preservation
            from ruamel.yaml import YAML
            yaml_obj = YAML()
            yaml_obj.preserve_quotes = True
            with open(template_path, "r", encoding="utf-8") as f:
                raw_template = yaml_obj.load(f)

            # Replace placeholders with sensible defaults
            result = copy.deepcopy(raw_template)

            # Helper to recursively replace placeholders in template keys AND values
            def replace_placeholders(obj):
                if isinstance(obj, dict):
                    new_dict = {}
                    for key, val in obj.items():
                        # Replace placeholder patterns in keys first
                        replaced_key = _resolve_placeholder_key(key)
                        new_dict[replaced_key] = replace_placeholders(val)
                    return new_dict
                elif isinstance(obj, list):
                    result_list = []
                    for item in obj:
                        result_list.append(replace_placeholders(item))
                    # Mutate in place to preserve ruamel structure
                    obj[:] = result_list
                    return obj
                elif isinstance(obj, str):
                    return _resolve_placeholder_value(obj)
                return obj

            def _resolve_placeholder_key(key: str) -> str:
                """Resolve placeholder patterns found in YAML dict keys."""
                if not isinstance(key, str):
                    return key
                
                stripped = key.strip()
                
                # Pattern: <agent_name>, <provider_name>, <model_name> (dict keys)
                if stripped.startswith("<") and stripped.endswith(">"):
                    inner = stripped[1:-1].lower()
                    if "agent" in inner:
                        return "BradiBot"
                    elif "provider" in inner or "lm_studio" in inner:
                        return "lm_studio"
                    elif "model" in inner:
                        return "default_model"
                    elif "tool" in inner:
                        return "web_search"
                
                # Pattern: agents/agent_name, etc. (paths inside values)
                if "/agent_name" in stripped or "/provider_name" in stripped:
                    return stripped.replace("agent_name", "BradiBot").replace("provider_name", "lm_studio")
                
                return key

            def _resolve_placeholder_value(value: str) -> str:
                """Resolve placeholder patterns found in YAML values."""
                if not isinstance(value, str):
                    return value
                
                # Empty strings stay empty — they are valid defaults (e.g. api_key, fallback_model)
                if not value or value == "<placeholder>":
                    return value
                
                # Provider/model reference pattern: <provider_name>/<model_name>
                if "/" in value and value.count("/") == 1:
                    parts = [p.strip() for p in value.split("/")]
                    resolved = []
                    for part in parts:
                        lower = part.lower()
                        if "provider" in lower or "<" in part:
                            resolved.append("lm_studio")
                        elif "model" in lower or "<" in part:
                            resolved.append("default_model")
                        else:
                            resolved.append(part)
                    return "/".join(resolved)
                
                # Direct placeholder markers like <model_id>, <provider_type>, etc.
                if value.startswith("<") and value.endswith(">"):
                    lower = value.lower()
                    if "agent" in lower:
                        return "BradiBot"
                    elif "provider" in lower or "type" in lower:
                        return "openai_compatible"
                    elif "endpoint" in lower or "url" in lower:
                        return "http://localhost:8080/v1"
                    else:
                        return value  # Keep unknown placeholders as-is
                
                # Known literal placeholder strings (from template comments)
                if value == "<model_id>":
                    return "default_model"
                if value == "<API endpoint URL>" or "endpoint" in value.lower():
                    return "http://localhost:8080/v1"
                if value == "<provider_type>":
                    return "openai_compatible"
                
                # Path patterns like agents/agent_name (in working_dir)
                if "/agent_name" in value:
                    return value.replace("agent_name", "BradiBot")
                
                return value

            result = replace_placeholders(result)

            # Write to output path preserving all comments/structure
            with open(output_path, "w", encoding="utf-8") as f:
                yaml_obj.dump(result, f)

            self.data = self._load_yaml(output_path)
            logger.info(
                "Config generato dal template '%s' -> '%s'", template_path, output_path
            )
            return self.data

        except Exception as e:
            raise ConfigError(
                f"Impossibile generare config dal template '{template_path}': {e}"
            ) from e
