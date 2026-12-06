"""ConfigStore — un bridge passivo tra framework e configurazione YAML.

Il config NON sa chi lo chiede. Risponde a query:
    Engine:   "Dammi providers.LMStudio"
    Dispatcher: "Dammi agents.default.tools"
    Memory:   "Dammi agents.default.working_dir"

Accesso con dot-notation, fallback automatico su config_template.yaml
per i valori di default.

Nessun broadcast, nessun push. Solo risposte a richiesta.
"""

from __future__ import annotations

import asyncio
import copy
import inspect
import json
import logging
import os
import re
import threading
import time
import yaml
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

from core.common.paths import Paths
from core.common.exceptions import ConfigKeyError, ConfigTypeMismatch, ValidationError

logger = logging.getLogger("cecioclaw.config")

_MISSING = object()
_ENV_VAR_PATTERN = re.compile(r"\$\{([A-Za-z0-9_]+)(?::-([^}]*))?\}")


def expand_env_vars(data: Any) -> Any:
    """Recursively expand ${ENV_VAR} or ${ENV_VAR:-default} in data structures."""
    if isinstance(data, dict):
        return {k: expand_env_vars(v) for k, v in data.items()}
    elif isinstance(data, list):
        return [expand_env_vars(item) for item in data]
    elif isinstance(data, str):
        def _replace_match(match: re.Match) -> str:
            var_name = match.group(1)
            default_val = match.group(2)
            if var_name in os.environ:
                return os.environ[var_name]
            elif default_val is not None:
                return default_val
            return ""

        return _ENV_VAR_PATTERN.sub(_replace_match, data)
    return data


