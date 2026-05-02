"""Backup, restore and integrity management for CecioClaw configuration."""

import yaml
from pathlib import Path
from typing import Any, Dict, Optional
from datetime import datetime
import logging
import shutil
import hashlib

from .schema import CONFIG_SCHEMA
from core.common import ConfigError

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
                logger.debug("YAML vuoto in '%s'; interpretato come dizionario vuoto.", filepath)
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
            raise ConfigError(
                f"Impossibile leggere '{filepath}': {e}"
            ) from e

    def _save_backup(self) -> None:
        """Saves a .bak copy of the current valid configuration."""
        bak_path = Path(str(self.path) + ".bak")

        try:
            if self.path.exists():
                shutil.copy2(self.path, bak_path)
                logger.debug(
                    "Backup config creato: '%s' -> '%s'.",
                    self.path,
                    bak_path,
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

                logger.debug(
                    "Backup config scritto da self.data in '%s'.",
                    bak_path,
                )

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
                        self._file_debug_info(filepath) if filepath.exists() else "file originale non esistente",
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
            logger.info("Backup '%s' caricato con successo (%d bytes).",
                        bak_path, len(yaml.dump(restored_data)))
            return restored_data

        except ConfigError as e:
            reason = (f"Backup non caricabile/parsing YAML fallito.\n"
                      f"Backup: {bak_path}\nErrore: {e}")
            logger.error(reason)
            self._save_discarded_config(bak_path, None,
                                        label="incompatible_backup", reason=reason)
            return None

    def validate_against_schema(self, data: Dict[str, Any]) -> bool:
        """Valida i dati contro CONFIG_SCHEMA usando ConfigValidator.

        Restituisce True se valido, False altrimenti. Usa import locale
        per evitare circular dependency con __init__.py.
        """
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

    def _generate_template(self) -> None:
        """Writes a clean, commented YAML template derived directly from CONFIG_SCHEMA."""
        lines = ["# CecioClaw Configuration", "# Auto-generated from CONFIG_SCHEMA. Edit safely.", ""]

        def _fmt(field_dict):
            raw = field_dict.get("default")
            if raw is None:
                return '""'
            return f'"{raw}"' if isinstance(raw, str) else repr(raw)

        # ── Global Settings ──
        lines.append("# ── Global Settings ──")
        for key, field in CONFIG_SCHEMA["global"].items():
            val = _fmt(field)
            lines.append(f'{key}: {val} # {field["desc"]}')

        # ── Providers ──
        lines.append("\n# ── Providers ──")
        lines.append(f"# {CONFIG_SCHEMA['providers']['desc']}")
        lines.append("providers:")
        lines.append("  lm_studio:")
        for k, v in CONFIG_SCHEMA["providers"]["provider_fields"].items():
            val = _fmt(v)
            lines.append(f"    {k}: {val} # {v.get('desc', '')}")

        lines.append("    models:")
        lines.append(f"      # {CONFIG_SCHEMA['providers']['models_section']['desc']}")
        lines.append("      lm_studio_default:")
        for k, v in CONFIG_SCHEMA["providers"]["models_section"]["model_fields"].items():
            val = _fmt(v)
            lines.append(f"        {k}: {val} # {v.get('desc', '')}")

        # OpenRouter provider (from legacy code)
        lines.append("\n  openrouter:")
        lines.append('    type: "openai_compatible"')
        lines.append('    base_url: "https://openrouter.ai/api/v1"')
        lines.append('    api_key: "" # Inserisci la tua chiave qui')
        lines.append("    models:")
        lines.append("      openrouter_default:")
        lines.append('        provider: "openrouter"')
        lines.append('        id: ""')

        # ── Agents Config ──
        lines.append("\n# ── Agents Config ──")
        lines.append(f"# {CONFIG_SCHEMA['agents']['desc']}")
        lines.append("agents:")
        lines.append("  BradiBot:")
        lines.append("    config:")
        for k, v in CONFIG_SCHEMA["agents"]["agent_fields"]["config"].items():
            val = _fmt(v)
            lines.append(f"      {k}: {val} # {v.get('desc', '')}")
        lines.append("    models:")
        for k, v in CONFIG_SCHEMA["agents"]["agent_fields"]["models"].items():
            val = _fmt(v)
            lines.append(f"      {k}: {val} # {v.get('desc', '')}")
        lines.append("    tools:")
        lines.append('      - name: "web_search"')
        lines.append('        gate_after_use: true # Richiede approvazione dopo l\'uso')

        with open(self.path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
        self.data = self._load_yaml(self.path)

    def _ensure_integrity(self):
        """
        Robust configuration lifecycle management:
        1. Try loading primary config.yaml.
        2. Validate against schema & check uniqueness.
        3. If valid -> Save backup to .bak and finish.
        4. If invalid/missing -> Attempt restore from .bak.
        5. If .bak missing/fails -> Generate fresh template from CONFIG_SCHEMA.
        """
        # Placeholder — l'implementazione completa verrà inserita in ConfigManager
        pass
