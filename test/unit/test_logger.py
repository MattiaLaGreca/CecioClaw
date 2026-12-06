import logging
from pathlib import Path
from core.common.logger import LoggerManager

def test_logger_setup_creates_run_folder(tmp_path: Path):
    log_dir = tmp_path / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    
    # Reset singleton if previously set
    LoggerManager._instance = None
    LoggerManager._current_run_dir = None
    
    # Setup logger
    logger = LoggerManager.setup(log_dir, level=logging.INFO, run_folder=True)
    logger.info("Session started")
    
    run_dir = LoggerManager.get_run_dir()
    assert run_dir.parent == log_dir
    assert run_dir.name.startswith("run_")
    assert run_dir.is_dir()
    
    # Check execution.log inside run_dir
    exec_log = run_dir / "execution.log"
    assert exec_log.exists()
    content = exec_log.read_text(encoding="utf-8")
    assert "Session started" in content
    
    # Check debug log paths
    api_debug_path = LoggerManager.get_api_debug_log_path()
    api_debug_msg_path = LoggerManager.get_api_debug_messages_path()
    assert api_debug_path == run_dir / "api_debug.log"
    assert api_debug_msg_path == run_dir / "api_debug_messages.md"
    
    # Clean up handlers so other tests aren't affected
    for handler in logger.handlers[:]:
        handler.close()
        logger.removeHandler(handler)
    LoggerManager._instance = None
    LoggerManager._current_run_dir = None
