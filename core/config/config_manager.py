"""Configuration manager for CecioClaw.

Handles loading, validation, defaults filling, backup/restore, and template creation.
Wraps ConfigValidator to provide a clean ALE.
"""

import copy
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, Optional

import yaml


CONFIG_TEMPLATE_PATH = Path(__file__).parent / "template.yaml"


class ConfigManager:
    """High-level config manager with validation pipeline."""
    
    def __init__(self, path):
        self.path = Path(path)
        self.data: Dict[str, Any] = {}
        self._original_data: Dict[str, Any] = {}

        if not self.path.exists():
            self._create_template()
        else:
            self._load()

        self._validate_and_fill()

    def _load(self):
        """Load YAML from file."""
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                raw = yaml.safe_load(f)
            self.data = raw if isinstance(raw, dict) else {}
        except yaml.YAMLError:
            self._create_template()

    def _create_template(self):
        """Create a minimal valid config from template."""
        with open(CONFIG_TEMPLATE_PATH, "r", encoding="utf-8") as f:
            template = yaml.safe_load(f) or {}
        self.data = copy.deepcopy(template)

    def _validate_and_fill(self):
        """Run validation and fill defaults."""
        from .validator import ConfigValidator

        validator = ConfigValidator(self.path)
        config_data = validator.load_all() if not self.data else self.data
        is_valid, errors = validator.validate(config_data)

        if is_valid:
            self.data = validator.fill_defaults()
        else:
            raise Exception(f"Config validation failed: {[e.message for e in errors]}")

    # ── Public API ────────────────────────────────────────────────────────

    def validate(self):
        """Validate the current config and fill defaults. Returns (is_valid, errors)."""
        from .validator import ConfigValidator

        validator = ConfigValidator(self.path)
        config_data = self.data or {}
        is_valid, errors = validator.validate(config_data)
        if is_valid:
            self.data = validator.fill_defaults()
        return is_valid, errors

    def on_reload(self, callback: Callable[[Dict[str, Any]], None]):
        """Register a callback to be called when the config file is reloaded."""
        self._reload_callback = callback  # type: ignore[attr-defined]

    def start_watching(self, poll_interval: float = 2.0):
        """Start watching the config file for changes in a background thread."""
        if hasattr(self, "_watch_thread") and self._watch_thread.is_alive():
            return  # Already watching

        self._stop_event = threading.Event()  # type: ignore[attr-defined]
        self._poll_interval = poll_interval
        self._last_mtime = self.path.stat().st_mtime  # type: ignore[attr-defined]

        def _watch_loop():
            while not self._stop_event.is_set():  # type: ignore[attr-defined]
                time.sleep(self._poll_interval)
                try:
                    current_mtime = self.path.stat().st_mtime
                    if current_mtime != getattr(self, "_last_mtime", None):
                        self._load()
                        if hasattr(self, "_reload_callback"):
                            self._reload_callback(self.data)  # type: ignore[attr-defined]
                        object.__setattr__(self, "_last_mtime", current_mtime)
                except Exception:
                    pass

        self._watch_thread = threading.Thread(target=_watch_loop, daemon=True)
        self._watch_thread.start()

    def stop_watching(self):
        """Stop watching the config file for changes."""
        if hasattr(self, "_stop_event"):
            self._stop_event.set()  # type: ignore[attr-defined]
 