def load_dotenv_if_present(env_path: Optional[Path] = None) -> bool:
    """Load key-value pairs from .env file into os.environ if not already defined."""
    if env_path is not None:
        target = Path(env_path)
    else:
        try:
            target = Paths.root / ".env"
        except Exception:
            target = Path(".env")

    if not target.exists() or not target.is_file():
        return False

    try:
        with open(target, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if "=" in line:
                    key, val = line.split("=", 1)
                    key = key.strip()
                    val = val.strip()
                    if (val.startswith('"') and val.endswith('"')) or (val.startswith("'") and val.endswith("'")):
                        val = val[1:-1]
                    if key and key not in os.environ:
                        os.environ[key] = val
        return True
    except Exception as e:
        logger.warning("Failed to load .env from %s: %s", target, e)
        return False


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
    ) -> None:
        self._config_path = Path(config_path)
        self._template_path = Path(template_path)

        self._lock = threading.RLock()
        self._callbacks_lock = threading.Lock()
        self._loop: Optional[asyncio.AbstractEventLoop] = None

        self._raw: Dict[str, Any] = self._load_yaml(self._config_path)
        self._template: Dict[str, Any] = self._load_yaml(self._template_path)

        # Multi-key dictionary-based cache per i percorsi navigati
        self._cache: Dict[str, Any] = {}
        self._reload_callback: Optional[Callable[[Optional[Dict[str, Any]]], Any]] = None
        self._callbacks: List[Callable[[Optional[Dict[str, Any]]], Any]] = []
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
        lock = getattr(self, "_lock", None)
        if lock is None:
            lock = threading.RLock()
            self._lock = lock

        cache = getattr(self, "_cache", None)
        if cache is None:
            cache = {}
            self._cache = cache

        with lock:
            if path in cache:
                val = cache[path]
                return copy.deepcopy(val) if isinstance(val, (dict, list)) else val

            value = self._resolve(path)
            cache[path] = copy.deepcopy(value) if isinstance(value, (dict, list)) else value
            return copy.deepcopy(value) if isinstance(value, (dict, list)) else value

    def get_default(self, path: str, default: Any = None) -> Any:
        """Come get(), ma ritorna `default` se il percorso non esiste."""
        try:
            return self.get(path)
        except ConfigKeyError:
            return default

    def get_dict(self, path: str) -> Dict[str, Any]:
        """Come get(), ma verifica che il risultato sia un dict (ritorna copia profonda)."""
        value = self.get(path)
        if not isinstance(value, dict):
            raise ConfigTypeMismatch(
                f"Path '{path}' esiste ma non è un dict (tipo: {type(value).__name__})"
            )
        return copy.deepcopy(value)

    def get_list(self, path: str) -> List[Any]:
        """Come get(), ma verifica che il risultato sia una list (ritorna copia profonda)."""
        value = self.get(path)
        if not isinstance(value, list):
            raise ConfigTypeMismatch(
                f"Path '{path}' esiste ma non è una list (tipo: {type(value).__name__})"
            )
        return copy.deepcopy(value)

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
        lock = getattr(self, "_lock", None)
        if lock is not None:
            with lock:
                try:
                    self._navigate(self._raw, path)
                    return True
                except ConfigKeyError:
                    return False
        else:
            try:
                self._navigate(self._raw, path)
                return True
            except ConfigKeyError:
                return False

    def has_in_template(self, path: str) -> bool:
        """Verifica se un percorso esiste nel template (inclusi placeholder)."""
        lock = getattr(self, "_lock", None)
        if lock is not None:
            with lock:
                return self._get_template_value(path) is not _MISSING
        return self._get_template_value(path) is not _MISSING

    def keys(self, path: str) -> List[str]:
        """Ritorna le chiavi di primo livello al percorso (solo se dict)."""
        d = self.get_dict(path)
        return sorted(d.keys())

    def structure(self, path: str = "", max_depth: int = 3) -> Dict[str, Any]:
        """Ritorna una struttura ad albero del percorso (per debugging)."""
        lock = getattr(self, "_lock", None)
        if lock is not None:
            with lock:
                data = self._resolve(path) if path else self._raw
                return self._build_tree(data, max_depth, 0)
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

    def reload(self, notify: bool = False) -> None:
        """Ricarica entrambi i file YAML e svuota la cache."""
        lock = getattr(self, "_lock", None)
        if lock is None:
            lock = threading.RLock()
            self._lock = lock

        with lock:
            self._raw = self._load_yaml(self._config_path)
            self._template = self._load_yaml(self._template_path)
            if hasattr(self, "_cache"):
                self._cache.clear()
            else:
                self._cache = {}
        if notify:
            self._dispatch_callbacks()

    def validate(self) -> bool:
        """Valida il config contro il template e gestisce backup/restore."""
        from core.config.config_backup import (
            generate_backup_from_template,
            restore_latest_backup,
            save_backup,
            save_invalid_snapshot,
        )
        from core.config.validate_config import validate_config, inject_semantic_docs

        errors = validate_config(str(self._config_path), str(self._template_path))
        if errors:
            invalid_yaml, invalid_log = save_invalid_snapshot(self._config_path, errors)
            logger.warning(
                "Validazione config fallita (%d errori). Snapshot: %s | Log: %s",
                len(errors),
                invalid_yaml,
                invalid_log,
            )
            print("\n" + "⚠️  ERRORE DI VALIDAZIONE CONFIGURAZIONE")
            print("─" * 60)
            print(f"Motivo principale: {errors[0]}")
            if len(errors) > 1:
                print(f"(Altri {len(errors) - 1} errori rilevati)")
            print(f"Report dettagliato salvato in: {invalid_log.resolve()}")
            print(f"Copia del file errato in:      {invalid_yaml.resolve()}")
            print("─" * 60)
            print("Tentativo di ripristino dell'ultimo backup valido...")

            if restore_latest_backup(self._config_path):
                self.reload()
                logger.warning("Backup config ripristinato e ricaricato.")
                print("✅ Ultimo backup valido ripristinato con successo. Riavvia l'applicazione.\n")
                return True

            logger.warning("Nessun backup disponibile. Generazione config dal template...")
            print("Nessun backup disponibile. Generazione config dal template...")
            if generate_backup_from_template(self._template_path, self._config_path):
                self.reload()
                logger.warning("Config rigenerato dal template e ricaricato.")
                print("✅ Config generato dal template. Riavvia l'applicazione.\n")
                return True

            raise ValidationError(
                "Config validation failed and recovery impossible:\n"
                + "\n".join(f"  - {e}" for e in errors)
            )

        # Iniezione commenti semantici e backup su config valido
        inject_semantic_docs(self._config_path, self._template_path)
        backup_file = save_backup(self._config_path)
        if backup_file:
            logger.info("Backup config creato: %s", backup_file)
        return True

    def _capture_running_loop(self) -> None:
        """Cattura l'event loop asyncio attivo nel thread corrente se disponibile."""
        try:
            loop = asyncio.get_running_loop()
            if loop and loop.is_running() and not loop.is_closed():
                self._loop = loop
        except RuntimeError:
            pass

    def on_config_reload(self, callback: Callable[[Optional[Dict[str, Any]]], Any]) -> None:
        """Registra una callback chiamata dopo il reload del singleton (thread-safe)."""
        self._capture_running_loop()
        with self._callbacks_lock:
            self._reload_callback = callback
            if callback not in self._callbacks:
                self._callbacks.append(callback)

    def on_reload(self, callback: Callable[[Optional[Dict[str, Any]]], Any]) -> None:
        """Alias thread-safe per registrare una callback di reload."""
        self.on_config_reload(callback)

    def on_change(self, callback: Callable[[Optional[Dict[str, Any]]], Any]) -> None:
        """Alias thread-safe per registrare una callback di cambio configurazione."""
        self.on_config_reload(callback)

    def add_on_change(self, callback: Callable[[Optional[Dict[str, Any]]], Any]) -> None:
        """Alias thread-safe per registrare una callback di cambio configurazione."""
        self.on_config_reload(callback)

    def start_watching(
        self,
        poll_interval: float = 2.0,
        loop: Optional[asyncio.AbstractEventLoop] = None,
    ) -> None:
        """Monitora config.yaml e ricarica il singleton quando cambia."""
        if loop is not None:
            self._loop = loop
        else:
            self._capture_running_loop()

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

    def _dispatch_callbacks(self) -> None:
        """Thread-safe dispatch delle callback con scheduling su loop asyncio se attivo."""
        with self._callbacks_lock:
            callbacks = list(self._callbacks)
            if self._reload_callback and self._reload_callback not in callbacks:
                callbacks.append(self._reload_callback)

        if not callbacks:
            return

        try:
            config_dict = self.get_dict("")
        except Exception as e:
            logger.debug("Failed retrieving config dict for reload callbacks: %s", e)
            config_dict = None

        loop = self._loop
        if loop is None or not loop.is_running() or loop.is_closed():
            try:
                cur_loop = asyncio.get_running_loop()
                if cur_loop and cur_loop.is_running() and not cur_loop.is_closed():
                    loop = cur_loop
            except RuntimeError:
                pass

        for cb in callbacks:
            self._dispatch_single_callback(cb, config_dict, loop)

    @staticmethod
    def _invoke_sync_cb(
        cb: Callable,
        data: Optional[Dict[str, Any]],
        loop: Optional[asyncio.AbstractEventLoop],
    ) -> None:
        try:
            try:
                res = cb(data)
            except TypeError:
                res = cb()
            if asyncio.iscoroutine(res):
                if loop and loop.is_running() and not loop.is_closed():
                    loop.create_task(res)
                else:
                    try:
                        asyncio.run(res)
                    except Exception as err:
                        logger.error("Error awaiting coroutine from reload callback %r: %s", cb, err)
        except Exception as e:
            logger.error("Error executing reload callback %r: %s", cb, e, exc_info=True)

    @staticmethod
    async def _invoke_async_cb(cb: Callable, data: Optional[Dict[str, Any]]) -> None:
        try:
            try:
                await cb(data)
            except TypeError:
                await cb()
        except Exception as e:
            logger.error("Error executing async reload callback %r: %s", cb, e, exc_info=True)

    def _dispatch_single_callback(
        self,
        cb: Callable,
        data: Optional[Dict[str, Any]],
        loop: Optional[asyncio.AbstractEventLoop],
    ) -> None:
        if asyncio.iscoroutinefunction(cb):
            if loop and loop.is_running() and not loop.is_closed():
                asyncio.run_coroutine_threadsafe(self._invoke_async_cb(cb, data), loop)
            else:
                try:
                    asyncio.run(self._invoke_async_cb(cb, data))
                except Exception as e:
                    logger.error("Error running async callback %r without active loop: %s", cb, e)
        else:
            if loop and loop.is_running() and not loop.is_closed():
                loop.call_soon_threadsafe(self._invoke_sync_cb, cb, data, loop)
            else:
                self._invoke_sync_cb(cb, data, None)

    def _watch_loop(self, poll_interval: float) -> None:
        last_mtime = self._config_path.stat().st_mtime if self._config_path.exists() else 0
        while self._watching:
            try:
                current_mtime = self._config_path.stat().st_mtime if self._config_path.exists() else 0
                if current_mtime != last_mtime:
                    last_mtime = current_mtime
                    self.reload()
                    self._dispatch_callbacks()
            except Exception as e:
                logger.debug("Config watcher error: %s", e)
            time.sleep(poll_interval)

    # ── Interni ─────────────────────────────────────────────────────

    @staticmethod
    def _load_yaml(filepath: Path) -> Dict[str, Any]:
        if not filepath.exists():
            raise FileNotFoundError(f"File non trovato: {filepath}")
        load_dotenv_if_present()
        with open(filepath, "r", encoding="utf-8") as f:
            raw = yaml.safe_load(f) or {}
        return expand_env_vars(raw)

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
                if template_value is not _MISSING and isinstance(template_value, dict):
                    return self._deep_merge(template_value, config_value)
            return config_value
        except ConfigKeyError:
            pass

        # 2. Fallback al template con placeholder
        template_value = self._get_template_value(path)
        if template_value is not _MISSING:
            return template_value

        # 3. Non trovato da nessuna parte
        raise ConfigKeyError(f"Percorso non trovato: '{path}'")

    def _get_template_value(self, path: str) -> Any:
        """Cerca il valore nel template, attraversando eventuali chiavi placeholder (es. <provider_name>).

        Ritorna _MISSING se il percorso non esiste nel template.
        """
        if not path:
            return self._template

        keys = path.split(".")
        return self._find_in_template(self._template, keys, 0)

    def _find_in_template(self, node: Any, keys: List[str], idx: int) -> Any:
        """Naviga ricorsivamente nel template gestendo chiavi con punti e placeholder."""
        if idx == len(keys):
            return node

        if not isinstance(node, dict):
            return _MISSING

        # 1. Chiave letterale esatta
        k = keys[idx]
        if k in node:
            res = self._find_in_template(node[k], keys, idx + 1)
            if res is not _MISSING:
                return res

        # 2. Chiave con punto combinata
        for j in range(idx + 2, len(keys) + 1):
            comb = ".".join(keys[idx:j])
            if comb in node:
                res = self._find_in_template(node[comb], keys, j)
                if res is not _MISSING:
                    return res

        # 3. Placeholder match (<provider_name>, <model_name>, <agent_name>, <tool_name>, etc.)
        placeholder_keys = [
            pk for pk in node.keys()
            if isinstance(pk, str) and pk.startswith("<") and pk.endswith(">")
        ]
        for ph in placeholder_keys:
            child = node[ph]
            # Il placeholder può consumare 1 o più token (es. nomi con punto)
            for j in range(idx + 1, len(keys) + 1):
                res = self._find_in_template(child, keys, j)
                if res is not _MISSING:
                    return res

        return _MISSING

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
        keys = path.split(".")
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
