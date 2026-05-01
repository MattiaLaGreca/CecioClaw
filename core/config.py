"""Configuration management with validation and auto-restoration for CecioClaw."""

import yaml
from pathlib import Path
from typing import Any, Dict, List, Optional
from datetime import datetime
import logging
import shutil
import hashlib

logger = logging.getLogger(__name__)

# ── Schema Unico di Verità ──
# Ogni campo definisce tipo, default, descrizione e se è obbligatorio.
# Questo elimina la necessità di sincronizzare manualmente template, docs e validazione.
CONFIG_SCHEMA = {
    "global": {
        "default_agent": {
            "type": str, 
            "default": "BradiBot", 
            "desc": "Agente predefinito da avviare al boot", 
            "required": True},
        "auto_install_deps": {
            "type": bool, 
            "default": True, 
            "desc": "Installa automaticamente le dipendenze mancanti all'avvio"},
        "gate_shell_commands": {
            "type": bool, 
            "default": True, 
            "desc": "Richiede approvazione utente prima di eseguire comandi shell tramite tool"},
        "log_level": {
            "type": str, 
            "default": "INFO", 
            "desc": "Livello di logging del sistema"},
        "provider": {
            "type": str, 
            "default": "lm_studio", 
            "desc": "Provider predefinito (fallback globale)"},
        "model": {
            "type": str, 
            "default": "lm_studio_default", 
            "desc": "Modello predefinito (fallback globale)"},
    },
    "providers": {
        "desc": "Definisce endpoint API, autenticazione e modelli disponibili.",
        "provider_fields": {
            "type": {
                "type": str,
                "required": True, 
                "desc": "Tipo API (es. openai_compatible)"},
            "base_url": {
                "type": str, 
                "required": True, 
                "desc": "URL base completamenti"},
            "api_key": {
                "type": str, 
                "default": "", 
                "desc": "Chiave API opzionale"},
        },
        "models_section": {
            "desc": "Definisce i modelli disponibili in questo provider.",
            "model_fields": {
                "provider": {
                    "type": str, 
                    "required": True, 
                    "desc": "Nome del provider genitore"},
                "id": {
                    "type": str, 
                    "required": True, 
                    "desc": "ID inviato all'API per selezionare il modello. Deve essere unico globalmente."},
                "temperature": {
                    "type": float, 
                    "default": 0.7, 
                    "desc": "Temperatura di generazione"},
                "max_tokens": {
                    "type": int, 
                    "default": 4096, 
                    "desc": "Token massimi per risposta"},
                "context_max_tokens": {
                    "type": int, 
                    "default": 100000, 
                    "desc": "Finestra di contesto in TOKEN (usato per memory management)"},
                "top_p": {
                    "type": float, 
                    "default": 1.0, 
                    "desc": "Nucleus sampling"},
                "top_k": {
                    "type": int, 
                    "default": 0, 
                    "desc": "Top-k sampling"},
                "min_p": {
                    "type": float, 
                    "default": 0.0, 
                    "desc": "Min-p sampling"},
                "presence_penalty": {
                    "type": float, 
                    "default": 0.0, 
                    "desc": "Penalità presenza"},
                "repetition_penalty": {
                    "type": float, 
                    "default": 1.0, 
                    "desc": "Penalità ripetizione"},
                "enable_thinking": {
                    "type": bool, 
                    "default": False, 
                    "desc": "Abilita modalità reasoning/thinking"},
            }
        }
    },
    "agents": {
        "desc": "Configurazione per ogni agente.",
        "agent_fields": {
            "config": {
                "working_directory": {
                    "type": str, 
                    "required": True, "desc": "Directory di lavoro dell'agente"},
                "shared_directories": {
                    "type": list, 
                    "default": [], 
                    "desc": "Directory condivise (normalizzato automaticamente in lista)"},
                "telegram_token": {
                    "type": str, 
                    "default": "", 
                    "desc": "Token bot Telegram"},
                "streaming": {
                    "type": bool, 
                    "default": False, 
                    "desc": "Abilita streaming risposte"},
                "summarize_on_load": {
                    "type": bool, 
                    "default": False, 
                    "desc": "Riassume sessione precedente all'avvio"},
                "gate_shell_commands": {
                    "type": bool, 
                    "default": None, 
                    "desc": "Override gate shell per questo agente (null = usa globale)"},
                "load_previous_sessions_on_startup": {
                    "type": bool, 
                    "default": False, 
                    "desc": "Override load previous sessions per questo agente (null = usa globale)"},
                "load_shared_context": {
                    "type": bool, 
                    "default": False, 
                    "desc": "Override load shared context per questo agente (null = usa globale)"},
            },
            "models": {
                "model": {
                    "type": str, 
                    "required": True, 
                    "default": "lm_studio_default", 
                    "desc": "Chiave modello da providers.models"},
                "fallback_model": {
                    "type": str, 
                    "default": None, 
                    "desc": "Modello fallback in caso di errore API"},
            },
            "tools": {
                "desc": "Lista di tool disponibili per l'agente",
                "tool_fields": {
                    "name": {"type": str, "required": True, "desc": "Nome del tool"},
                    "gate_after_use": {"type": bool, "default": False, "desc": "Blocca esecuzione finché l'utente non approva dopo l'uso del tool"},
                }
            }
        }
    }
}

