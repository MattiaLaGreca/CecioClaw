# Handoff Report: Milestone 1 — Core Channels & Single Active Binary

**Role**: Codebase Explorer (`explorer_m1_1`)  
**Target Recipient**: Milestone 1 Sub-Orchestrator (`sub_orch_m1`) / Worker  
**Date**: 2026-11-13  
**Status**: Investigation & Architecture Design Complete  

---

## 1. Observation

### 1.1 Channel Architecture Baseline
- **`core/channels/base_channel.py` (lines 6-34)**:
  `BaseChannel(ABC)` defines the abstract contract:
  - `@property @abstractmethod def name(self) -> str:`
  - `@property @abstractmethod def is_running(self) -> bool:`
  - `@abstractmethod async def start(self) -> None:`
  - `@abstractmethod async def stop(self) -> None:`
  - `@abstractmethod async def on_config_reload(self) -> None:`
- **`core/channels/channel_manager.py` (lines 12-153)**:
  `ChannelManager` accepts `channels: Optional[List[BaseChannel]] = None`, registers them via `self.register_channel(ch)`, and:
  - Lines 48-66: `start_all()` runs `await asyncio.gather(*(channel.start() for channel in self._channels.values()))`.
  - Lines 68-85: `stop_all()` iterates over running channels and awaits `channel.stop()`.
  - Lines 96-152: `send_proactive_message(channel_name, agent_name, text, chat_id=None, reply_markup=None)` checks `"telegram"` and `"cli"` when `channel_name == "auto"`, or routes directly to `target_ch.send_proactive_message(...)`.
- **`core/channels/cli_channel.py` (lines 50-60, 225-230)**:
  Defines `name -> "cli"`, `is_running`, `start()`, `stop()`, `on_config_reload()`, and `send_proactive_message(agent_name, text)`.
- **`core/channels/telegram_channel.py` (lines 160-165, 980-1170)**:
  Defines `name -> "telegram"`, `is_running`, `start()`, `stop()`, `on_config_reload()`, and `send_proactive_message(agent_name, text, chat_id=None, reply_markup=None)`.
- **`core/channels/__init__.py` (lines 1-13)**:
  Currently exports `BaseChannel`, `ChannelManager`, `CLIChannel`, `TelegramChannel`. `WebChannel` is missing.

### 1.2 Current Main Application Lifecycle
- **`core/main.py` (lines 57-64, 110-152)**:
  - Lines 57-63:
    ```python
    telegram_channel = TelegramChannel(config, dispatcher, memory_mgr)
    cli_channel = CLIChannel(config, dispatcher, memory_mgr)
    channel_mgr = ChannelManager([telegram_channel, cli_channel])
    ```
  - Lines 135-152: Ad-hoc startup of uvicorn for FastAPI:
    ```python
    uv_config = uvicorn.Config(web_app, host=web_host, port=web_port, log_level="warning")
    web_server = uvicorn.Server(uv_config)
    web_task = asyncio.create_task(web_server.serve())
    ```
  - Lines 110-118: Ad-hoc shutdown in `stop_web_and_supervisor()`:
    ```python
    if web_server is not None:
        web_server.should_exit = True
    if web_task is not None:
        try:
            await asyncio.wait_for(asyncio.shield(web_task), timeout=2.0)
        except Exception:
            pass
    ```
  The Web Station is currently managed outside `ChannelManager` as an unmanaged ad-hoc task in `main.py`.

