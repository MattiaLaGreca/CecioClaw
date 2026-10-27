"""Centralized logging configuration for CecioClaw."""

import logging
import sys
from datetime import datetime
from pathlib import Path
from typing import Optional


class LoggerManager:
    """Manages logging configuration across the application."""
    
    _instance: Optional[logging.Logger] = None
    _current_run_dir: Optional[Path] = None
    
    @classmethod
    def setup(cls, log_dir: Path, level: int = logging.INFO, run_folder: bool = True) -> logging.Logger:
        """
        Initialize logging with both file and console handlers in a run-specific folder.
        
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
        for handler in logger.handlers[:]:  # Create a copy of the list
            handler.close()
            logger.removeHandler(handler)
        
        logger.setLevel(level)
        
        if hasattr(sys.stdout, "reconfigure"):
            try:
                sys.stdout.reconfigure(errors="replace")
            except Exception:
                pass
        
        # Console handler - use stdout directly
        console_handler = logging.StreamHandler(sys.stdout)
        console_handler.setLevel(level)
        
        # File handler
        file_handler = logging.FileHandler(
            target_dir / "execution.log",
            mode="a",
            encoding='utf-8',
            errors='replace'
        )
        file_handler.setLevel(level)
        
        # Formatter
        formatter = logging.Formatter(
            fmt="%(asctime)s [%(levelname)s] %(name)s - %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S"
        )
        console_handler.setFormatter(formatter)
        file_handler.setFormatter(formatter)
        
        logger.addHandler(console_handler)
        logger.addHandler(file_handler)
        
        cls._instance = logger
        return logger
    
    @classmethod
    def get_run_dir(cls, fallback_dir: Optional[Path] = None) -> Path:
        """Get the directory of the current run."""
        if cls._current_run_dir:
            return cls._current_run_dir
        base = fallback_dir or (Path(__file__).parent.parent.parent / "logs")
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
    def set_level(cls, level: int):
        """Update the log level for the existing logger instance and its handlers."""
        if cls._instance:
            cls._instance.setLevel(level)
            for handler in cls._instance.handlers:
                handler.setLevel(level)
    
    @classmethod
    def get(cls) -> logging.Logger:
        """Get the logger instance."""
        if not cls._instance:
            raise RuntimeError("Logger not initialized. Call LoggerManager.setup() first.")
        return cls._instance

    @staticmethod
    def create_instance(log_dir: Path, name: str = "cecioclaw", level: int = logging.INFO, mode: str = "a") -> logging.Logger:
        """Create a standalone logger instance (no singleton). Useful for testing or multi-instance scenarios.
        
        Args:
            log_dir: Directory for log files
            name: Logger name
            level: Logging level
            mode: File open mode
            
        Returns:
            Configured logger instance (not stored as singleton)
        """
        log_dir.mkdir(parents=True, exist_ok=True)
        
        logger = logging.getLogger(name)
        
        # Close and clear existing handlers to avoid duplicates
        for handler in logger.handlers[:]:
            handler.close()
            logger.removeHandler(handler)
        
        logger.setLevel(level)
        
        console_handler = logging.StreamHandler(sys.stdout)
        console_handler.setLevel(level)
        
        file_handler = logging.FileHandler(
            log_dir / f"{name}.log",
            mode=mode,
            encoding='utf-8',
            errors='replace'
        )
        file_handler.setLevel(level)
        
        formatter = logging.Formatter(
            fmt="%(asctime)s [%(levelname)s] %(name)s - %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S"
        )
        console_handler.setFormatter(formatter)
        file_handler.setFormatter(formatter)
        
        logger.addHandler(console_handler)
        logger.addHandler(file_handler)
        
        return logger
