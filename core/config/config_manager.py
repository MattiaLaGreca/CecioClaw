"""ConfigManager — orchestrazione completa di configurazione, validazione, normalizzazione e backup."""

import yaml
from pathlib import Path
from typing import Any, Dict, Optional
import logging
from core.common.exceptions import ConfigError

from .schema import CONFIG_SCHEMA
from .validator import ConfigValidator
from .normalizer import normalize as _normalize_config
from .backup import ConfigBackupManager

logger = logging.getLogger(__name__)


class ConfigManager:
    """Manages config.yaml with schema-driven validation, backup chain, and auto-restoration.

    This class orchestrates the sub-modules in core/config/:
    - schema.py        : CONFIG_SCHEMA + ConfigError
    - validator.py     : ConfigValidator
    - normalizer.py    : _normalize_config
    - backup.py : ConfigBackupManager (backup/restore/template)

    Public API remains backward-compatible with engine.py and main.py.
    """

    def __init__(self, config_path: Path):
        self._backup_mgr = ConfigBackupManager(config_path)
        self.path = config_path
        self.data: Dict[str, Any] = {}
        self._ensure_integrity()

    # ── Lifecycle / Integrity ────────────────────────

    def _ensure_integrity(self):
        """Robust configuration lifecycle management."""
        logger.debug("Avvio controllo integrità config: %s", self.path)

        primary_valid = False
        primary_incompatible = False
        primary_error: Optional[str] = None

        if not self.path.exists():
            logger.warning(
                "Config file '%s' non esiste — generazione nuovo template.",
                self.path,
            )
            self._backup_mgr._generate_template()
            return

        # Ispezione euristica delle prime righe
        try:
            raw_lines = self.path.read_text(encoding="utf-8").splitlines()[:30]
            first_errors = []

            for i, line in enumerate(raw_lines):
                stripped = line.strip()
                if stripped.startswith("#"):
                    continue
                if ":" not in stripped and stripped not in ("", "-", "[]", "{}"):
                    first_errors.append(
                        f"  Linea {i + 1}: {stripped!r} — possibile YAML non valido"
                    )

            if first_errors:
                logger.warning(
                    "Rilevati possibili problemi di sintassi nelle prime righe di '%s':\n%s",
                    self.path,
                    "\n".join(first_errors),
                )

        except Exception as e:
            logger.debug("Impossibile ispezionare le righe iniziali del config: %s", e)

        # Parsing YAML
        try:
            self.data = self._backup_mgr._load_yaml(self.path)
        except ConfigError as e:
            primary_error = f"Errore parsing YAML nel config primario '{self.path}'.\n{e}"
            logger.error(primary_error)
            primary_incompatible = True

        # Validazione schema
        if not primary_incompatible:
            try:
                validator = ConfigValidator()
                validator.validate(self.data)
                _normalize_config(self.data)
                primary_valid = True
            except ConfigError as e:
                primary_error = f"Errore validazione schema nel config primario '{self.path}'.\n{e}"
                logger.error(primary_error)
                primary_incompatible = True

        if primary_valid:
            logger.info("Config '%s' caricato e validato con successo.", self.path)
            self._backup_mgr._save_backup()
            return

        # Config primaria non valida: salva copia scartata
        if primary_incompatible:
            discarded_path = self._backup_mgr._save_discarded_config(
                self.path,
                self.data if self.data else None,
                label="incompatible",
                reason=primary_error,
            )
            logger.warning("Config primario incompatibile scartato. File salvato: %s", discarded_path or "salvataggio fallito")

        # Tentativo backup
        bak_path = Path(str(self.path) + ".bak")
        logger.info("Tentativo di ripristino da backup dopo config primario non valido.")

        restored_data = self._backup_mgr.try_restore_backup(bak_path)
        if restored_data is not None:
            # Validazione del backup contro lo schema
            try:
                validator = ConfigValidator()
                validator.validate(restored_data)
                _normalize_config(restored_data)
                # Scrittura del backup validato come config primario
                with open(self.path, "w", encoding="utf-8") as f:
                    yaml.dump(
                        restored_data,
                        f,
                        allow_unicode=True,
                        default_flow_style=False,
                        sort_keys=False,
                    )
                self.data = restored_data
                logger.info(
                    "Config ripristinato con successo dal backup '%s' verso '%s'.",
                    bak_path, self.path,
                )
                self._backup_mgr._save_backup()
                return
            except ConfigError as e:
                logger.warning(
                    "Backup valido ma non conforme allo schema: %s", e)
                # Prosegui con la generazione del template

        logger.critical(
            "Nessun backup valido trovato. Generazione di un nuovo config template in '%s'.",
            self.path,
        )
        self._backup_mgr._generate_template()

    # ── Public Model Resolution API ────────────────

    def get_model_config(self, display_name: str) -> Dict[str, Any]:
        """Resolves a model by its key (display name) to full config + provider details."""
        models_registry = {}
        for prov_name, prov_cfg in self.data.get("providers", {}).items():
            if not isinstance(prov_cfg, dict):
                continue
            base_url = prov_cfg.get("base_url")
            api_key = prov_cfg.get("api_key", "")
            for key, model_def in (prov_cfg.get("models") or {}).items():
                models_registry[key] = {
                    "provider_name": prov_name,
                    "id": model_def.get("id"),
                    "base_url": base_url,
                    "api_key": api_key,
                    **model_def,
                }

        if display_name not in models_registry:
            raise ConfigError(f"Model '{display_name}' not found. Check spelling or providers.")
        return models_registry[display_name]

    def resolve_agent_model(self, agent_name: str) -> Dict[str, Any]:
        """Returns the fully resolved model config for an agent."""
        agents = self.data.get("agents", {})
        agent_cfg = agents.get(agent_name, {})
        models_section = agent_cfg.get("models", {})
        model_key = str(models_section.get("model") or "lm_studio_default")
        return self.get_model_config(model_key)

    # ── Validation ───────────────────────────────────

    def validate(self):
        """Public validation method."""
        validator = ConfigValidator()
        validator.validate(self.data)

    # ── Compat helpers for engine.py ────────────────

    def get(self, key: str, default=None):
        """Generic getter from top-level config data."""
        return self.data.get(key, default)

    def get_str(self, key: str, default: Optional[str] = None) -> str:
        val = self.data.get(key, default)
        return str(val) if val is not None else (default or "")

    def get_int(self, key: str, default: int = 0) -> int:
        raw = self.data.get(key)
        if raw is None:
            return default
        try:
            return int(raw)
        except (TypeError, ValueError):
            return default

    def resolve_model_for_agent(self, agent_name: str) -> Dict[str, Any]:
        """Alias for resolve_agent_model (compat with engine.py)."""
        return self.resolve_agent_model(agent_name)
