"""WebChannel implementation hosting CecioClaw Web Station as a managed channel."""

import asyncio
import logging
import os
import signal
import socket
import sys
from pathlib import Path
from typing import Any, Dict, Optional, Set

from core.channels.base_channel import BaseChannel

logger = logging.getLogger(__name__)


def _is_port_in_use(host: str, port: int) -> bool:
    """Probe whether the given host and port are already in use."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if sys.platform == "win32" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            except OSError:
                pass
        sock.bind((host, port))
        return False
    except OSError:
        return True
    finally:
        try:
            sock.close()
        except Exception:
            pass


class WebChannel(BaseChannel):
    """Hosts the FastAPI Web Station ASGI server as a managed asyncio task."""

    def __init__(
        self,
        config_store: Optional[Any] = None,
        dispatcher: Optional[Any] = None,
        memory_mgr: Optional[Any] = None,
        host: Optional[str] = None,
        port: Optional[int] = None,
        app: Optional[Any] = None,
        event_router: Optional[Any] = None,
    ) -> None:
        self._config_store = config_store
        self._dispatcher = dispatcher
        self._memory_mgr = memory_mgr
        self._event_router = event_router

        # Determine host and port from arguments, env, or config
        env_host = os.environ.get("MONITOR_HOST") or os.environ.get("WEB_STATION_HOST")
        if host is not None:
            self._host = str(host)
        elif env_host:
            self._host = str(env_host)
        elif config_store:
            raw_host = config_store.get_default("web_station.host", "127.0.0.1")
            if isinstance(raw_host, str) and raw_host.upper() in ("INFO", "DEBUG", "WARNING", "ERROR"):
                self._host = "127.0.0.1"
            else:
                self._host = str(raw_host)
        else:
            self._host = "127.0.0.1"

        env_port = os.environ.get("MONITOR_PORT") or os.environ.get("WEB_STATION_PORT")
        if port is not None:
            try:
                self._port = int(port)
            except (ValueError, TypeError):
                self._port = 8055
        elif env_port:
            try:
                self._port = int(env_port)
            except (ValueError, TypeError):
                self._port = 8055
        elif config_store:
            raw_port = config_store.get_default("web_station.port", 8055)
            try:
                self._port = int(raw_port)
            except (ValueError, TypeError):
                self._port = 8055
        else:
            self._port = 8055

        self._app = app
        self._server: Optional[Any] = None
        self._server_task: Optional[asyncio.Task] = None
        self._is_running = False
        self._stop_event = asyncio.Event()

    @property
    def name(self) -> str:
        return "web"

    @property
    def is_running(self) -> bool:
        return self._is_running

    @property
    def host(self) -> str:
        return self._host

    @property
    def port(self) -> int:
        return self._port

    @property
    def app(self) -> Any:
        return self._app

    @property
    def server(self) -> Optional[Any]:
        return self._server

    @property
    def event_router(self) -> Optional[Any]:
        return self._event_router

    async def start(self) -> None:
        """Start the Web Station ASGI server as a managed asyncio task."""
        if self._is_running:
            logger.warning("WebChannel is already running.")
            return

        if self._config_store and not self._config_store.get_default("web_station.enabled", True):
            logger.info("WebChannel is disabled in configuration, skipping start.")
            return

        if _is_port_in_use(self._host, self._port):
            self._is_running = False
            raise OSError(f"Port {self._port} on host {self._host} is already in use")

        import uvicorn
        from core.channels.web.app import app as default_web_app, set_event_router
        if self._app is None:
            self._app = default_web_app

        if self._event_router is not None:
            if hasattr(self._app, "state"):
                self._app.state.event_router = self._event_router
            if self._app is default_web_app:
                set_event_router(self._event_router)

        uv_config = uvicorn.Config(
            self._app,
            host=self._host,
            port=self._port,
            log_level="warning",
            access_log=False,
        )
        self._server = uvicorn.Server(uv_config)
        self._stop_event.clear()
        task = asyncio.create_task(self._server.serve())
        self._server_task = task

        # Wait briefly until server socket binds or task terminates
        for _ in range(50):
            if self._stop_event.is_set():
                break
            if getattr(self._server, "started", False):
                break
            if task.done():
                break
            await asyncio.sleep(0.02)

        if self._stop_event.is_set():
            self._is_running = False
            logger.info("WebChannel start aborted: stop signal received during initialization.")
            return

        if task.done():
            self._is_running = False
            exc = None
            try:
                exc = task.exception()
            except (asyncio.CancelledError, Exception) as e:
                exc = e
            except BaseException as be:
                exc = be

            if exc:
                logger.error("Failed to start WebChannel uvicorn server: %s", exc)
                if isinstance(exc, SystemExit):
                    raise OSError(f"WebChannel uvicorn exited with SystemExit (port {self._port} conflict): {exc}") from exc
                raise exc
            raise OSError(f"WebChannel uvicorn server terminated unexpectedly during startup")

        self._is_running = True
        logger.info("CecioClaw Web Station active on http://%s:%s", self._host, self._port)
        print(f"\n🌐 Web Station attiva: http://{self._host}:{self._port}\n")

    async def stop(self) -> None:
        """Gracefully stop the ASGI server and release resources."""
        if not self._is_running and self._server_task is None:
            return

        self._is_running = False
        self._stop_event.set()
        logger.info("Stopping WebChannel server on http://%s:%s...", self._host, self._port)

        if self._server:
            self._server.should_exit = True

        if self._server_task:
            try:
                await asyncio.wait_for(asyncio.shield(self._server_task), timeout=3.0)
            except (asyncio.TimeoutError, asyncio.CancelledError, Exception) as e:
                logger.debug("WebChannel server task stopped: %s", e)
            finally:
                if self._server_task and not self._server_task.done():
                    self._server_task.cancel()
                    try:
                        await self._server_task
                    except (asyncio.CancelledError, Exception):
                        pass
                self._server_task = None

        if self._event_router is not None:
            try:
                from core.channels.web.app import get_event_router, set_event_router
                if get_event_router() is self._event_router:
                    set_event_router(None)
                if self._app is not None and hasattr(self._app, "state"):
                    if getattr(self._app.state, "event_router", None) is self._event_router:
                        self._app.state.event_router = None
            except Exception as e:
                logger.debug("Error unbinding EventRouter on WebChannel stop: %s", e)

        logger.info("WebChannel server stopped")

    async def on_config_reload(self) -> None:
        """Forward configuration reload event to WebChannel."""
        if not self._config_store:
            return
        raw_host = self._config_store.get_default("web_station.host", self._host)
        new_host = self._host if isinstance(raw_host, str) and raw_host.upper() in ("INFO", "DEBUG", "WARNING", "ERROR") else str(raw_host)
        raw_port = self._config_store.get_default("web_station.port", self._port)
        try:
            new_port = int(raw_port)
        except (ValueError, TypeError):
            new_port = self._port
        if new_host != self._host or new_port != self._port:
            logger.warning(
                "WebStation config changed (%s:%s -> %s:%s). Restart required to bind new address.",
                self._host, self._port, new_host, new_port,
            )

    async def send_proactive_message(
        self,
        agent_name: str,
        text: str,
        **kwargs: Any,
    ) -> bool:
        """Broadcast proactive message to connected web clients via WebSocket and SSE."""
        payload = {
            "type": "proactive_message",
            "agent": agent_name,
            "text": text,
            **kwargs,
        }
        success = False
        try:
            from core.channels.web.app import sse_broadcast, ws_broadcast
            await sse_broadcast("proactive_message", payload)
            await ws_broadcast(payload)
            success = True
        except Exception as e:
            logger.error("Failed to broadcast proactive message over WebChannel: %s", e)
        return success

    async def serve_forever(self) -> None:
        """Keep running until server stops or cancellation occurs (used by standalone runner)."""
        if self._server_task:
            try:
                await self._server_task
            except (asyncio.CancelledError, Exception):
                pass


async def _run_standalone() -> int:
    """Entry point for standalone runner `python -m core.channels.web_channel`."""
    import argparse
    from core.common import Paths, LoggerManager, setup_graceful_shutdown
    from core.config import get_store

    logger = LoggerManager.setup(Paths.logs, level=20, console=False)
    print("\n" + "=" * 35)
    print("  CecioClaw Web Station Standalone")
    print("=" * 35)

    parser = argparse.ArgumentParser(description="CecioClaw Web Station Standalone Runner")
    parser.add_argument(
        "--host",
        default=os.environ.get("MONITOR_HOST") or os.environ.get("WEB_STATION_HOST", "127.0.0.1"),
        help="Host to bind",
    )
    parser.add_argument(
        "--port",
        "-p",
        type=int,
        default=int(os.environ.get("MONITOR_PORT") or os.environ.get("WEB_STATION_PORT", "8055")),
        help="Port to bind",
    )
    args, _ = parser.parse_known_args()

    config = None
    try:
        config = get_store(Paths.config, Paths.config_template)
        config.validate()
    except Exception as e:
        logger.warning("Running without config store: %s", e)

    channel = WebChannel(host=args.host, port=args.port, config_store=config)
    loop = asyncio.get_running_loop()

    async def shutdown():
        logger.info("Standalone runner shutdown signal received")
        await channel.stop()

    setup_graceful_shutdown(loop, shutdown)

    try:
        await channel.start()
        browser_host = "127.0.0.1" if channel.host in ("0.0.0.0", "::") else channel.host
        url = f"http://{browser_host}:{channel.port}"
        print("  Status: RUNNING")
        print(f"  URL: http://{channel.host}:{channel.port}")
        print("  Press Ctrl+C to stop.")
        print("=" * 35 + "\n")

        open_browser = config.get_default("channels.web.open_browser", True) if config else True
        if (
            open_browser
            and "--no-browser" not in sys.argv
            and not os.environ.get("CECIOCLAW_NO_BROWSER")
            and not os.environ.get("PYTEST_CURRENT_TEST")
        ):
            try:
                import webbrowser
                webbrowser.open(url)
            except Exception as e:
                logger.debug("Could not open browser automatically: %s", e)

        await channel.serve_forever()
    except (KeyboardInterrupt, asyncio.CancelledError):
        logger.info("Standalone runner interrupted by user")
    finally:
        await channel.stop()

    print("\n👋 Web Station stopped.")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(_run_standalone()))