### 1.3 `InferenceEngineSupervisor` Binary Management
- **`core/engine/supervisor.py` (lines 261-272, 330-380)**:
  - Line 271: `self.base_bin_dir = Path(base_bin_dir) if base_bin_dir else (ROOT / "bin" / "llama")`.
  - Line 276: `self.backend: str = "vulkan"`.
  - Lines 330-353:
    ```python
    def resolve_binary(self, backend: Optional[str] = "vulkan", must_exist: bool = False) -> Path:
        is_default_layout = (
            self.base_bin_dir == (ROOT / "bin" / "llama")
            or str(self.base_bin_dir).replace("\\", "/").endswith("bin/llama")
        )
        if (
            self.base_bin_dir
            and not self.base_bin_dir.exists()
            and not is_default_layout
        ):
            raise FileNotFoundError(f"llama-server binary directory not found: {self.base_bin_dir}")

        norm_b = (backend or "vulkan").strip().lower()
        sub = "dspark" if norm_b == "dspark" else "vulkan"
        bin_path = (self.base_bin_dir / sub / "llama-server.exe").resolve()

        if must_exist and not bin_path.exists():
            raise FileNotFoundError(f"llama-server binary not found at {bin_path}")

        return bin_path
    ```
  - Lines 360-367: `build_launch_command` calls `binary = self.resolve_binary(backend)` and sets `cmd = [str(binary), ...]`.
  - Lines 404-450: `discover_models()` recursively scans `models_dir` for `.gguf` files. However, there is no `discover_binaries()`, no `set_active_binary()`, no `get_active_binary()`, and no `self._active_binary` pointer.
  - Binaries are hardcoded to dispatch based on `sub = "dspark" if norm_b == "dspark" else "vulkan"`.

### 1.4 Inference Monitor & API Endpoints
- **`core/inference_monitor/app.py` (lines 423-425, 507-514, 1216-1244, 1290-1365)**:
  - Lines 423-424: `monitor_state.sse_queues: List[asyncio.Queue] = []`.
  - Lines 507-514: `async def sse_broadcast(event_type: str, data: Any):` formats `f"event: {event_type}\ndata: {json.dumps(data)}\n\n"` and enqueues to all `sse_queues`.
  - Lines 1216-1244: SSE endpoint `GET /api/events` streams events to subscribers.
  - Lines 1290-1365: Engine supervisor endpoints exist for `/api/engine/status`, `/api/engine/start`, `/api/engine/stop`, `/api/engine/eject`, `/api/engine/hotswap`, `/api/engine/switch`.
  - Currently, NO endpoints exist for `/api/engine/binaries` or `/api/engine/binaries/select`.
  - Currently, NO WebSocket endpoint exists for `/ws/chat`.

### 1.5 Runner Scripts
- **`run.bat` & `run.sh`**:
  - `run.bat`: Starts cmd max, cds to script dir, executes `python -m core.main`.
  - `run.sh`: Checks for `venv` or `.venv` activation, executes `python3 -m core.main "$@"`.
  - There are currently no standalone runners for the web station (`run_web.bat`, `run_web.sh`).

---

## 2. Logic Chain

1. **Unification under BaseChannel**:
   - `BaseChannel` enforces `name`, `is_running`, `start()`, `stop()`, `on_config_reload()`.
   - By creating `WebChannel(BaseChannel)` in `core/channels/web_channel.py`, the uvicorn ASGI lifecycle becomes a managed citizen of `ChannelManager`.
   - `WebChannel.start()` can launch `uvicorn.Server.serve()` in a managed `asyncio.Task`, while `WebChannel.stop()` signals `server.should_exit = True` and gracefully awaits task completion.
   - This eliminates the duplicated, ad-hoc uvicorn start/stop code in `core/main.py`.

2. **Full Lifecycle and Proactive Broadcasting**:
   - `ChannelManager.start_all()` runs `asyncio.gather(*(channel.start() ...))`. Since `WebChannel.start()` returns once the uvicorn server has started listening (running `serve()` in the background task), it integrates smoothly into concurrent startup.
   - `ChannelManager.stop_all()` stops all channels orderly.
   - For proactive messages: `WebChannel.send_proactive_message(agent_name, text, **kwargs)` should broadcast both via `sse_broadcast("proactive_message", ...)` to SSE clients and via `ws_broadcast(...)` to active WebSockets on `/ws/chat`.

