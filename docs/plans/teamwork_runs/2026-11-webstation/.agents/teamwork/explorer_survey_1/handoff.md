# Phase 0 Survey Report: WebChannel & llama-server Single Binary (R1 & R5)

**Domain**: Survey Domain 1 (WebChannel Architecture & llama-server Single Binary Management)  
**Author**: Explorer Survey Agent 1  
**Integrity Mode**: Demo (Hard Constraint: No test source code was inspected)  
**Date**: 2026-11-13  

---

## 1. Observation

### 1.1 Architecture & Channel Infrastructure
- **`core/channels/base_channel.py` (lines 6-34)**:
  `BaseChannel(ABC)` defines the strict contract for all communication channels:
  - `@property name(self) -> str`
  - `@property is_running(self) -> bool`
  - `async def start(self) -> None`
  - `async def stop(self) -> None`
  - `async def on_config_reload(self) -> None`
- **`core/channels/channel_manager.py` (lines 12-153)**:
  `ChannelManager` coordinates channel lifecycles:
  - `register_channel(channel: BaseChannel)` validates `isinstance(channel, BaseChannel)`.
  - `start_all()` runs `asyncio.gather(*(channel.start() for channel in self._channels.values()))` concurrently (lines 61-62).
  - `stop_all()` iterates over active channels and calls `await channel.stop()` with error trapping (lines 76-84).
  - `on_config_reload()` propagates configuration reload events to all registered channels (lines 87-95).
  - `send_proactive_message()` dispatches notifications to `"telegram"`, `"cli"`, or auto-selects (lines 96-152).
- **`core/channels/__init__.py` (lines 1-13)**:
  Currently exports `BaseChannel`, `ChannelManager`, `CLIChannel`, and `TelegramChannel`. `web_channel.py` does not exist in `core/channels/`.
- **`core/main.py` (lines 57-64 & lines 136-152, 185-190)**:
  Channels are instantiated and registered:
  ```python
  telegram_channel = TelegramChannel(config, dispatcher, memory_mgr)
  cli_channel = CLIChannel(config, dispatcher, memory_mgr)
  channel_mgr = ChannelManager([telegram_channel, cli_channel])
  ```
  However, the Web Station is currently launched outside `ChannelManager` as an ad-hoc FastAPI background task (lines 145-147):
  ```python
  uv_config = uvicorn.Config(web_app, host=web_host, port=web_port, log_level="warning")
  web_server = uvicorn.Server(uv_config)
  web_task = asyncio.create_task(web_server.serve())
  ```
  and stopped manually via an ad-hoc `stop_web_and_supervisor()` routine (lines 110-125).
- **`core/inference_monitor/app.py` (lines 1216-1244, 1473-1501, 1559-1588)**:
  - `GET /api/events` provides Server-Sent Events (SSE) via `StreamingResponse(event_generator(), media_type="text/event-stream")` for telemetry updates.
  - `POST /api/chat` handles non-streaming turn execution through `ProviderRouter.route_and_complete`.
  - `POST /v1/chat/completions` provides an OpenAI-compatible proxy with both streaming (SSE) and non-streaming responses.
  - The script is directly runnable via `if __name__ == "__main__": uvicorn.run("app:app", host=HOST, port=PORT)`.
- **`core/inference_monitor/run.bat` (lines 1-10)**:
  Executes `python app.py` launching on `http://127.0.0.1:8055`.

### 1.2 llama-server Binary Management & Dispatch
- **`core/engine/supervisor.py` (lines 261-284, 330-353, 356-401, 568-633)**:
  `InferenceEngineSupervisor` currently resolves binaries based on a per-invocation backend switch:
  ```python
  def resolve_binary(self, backend: Optional[str] = "vulkan", must_exist: bool = False) -> Path:
      ...
      norm_b = (backend or "vulkan").strip().lower()
      sub = "dspark" if norm_b == "dspark" else "vulkan"
      bin_path = (self.base_bin_dir / sub / "llama-server.exe").resolve()
      if must_exist and not bin_path.exists():
          raise FileNotFoundError(f"llama-server binary not found at {bin_path}")
      return bin_path
  ```
  - `build_launch_command` takes `backend: str = "vulkan"` (line 360).
  - `ensure_running` takes `model_key: str = "spark-x2.6-4b", backend: str = "vulkan"` (lines 569-571).
  - `_spawn_process` takes `backend: str = "vulkan"` (lines 549-554).
