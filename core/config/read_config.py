"""ConfigStore — un bridge passivo tra framework e configurazione YAML.

Il config NON sa chi lo chiede. Risponde a query:
    Engine:   "Dammi providers.LMStudio"
    Dispatcher: "Dammi agents.BradiBot.tools"
    Memory:   "Dammi agents.BradiBot.working_dir"

Accesso con dot-notation, fallback automatico su config_template.yaml
per i valori di default.

Nessun broadcast, nessun push. Solo risposte a richiesta.
"""

from __future__ import annotations

import json
import logging
import threading
import time
import yaml
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

from core.common.path_resolver import Paths
from core.common.exceptions import ConfigKeyError, ConfigTypeMismatch

logger = logging.getLogger("cecioclaw.config")


# ─── ConfigStore ─────────────────────────────────────────────────────

class ConfigStore:
    """Store passivo per la configurazione CecioClaw.

    Carica config.yaml e config_template.yaml all'avvio.
    Tutti i metodi sono stateless e thread-safe per lettura.
    """

    def __init__(
        self,
        config_path: str | Path,
        template_path: str | Path,
    ):
        self._config_path = Path(config_path)
        self._template_path = Path(template_path)

        self._raw: Dict[str, Any] = self._load_yaml(self._config_path)
        self._template: Dict[str, Any] = self._load_yaml(self._template_path)

        # Cache del percorso navigato più recente
        self._cache_path: Optional[str] = None
        self._cache_value: Any = None
        self._reload_callback: Optional[Callable[[Optional[Dict[str, Any]]], None]] = None
        self._watching = False
        self._watch_thread: Optional[threading.Thread] = None

    # ── Accesso pubblico ────────────────────────────────────────────

    def get(self, path: str) -> Any:
        """Ritorna il valore al percorso dot-notation.

        Logica:
          1. Cerca in config.yaml
          2. Se non trovato → cerca in config_template.yaml (default)
          3. Se non trovato in nessuno → ConfigKeyError

        Esempi:
            store.get("global.default_model")          → "LMStudio/Qwen3.6-35b-general"
            store.get("providers.LMStudio.base_url")   → "http://127.0.0.1:1234/v1/..."
            store.get("providers.LMStudio.models")     → {"Qwen3.6-35b-general": {...}, ...}
        """
        # Cache hit
        if self._cache_path == path:
            return self._cache_value

        value = self._resolve(path)
        self._cache_path = path
        self._cache_value = value
        return value

    def get_default(self, path: str, default: Any = None) -> Any:
        """Come get(), ma ritorna `default` se il percorso non esiste."""
        try:
            return self.get(path)
        except ConfigKeyError:
            return default

    def get_dict(self, path: str) -> Dict[str, Any]:
        """Come get(), ma verifica che il risultato sia un dict."""
        value = self.get(path)
        if not isinstance(value, dict):
            raise ConfigTypeMismatch(
                f"Path '{path}' esiste ma non è un dict (tipo: {type(value).__name__})"
            )
        return value

    def get_list(self, path: str) -> List[Any]:
        """Come get(), ma verifica che il risultato sia una list."""
        value = self.get(path)
        if not isinstance(value, list):
            raise ConfigTypeMismatch(
                f"Path '{path}' esiste ma non è una list (tipo: {type(value).__name__})"
            )
        return value

    def get_str(self, path: str) -> str:
        """Come get(), ma verifica che il risultato sia una stringa."""
        value = self.get(path)
        if not isinstance(value, str):
            raise ConfigTypeMismatch(
                f"Path '{path}' esiste ma non è una stringa (tipo: {type(value).__name__})"
            )
        return value

    def get_int(self, path: str) -> int:
        """Come get(), ma converte a int."""
        value = self.get(path)
        try:
            return int(value)
        except (TypeError, ValueError):
            raise ConfigTypeMismatch(
                f"Path '{path}' esiste ma non è convertibile a int (valore: {value!r})"
            )

    def has(self, path: str) -> bool:
        """Verifica se un percorso esiste nel config (senza fallback template)."""
        try:
            self._navigate(self._raw, path)
            return True
        except ConfigKeyError:
            return False

    def has_in_template(self, path: str) -> bool:
        """Verifica se un percorso esiste nel template."""
        try:
            self._navigate(self._template, path)
            return True
        except ConfigKeyError:
            return False

    def keys(self, path: str) -> List[str]:
        """Ritorna le chiavi di primo livello al percorso (solo se dict)."""
        d = self.get_dict(path)
        return sorted(d.keys())

    def structure(self, path: str = "", max_depth: int = 3) -> Dict[str, Any]:
        """Ritorna una struttura ad albero del percorso (per debugging)."""
        data = self._resolve(path) if path else self._raw
        return self._build_tree(data, max_depth, 0)

    def as_json(self, path: str, indent: int = 2) -> str:
        """Ritorna il valore al percorso come JSON."""
        value = self.get(path)
        return json.dumps(value, indent=indent, ensure_ascii=False, default=str)

    def as_yaml(self, path: str) -> str:
        """Ritorna il valore al percorso come YAML."""
        value = self.get(path)
        return yaml.dump(value, allow_unicode=True, default_flow_style=False)

    # ── Reload ──────────────────────────────────────────────────────

    def reload(self):
        """Ricarica entrambi i file YAML e svuota la cache."""
        self._raw = self._load_yaml(self._config_path)
        self._template = self._load_yaml(self._template_path)
        self._cache_path = None
        self._cache_value = None

    def validate(self) -> bool:
        """Valida il config contro il template e gestisce backup/restore."""
        from core.config.config_backup import (
            generate_backup_from_template,
            restore_latest_backup,
            save_backup,
        )
        from core.config.validate_config import validate_config

        errors = validate_config(str(self._config_path), str(self._template_path))
        if errors:
            logger.warning("Validazione config fallita. Tentativo di ripristino backup...")
            if restore_latest_backup(self._config_path):
                self.reload()
                logger.warning("Backup config ripristinato e ricaricato.")
                return True

            logger.warning("Nessun backup disponibile. Generazione config dal template...")
            if generate_backup_from_template(self._template_path, self._config_path):
                self.reload()
                logger.warning("Config rigenerato dal template e ricaricato.")
                return True

            raise ValueError(
                "Config validation failed and recovery impossible:\n"
                + "\n".join(f"  - {e}" for e in errors)
            )

        backup_file = save_backup(self._config_path)
        if backup_file:
            logger.info("Backup config creato: %s", backup_file)
        return True

    def on_config_reload(self, callback: Callable[[Optional[Dict[str, Any]]], None]) -> None:
        """Registra una callback chiamata dopo il reload del singleton."""
        self._reload_callback = callback

    def start_watching(self, poll_interval: float = 2.0) -> None:
        """Monitora config.yaml e ricarica il singleton quando cambia."""
        if self._watching:
            return
        self._watching = True
        self._watch_thread = threading.Thread(
            target=self._watch_loop,
            args=(poll_interval,),
            daemon=True,
        )
        self._watch_thread.start()

    def stop_watching(self) -> None:
        """Ferma il watcher del config."""
        self._watching = False
        if self._watch_thread and self._watch_thread.is_alive():
            self._watch_thread.join(timeout=5)

    def _watch_loop(self, poll_interval: float) -> None:
        last_mtime = self._config_path.stat().st_mtime if self._config_path.exists() else 0
        while self._watching:
            try:
                current_mtime = self._config_path.stat().st_mtime if self._config_path.exists() else 0
                if current_mtime != last_mtime:
                    last_mtime = current_mtime
                    self.reload()
                    if self._reload_callback:
                        try:
                            self._reload_callback(self.get_dict(""))
                        except Exception:
                            self._reload_callback(None)
            except Exception as e:
                logger.debug("Config watcher error: %s", e)
            time.sleep(poll_interval)

    # ── Interni ─────────────────────────────────────────────────────

    @staticmethod
    def _load_yaml(filepath: Path) -> Dict[str, Any]:
        if not filepath.exists():
            raise FileNotFoundError(f"File non trovato: {filepath}")
        with open(filepath, "r", encoding="utf-8") as f:
            return yaml.safe_load(f) or {}

    def _resolve(self, path: str) -> Any:
        """Naviga con dot-notation, fallback al template.

        Se il valore esiste in config.yaml ed è un dict, viene fatto un deep merge
        con il valore corrispondente nel template (template come base, config come override).
        """
        if not path:
            return self._raw

        # 1. Prova nel config principale
        try:
            config_value = self._navigate(self._raw, path)
            # Se è un dict, merge con il template (template = base, config = override)
            if isinstance(config_value, dict):
                template_value = self._get_template_value(path)
                if template_value is not None and isinstance(template_value, dict):
                    return self._deep_merge(template_value, config_value)
            return config_value
        except ConfigKeyError:
            pass

        # 2. Fallback al template
        try:
            return self._navigate(self._template, path)
        except ConfigKeyError:
            pass

        # 3. Non trovato da nessuna parte
        raise ConfigKeyError(f"Percorso non trovato: '{path}'")

    def _get_template_value(self, path: str) -> Optional[Any]:
        """Cerca il valore nel template, attraversando eventuali chiavi placeholder (es. <provider_name>)."""
        current = self._template
        keys = path.split('.')
        i = 0
        while i < len(keys):
            if not isinstance(current, dict):
                return None
            key = keys[i]
            
            if key in current:
                current = current[key]
                i += 1
            else:
                # Prova combinazione per chiavi con punto
                found_combined = False
                temp_key = key
                for j in range(i + 1, len(keys)):
                    temp_key = f"{temp_key}.{keys[j]}"
                    if temp_key in current:
                        current = current[temp_key]
                        i = j + 1
                        found_combined = True
                        break
                
                if found_combined:
                    continue
                
                # Se non trovato, cerca un placeholder
                placeholder_key = next((k for k in current.keys() if isinstance(k, str) and k.startswith('<') and k.endswith('>')), None)
                if placeholder_key:
                    current = current[placeholder_key]
                    i += 1
                else:
                    return None
                    
        return current

    @staticmethod
    def _deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
        """Deep merge: override sovrascrive base. Ricorsivo per dict annidati."""
        result = dict(base)
        for key, value in override.items():
            if key in result and isinstance(result[key], dict) and isinstance(value, dict):
                result[key] = ConfigStore._deep_merge(result[key], value)
            else:
                result[key] = value
        return result

    @staticmethod
    def _navigate(data: Dict[str, Any], path: str) -> Any:
        current: Any = data
        parts: List[str] = []
        keys = path.split('.')
        i = 0

        while i < len(keys):
            key = keys[i]
            parts.append(key)
            if isinstance(current, dict) and key in current:
                current = current[key]
                i += 1
            else:
                # Chiave non trovata: prova a combinare con le successive
                # Questo gestisce chiavi che contengono punti (es. Qwen3.6-35b-general)
                found = False
                while i + 1 < len(keys):
                    i += 1
                    key = f"{key}.{keys[i]}"
                    if isinstance(current, dict) and key in current:
                        current = current[key]
                        found = True
                        break
                if not found:
                    raise ConfigKeyError(
                        f"Chiave '{parts[-1]}' non trovata in {'.'.join(parts[:-1])}"
                    )

        return current

    @staticmethod
    def _build_tree(
        data: Any, max_depth: int, depth: int
    ) -> Dict[str, Any]:
        if depth >= max_depth or not isinstance(data, dict):
            return {
                "_type": type(data).__name__,
                "_value": str(data) if not isinstance(data, (dict, list)) else None,
            }

        result: Dict[str, Any] = {"_type": "dict", "_keys_count": len(data)}
        for key, value in data.items():
            result[key] = ConfigStore._build_tree(value, max_depth, depth + 1)
        return result


# ─── Singleton globale ───────────────────────────────────────────────

_store: Optional[ConfigStore] = None


def get_store(
    config_path: str | Path | None = None,
    config_template_path: str | Path | None = None,
) -> ConfigStore:
    """Ritorna il ConfigStore singleton.

    Crea il singleton alla prima chiamata con i percorsi dati.
    Le chiamate successive ignorano i percorsi e ritornano lo stesso store.
    """
    global _store
    if _store is None:
        c_path = config_path if config_path is not None else Paths.config
        t_path = config_template_path if config_template_path is not None else Paths.config_template
        _store = ConfigStore(c_path, t_path)
    return _store


def reset_store():
    """Resetta il singleton (utile per test o reload)."""
    global _store
    _store = None
