"""Centralized logging configuration for CecioClaw."""

import logging
import sys
import io
from pathlib import Path
from typing import Optional


class LoggerManager:
    """Manages logging configuration across the application."""
    
    _instance: Optional[logging.Logger] = None
    
    @classmethod
    def setup(cls, log_dir: Path, level: int = logging.DEBUG) -> logging.Logger:
        """
        Initialize logging with both file and console handlers.
        
        Args:
            log_dir: Directory for log files
            level: Logging level (default: INFO)
            
        Returns:
            Configured logger instance
        """
        if cls._instance:
            return cls._instance
        
        log_dir.mkdir(parents=True, exist_ok=True)
        
        logger = logging.getLogger("cecioclaw")
        logger.setLevel(level)
        
        # Console handler (UTF-8 safe for Windows)
        if sys.platform == 'win32':
            sys.stdout.reconfigure(encoding='utf-8', errors='replace')
        
        console_stream = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
        console_handler = logging.StreamHandler(console_stream)
        console_handler.setLevel(level)
        
        # File handler
        file_handler = logging.FileHandler(
            log_dir / "execution.log",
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
    def get(cls) -> logging.Logger:
        """Get the logger instance."""
        if not cls._instance:
            raise RuntimeError("Logger not initialized. Call LoggerManager.setup() first.")
        return cls._instance

    @staticmethod
    def create_instance(log_dir: Path, name: str = "cecioclaw", level: int = logging.DEBUG) -> logging.Logger:
        """Create a standalone logger instance (no singleton). Useful for testing or multi-instance scenarios.
        
        Args:
            log_dir: Directory for log files
            name: Logger name
            level: Logging level
            
        Returns:
            Configured logger instance (not stored as singleton)
        """
        log_dir.mkdir(parents=True, exist_ok=True)
        
        logger = logging.getLogger(name)
        if logger.handlers:
            return logger  # Already configured
        
        logger.setLevel(level)
        
        if sys.platform == 'win32':
            sys.stdout.reconfigure(encoding='utf-8', errors='replace')
        
        console_stream = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
        console_handler = logging.StreamHandler(console_stream)
        console_handler.setLevel(level)
        
        file_handler = logging.FileHandler(
            log_dir / "execution.log",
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