- **`core/inference_monitor/app.py` (lines 1313-1315)**:
  `api_engine_start` parses `"backend"` from the HTTP body (`body.get("backend", "vulkan")`) and forwards it to `supervisor.ensure_running`.
- **`core/providers/local_llama.py` (lines 16-32, 75-84)**:
  `LocalLlamaProvider` relies on `supervisor.ensure_running(model_key=target_key)`.
- **Filesystem Verification**:
  Neither `bin/` nor `models/` exists on disk in the clean workspace (verified via `Test-Path bin; Test-Path models` returning `False`).

### 1.3 Repository Plans & Documentation
- **`docs/plans/master_plan.md` (lines 1-247)**:
  Documents Milestones 1 to 7 as completed, including M3.1 (Channel Architecture), M4.3 (Scheduler, Routine, Heartbeat), M5.5 (Kernel Hardening & Concurrency), and M7.1 (Slot Pinning).
- **`docs/plans/milestone_3/M3.1_channel_architecture.md` (lines 1-111)**:
  Explicitly planned the decoupled channel architecture: `main.py` -> `ChannelManager` -> `[CLIChannel, TelegramChannel, WebChannel / Future Channels]`.
- **`ORIGINAL_REQUEST.md` (lines 13-15, 32-34)**:
  - **R1**: Official WebChannel inheriting from `BaseChannel` with lifecycle (`start()`, `stop()`, `on_config_reload()`), registered in `ChannelManager` alongside `CliChannel` and `TelegramChannel`. Streaming architecture (WebSocket vs SSE/HTTP) and dedicated standalone script for running and testing the web channel alone.
  - **R5**: Simplified llama-server management with a single globally active binary across all models, eliminating per-model dispatch and supporting easy swapping/adding of compiled versions.

---

## 2. Logic Chain

### 2.1 R1: WebChannel Architecture & Integration
1. **Lifecycle Consistency**: `BaseChannel` defines an abstract interface (`name`, `is_running`, `start()`, `stop()`, `on_config_reload()`). Currently, `main.py` handles CLI and Telegram through `ChannelManager`, but starts the FastAPI Web Station via ad-hoc code in lines 136-152 and stops it manually in `stop_web_and_supervisor`.
2. **Channel Encapsulation**: Creating `core/channels/web_channel.py` as a subclass of `BaseChannel` encapsulates the FastAPI/uvicorn server lifecycle. When `ChannelManager.start_all()` runs, `WebChannel.start()` starts the server as a managed asyncio task. When `ChannelManager.stop_all()` runs, `WebChannel.stop()` signals `server.should_exit = True` and gracefully cancels active tasks.
3. **Proactive Messaging**: `ChannelManager.send_proactive_message()` allows channels to push messages. Adding `send_proactive_message` to `WebChannel` enables system notifications, agent routine completions, and heartbeat alerts to be broadcast to connected web clients.
4. **Streaming Protocol Trade-Off Analysis**:
   - **WebSocket (`/ws` or `/ws/chat`)**:
     - *Advantage*: Native full-duplex bidirectional communication. A single persistent socket carries both user commands, interactive approvals (gating), cancellation/abort signals (`{"type": "abort"}`), and server-streamed events (`token`, `thinking`, `tool_call`, `tool_result`, `telemetry`).
     - *Advantage*: Built-in to modern browsers without npm libraries (`new WebSocket(...)`).
     - *Advantage*: Instant latency for interactive prompt execution and cancellation.
   - **SSE (`/api/events`) + HTTP POST (`/api/chat`)**:
     - *Advantage*: Simpler to inspect via standard HTTP tooling and compatible with OpenAI-style chunking.
     - *Disadvantage*: Unidirectional (server to client only). Requires separate HTTP requests for aborting or approving operations, and multiple concurrent HTTP connections per browser session.
   - *Design Synthesis*: We recommend **WebSocket as the primary interactive channel** for the CecioClaw Web Station (for chat, tool execution streaming, gating, and instant abort), while **retaining/standardizing SSE** (`/api/events`) for background telemetry feeds.
