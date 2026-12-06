"""Centralized logging configuration for CecioClaw (Architettura a 3 Livelli).

Livello 1: Log Tecnico Dettagliato (Console / execution.log / api_debug.log)
Livello 2: Canale di Servizio / Debug (Semafori Turno, Alert Critici, Gate)
Livello 3: Canale Utente (Risposte conversazionali pulite)
"""

from __future__ import annotations

import logging
import sys
from datetime import datetime
from pathlib import Path
from typing import Optional

from .debug_channel import DebugChannel, get_debug_channel, reset_debug_channel


class LoggerManager:
    """Manages logging configuration and the 3-level logging architecture."""

    _instance: Optional[logging.Logger] = None
    _current_run_dir: Optional[Path] = None
    _debug_channel: Optional[DebugChannel] = None

    @classmethod
    def setup(
        cls,
        log_dir: Path,
        level: int = logging.INFO,
        run_folder: bool = True,
        console: bool = True,
    ) -> logging.Logger:
        """Initialize Level 1 technical logging with both file and console handlers.

        Args:
            log_dir: Base directory for log files
            level: Logging level (default: INFO)
            run_folder: If True, creates a timestamped folder (run_YYYY-MM-DD_HH-MM-SS) inside log_dir

        Returns:
            Configured logger instance
        """
        if cls._instance:
            return cls._instance

        if run_folder:
            run_name = datetime.now().strftime("run_%Y-%m-%d_%H-%M-%S")
            target_dir = log_dir / run_name
        else:
            target_dir = log_dir

        target_dir.mkdir(parents=True, exist_ok=True)
        cls._current_run_dir = target_dir

        logger = logging.getLogger("cecioclaw")

        # Close and clear existing handlers to avoid duplicates
        for handler in logger.handlers[:]:
            handler.close()
            logger.removeHandler(handler)

        logger.setLevel(level)

        if hasattr(sys.stdout, "reconfigure"):
            try:
                sys.stdout.reconfigure(errors="replace")
            except Exception:
                pass

        # Formatter
        formatter = logging.Formatter(
            fmt="%(asctime)s [%(levelname)s] %(name)s - %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )

        # Console handler (Level 1)
        if console:
            console_handler = logging.StreamHandler(sys.stdout)
            console_handler.setLevel(level)
            console_handler.setFormatter(formatter)
            logger.addHandler(console_handler)

        # File handler (Level 1: execution.log)
        file_handler = logging.FileHandler(
            target_dir / "execution.log",
            mode="a",
            encoding="utf-8",
            errors="replace",
        )
        file_handler.setLevel(level)

        # Formatter
        file_handler.setFormatter(formatter)

        logger.addHandler(file_handler)

        cls._instance = logger
        return logger

    @classmethod
    def get_run_dir(cls, fallback_dir: Optional[Path] = None) -> Path:
        """Get the directory of the current run."""
        if cls._current_run_dir:
            return cls._current_run_dir
        if fallback_dir is not None:
            base = fallback_dir
        else:
            from core.common.paths import Paths

            base = Paths.logs
        if base.exists():
            runs = [d for d in base.iterdir() if d.is_dir() and d.name.startswith("run_")]
            if runs:
                return max(runs, key=lambda d: d.name)
        return base

    @classmethod
    def get_api_debug_log_path(cls, fallback_dir: Optional[Path] = None) -> Path:
        """Get path for api_debug.log in current run folder."""
        return cls.get_run_dir(fallback_dir) / "api_debug.log"

    @classmethod
    def get_api_debug_messages_path(cls, fallback_dir: Optional[Path] = None) -> Path:
        """Get path for api_debug_messages.md in current run folder."""
        return cls.get_run_dir(fallback_dir) / "api_debug_messages.md"

    @classmethod
    def set_level(cls, level: int) -> None:
        """Update the log level for the existing logger instance and its handlers."""
        if cls._instance:
            cls._instance.setLevel(level)
            for handler in cls._instance.handlers:
                handler.setLevel(level)

    @classmethod
    def get(cls) -> logging.Logger:
        """Get the Level 1 logger instance."""
        if not cls._instance:
            raise RuntimeError("Logger not initialized. Call LoggerManager.setup() first.")
        return cls._instance

    @classmethod
    def reset(cls) -> None:
        """Reset the singleton instance (useful in tests)."""
        if cls._instance:
            for handler in cls._instance.handlers[:]:
                handler.close()
                cls._instance.removeHandler(handler)
        cls._instance = None
        cls._current_run_dir = None
        cls._debug_channel = None
        reset_debug_channel()

    # ── Integrazione Livello 2 (DebugChannel) ───────────────────────────────────

    @classmethod
    def get_debug_channel(cls) -> DebugChannel:
        """Get or initialize the Level 2 DebugChannel instance."""
        cls._debug_channel = get_debug_channel()
        return cls._debug_channel

    @classmethod
    def configure_debug_channel(
        cls,
        enabled: bool = True,
        target: str = "terminal",
        chat_id: Optional[str] = None,
        file_path: Optional[Path | str] = None,
    ) -> DebugChannel:
        """Configure and return the Level 2 DebugChannel."""
        dc = cls.get_debug_channel()
        dc.configure(enabled=enabled, target=target, chat_id=chat_id, file_path=file_path)
        return dc

    @staticmethod
    def create_instance(
        log_dir: Path,
        name: str = "cecioclaw",
        level: int = logging.INFO,
        mode: str = "a",
    ) -> logging.Logger:
        """Create a standalone logger instance (no singleton). Useful for testing or multi-instance scenarios."""
        log_dir.mkdir(parents=True, exist_ok=True)

        logger = logging.getLogger(name)

        for handler in logger.handlers[:]:
            handler.close()
            logger.removeHandler(handler)

        logger.setLevel(level)

        console_handler = logging.StreamHandler(sys.stdout)
        console_handler.setLevel(level)

        file_handler = logging.FileHandler(
            log_dir / f"{name}.log",
            mode=mode,
            encoding="utf-8",
            errors="replace",
        )
        file_handler.setLevel(level)

        formatter = logging.Formatter(
            fmt="%(asctime)s [%(levelname)s] %(name)s - %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
        console_handler.setFormatter(formatter)
        file_handler.setFormatter(formatter)

        logger.addHandler(console_handler)
        logger.addHandler(file_handler)

        return logger
