"""ConfigManager — orchestrazione completa di configurazione, validazione, normalizzazione e backup.

Uses template-based validation (core/config/config_template.yaml) instead of hard-coded schema.
Template location: core/config/config_template.yaml
To add new fields/sections, edit the template YAML — no code change needed.
"""

import yaml
import hashlib
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional, Callable, List
import logging
from core.common.exceptions import ConfigError

from .validator import ConfigValidator
from .normalizer import normalize as _normalize_config
from .backup import ConfigBackupManager

logger = logging.getLogger(__name__)


class ConfigManager:
    """Manages config.yaml with template-driven validation, backup chain, and auto-restoration.

    This class orchestrates the sub-modules in core/config/:
    - validator.py     : ConfigValidator (strict mode based on template)
    - normalizer.py    : _normalize_config
    - backup.py        : ConfigBackupManager (backup/restore/template)
    - config_template.yaml: Source of truth for validation rules and comments

    Public API remains backward-compatible with engine.py and main.py.
    
    Features:
    - Dynamic file watching with periodic polling
    - Automatic reload and revalidation on file changes
    - Callback system to notify components of config changes
    """

    def __init__(self, config_path: Path):
        self._backup_mgr = ConfigBackupManager(config_path)
        self.path = config_path
        self.data: Dict[str, Any] = {}
        
        # File watching
        self._file_hash: Optional[str] = None
        self._watching = False
        self._watch_thread: Optional[threading.Thread] = None
        self._watch_lock = threading.RLock()
        self._reload_callbacks: List[Callable[[Dict[str, Any]], None]] = []
        self._poll_interval = 2  # seconds
        
        self._ensure_integrity()
        self._update_file_hash()
    
    # ── File Hash Tracking ──────────────────────────
    
    def _get_file_hash(self) -> Optional[str]:
        """Calculate hash of config file content."""
        if not self.path.exists():
            return None
        try:
            content = self.path.read_bytes()
            return hashlib.sha256(content).hexdigest()
        except Exception as e:
            logger.debug(f"Error calculating file hash: {e}")
            return None
    
    def _update_file_hash(self) -> None:
        """Update internal file hash after successful reload."""
        with self._watch_lock:
            self._file_hash = self._get_file_hash()
    
    def _file_has_changed(self) -> bool:
        """Check if config file has changed since last load."""
        current_hash = self._get_file_hash()
        if current_hash is None:
            return False
        return current_hash != self._file_hash
    
    # ── Callback System ─────────────────────────────
    
    def on_reload(self, callback: Callable[[Dict[str, Any]], None]) -> None:
        """Register callback to be called when config is reloaded.
        
        Args:
            callback: Function(new_config_data) to call on reload
        """
        if callback not in self._reload_callbacks:
            self._reload_callbacks.append(callback)
    
    def _trigger_reload_callbacks(self) -> None:
        """Trigger all registered reload callbacks."""
        for callback in self._reload_callbacks:
            try:
                callback(self.data)
            except Exception as e:
                logger.error(f"Error in reload callback: {e}")
    
    # ── Dynamic Reload ──────────────────────────────
    
    def reload(self) -> bool:
        """Reload config from file and revalidate.
        
        Returns:
            True if config was reloaded, False if no changes detected
        """
        with self._watch_lock:
            if not self._file_has_changed():
                return False
            
            try:
                logger.info(f"Config file changed, reloading from {self.path}")
                
                # Load new data
                new_data = self._backup_mgr._load_yaml(self.path)
                
                # Validate new data
                validator = ConfigValidator()
                validator.validate(new_data)
                _normalize_config(new_data)
                
                # Update data if validation passed
                old_data = self.data.copy()
                self.data = new_data
                self._update_file_hash()
                
                logger.info("Config reloaded and validated successfully")
                self._trigger_reload_callbacks()
                
                return True
                
            except Exception as e:
                # Revert on error
                logger.error(f"Failed to reload config: {e}")
                logger.warning("Keeping previous config state")
                self._update_file_hash()  # Still update hash to avoid repeated errors
                return False
    
    # ── File Watching (Background) ───────────────────
    
    def start_watching(self, poll_interval: int = 2) -> None:
        """Start background file watching thread.
        
        Args:
            poll_interval: Seconds between file checks (default: 2)
        """
        with self._watch_lock:
            if self._watching:
                logger.debug("File watching already active")
                return
            
            self._poll_interval = poll_interval
            self._watching = True
            self._watch_thread = threading.Thread(
                target=self._watch_loop,
                daemon=True,
                name="ConfigWatcher"
            )
            self._watch_thread.start()
            logger.info(f"Config file watching started (polling every {poll_interval}s)")
    
    def stop_watching(self) -> None:
        """Stop background file watching thread."""
        with self._watch_lock:
            if not self._watching:
                return
            
            self._watching = False
        
        if self._watch_thread:
            self._watch_thread.join(timeout=5)
            logger.info("Config file watching stopped")
    
    def _watch_loop(self) -> None:
        """Background loop for file monitoring."""
        while self._watching:
            try:
                time.sleep(self._poll_interval)
                self.reload()
            except Exception as e:
                logger.error(f"Error in config watch loop: {e}")

    # ── Lifecycle / Integrity ────────────────────────

    def _ensure_integrity(self):
        """Robust configuration lifecycle management."""
        logger.debug("Avvio controllo integrità config: %s", self.path)

        # ── Resolve template path once, at the start ───────────────
        template_path = Path(__file__).parent / "config_template.yaml"

        primary_valid = False
        primary_incompatible = False
        primary_error: Optional[str] = None

        if not self.path.exists():
            logger.warning(
                "Config file '%s' non esiste — generazione nuovo template.",
                self.path,
            )
            try:
                self._backup_mgr.generate_from_template(template_path)
            except Exception as e:
                logger.critical("Impossibile generare config dal template: %s", e)
            return

        # ── Ispezione euristica delle prime righe ────────────────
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
        
        # Use the new template-based generation instead of old CONFIG_SCHEMA approach
        template_path = Path(__file__).parent / "config_template.yaml"
        if template_path.exists():
            try:
                self._backup_mgr.generate_from_template(template_path, self.path)
            except Exception as e:
                logger.error(f"Failed to generate config from template: {e}")
                raise ConfigError(f"Impossibile generare config dal template: {e}") from e
        else:
            raise ConfigError(f"Template file not found: {template_path}")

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
        """Returns the fully resolved model config for an agent.
        
        Works with both flat schema (model directly under agent) and legacy nested format.
        """
        agents = self.data.get("agents", {})
        agent_cfg = agents.get(agent_name, {})
        
        # Flat schema: model is directly under agent
        model_key = str(agent_cfg.get("model") or "lm_studio_default")
        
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
    
    # ── Cleanup ──────────────────────────────────────
    
    def __del__(self):
        """Cleanup: stop file watching on object destruction."""
        try:
            self.stop_watching()
        except Exception:
            pass  # Ignore errors during cleanup
