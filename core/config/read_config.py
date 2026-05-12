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
import yaml
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence


# ─── Eccezioni ───────────────────────────────────────────────────────

class ConfigKeyError(KeyError):
    """Percorso non trovato nel config né nel template."""
    pass


class ConfigTypeMismatch(TypeError):
    """Il percorso esiste ma non è del tipo richiesto."""
    pass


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

    # ── Interni ─────────────────────────────────────────────────────

    @staticmethod
    def _load_yaml(filepath: Path) -> Dict[str, Any]:
        if not filepath.exists():
            raise FileNotFoundError(f"File non trovato: {filepath}")
        with open(filepath, "r", encoding="utf-8") as f:
            return yaml.safe_load(f) or {}

    def _resolve(self, path: str) -> Any:
        """Naviga con dot-notation, fallback al template."""
        if not path:
            return self._raw

        # 1. Prova nel config principale
        try:
            return self._navigate(self._raw, path)
        except ConfigKeyError:
            pass

        # 2. Fallback al template
        try:
            return self._navigate(self._template, path)
        except ConfigKeyError:
            pass

        # 3. Non trovato da nessuna parte
        raise ConfigKeyError(f"Percorso non trovato: '{path}'")

    @staticmethod
    def _navigate(data: Dict[str, Any], path: str) -> Any:
        current: Any = data
        parts: List[str] = []

        for key in path.split("."):
            parts.append(key)
            if isinstance(current, dict) and key in current:
                current = current[key]
            else:
                raise ConfigKeyError(
                    f"Chiave '{key}' non trovata in {'.'.join(parts[:-1])}"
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
    config_path: str = "config.yaml",
    template_path: str = "config_template.yaml",
) -> ConfigStore:
    """Ritorna il ConfigStore singleton.

    Crea il singleton alla prima chiamata con i percorsi dati.
    Le chiamate successive ignorano i percorsi e ritornano lo stesso store.
    """
    global _store
    if _store is None:
        _store = ConfigStore(config_path, template_path)
    return _store


def reset_store():
    """Resetta il singleton (utile per test o reload)."""
    global _store
    _store = None


# ── Compatibilità con il vecchio modulo ─────────────────────────────

# Per backward-compat: questi nomi puntano al singleton.
# Preferire import diretto di get_store() in nuovo codice.
get = get_store
get_value = lambda path: get_store().get(path)
extract_keys = lambda path: get_store().keys(path)
get_yaml_data = lambda path: get_store().get(path)
get_yaml_structure = lambda path, max_depth=3: get_store().structure(path, max_depth)