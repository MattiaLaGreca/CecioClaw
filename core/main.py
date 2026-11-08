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

    restart_requested = False

    async def do_restart():
        nonlocal restart_requested
        logger.info("Restarting application...")
        print("🔄 Restarting CecioClaw...")
        restart_requested = True
        try:
            await scheduler.stop()
        except Exception as e:
            logger.error("Error stopping scheduler during restart: %s", e)
        try:
            await channel_mgr.stop_all()
        except Exception as e:
            logger.error("Error stopping channels during restart: %s", e)
        try:
            config.stop_watching()
        except Exception as e:
            logger.error("Error stopping config watcher during restart: %s", e)

        # Allow brief moment for any pending events / socket cleanup
        await asyncio.sleep(0.2)
        if restart_requested:
            logger.info("Spawning new process for restart via do_restart...")
            args = [sys.executable] + sys.argv
            os.execv(sys.executable, args)

    CommandRouter.restart_callback = do_restart

    async def stop_web_and_supervisor():
        nonlocal web_server, web_task
        if web_server is not None:
            web_server.should_exit = True
        if web_task is not None:
            try:
                await asyncio.wait_for(asyncio.shield(web_task), timeout=2.0)
            except Exception:
                pass
        try:
            from core.engine.supervisor import InferenceEngineSupervisor
            sup = InferenceEngineSupervisor.get_instance()
            await sup.stop()
        except Exception as e:
            logger.debug("Supervisor stop error: %s", e)

    async def handle_shutdown():
        logger.info("Graceful shutdown initiated via signal...")
        await scheduler.stop()
        await channel_mgr.stop_all()
        config.stop_watching()
        await stop_web_and_supervisor()

    setup_graceful_shutdown(loop, handle_shutdown)

    # Start Web Station & Inference Engine (FastAPI on port 8055)
    web_server = None
    web_task = None
    try:
        import uvicorn
        from core.inference_monitor.app import app as web_app
        web_enabled = config.get_default("web_station.enabled", True)
        if web_enabled:
            web_port = int(config.get_default("web_station.port", 8055))
            web_host = config.get_default("web_station.host", "127.0.0.1")
            uv_config = uvicorn.Config(web_app, host=web_host, port=web_port, log_level="warning")
            web_server = uvicorn.Server(uv_config)
            web_task = asyncio.create_task(web_server.serve())
            logger.info("CecioClaw Web Station active on http://%s:%s", web_host, web_port)
            print(f"\n🌐 Web Station attiva: http://{web_host}:{web_port}\n")
    except Exception as e:
        logger.warning("Could not start Web Station: %s", e)

    # Auto-start local inference engine model if configured
    try:
        from core.engine.supervisor import InferenceEngineSupervisor
        sup = InferenceEngineSupervisor.get_instance()
        auto_start = config.get_default("inference.auto_start", False)
        default_model = config.get_default("inference.default_model", None)
        if auto_start and default_model:
            logger.info("Auto-starting local inference engine with model: %s", default_model)
            asyncio.create_task(sup.ensure_running(default_model))
    except Exception as e:
        logger.warning("Could not check/auto-start inference engine: %s", e)

    # Pre-warm Laya Reflex Layer if enabled before signaling system ready
    try:
        from core.engine.reflex_layer import ReflexLayer
        reflex_inst = ReflexLayer.get_instance()
        if reflex_inst.is_enabled():
            logger.info("Pre-warming Laya Reflex Model before starting channels...")
            await reflex_inst.warmup()
    except Exception as e:
        logger.warning("Could not pre-warm Laya Reflex Layer: %s", e)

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
        await stop_web_and_supervisor()

    if restart_requested:
        logger.info("Spawning new process for restart via main exit...")
        args = [sys.executable] + sys.argv
        os.execv(sys.executable, args)

    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
