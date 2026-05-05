"""Configuration manager for CecioClaw.

Loads, validates, backs up and writes back config.yaml based on
the template in core/config/config_template.yaml.

Flow:
  1. Load user config.yaml (if it exists)
  2. Validate against template schema
  3. If valid → backup to backup/ dir, write merged config
  4. If invalid → try last backup; if backup fails → create from template with valid parts
  5. Write error log for invalid configs

All config writes preserve the template format (comments, structure).
"""

import copy
import hashlib
import os
import sys
import threading
from datetime import datetime
from pathlib import Path

# ── ruamel.yaml import (lazy with install-on-demand) ──────────────

_RuYAML_GLOBAL = None


def _ensure_ruamel():
    """Ensure ruamel.yaml is available, installing if necessary."""
    global _RuYAML_GLOBAL
    if _RuYAML_GLOBAL is not None:
        return True
    try:
        from ruamel.yaml import YAML as RuYAML
        _RuYAML_GLOBAL = RuYAML
        return True
    except ImportError:
        pass
    # Install on demand
    try:
        import subprocess
        subprocess.check_call(
            [sys.executable, '-m', 'pip', 'install', '--quiet', 'ruamel.yaml'],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        from ruamel.yaml import YAML as RuYAML
        _RuYAML_GLOBAL = RuYAML
        return True
    except Exception:
        print("[ERROR] Failed to install ruamel.yaml — config will not work")
        return False


def _make_yaml_instance():
    """Create a configured ruamel.yaml.YAML instance."""
    Cls = _RuYAML_GLOBAL
    if Cls is None:
        raise RuntimeError("ruamel.yaml is not available — ensure it's installed")
    y = Cls()
    y.preserve_quotes = True
    y.width = 120
    return y


# ── Constants ──────────────────────────────────────────────

ROOT_DIR = Path(__file__).parent.parent.parent  # project root
CONFIG_TEMPLATE_PATH = ROOT_DIR / 'core' / 'config' / 'config_template.yaml'
CONFIG_FILE_PATH = ROOT_DIR / 'config.yaml'
BACKUP_DIR = ROOT_DIR / 'backup'
ERROR_LOG_DIR = ROOT_DIR


class ConfigManager:
    """Manages config.yaml lifecycle: load, validate, backup, write."""

    def __init__(self, path=None):
        self.path = Path(path) if path else CONFIG_FILE_PATH
        self._data = {}
        self._watching = False
        self._on_reload_callback = None
        self._last_hash = None
        self._lock = threading.Lock()  # Protects _data, _last_hash, _on_reload_callback

        os.makedirs(self.path.parent, exist_ok=True)

        # Ensure ruamel.yaml is available
        if not _ensure_ruamel():
            raise RuntimeError("ruamel.yaml could not be loaded or installed")

        # Parse template
        from .template_parser import TemplateParser
        self.template_parser = TemplateParser(CONFIG_TEMPLATE_PATH)
        self.template_parser.parse()

        # Load and validate config
        self._load_and_process()

    @property
    def data(self):
        """The current validated config data (deep copy)."""
        return copy.deepcopy(self._data)

    @data.setter
    def data(self, value):
        if isinstance(value, dict):
            self._data = copy.deepcopy(value)
        else:
            raise TypeError("Config data must be a dict")

    # ── Load & Process Pipeline ──────────────────────────────

    def _load_and_process(self):
        """Main load → validate → backup/write pipeline."""

        if not self.path.exists():
            self._create_template_config()
            return

        raw_data = self._parse_yaml_file_safe(self.path)
        if raw_data is None:
            self._handle_parse_failure()
            return

        # Validate against template schema (Level 1 + Level 2)
        from .validator import ConfigValidator
        validator = ConfigValidator(self.template_parser)
        is_valid, errors = validator.validate(raw_data)

        if is_valid:
            self._data = raw_data
            self._write_merged_config(raw_data)
            # Already validated, skip redundant validation in backup
            self._backup_config(validated=False)
            return

        # ── Invalid config handling ──────────────────────
        print(f"[WARNING] Invalid config.yaml:\n  " + "\n  ".join(errors))
        self._write_error_log(errors)

        last_backup = self._find_last_backup()
        if last_backup and last_backup.exists():
            backup_data = self._parse_yaml_file_safe(last_backup)
            if backup_data is not None:
                validator2 = ConfigValidator(self.template_parser)
                valid2, errors2 = validator2.validate(backup_data)
                if valid2:
                    print(f"[INFO] Restoring config from backup: {last_backup.name}")
                    self._data = backup_data
                    self._write_merged_config(backup_data)
                    return

        # No usable backup → partial template with valid parts
        print("[INFO] Creating new config from template with partial data")
        self._create_partial_template(raw_data or {})

    def _parse_yaml_file_safe(self, filepath):
        """Parse YAML safely; returns dict or None on any failure."""
        try:
            y = _make_yaml_instance()
            with open(filepath, 'r', encoding='utf-8') as f:
                result = y.load(f)
            return result if isinstance(result, dict) else {}
        except Exception as e:
            print(f"[ERROR] YAML parse failed for {filepath}: {e}")
            return None

    def _handle_parse_failure(self):
        """Complete YAML parse failure — try backup or create template."""
        last_backup = self._find_last_backup()
        if last_backup and last_backup.exists():
            print(f"[INFO] Restoring config from backup: {last_backup.name}")
            data = self._parse_yaml_file_safe(last_backup)
            if data is not None:
                from .validator import ConfigValidator
                validator = ConfigValidator(self.template_parser)
                valid, errors = validator.validate(data)
                if valid:
                    self._data = data
                    self._write_merged_config(data)
                    return

        print("[INFO] Creating new config from template")
        self._create_template_config()

    # ── Template creation helpers ──────────────────────────────

    def _create_template_config(self):
        """Create a fresh config.yaml from the template."""
        y = _make_yaml_instance()
        with open(CONFIG_TEMPLATE_PATH, 'r', encoding='utf-8') as f:
            data = y.load(f)
        if not isinstance(data, dict):
            data = {}

        self._data = data
        self._write_yaml_file(self.path, data)
        # Template is already valid (it's the template itself), skip validation
        self._backup_config(validated=False)
        print(f"[INFO] Created new config.yaml from template at {self.path}")

    def _create_partial_template(self, user_data: dict):
        """Create a config from template with only valid parts of user data."""
        y = _make_yaml_instance()
        with open(CONFIG_TEMPLATE_PATH, 'r', encoding='utf-8') as f:
            template_data = y.load(f)
        if not isinstance(template_data, dict):
            template_data = {}

        merged = self._merge_valid_parts(user_data, template_data)
        self._data = merged
        self._write_yaml_file(self.path, merged)
        print(f"[INFO] Created partial config.yaml at {self.path}")

    def _merge_valid_parts(self, user_data: dict, template_data: dict) -> dict:
        """Merge only valid (non-placeholder, non-error) parts of user data into template."""
        result = copy.deepcopy(template_data)

        for section in ['global', 'providers', 'agents']:
            if section in user_data and isinstance(user_data[section], dict):
                if not isinstance(result.get(section), dict):
                    result[section] = {}
                self._safe_merge_section(result[section], user_data[section])

        return result

    def _safe_merge_section(self, target: dict, source: dict):
        """Deep merge source→target, skipping placeholders and invalid entries."""
        for key, value in source.items():
            if isinstance(value, dict) and key in target and isinstance(target[key], dict):
                self._safe_merge_section(target[key], value)
            elif not (isinstance(value, str) and value.startswith('<')):
                target[key] = copy.deepcopy(value)

    # ── Write & Backup ──────────────────────────────

    def _write_merged_config(self, config_data: dict):
        """Merge validated config into template format and write to disk."""
        from .validator import ConfigValidator
        y = _make_yaml_instance()

        with open(CONFIG_TEMPLATE_PATH, 'r', encoding='utf-8') as f:
            template_yaml = y.load(f)

        validator = ConfigValidator(self.template_parser)
        merged = validator.merge_config_into_template(config_data, template_yaml)
        self._write_yaml_file(self.path, merged)

    def _backup_config(self, validated: bool = True):
        """Backup current config to backup/ with timestamp.

        Args:
            validated: If True, validates config before backing up.
                      If False, skips validation (use only for already-validated configs).
        """
        # Only validate if not already validated upstream
        if validated:
            from .validator import ConfigValidator
            validator = ConfigValidator(self.template_parser)
            is_valid, errors = validator.validate(self._data)
            if not is_valid:
                print(f"[ERROR] Backup skipped — invalid config: {'; '.join(errors)}")
                return

        os.makedirs(BACKUP_DIR, exist_ok=True)
        ts = datetime.now().strftime('%Y%m%d_%H%M%S')
        backup_path = BACKUP_DIR / f"config_{ts}.yaml"

        try:
            self._write_yaml_file(backup_path, self._data)
        except Exception as e:
            print(f"[ERROR] Backup failed: {e}")

    def _find_last_backup(self):
        """Find the most recent backup file."""
        if not BACKUP_DIR.exists():
            return None
        backups = sorted(BACKUP_DIR.glob('config_*.yaml'), reverse=True)
        return backups[0] if backups else None

    def _write_yaml_file(self, filepath: Path, data: dict):
        """Write dict to YAML using ruamel.yaml (preserves comments/structure)."""
        y = _make_yaml_instance()
        os.makedirs(filepath.parent, exist_ok=True)
        with open(filepath, 'w', encoding='utf-8') as f:
            y.dump(data, f)

    # ── File watching & reload ──────────────────────────────

    def start_watching(self, poll_interval=2):
        """Start background thread that polls for file changes."""
        if self._watching:
            return
        self._watching = True
        self._last_hash = self._get_file_hash()
        t = threading.Thread(target=self._watch_loop, args=(poll_interval,), daemon=True)
        t.start()

    def stop_watching(self):
        """Stop watching the config file."""
        self._watching = False

    def on_reload(self, callback):
        """Set a callback called when validated config changes are detected.

        Args:
            callback: Callable[[dict], None] — receives the new config data.
        """
        with self._lock:
            self._on_reload_callback = callback

    def _watch_loop(self, poll_interval=2):
        while self._watching:
            try:
                current_hash = self._get_file_hash()

                # Acquire lock to safely read/write shared state
                with self._lock:
                    if current_hash and self._last_hash != current_hash:
                        new_data = self._parse_yaml_file_safe(self.path)

                        if new_data is not None:
                            from .validator import ConfigValidator
                            validator = ConfigValidator(self.template_parser)
                            valid, errors = validator.validate(new_data)

                            if valid and callable(self._on_reload_callback):
                                old_hash = self._last_hash
                                try:
                                    self._data = new_data
                                    self._write_merged_config(new_data)
                                    # Update hash ONLY after successful validation + callback setup
                                    self._last_hash = current_hash

                                    # Notify callback in its own thread to avoid blocking watcher
                                    t2 = threading.Thread(
                                        target=self._on_reload_callback, args=(new_data,), daemon=True
                                    )
                                    t2.start()
                                except Exception as e:
                                    print(f"[ERROR] Config reload failed: {e}")
                                    self._last_hash = old_hash  # don't corrupt state
                            else:
                                if errors and not valid:
                                    self._write_error_log(errors)
                                    # Don't update _last_hash for invalid configs — retry next cycle
                        else:
                            # new_data is None, file unreadable — keep old hash to retry
                            pass
                    elif current_hash is None:
                        # File doesn't exist or can't be read — don't update hash, will retry
                        pass

            except Exception as e:
                print(f"[ERROR] Watch loop error: {e}")

            import time
            time.sleep(poll_interval)

    def _get_file_hash(self):
        """MD5 hash of the config file, or None."""
        try:
            with open(self.path, 'rb') as f:
                return hashlib.md5(f.read()).hexdigest()
        except Exception:
            return None

    # ── Error logging ──────────────────────────────

    def _write_error_log(self, errors: list):
        """Write validation error to root directory."""
        os.makedirs(ERROR_LOG_DIR, exist_ok=True)
        ts = datetime.now().strftime('%Y%m%d_%H%M%S')
        log_path = ERROR_LOG_DIR / f"config_error_{ts}.log"

        with open(log_path, 'w', encoding='utf-8') as f:
            f.write(f"# Config Validation Error — {datetime.now().isoformat()}\n\n")
            f.write(f"# Source: {self.path}\n\nErrors:\n")
            for i, err in enumerate(errors, 1):
                f.write(f"  {i}. {err}\n")

    # ── Convenience accessors ──────────────────────────────

    def get(self, key: str, default=None):
        """Get a value by dotted path (e.g. 'global.default_agent')."""
        parts = key.split('.')
        current = self._data
        for part in parts:
            if isinstance(current, dict) and part in current:
                current = current[part]
            else:
                return default
        return current

    def get_int(self, key: str, default=0):
        val = self.get(key)
        if val is None:
            return default
        try:
            return int(val)
        except (ValueError, TypeError):
            return default

    def get_str(self, key: str, default=''):
        val = self.get(key)
        return '' if val is None or not isinstance(val, str) else str(val)