3. **Single Active Binary Global Pointer**:
   - Requirement R5 mandates removing per-model binary associations and enforcing a single globally active `llama-server` binary for all local models.
   - By adding `self._active_binary: Optional[Path] = None` to `InferenceEngineSupervisor`:
     - `discover_binaries() -> List[Dict[str, Any]]` scans `self.base_bin_dir` for executables matching `llama-server*`.
     - `set_active_binary(binary_identifier_or_path: Union[str, Path]) -> Path` validates existence and sets the single active pointer.
     - `get_active_binary() -> Path` returns `self._active_binary` if set, auto-discovers if available, or falls back to default resolution.
     - `resolve_binary(backend: Optional[str] = "vulkan", must_exist: bool = False) -> Path` maintains its exact signature: if `self._active_binary` is set, it returns `self._active_binary`; otherwise, it preserves legacy `vulkan`/`dspark` resolution and custom `base_bin_dir` validation.
     - Because `build_launch_command()` calls `self.resolve_binary(backend)`, all model spawns in `_spawn_process()` automatically use the single active binary!

4. **API Integration in Inference Monitor**:
   - Exposing `GET /api/engine/binaries` and `POST /api/engine/binaries/select` in `core/inference_monitor/app.py` allows the Web Station to query and dynamically switch the active binary.
   - Adding `@app.websocket("/ws/chat")` in `app.py` fulfills the requirement for bidirectional WebSocket streaming alongside existing SSE at `/api/events`.

5. **Standalone Execution**:
   - Adding `if __name__ == "__main__":` to `core/channels/web_channel.py` allows running `python -m core.channels.web_channel`.
   - Adding `run_web.bat` and `run_web.sh` provides 1-click standalone launching without starting CLI or Telegram channels.

---

## 3. Caveats

1. **Integrity Mode Constraint**:
   No test code was inspected. The design relies purely on production code inspection (`core/channels/`, `core/engine/`, `core/inference_monitor/`, `core/main.py`) and project documentation (`ORIGINAL_REQUEST.md`, `PROJECT.md`, `SCOPE.md`).
2. **Binary Directory Existence**:
   `bin/llama` may not exist in fresh checkouts or CI test runs. Both `discover_binaries()` and `resolve_binary(must_exist=False)` must handle non-existent directories gracefully without raising unhandled exceptions unless `must_exist=True` or `base_bin_dir` is explicitly non-default.
3. **Web Station Port Conflicts**:
   Default port is 8055. In environments where port 8055 might be busy, `WebChannel` must cleanly catch errors and log diagnostic messages.

---

## 4. Conclusion & Implementation Plan

### 4.1 Target File Modifications & Creations

| File | Status | Responsibility |
|---|---|---|
| `core/channels/web_channel.py` | NEW | `WebChannel(BaseChannel)` implementation & standalone runner main |
| `core/channels/__init__.py` | MODIFY | Export `WebChannel` in `__all__` |
| `core/channels/channel_manager.py` | MODIFY | Support `"web"` channel in `send_proactive_message()` |
| `core/main.py` | MODIFY | Instantiate `WebChannel`, register in `ChannelManager`, remove ad-hoc uvicorn code |
| `run_web.bat` | NEW | Windows batch script for standalone WebChannel runner |
| `run_web.sh` | NEW | Unix bash script for standalone WebChannel runner |
| `core/engine/supervisor.py` | MODIFY | Single active binary tracking (`self._active_binary`), `discover_binaries()`, `set_active_binary()`, `get_active_binary()`, backward-compatible `resolve_binary()` |
| `core/inference_monitor/app.py` | MODIFY | `GET /api/engine/binaries`, `POST /api/engine/binaries/select`, `@app.websocket("/ws/chat")`, `ws_broadcast` helper |

---

### 4.2 Detailed Specifications for Implementer

#### Specification A: `core/channels/web_channel.py`