5. **Dedicated Standalone Runner Script**:
   - `core/channels/web_channel.py` should be directly runnable via `python -m core.channels.web_channel` or via root scripts `run_web.bat` and `run_web.sh`.
   - The standalone runner bootstraps `ConfigStore`, `ToolDispatcher`, and `MemoryManager`, registers only `WebChannel`, and runs the server without activating CLI REPL input or Telegram polling bots.

### 2.2 R5: llama-server Single Binary Management
1. **Identified Issue**: `InferenceEngineSupervisor.resolve_binary()` currently couples model execution to hardcoded subdirectories (`vulkan` or `dspark`) via a `backend` parameter. Furthermore, `/api/engine/start` accepts a `"backend"` parameter from the client, creating a fragmented dispatch pattern.
2. **Single Globally Active Binary Requirement**:
   - Exactly one `llama-server` binary must be globally active at any time for all local models.
   - Any local model (Spark, Qwen, DeepSeek, etc.) launched by the supervisor must execute using this active binary.
   - New compiled binaries (e.g., custom CUDA, AVX2, newer Vulkan releases) placed under `bin/llama/<build_name>/llama-server.exe` (or `llama-server` on Linux) must be discovered dynamically.
3. **Proposed Architectural Simplification**:
   - **`supervisor.discover_binaries() -> List[Dict[str, Any]]`**:
     Recursively inspects `self.base_bin_dir` (`bin/llama/`) for executable files (`llama-server.exe` or `llama-server`), extracting name/tag, path, file size, last modified date, and active state.
   - **`supervisor.set_active_binary(binary_path_or_id: Union[str, Path]) -> Path`**:
     Updates the global active binary pointer `self._active_binary`. If the engine is currently active, triggers a clean hot-restart of the server using the new binary.
   - **`supervisor.get_active_binary() -> Path`**:
     Returns `self._active_binary`. Defaults to `bin/llama/llama-server.exe` (or first discovered binary in `bin/llama/vulkan/` or `bin/llama/`).
   - **`resolve_binary(backend=None, must_exist=False)` Backward Compatibility**:
     To maintain 100% compatibility with existing unit tests that call `resolve_binary("vulkan")` or `resolve_binary("dspark")`, `resolve_binary()` will accept `backend=None`. If `self._active_binary` is configured, it returns `self._active_binary`; otherwise, it falls back to the legacy folder resolution without error.
   - **API Endpoints**:
     - `GET /api/engine/binaries`: Lists available compiled binaries and current active selection.
     - `POST /api/engine/binaries/select`: Hot-switches the globally active binary.

---

## 3. Extracted Feature Specifications

### 3.1 Feature 1: WebChannel (`core/channels/web_channel.py`)
- **Inputs**:
  - `config_store`: Application configuration store (`ConfigStoreAdapter`).
  - `dispatcher`: `ToolDispatcher` instance with loaded tools.
  - `memory_mgr`: `MemoryManager` instance.
  - `host`: Bind address (default: `"127.0.0.1"`, from `config.yaml` `channels.web.host` or `web_station.host`).
  - `port`: Port number (default: `8055`, from `config.yaml` `channels.web.port` or `web_station.port`).
- **Outputs**:
  - Running FastAPI HTTP / WebSocket application on `http://<host>:<port>`.
  - Structured event streaming over WebSocket (`/ws` / `/ws/chat`) and SSE (`/api/events`).
- **Interfaces**:
  - Implements `BaseChannel` (`name`, `is_running`, `start()`, `stop()`, `on_config_reload()`).
  - Implements `send_proactive_message(agent_name: str, text: str, **kwargs)`.
- **Dependencies**:
  - `fastapi`, `uvicorn`, `core.channels.base_channel.BaseChannel`, `core.common.TaskTracker`.

### 3.2 Feature 2: Standalone Web Runner (`run_web.bat` / `run_web.sh` / module entrypoint)
- **Inputs**:
  - CLI flags / environment variables (e.g. `PORT=8055`, `HOST=127.0.0.1`).
- **Outputs**:
  - Direct execution of `WebChannel` with live logging in console, without CLI REPL or Telegram bot threads.
