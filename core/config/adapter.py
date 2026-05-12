"""ConfigStoreAdapter — adapter unificato che espone l'API di ConfigStore.

Questo adapter permette a core/engine e altri moduli di usare la stessa API
(dot-notation, get, get_int, get_dict, has, keys).

Backend:
  - ConfigStore (read_config.py) — con dot-notation e fallback template
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger("cecioclaw.config.adapter")


class ConfigStoreAdapter:
    """Adapter unificato che espone l'API di ConfigStore.

    Usa ConfigStore se disponibile (ruamel.yaml installato), altrimenti
    usa ConfigManager come fallback.
    """

    def __init__(self, config_path: str | Path):
        self._config_path = Path(config_path)
        self._backend = self._init_backend()

    def _init_backend(self):
        """Inizializza il backend: ConfigStore se disponibile, altrimenti ConfigManager."""
        # Prova a usare ConfigStore (con dot-notation e fallback template)
        try:
            from core.config.read_config import ConfigStore

            # ConfigStore ha bisogno di config_path + template_path
            # Cerca il template nella stessa directory
            template =  self._config_path.parent / "core/config/config_template.yaml"

            store = ConfigStore(self._config_path, template)
            logger.info("Using ConfigStore backend for %s", self._config_path)
            return {"type": "ConfigStore", "store": store}
        except (ImportError, FileNotFoundError) as e:
            raise RuntimeError(
                f"ConfigStore (ruamel.yaml) is required but not available: {e}"
            ) from e

    # ── API pubblica (ConfigStore-compatible) ──────────────────────

    def get(self, path: str) -> Any:
        """Ritorna il valore al percorso dot-notation."""
        return self._backend["store"].get(path)

    def get_default(self, path: str, default: Any = None) -> Any:
        """Come get(), ma ritorna `default` se il percorso non esiste."""
        try:
            return self.get(path)
        except (KeyError, TypeError):
            return default

    def get_dict(self, path: str) -> Dict[str, Any]:
        """Come get(), ma verifica che il risultato sia un dict."""
        value = self.get(path)
        if not isinstance(value, dict):
            raise TypeError(
                f"Path '{path}' esiste ma non è un dict (tipo: {type(value).__name__})"
            )
        return value

    def get_list(self, path: str) -> List[Any]:
        """Come get(), ma verifica che il risultato sia una list."""
        value = self.get(path)
        if not isinstance(value, list):
            raise TypeError(
                f"Path '{path}' esiste ma non è una list (tipo: {type(value).__name__})"
            )
        return value

    def get_str(self, path: str) -> str:
        """Come get(), ma verifica che il risultato sia una stringa."""
        value = self.get(path)
        if not isinstance(value, str):
            raise TypeError(
                f"Path '{path}' esiste ma non è una stringa (tipo: {type(value).__name__})"
            )
        return value

    def get_int(self, path: str, default: int | None = None) -> int:
        """Come get(), ma converte a int."""
        try:
            value = self.get(path)
            return int(value)
        except (TypeError, ValueError, KeyError, TypeError):
            if default is not None:
                return default
            raise TypeError(
                f"Path '{path}' esiste ma non è convertibile a int (valore: {value!r})"
            )

    def has(self, path: str) -> bool:
        """Verifica se un percorso esiste nel config (senza fallback template)."""
        return self._backend["store"].has(path)

    def keys(self, path: str = "") -> List[str]:
        """Ritorna le chiavi di primo livello al percorso (solo se dict)."""
        d = self.get_dict(path) if path else self.get_dict("")
        return sorted(d.keys())

    def reload(self):
        """Ricarica il config dal file."""
        self._backend["store"].reload()

    def validate(self) -> bool:
        """Valida il config contro il template."""
        from core.config.validate_config import validate_config
        errors = validate_config(
            str(self._config_path),
            str(self._config_path.parent / "core/config/config_template.yaml"),
        )
        if errors:
            raise ValueError(
                f"Config validation failed:\n" + "\n".join(f"  - {e}" for e in errors)
            )
        return True

    # ── File watching ─────────────────────────────────────────────

    def on_reload(self, callback):
        """Registra un callback da eseguire al reload del config.
        
        Args:
            callback: Funzione chiamata con i nuovi dati config (dict) dopo il reload.
        """
        self._reload_callback = callback

    def start_watching(self, poll_interval: float = 2.0):
        """Avvia il monitoraggio del file config in background.
        
        Controlla periodicamente se il file è cambiato e richiama il callback
        se presente.
        
        Args:
            poll_interval: Intervallo in secondi tra i controlli.
        """
        import threading
        import time

        self._watching = True
        self._watch_thread = threading.Thread(
            target=self._watch_loop,
            args=(poll_interval,),
            daemon=True,
        )
        self._watch_thread.start()

    def stop_watching(self):
        """Ferma il monitoraggio del file config."""
        self._watching = False
        if hasattr(self, "_watch_thread") and self._watch_thread.is_alive():
            self._watch_thread.join(timeout=5)

    def _watch_loop(self, poll_interval: float):
        """Loop di monitoraggio in background."""
        last_mtime = self._config_path.stat().st_mtime if self._config_path.exists() else 0

        while self._watching:
            try:
                current_mtime = self._config_path.stat().st_mtime if self._config_path.exists() else 0
                if current_mtime != last_mtime:
                    last_mtime = current_mtime
                    self.reload()
                    if hasattr(self, "_reload_callback"):
                        # Passa i dati config al callback
                        try:
                            self._reload_callback(self.get_dict(""))
                        except Exception:
                            self._reload_callback(None)
            except Exception:
                pass
            time.sleep(poll_interval)