```python
"""WebChannel implementation hosting CecioClaw Web Station as a managed channel."""

import asyncio
import logging
import signal
import sys
from pathlib import Path
from typing import Any, Dict, Optional, Set

from core.channels.base_channel import BaseChannel

logger = logging.getLogger(__name__)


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
    ) -> None:
        self._config_store = config_store
        self._dispatcher = dispatcher
        self._memory_mgr = memory_mgr

        # Determine host and port from arguments or config
        if host is not None:
            self._host = host
        elif config_store:
            self._host = str(config_store.get_default("web_station.host", "127.0.0.1"))
        else:
            self._host = "127.0.0.1"

        if port is not None:
            self._port = int(port)
        elif config_store:
            self._port = int(config_store.get_default("web_station.port", 8055))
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

    async def start(self) -> None:
        """Start the Web Station ASGI server as a managed asyncio task."""
        if self._is_running:
            logger.warning("WebChannel is already running.")
            return

        if self._config_store and not self._config_store.get_default("web_station.enabled", True):
            logger.info("WebChannel is disabled in configuration, skipping start.")
            return

        import uvicorn
        if self._app is None:
            from core.inference_monitor.app import app as web_app
            self._app = web_app

        uv_config = uvicorn.Config(
            self._app,
            host=self._host,
            port=self._port,
            log_level="warning",
            access_log=False,
        )
        self._server = uvicorn.Server(uv_config)
        self._stop_event.clear()
        self._server_task = asyncio.create_task(self._server.serve())

        # Wait briefly until server socket binds or task terminates
        for _ in range(50):
            if getattr(self._server, "started", False) or self._server_task.done():
                break
            await asyncio.sleep(0.02)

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
                self._server_task = None

        logger.info("WebChannel server stopped")

    async def on_config_reload(self) -> None:
        """Forward configuration reload event to WebChannel."""
        if not self._config_store:
            return
        new_host = str(self._config_store.get_default("web_station.host", self._host))
        new_port = int(self._config_store.get_default("web_station.port", self._port))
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
            from core.inference_monitor.app import sse_broadcast, ws_broadcast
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
    from core.common import Paths, LoggerManager, setup_graceful_shutdown
    from core.config import get_store

    logger = LoggerManager.setup(Paths.logs, level=20)
    print("\n" + "=" * 35)
    print("  CecioClaw Web Station Standalone")
    print("=" * 35)

    config = None
    try:
        config = get_store(Paths.config, Paths.config_template)
        config.validate()
    except Exception as e:
        logger.warning("Running without config store: %s", e)

    channel = WebChannel(config_store=config)
    loop = asyncio.get_running_loop()

    async def shutdown():
        logger.info("Standalone runner shutdown signal received")
        await channel.stop()

    setup_graceful_shutdown(loop, shutdown)

    try:
        await channel.start()
        print("  Status: RUNNING")
        print(f"  URL: http://{channel.host}:{channel.port}")
        print("  Press Ctrl+C to stop.")
        print("=" * 35 + "\n")
        await channel.serve_forever()
    except (KeyboardInterrupt, asyncio.CancelledError):
        logger.info("Standalone runner interrupted by user")
    finally:
        await channel.stop()

    print("\n👋 Web Station stopped.")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(_run_standalone()))
```

---

#### Specification B: `core/channels/__init__.py` and `core/channels/channel_manager.py`

In `core/channels/__init__.py`:
```python
"""CecioClaw channels package providing decoupled I/O communication abstractions."""

from .base_channel import BaseChannel
from .channel_manager import ChannelManager
from .cli_channel import CLIChannel
from .telegram_channel import TelegramChannel
from .web_channel import WebChannel

__all__ = [
    "BaseChannel",
    "ChannelManager",
    "CLIChannel",
    "TelegramChannel",
    "WebChannel",
]
```

In `core/channels/channel_manager.py` (`send_proactive_message`):
- Support `channel_name == "auto"` fallback to `web` if `tg` and `cli` are inactive or missing.
- When `target_ch.name == "web"` or generic: pass `agent_name`, `text`, and `**kwargs`.

---

#### Specification C: `core/main.py`

1. Import `WebChannel`:
   ```python
   from core.channels import ChannelManager, CLIChannel, TelegramChannel, WebChannel
   ```
2. Register in `ChannelManager`:
   ```python
   telegram_channel = TelegramChannel(config, dispatcher, memory_mgr)
   cli_channel = CLIChannel(config, dispatcher, memory_mgr)
   web_channel = WebChannel(config, dispatcher, memory_mgr)

   channel_mgr = ChannelManager([
       telegram_channel,
       cli_channel,
       web_channel,
   ])
   ```
