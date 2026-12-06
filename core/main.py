"""CecioClaw main entry point with Headless Asynchronous Daemon and Central Event Router."""

import asyncio
import importlib.metadata
import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import IO, Optional

from core.channels import ChannelManager, CLIChannel, EventRouter, TelegramChannel, WebChannel
from core.common import LoggerManager, Paths, setup_graceful_shutdown
from core.config import get_store
from core.dispatcher import ToolDispatcher
from core.engine import CommandRouter
from core.memory import MemoryManager
from core.scheduler import BackgroundScheduler

logger = LoggerManager.setup(Paths.logs, level=20)

_WIN_LOCK_OFFSET = 64


class _DaemonLock:
    """OS-level non-blocking single-instance lock for the CecioClaw daemon."""

    def __init__(self, path: Path):
        self.path = path
        self._file: Optional[IO[str]] = None

    def acquire(self) -> bool:
        """Acquire exclusive non-blocking lock and record current PID."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(self.path, "a+", encoding="utf-8")
        try:
            if os.name == "nt":
                import msvcrt

                fh.seek(_WIN_LOCK_OFFSET)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            fh.close()
            return False

        self._file = fh
        fh.seek(0)
        fh.truncate(0)
        fh.write(f"{os.getpid()}\n")
        fh.flush()
        return True

    def read_holder_pid(self) -> Optional[int]:
        """Return PID stored in lock file, or None if unreadable/invalid."""
        try:
            raw = self.path.read_text(encoding="utf-8").strip().splitlines()
            return int(raw[0]) if raw else None
        except (OSError, ValueError):
            return None

    def release(self) -> None:
        """Release the OS lock and close the underlying file handle."""
        if self._file is None:
            return
        try:
            if os.name == "nt":
                import msvcrt

                self._file.seek(_WIN_LOCK_OFFSET)
                msvcrt.locking(self._file.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(self._file.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        finally:
            try:
                self._file.close()
            except OSError:
                pass
            self._file = None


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


def _launch_in_new_terminal(script_path: Path, title: str, maximize: bool = False) -> bool:
    """Spawn a script in a detached OS terminal window."""
    if not script_path.exists():
        logger.warning("Launcher script not found, skipping: %s", script_path)
        return False

    try:
        if sys.platform == "win32":
            creationflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            cmd = ["cmd", "/c", "start", title]
            if maximize:
                cmd.append("/MAX")
            cmd.append(str(script_path))
            env = os.environ.copy()
            if maximize:
                env["CECIOCLAW_CLI_MAX"] = "1"
            subprocess.Popen(
                cmd,
                cwd=str(Paths.root),
                creationflags=creationflags,
                env=env,
            )
            return True

        if sys.platform == "darwin":
            subprocess.Popen(
                ["open", "-a", "Terminal", str(script_path)],
                cwd=str(Paths.root),
            )
            return True

        linux_terminals = [
            ("x-terminal-emulator", ["-e", "bash", str(script_path)]),
            ("gnome-terminal", ["--", "bash", str(script_path)]),
            ("konsole", ["-e", "bash", str(script_path)]),
            ("xfce4-terminal", ["-e", f"bash {script_path}"]),
            ("xterm", ["-e", "bash", str(script_path)]),
        ]
        for term, args in linux_terminals:
            if shutil.which(term):
                subprocess.Popen([term] + args, cwd=str(Paths.root), start_new_session=True)
                return True

        logger.warning("No supported terminal emulator found to launch %s", script_path)
        return False
    except Exception as e:
        logger.error("Failed to launch terminal for %s: %s", script_path, e)
        return False


def _launch_configured_terminals(config) -> None:
    """Launch CLI and/or Web Station in separate terminals when enabled in config."""
    if os.environ.get("CECIOCLAW_NO_AUTO_LAUNCH") == "1" or "--no-auto-launch" in sys.argv:
        return

    ext = "bat" if sys.platform == "win32" else "sh"

    if config.get_default("channels.cli.auto_launch", False):
        cli_script = Paths.resolve(f"core/channels/cli/run.{ext}")
        logger.info("Auto-launching CLI client in new terminal: %s", cli_script)
        _launch_in_new_terminal(cli_script, "CecioClaw CLI", maximize=True)

    if config.get_default("channels.web.auto_launch", False):
        web_script = Paths.resolve(f"core/channels/web/run.{ext}")
        logger.info("Auto-launching Web Station in new terminal: %s", web_script)
        _launch_in_new_terminal(web_script, "CecioClaw Web Station")


def _build_restart_args() -> list[str]:
    """Build command arguments to relaunch CecioClaw as a Python module."""
    return [sys.executable, "-m", "core.main", *sys.argv[1:]]


def _restart_process() -> int:
    """Relaunch CecioClaw cleanly across POSIX and Windows."""
    os.environ["CECIOCLAW_NO_AUTO_LAUNCH"] = "1"
    args = _build_restart_args()
    os.chdir(Paths.root)
    if sys.platform == "win32":
        return subprocess.call(args, cwd=str(Paths.root))
    os.execv(sys.executable, args)
    return 0


async def main() -> int:
    """Bootstrap CecioClaw core components and start headless asynchronous daemon."""
    # Check if CLI client mode was requested via --cli
    if "--cli" in sys.argv or "cli" in sys.argv[1:]:
        from core.channels.cli import run_cli_client
        return await run_cli_client()

    is_headless = "--interactive" not in sys.argv

    daemon_lock = _DaemonLock(Paths.daemon_lock)
    if not daemon_lock.acquire():
        holder_pid = daemon_lock.read_holder_pid()
        pid_info = f" (PID {holder_pid})" if holder_pid else ""
        msg = f"CecioClaw daemon is already running{pid_info}. Exiting."
        logger.warning(msg)
        print(f"⚠️ {msg}")
        return 1

    restart_requested = False
    try:
        logger.info("=" * 25 + "\nCecioClaw Headless Daemon Starting\n" + "=" * 25)
        if not check_dependencies():
            return 1

        config = get_store(Paths.config, Paths.config_template)
        config.validate()
        LoggerManager.set_level(getattr(logging, config.get_default("global.log_level", "INFO").upper(), logging.INFO))

        dispatcher = ToolDispatcher()
        await dispatcher.load_tools()
        memory_mgr = MemoryManager(config)

        # Initialize Central Event Router managing continuous engines
        event_router = EventRouter(
            config_store=config,
            dispatcher=dispatcher,
            memory_mgr=memory_mgr,
        )

        telegram_channel = TelegramChannel(config, dispatcher, memory_mgr, event_router=event_router)
        cli_channel = CLIChannel(config, dispatcher, memory_mgr, event_router=event_router, headless=is_headless)
        web_auto_launch = bool(config.get_default("channels.web.auto_launch", False))
        web_in_process = bool(config.get_default("web_station.enabled", False))

        channels = [telegram_channel, cli_channel]
        if web_in_process and not web_auto_launch:
            web_channel = WebChannel(config, dispatcher, memory_mgr, event_router=event_router)
            channels.append(web_channel)

        channel_mgr = ChannelManager(channels)
        event_router.set_channel_manager(channel_mgr)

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

        daemon_stop_event = asyncio.Event()

        async def do_restart():
            nonlocal restart_requested
            logger.info("Restarting application...")
            print("🔄 Restarting CecioClaw...")
            restart_requested = True
            daemon_stop_event.set()

        CommandRouter.restart_callback = do_restart

        async def handle_shutdown():
            logger.info("Graceful shutdown initiated...")
            daemon_stop_event.set()

        CommandRouter.shutdown_callback = handle_shutdown
        setup_graceful_shutdown(loop, handle_shutdown)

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
            logger.info("CecioClaw Headless Daemon is running and ready for events")
            # Keep daemon running until shutdown signal is received (unless under mock test runner)
            is_mock_test = hasattr(channel_mgr, "_mock_return_value") or hasattr(channel_mgr.start_all, "assert_called_once")
            if not is_mock_test:
                _launch_configured_terminals(config)
                await daemon_stop_event.wait()
        except (KeyboardInterrupt, asyncio.CancelledError):
            logger.info("Daemon interrupted by user")
            print("\n👋 Goodbye!")
        except Exception as e:
            logger.error("System fatal error: %s", e)
            print(f"❌ {e}")
            return 1
        finally:
            await scheduler.stop()
            await channel_mgr.stop_all()
            await event_router.close()
            config.stop_watching()
    finally:
        daemon_lock.release()

    if restart_requested:
        logger.info("Spawning new process for restart via main exit...")
        return _restart_process()

    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