class ConfigError(Exception):
    """Raised for configuration validation failures."""
    pass

class ConfigManager:
    """Manages config.yaml with schema-driven validation, backup chain, and auto-restoration."""
    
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
    
    def __init__(self, config_path: Path):
        self.path = config_path
        self.data: Dict[str, Any] = {}
        self._ensure_integrity()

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

    def _ensure_integrity(self):
        """
        Robust configuration lifecycle management:
        1. Try loading primary config.yaml.
        2. Validate against schema & check uniqueness.
        3. If valid -> Save backup to .bak and finish.
        4. If invalid/missing -> Attempt restore from .bak.
        5. If .bak missing/fails -> Generate fresh template from CONFIG_SCHEMA.
        """
        logger.debug("Avvio controllo integrità config: %s", self.path)

        primary_valid = False
        primary_incompatible = False
        primary_error: Optional[str] = None

        if not self.path.exists():
            logger.warning(
                "Config file '%s' non esiste — generazione nuovo template.",
                self.path,
            )
            self._generate_template()
            return

        logger.debug("Config primario trovato: %s", self._file_debug_info(self.path))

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
                        f"  Linea {i + 1}: {stripped!r} — possibile YAML non valido "
                        f"(formato o indentazione)"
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
            self.data = self._load_yaml(self.path)
        except ConfigError as e:
            primary_error = (
                f"Errore parsing YAML nel config primario '{self.path}'.\n"
                f"{e}"
            )
            logger.error(primary_error)
            primary_incompatible = True

        # Validazione schema
        if not primary_incompatible:
            try:
                self._validate()
                self._normalize()
                primary_valid = True
            except ConfigError as e:
                primary_error = (
                    f"Errore validazione schema nel config primario '{self.path}'.\n"
                    f"{e}"
                )
                logger.error(primary_error)
                primary_incompatible = True

        if primary_valid:
            logger.info("Config '%s' caricato e validato con successo.", self.path)
            self._save_backup()
            return

        # Config primaria non valida: salva copia scartata
        if primary_incompatible:
            discarded_path = self._save_discarded_config(
                self.path,
                self.data if self.data else None,
                label="incompatible",
                reason=primary_error,
            )

            logger.warning(
                "Config primario incompatibile scartato. File salvato: %s",
                discarded_path or "salvataggio fallito",
            )

        # Tentativo backup
        bak_path = Path(str(self.path) + ".bak")
        logger.info("Tentativo di ripristino da backup dopo config primario non valido.")

        if self._try_restore_backup(bak_path):
            return

        logger.critical(
            "Nessun backup valido trovato. Generazione di un nuovo config template in '%s'.",
            self.path,
        )
        self._generate_template()

    def _build_validation_report(self, data: Optional[Dict] = None) -> str:
        """Restituisce una descrizione leggibile dei problemi del config corrente."""
        source = self.data if data is None else data

        try:
            self._validate(data=source)
            return "  Nessun problema specifico identificato."
        except ConfigError as e:
            return str(e)
    
    def _try_restore_backup(self, bak_path: Path) -> bool:
        """Tenta di ripristinare il config da un backup. Restituisce True se riuscito."""
        logger.info("Tentativo di ripristino dal backup '%s'...", bak_path)

        if not bak_path.exists():
            logger.warning("File di backup non trovato: '%s'.", bak_path)
            return False

        logger.debug("Backup trovato: %s", self._file_debug_info(bak_path))

        try:
            restored_data = self._load_yaml(bak_path)

        except ConfigError as e:
            reason = (
                f"Backup non caricabile/parsing YAML fallito.\n"
                f"Backup: {bak_path}\n"
                f"Errore: {e}"
            )
            logger.error(reason)

            self._save_discarded_config(
                bak_path,
                None,
                label="incompatible_backup",
                reason=reason,
            )
            return False

        try:
            self._validate(data=restored_data)

        except ConfigError as e:
            reason = (
                f"Backup YAML leggibile ma non valido secondo lo schema.\n"
                f"Backup: {bak_path}\n"
                f"{e}"
            )
            logger.error(reason)

            self._save_discarded_config(
                bak_path,
                restored_data,
                label="incompatible_backup",
                reason=reason,
            )
            return False

        try:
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
                bak_path,
                self.path,
            )
            return True

        except Exception as e:
            reason = (
                f"Backup valido ma errore durante la scrittura del config primario.\n"
                f"Backup: {bak_path}\n"
                f"Destinazione: {self.path}\n"
                f"Errore: {e}"
            )
            logger.error(reason)

            self._save_discarded_config(
                bak_path,
                restored_data,
                label="restore_write_failed",
                reason=reason,
            )
            return False

    def _validate(self, data: Optional[Dict] = None):
        """
        Validates structure, types, required fields, model references and uniqueness.
        
        Important:
        - Uses `self.data if data is None else data`.
        Do NOT use `data or self.data`, otherwise an empty dict passed explicitly
        would be ignored.
        """
        source = self.data if data is None else data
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
            if not isinstance(value, expected_type):
                add(
                    path,
                    f"tipo non valido: atteso {type_name(expected_type)}, "
                    f"trovato {type(value).__name__} con valore {value!r}"
                )

        logger.debug("Inizio validazione config.")

        if not isinstance(source, dict):
            raise ConfigError(
                f"Config root non valida: atteso dict, trovato {type(source).__name__}."
            )

        # ------------------------------------------------------------------
        # Global fields: nel tuo template sono top-level, NON sotto "global".
        # ------------------------------------------------------------------
        if isinstance(source.get("global"), dict):
            add(
                "global",
                "sezione non supportata in questo formato: i campi globali "
                "devono stare al root del file, es. default_agent:, provider:, model:"
            )

        for key, field in CONFIG_SCHEMA["global"].items():
            path = key
            required = field.get("required", False)
            expected = field.get("type")

            if required and key not in source:
                add(path, "campo obbligatorio mancante")
                continue

            if key in source:
                check_type(path, source[key], expected)

        # ------------------------------------------------------------------
        # Providers
        # ------------------------------------------------------------------
        providers = source.get("providers")
        if not isinstance(providers, dict):
            add("providers", "campo mancante o non valido: atteso dizionario")
            providers = {}

        seen_model_keys: Dict[str, str] = {}     # chiave-modello (nome) -> path già visto
        available_model_keys = set()

        # Per la nuova logica: una chiave è "validamente definita" solo se ha un id valido
        # (presente, stringa, non vuoto). Le chiavi senza id valido non concorrono al check
        # di duplicazione: l'errore prioritario è la mancanza/invalidità dell'id stesso.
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
                # 1) Gli ID possono essere duplicati: NON è più un errore.
                # 2) I nomi (chiavi-modello) devono essere unici globalmente,
                #    ma l'enforcement scatta solo se l'id di QUESTO modello è valido.
                #    Se l'id è mancante/non valido, l'errore prioritario è già stato
                #    aggiunto sopra (campo obbligatorio mancante / tipo non valido).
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
                else:
                    logger.debug(
                        "Skip controllo unicità nome per %s: id mancante o non valido, "
                        "errore prioritario già segnalato.",
                        model_path,
                    )
                # ──────────────────────────────────────────────────────

        # ------------------------------------------------------------------
        # Agents
        # ------------------------------------------------------------------
        agents = source.get("agents")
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

    def _normalize(self):
        """Ensures types are consistent."""
        logger.debug("Avvio normalizzazione config.")

        agents = self.data.get("agents", {})

        if not isinstance(agents, dict):
            logger.debug("Normalizzazione saltata: 'agents' non è un dizionario.")
            return

        for agent_name, agent_cfg in agents.items():
            if not isinstance(agent_cfg, dict):
                logger.debug(
                    "Normalizzazione saltata per agent '%s': configurazione non dict.",
                    agent_name,
                )
                continue

            config_section = agent_cfg.get("config", {})

            if not isinstance(config_section, dict):
                logger.debug(
                    "Normalizzazione saltata per agent '%s': config non dict.",
                    agent_name,
                )
                continue

            dirs = config_section.get("shared_directories")

            if isinstance(dirs, str):
                logger.debug(
                    "Normalizzazione agents.%s.config.shared_directories: str -> list. Valore originale: %r",
                    agent_name,
                    dirs,
                )
                config_section["shared_directories"] = [dirs]

            elif dirs is None:
                logger.debug(
                    "Normalizzazione agents.%s.config.shared_directories: None/mancante -> []",
                    agent_name,
                )
                config_section["shared_directories"] = []

            elif not isinstance(dirs, list):
                logger.warning(
                    "Normalizzazione agents.%s.config.shared_directories: tipo non valido %s -> []. Valore originale: %r",
                    agent_name,
                    type(dirs).__name__,
                    dirs,
                )
                config_section["shared_directories"] = []

        logger.debug("Normalizzazione config completata.")

    def _save_backup(self):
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
        """
        Saves a copy of a discarded config file for later inspection.

        Also writes a .reason.txt file with the exact reason why it was discarded.
        Returns the actual saved path.
        """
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

            logger.debug("Motivo scarto config '%s':\n%s", filepath, reason_text)

            return target_path

        except Exception as e:
            logger.warning(
                "Impossibile salvare config scartata da '%s' a '%s': %s",
                filepath,
                target_path,
                e,
            )
            return None
    
    def _generate_template(self):
        """Writes a clean, commented YAML template derived directly from CONFIG_SCHEMA."""
        lines = ["# CecioClaw Configuration", "# Auto-generated from CONFIG_SCHEMA. Edit safely.", ""]

        # Helper: format default value safely (some fields may not have one)
        def _fmt(field_dict):
            raw = field_dict.get("default")
            if raw is None:
                return '""'
            return f'"{raw}"' if isinstance(raw, str) else repr(raw)

        # Global
        lines.append("# ── Global Settings ──")
        for key, field in CONFIG_SCHEMA["global"].items():
            val = _fmt(field)
            lines.append(f'{key}: {val} # {field["desc"]}')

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

        lines.append("\n  openrouter:")
        lines.append("    type: \"openai_compatible\"")
        lines.append("    base_url: \"https://openrouter.ai/api/v1\"")
        lines.append('    api_key: "" # Inserisci la tua chiave qui')
        lines.append("    models:")
        lines.append("      openrouter_default:")
        lines.append("        provider: \"openrouter\"")
        lines.append('        id: ""')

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
        lines.append("      - name: \"web_search\"")
        lines.append("        gate_after_use: true # Richiede approvazione dopo l'uso")

        with open(self.path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
        self.data = self._load_yaml(self.path)

    # ── Public API ──────────────────────────────────────

    def get_model_config(self, display_name: str) -> Dict[str, Any]:
        """Resolves a model by its key (display name) to full config + provider details."""
        models_registry = {}
        for prov_name, prov_cfg in self.data.get("providers", {}).items():
            if not isinstance(prov_cfg, dict): continue
            base_url = prov_cfg.get("base_url")
            api_key = prov_cfg.get("api_key", "")
            for key, model_def in prov_cfg.get("models", {}).items():
                models_registry[key] = {
                    "provider_name": prov_name,
                    "id": model_def.get("id"),
                    "base_url": base_url,
                    "api_key": api_key,
                    **model_def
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

    def validate(self):
        """Public validation method."""
        self._validate()

    # ── Compat helpers for engine.py ────────────────────────────────
    def get(self, key: str, default=None):
        """Generic getter from top-level config data."""
        return self.data.get(key, default)

    def get_str(self, key: str, default: Optional[str] = None) -> str:
        """Get a string value from the global section (compat helper)."""
        val = self.data.get(key, default)
        return str(val) if val is not None else (default or "")

    def get_int(self, key: str, default: int = 0) -> int:
        """Get an integer value from config with schema fallback."""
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
