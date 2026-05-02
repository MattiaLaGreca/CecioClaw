"""CecioClaw main entry point with dependency injection and error handling."""

import os
import sys
import subprocess
import importlib.metadata
import asyncio
from pathlib import Path
from logging import getLogger

from core.common.logger import LoggerManager
from core.config import ConfigManager
from core.common.exceptions import CecioException
from core.engine import CecioEngine
from core.Tools.dispatcher import ToolDispatcher
from core.memory.memory_manager import MemoryManager

# Setup
ROOT = Path(__file__).parent
CONFIG_PATH = ROOT / "config.yaml"
LOG_DIR = ROOT / "logs"

# Initialize logger first
logger = LoggerManager.setup(LOG_DIR, level=20)  # INFO level
logger.info("=" * 60)
logger.info("CecioClaw System Starting")
logger.info("=" * 60)


def check_dependencies() -> bool:
    """
    Check and install missing dependencies.
    
    Returns:
        True if all dependencies available, False otherwise
    """
    req_file = ROOT / "requirements.txt"
    
    if not req_file.exists():
        logger.error("requirements.txt not found")
        return False
    
    try:
        with open(req_file, encoding="utf-8") as f:
            deps = [line.strip() for line in f if line.strip() and not line.startswith("#")]
        
        missing = []
        for dep in deps:
            pkg_name = dep.split(">=")[0].split("<")[0].split("[")[0]
            try:
                importlib.metadata.version(pkg_name)
            except importlib.metadata.PackageNotFoundError:
                missing.append(dep)
        
        if missing:
            logger.info(f"Installing missing dependencies: {', '.join(missing)}")
            subprocess.check_call(
                [sys.executable, "-m", "pip", "install", "--quiet"] + missing
            )
            logger.info("Dependencies installed successfully")
        else:
            logger.info("All dependencies available")
        
        return True
        
    except Exception as e:
        logger.error(f"Dependency check failed: {e}")
        return False


async def main():
    """Main async entry point."""
    try:
        # Check dependencies
        if not check_dependencies():
            logger.error("Cannot proceed without dependencies")
            return
        
        # Load configuration
        logger.info(f"Loading config from {CONFIG_PATH}")
        config = ConfigManager(CONFIG_PATH)
        config.validate()
        logger.info("Config loaded and validated")
        
        # Initialize components
        logger.info("Initializing engine, dispatcher, and memory manager...")
        engine = CecioEngine(config)
        dispatcher = ToolDispatcher(engine)
        memory_mgr = MemoryManager(ROOT / "agents")
        
        # Load tools
        await dispatcher.load_tools()
        logger.info("Tools loaded")
        
        logger.info("✅ System ready")
        print("\n" + "=" * 60)
        print("  CecioClaw Ready")
        print("=" * 60)
        print(f"  Agent: {engine.current_agent}")
        print(f"  Commands: /agent <name>, /new-session, /status")
        print("=" * 60 + "\n")
        
        # Main loop
        while True:
            try:
                raw_input = input("\n> ").strip()
                
                if not raw_input:
                    continue
                
                if raw_input.lower() in ("exit", "quit", "/quit"):
                    logger.info("Shutting down")
                    print("👋 Goodbye!")
                    break
                
                await engine.process_input(raw_input, dispatcher, memory_mgr)
                
            except KeyboardInterrupt:
                logger.info("Interrupted by user")
                print("\n👋 Goodbye!")
                break
            except CecioException as e:
                logger.error(f"System error: {e}")
                print(f"❌ Error: {e}")
            except Exception as e:
                logger.error(f"Unexpected error: {e}")
                print(f"❌ Unexpected error: {e}")
    
    except CecioException as e:
        logger.error(f"Initialization failed: {e}")
        print(f"❌ {e}")
        return 1
    except Exception as e:
        logger.error(f"Fatal error: {e}")
        print(f"❌ Fatal error: {e}")
        return 1
    
    return 0


if __name__ == "__main__":
    exit_code = asyncio.run(main())
    sys.exit(exit_code)