3. Remove ad-hoc `uvicorn.Config` / `uvicorn.Server` instantiation and task creation (lines 135-152).
4. Update `stop_web_and_supervisor()`:
   ```python
   async def stop_web_and_supervisor():
       try:
           from core.engine.supervisor import InferenceEngineSupervisor
           sup = InferenceEngineSupervisor.get_instance()
           await sup.stop()
       except Exception as e:
           logger.debug("Supervisor stop error: %s", e)
   ```

---

#### Specification D: Standalone Runners (`run_web.bat`, `run_web.sh`)

`run_web.bat`:
```bat
if not "%1" == "max" start /MAX cmd /c "%~f0" max & exit /b
@echo off
cd /d %~dp0
python -m core.channels.web_channel
pause
```

`run_web.sh`:
```bash
#!/usr/bin/env bash
# CecioClaw Standalone Web Channel Runner (Linux / macOS)
set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

if [ -d "venv" ] && [ -f "venv/bin/activate" ]; then
    source venv/bin/activate
elif [ -d ".venv" ] && [ -f ".venv/bin/activate" ]; then
    source .venv/bin/activate
fi

if command -v python3 >/dev/null 2>&1; then
    exec python3 -m core.channels.web_channel "$@"
else
    exec python -m core.channels.web_channel "$@"
fi
```

---

#### Specification E: `core/engine/supervisor.py` (Single Active Binary)

In `InferenceEngineSupervisor`:
1. In `__init__`:
   ```python
   self._active_binary: Optional[Path] = None
   ```
2. Add `discover_binaries(self) -> List[Dict[str, Any]]`:
   ```python
   def discover_binaries(self) -> List[Dict[str, Any]]:
       """Recursively scan base_bin_dir for compiled llama-server binaries."""
       binaries: List[Dict[str, Any]] = []
       if not self.base_bin_dir or not self.base_bin_dir.exists():
           return binaries

       active_path = None
       try:
           active_path = self.get_active_binary()
       except Exception:
           pass

       candidate_files = []
       for p in self.base_bin_dir.rglob("*"):
           if not p.is_file():
               continue
           name_lower = p.name.lower()
           if (
               name_lower in ("llama-server.exe", "llama-server")
               or name_lower.startswith("llama-server")
           ):
               candidate_files.append(p)

       candidate_files.sort(key=lambda p: str(p.relative_to(self.base_bin_dir)))

       for p in candidate_files:
           try:
               rel_path = p.relative_to(self.base_bin_dir)
               stat = p.stat()
               resolved = p.resolve()
               is_active = (active_path is not None and resolved == active_path.resolve())

               identifier = rel_path.parent.name if rel_path.parent != Path(".") else rel_path.stem
               if not identifier or identifier == ".":
                   identifier = rel_path.stem

               binaries.append({
                   "id": str(rel_path).replace("\\", "/"),
                   "name": identifier,
                   "path": str(resolved),
                   "active": is_active,
                   "size_bytes": stat.st_size,
                   "modified_at": stat.st_mtime,
                   "backend": identifier,
               })
           except Exception as e:
               logger.debug("Error inspecting binary at %s: %s", p, e)

       return binaries
   ```
3. Add `set_active_binary(self, binary_identifier_or_path: Union[str, Path]) -> Path`:
   ```python
   def set_active_binary(self, binary_identifier_or_path: Union[str, Path]) -> Path:
       """Set the global single active llama-server binary.
       
       Args:
           binary_identifier_or_path: Path object, string path, or backend/id identifier.
       """
       target = Path(binary_identifier_or_path)
       resolved_path: Optional[Path] = None

       # 1. Direct path check
       if target.is_file():
           resolved_path = target.resolve()
       # 2. Check relative to base_bin_dir
       elif self.base_bin_dir:
           cand1 = (self.base_bin_dir / target).resolve()
           if cand1.is_file():
               resolved_path = cand1
           else:
               cand2 = (self.base_bin_dir / target / "llama-server.exe").resolve()
               if cand2.is_file():
                   resolved_path = cand2
               else:
                   cand3 = (self.base_bin_dir / target / "llama-server").resolve()
                   if cand3.is_file():
                       resolved_path = cand3

       # 3. Check discovered binaries by ID or name
       if not resolved_path:
           for b in self.discover_binaries():
               if b["id"] == str(binary_identifier_or_path) or b["name"] == str(binary_identifier_or_path):
                   resolved_path = Path(b["path"])
                   break

       if not resolved_path or not resolved_path.exists():
           raise FileNotFoundError(f"llama-server binary not found for identifier: {binary_identifier_or_path}")

       self._active_binary = resolved_path
       backend_name = resolved_path.parent.name if resolved_path.parent.name in ("vulkan", "dspark") else resolved_path.stem
       self.backend = backend_name
       logger.info("Active llama-server binary set to: %s (backend: %s)", self._active_binary, self.backend)
       return self._active_binary
   ```
