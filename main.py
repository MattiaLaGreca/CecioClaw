"""CecioClaw main entry point with Channel Architecture."""

import asyncio, importlib.metadata, logging, os, subprocess, sys
from core.channels import ChannelManager, CLIChannel, TelegramChannel
from core.common import LoggerManager, Paths, setup_graceful_shutdown
from core.config import get_store
from core.dispatcher import ToolDispatcher
from core.engine import CommandRouter
from core.memory import MemoryManager
from core.scheduler import BackgroundScheduler

logger = LoggerManager.setup(Paths.logs, level=20)


def check_dependencies() -> bool:
    """Verify and install any missing requirements."""
    if not Paths.requirements.exists():
        logger.error("requirements.txt not found")
        return False
    try:
        with open(Paths.requirements, encoding="utf-8") as f:
            deps = [line.strip() for line in f if line.strip() and not line.startswith("#")]
        missing = [d for d in deps if not _is_installed(d)]
        if missing:
            logger.info("Installing missing dependencies: %s", ", ".join(missing))
            subprocess.check_call([sys.executable, "-m", "pip", "install", "--quiet"] + missing)
        return True
    except Exception as e:
        logger.error("Dependency check failed: %s", e)
        return False


def _is_installed(dep: str) -> bool:
    pkg = dep.split(">=")[0].split("<")[0].split("[")[0].strip()
    try:
        importlib.metadata.version(pkg)
        return True
    except importlib.metadata.PackageNotFoundError:
        return False


async def main() -> int:
    """Bootstrap CecioClaw core components and start communication channels."""
    print("\033[9;1t\n", end="", flush=True)
    logger.info("=" * 25 + "\nCecioClaw System Starting\n" + "=" * 25)
    if not check_dependencies():
        return 1

    config = get_store(Paths.config, Paths.config_template)
    config.validate()
    LoggerManager.set_level(getattr(logging, config.get_default("global.log_level", "INFO").upper(), logging.INFO))

    dispatcher = ToolDispatcher()
    await dispatcher.load_tools()
    memory_mgr = MemoryManager()

    telegram_channel = TelegramChannel(config, dispatcher, memory_mgr)
    cli_channel = CLIChannel(config, dispatcher, memory_mgr)

    channel_mgr = ChannelManager([
        telegram_channel,
        cli_channel,
    ])

    scheduler = BackgroundScheduler(
        config=config,
        channel_manager=channel_mgr,
        dispatcher=dispatcher,
        memory_mgr=memory_mgr,
    )
    telegram_channel.set_scheduler(scheduler)
    CommandRouter.scheduler = scheduler

    loop = asyncio.get_running_loop()
    config.on_config_reload(lambda _: (
        LoggerManager.set_level(getattr(logging, config.get_default("global.log_level", "INFO").upper(), logging.INFO)),
        loop.call_soon_threadsafe(asyncio.create_task, channel_mgr.on_config_reload()),
    ))
    config.start_watching(poll_interval=2)

    async def do_restart():
        logger.info("Restarting application...")
        print("🔄 Restarting CecioClaw...")
        await scheduler.stop()
        await channel_mgr.stop_all()
        config.stop_watching()
        await asyncio.sleep(0.5)
        os.execv(sys.executable, ["python"] + sys.argv)

    CommandRouter.restart_callback = do_restart

    async def handle_shutdown():
        logger.info("Graceful shutdown initiated via signal...")
        await scheduler.stop()
        await channel_mgr.stop_all()
        config.stop_watching()

    setup_graceful_shutdown(loop, handle_shutdown)

    try:
        await scheduler.start()
        await channel_mgr.start_all()
    except (KeyboardInterrupt, asyncio.CancelledError):
        logger.info("Interrupted by user")
        print("\n👋 Goodbye!")
    except Exception as e:
        logger.error("System fatal error: %s", e)
        print(f"❌ {e}")
        return 1
    finally:
        await scheduler.stop()
        await channel_mgr.stop_all()
        config.stop_watching()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