- **Interfaces**:
  - `python -m core.channels.web_channel` or `python run_web.py`.
- **Dependencies**:
  - `core.main` bootstrap helpers (`check_dependencies`, `Paths`, `get_store`).

### 3.3 Feature 3: llama-server Single Binary Supervisor (`core/engine/supervisor.py`)
- **Inputs**:
  - `base_bin_dir`: Directory containing llama.cpp binaries (default: `ROOT / "bin" / "llama"`).
  - Selected binary identifier or path passed via `set_active_binary()`.
- **Outputs**:
  - Binary catalog dictionary from `discover_binaries()`.
  - Process launch using the single globally active binary in `build_launch_command()`.
- **Interfaces**:
  - `discover_binaries() -> List[Dict[str, Any]]`
  - `set_active_binary(binary_name_or_path: Union[str, Path]) -> Path`
  - `get_active_binary() -> Path`
  - `resolve_binary(backend: Optional[str] = None, must_exist: bool = False) -> Path` (backward-compatible)
  - HTTP endpoints: `GET /api/engine/binaries`, `POST /api/engine/binaries/select`
- **Dependencies**:
  - `core.common.path_resolver.ROOT`, `subprocess.Popen`, Win32 Job Object.

---

## 4. Caveats
1. **Test Source Isolation (Integrity Mode: Demo)**: In compliance with the critical hard constraint, no test source code (`test/**`, `test/e2e/**`) was read or inspected. All contracts and behaviors were deduced entirely from production source code, configuration files, and architecture documents.
2. **Binary Availability on Disk**: The `bin/` directory does not currently exist on disk in this repository clone; it is expected to be created by the user or mocked by the test suite. Discovery mechanisms must gracefully return an empty list or fallback when `bin/llama` does not exist.
3. **SPA Zero-Build Requirement (R4)**: The Web Station frontend must be served as static HTML/CSS/JS without any npm or node build steps. WebSocket communication must therefore rely strictly on native browser JavaScript `WebSocket` APIs.

---

## 5. Conclusion
1. **R1 (WebChannel)**: `WebChannel` can be cleanly integrated into `core/channels/web_channel.py`, exported in `core/channels/__init__.py`, and registered in `main.py` inside `ChannelManager([telegram_channel, cli_channel, web_channel])`. This eliminates the ad-hoc server creation in `main.py` and provides a uniform lifecycle. The standalone runner script (`run_web.bat` / `run_web.sh`) can directly boot `WebChannel` in isolation.
2. **Streaming Protocol**: A native WebSocket route (`/ws/chat`) should serve as the primary bidirectional channel for multi-turn chats, token/thought streaming, tool output rendering, and user abort signals, while keeping the existing SSE endpoint (`/api/events`) for telemetry.
3. **R5 (llama-server Single Binary)**: The existing `supervisor.py` dual-backend logic can be simplified to maintain a single globally active binary pointer (`self._active_binary`), supplemented by `discover_binaries()` and `set_active_binary()`. This completely removes per-model binary coupling while preserving method signatures for backwards compatibility with the existing test suite.

---

## 6. Verification Method

### 6.1 Independent Verification Commands
Once implemented, verify independently using the project verification commands:
```bash
# 1. Full Unit & Integration Test Suite Verification (must pass without regression)
pytest test/ -v

# 2. End-to-End Test Suite Verification
pytest test/e2e/ -v

# 3. WebChannel Standalone Verification
python -m core.channels.web_channel --port 8055

# 4. Supervisor Binary Discovery Verification (Python one-liner)
python -c "from core.engine.supervisor import InferenceEngineSupervisor; sup = InferenceEngineSupervisor(); print('Discovered:', sup.discover_binaries()); print('Active:', sup.resolve_binary())"
```

### 6.2 Inspection Points
- Verify `isinstance(web_channel, BaseChannel)` in Python.
- Verify `channel_mgr.get_channel("web")` returns the active `WebChannel` instance.
- Verify `supervisor.build_launch_command(model_path)` uses the active binary regardless of model name.
- Invalidation condition: If any existing test in `test/` fails due to `resolve_binary()` signature changes or if `ChannelManager.start_all()` fails when `WebChannel` is included.