4. Add `get_active_binary(self) -> Path`:
   ```python
   def get_active_binary(self) -> Path:
       """Return the currently active llama-server binary path."""
       if self._active_binary is not None and self._active_binary.exists():
           return self._active_binary

       if self.base_bin_dir and self.base_bin_dir.exists():
           discovered = self.discover_binaries()
           if discovered:
               self._active_binary = Path(discovered[0]["path"])
               return self._active_binary

       return self.resolve_binary(must_exist=False)
   ```
5. Update `resolve_binary(self, backend: Optional[str] = "vulkan", must_exist: bool = False) -> Path`:
   ```python
   def resolve_binary(self, backend: Optional[str] = "vulkan", must_exist: bool = False) -> Path:
       """Resolve executable path with single active binary priority and backward compatibility."""
       from core.common.path_resolver import ROOT

       is_default_layout = (
           self.base_bin_dir == (ROOT / "bin" / "llama")
           or str(self.base_bin_dir).replace("\\", "/").endswith("bin/llama")
       )
       if (
           self.base_bin_dir
           and not self.base_bin_dir.exists()
           and not is_default_layout
       ):
           raise FileNotFoundError(f"llama-server binary directory not found: {self.base_bin_dir}")

       # If an active binary is set, use it
       if self._active_binary is not None:
           if must_exist and not self._active_binary.exists():
               raise FileNotFoundError(f"llama-server binary not found at {self._active_binary}")
           return self._active_binary

       # Backward compatible fallback
       norm_b = (backend or "vulkan").strip().lower()
       sub = "dspark" if norm_b == "dspark" else "vulkan"
       bin_path = (self.base_bin_dir / sub / "llama-server.exe").resolve()

       if must_exist and not bin_path.exists():
           raise FileNotFoundError(f"llama-server binary not found at {bin_path}")

       return bin_path
   ```

---

#### Specification F: `core/inference_monitor/app.py` (Endpoints & WebSocket)

1. Add `active_websockets` to `MonitorState`:
   ```python
   self.active_websockets: Set[Any] = set()
   ```
2. Add `ws_broadcast`:
   ```python
   async def ws_broadcast(data: Any):
       """Broadcast JSON payload to all active WebSocket clients on /ws/chat."""
       for ws in list(monitor_state.active_websockets):
           try:
               await ws.send_json(data)
           except Exception:
               pass
   ```
3. Add endpoints for binary management:
   ```python
   @app.get("/api/engine/binaries")
   async def api_engine_binaries():
       """List discovered llama-server binaries and the current active binary."""
       active = engine_supervisor.get_active_binary()
       binaries = engine_supervisor.discover_binaries()
       return {
           "active_binary": str(active) if active else None,
           "binaries": binaries,
       }

   @app.post("/api/engine/binaries/select")
   async def api_engine_binaries_select(request: Request):
       """Select the globally active llama-server binary."""
       try:
           body = await request.json()
       except Exception:
           raise HTTPException(status_code=400, detail="Invalid JSON body")

       binary_id_or_path = body.get("path") or body.get("binary") or body.get("id")
       if not binary_id_or_path:
           raise HTTPException(status_code=400, detail="Missing 'path', 'binary', or 'id' in request body")

       try:
           new_active = engine_supervisor.set_active_binary(binary_id_or_path)
       except FileNotFoundError as e:
           raise HTTPException(status_code=404, detail=str(e))
       except Exception as e:
           raise HTTPException(status_code=400, detail=str(e))

       return {
           "status": "ok",
           "active_binary": str(new_active),
       }
   ```
