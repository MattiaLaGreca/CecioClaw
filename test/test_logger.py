"""Test per il logger manager."""

import pytest
import logging
from pathlib import Path
from unittest.mock import MagicMock, patch
from core.common.logger import LoggerManager


class TestLoggerManager:
    """Verifica configurazione e comportamento del logger."""

    def test_setup_returns_logger(self, tmp_path):
        log_dir = tmp_path / "logs"
        log_dir.mkdir()
        
        logger = LoggerManager.setup(log_dir, level=logging.INFO)
        
        assert logger is not None
        assert isinstance(logger, logging.Logger)
        assert logger.name == "cecioclaw"

    def test_setup_singleton_behavior(self, tmp_path):
        """LoggerManager deve essere singleton."""
        LoggerManager._instance = None
        
        log_dir = tmp_path / "logs"
        log_dir.mkdir()
        
        logger1 = LoggerManager.setup(log_dir, level=logging.DEBUG)
        handlers1_count = len(logger1.handlers)
        
        # Reset singleton per il secondo setup con path diverso
        LoggerManager._instance = None
        
        log_dir2 = tmp_path / "logs2"
        log_dir2.mkdir()
        logger2 = LoggerManager.setup(log_dir2, level=logging.INFO)
        handlers2_count = len(logger2.handlers)
        
        # Stesso logger object (same name), handlers should be refreshed
        assert logger1 is logger2
        # Verify handlers were refreshed (should have new file handlers pointing to new dirs)
        assert handlers1_count == handlers2_count  # Same count but different handlers

    def test_singleton_returns_same_instance(self):
        """Chiamate multiple devono restituire lo stesso logger."""
        # Reset prima del test
        LoggerManager._instance = None
        
        log_dir = Path("logs")
        log_dir.mkdir(exist_ok=True)
        
        logger1 = LoggerManager.setup(log_dir, level=logging.WARNING)
        logger2 = LoggerManager.setup(log_dir, level=logging.ERROR)  # stesso path
        
        assert logger1 is logger2

    def test_logger_sets_correct_level(self, tmp_path):
        LoggerManager._instance = None
        
        log_dir = tmp_path / "logs"
        log_dir.mkdir()
        
        logger = LoggerManager.setup(log_dir, level=logging.DEBUG)
        assert logger.level == logging.DEBUG

    def test_setup_creates_log_file(self, tmp_path):
        LoggerManager._instance = None
        
        log_dir = tmp_path / "logs"
        log_dir.mkdir()
        
        LoggerManager.setup(log_dir, level=logging.INFO)
        
        log_file = log_dir / "execution.log"
        assert log_file.exists()

    @pytest.mark.parametrize("level", [logging.DEBUG, logging.INFO, logging.WARNING, logging.ERROR])
    def test_all_log_levels_work(self, tmp_path, level):
        """Verifica che tutti i livelli di log siano supportati."""
        LoggerManager._instance = None
        
        log_dir = tmp_path / "logs"
        log_dir.mkdir()
        
        logger = LoggerManager.setup(log_dir, level=level)
        assert logger.level == level

    def test_logger_has_handlers(self, tmp_path):
        log_dir = tmp_path / "logs"
        log_dir.mkdir()
        
        # Reset singleton
        LoggerManager._instance = None
        
        logger = LoggerManager.setup(log_dir, level=logging.INFO)
        
        assert len(logger.handlers) > 0

    def test_multiple_setup_calls_same_logger(self):
        """Reset e verifica."""
        LoggerManager._instance = None
        
        log_dir = Path("logs")
        log_dir.mkdir(exist_ok=True)
        
        logger1 = LoggerManager.setup(log_dir, level=logging.INFO)
        assert id(LoggerManager._instance) == id(logger1)

    def test_logger_can_be_reset(self, tmp_path):
        """Test reset manuale del singleton."""
        LoggerManager._instance = None
        
        log_dir = tmp_path / "logs"
        log_dir.mkdir()
        
        logger1 = LoggerManager.setup(log_dir, level=logging.INFO)
        initial_level = logger1.level
        
        # Reset
        LoggerManager._instance = None
        
        logger2 = LoggerManager.setup(log_dir, level=logging.DEBUG)
        
        # Stesso logger object, but level should be updated
        assert logger1 is logger2
        assert logger2.level == logging.DEBUG
        assert initial_level != logger2.level

    def test_logger_output(self, tmp_path):
        """Verifica che il logger possa essere usato."""
        log_dir = tmp_path / "logs"
        log_dir.mkdir()
        
        # Reset singleton
        LoggerManager._instance = None
        
        logger = LoggerManager.setup(log_dir, level=logging.DEBUG)
        
        # Deve poter scrivere senza errori
        for method in ("debug", "info", "warning", "error", "critical"):
            func = getattr(logger, method)
            func("test message")