4. Add `@app.websocket("/ws/chat")`:
   ```python
   @app.websocket("/ws/chat")
   async def websocket_chat_endpoint(websocket: WebSocket):
       await websocket.accept()
       monitor_state.active_websockets.add(websocket)
       try:
           await websocket.send_json({"type": "connected", "message": "WebSocket connected to CecioClaw"})
           while True:
               text_data = await websocket.receive_text()
               try:
                   msg = json.loads(text_data)
               except Exception:
                   await websocket.send_json({"type": "error", "message": "Invalid JSON format"})
                   continue

               action = msg.get("action") or msg.get("type", "chat")
               if action == "ping":
                   await websocket.send_json({"type": "pong"})
               elif action in ("chat", "message"):
                   messages = msg.get("messages", [])
                   if not messages and msg.get("content"):
                       messages = [{"role": "user", "content": msg["content"]}]
                   model = msg.get("model") or monitor_state.active_model
                   fallback = msg.get("fallback_model")
                   tools = msg.get("tools")
                   profile_data = msg.get("profile") or {}
                   profile = SamplingProfile.from_dict(profile_data) if profile_data else None

                   await websocket.send_json({"type": "turn_start", "model": model})
                   try:
                       resp = await provider_router.route_and_complete(
                           model_key=model,
                           messages=messages,
                           fallback_key=fallback,
                           tools=tools,
                           profile=profile,
                       )
                       await websocket.send_json({
                           "type": "turn_complete",
                           "content": resp.content,
                           "rendered_text": resp.to_rendered_text(),
                           "thinking": resp.thinking,
                           "thinking_duration_s": resp.thinking_duration_s,
                           "thinking_tokens": resp.thinking_tokens,
                           "tool_calls": resp.tool_calls,
                           "system_banners": resp.system_banners,
                           "usage": resp.usage,
                       })
                   except Exception as ex:
                       await websocket.send_json({"type": "error", "message": str(ex)})
               else:
                   await websocket.send_json({"type": "echo", "data": msg})
       except WebSocketDisconnect:
           pass
       finally:
           monitor_state.active_websockets.discard(websocket)
   ```

---

## 5. Verification Method

Once implemented by Worker:

1. **Compilation / Syntax Verification**:
   ```powershell
   python -m py_compile core/channels/web_channel.py core/channels/__init__.py core/channels/channel_manager.py core/main.py core/engine/supervisor.py core/inference_monitor/app.py
   ```
2. **ChannelManager Integration Verification**:
   ```powershell
   python -c "from core.channels import ChannelManager, WebChannel, CLIChannel, TelegramChannel; ch = WebChannel(); print('WebChannel name:', ch.name, 'is_running:', ch.is_running)"
   ```
3. **Supervisor Binary Management Verification**:
   ```powershell
   python -c "from core.engine.supervisor import InferenceEngineSupervisor; sup = InferenceEngineSupervisor(); print('Discovered binaries:', sup.discover_binaries()); print('Active binary:', sup.get_active_binary())"
   ```
4. **FastAPI Endpoints Verification**:
   ```powershell
   python -c "from fastapi.testclient import TestClient; from core.inference_monitor.app import app; client = TestClient(app); r = client.get('/api/engine/binaries'); print('GET /api/engine/binaries:', r.status_code, r.json())"
   ```
5. **WebSocket Verification**:
   ```powershell
   python -c "from fastapi.testclient import TestClient; from core.inference_monitor.app import app; client = TestClient(app); ws = client.websocket_connect('/ws/chat'); print('Connected WS:', ws.receive_json()); ws.send_json({'type': 'ping'}); print('WS ping reply:', ws.receive_json()); ws.close()"
   ```
6. **Full Test Suite Run (Zero Regressions)**:
   ```powershell
   pytest
   ```
   Ensuring all 556 existing unit tests and 300 E2E tests continue to pass green.
