# Project: CecioClaw Web Station & Sandbox Laboratory

## Architecture
CecioClaw is an agentic AI operating system combining local GGUF model execution (`llama.cpp`), multi-channel communications (`telegram`, `cli`, `web`), air-gapped sandboxed environments for benchmark testing and tool verification, and a dark-themed Web Station SPA served without npm build steps.

```
+-----------------------------------------------------------------------------------+
|                            CecioClaw Web Station SPA                              |
|   (Port 8055, Zero npm build, Dark Theme LM Studio Style, Vanilla ES2022/CSS/SVG) |
|   - Header: VRAM Gauge, Master Switch (ACTIVE/STANDBY), Eject VRAM, Ctrl+L Modal  |
|   - Tab 1: Hub Produzione (Kernel State, Active Channels: telegram/cli/web)       |
|   - Tab 2: Laboratorio Sandbox (3-Col: Saved Benchmarks, Chat + Tools, 3-Tab Drawer)|
|   - Tab 3: Model Library & HF Downloader (GGUF Catalog, 3-Tab Inspector, Download)|
+-----------------------------------------------------------------------------------+
                                         | HTTP / WebSocket / SSE
                                         v
+-----------------------------------------------------------------------------------+
|                        WebChannel (core/channels/web_channel.py)                   |
|                        - Inherits from BaseChannel (start, stop, reload)          |
|                        - Registered in ChannelManager alongside CLI & Telegram     |
|                        - Standalone Runner (run_web.bat / run_web.sh)             |
|                        - FastAPI Router / WebSocket & SSE Event Streaming         |
+-----------------------------------------------------------------------------------+
         |                                           |
         v                                           v
+----------------------------------+   +--------------------------------------------+
| InferenceEngineSupervisor        |   | Sandbox Subsystem                          |
| (core/engine/supervisor.py)      |   | - SandboxManager (core/sandbox/manager.py) |
| - Single Active llama-server     |   | - SandboxAgentRunner (core/sandbox/runner) |
|   binary global pointer          |   |   * Multi-turn REACT loop                  |
| - discover_binaries()            |   |   * Physical ToolDispatcher execution      |
| - set_active_binary()            |   |   * ToolExecutionContext (is_sandbox=True) |
| - resolve_binary() backward-comp |   |   * SecurityGuard Default-Deny isolation   |
| - Endpoints: /api/engine/binaries|   |   * Saves sandboxes/<id>/sessions/<name>.json|
+----------------------------------+   | - File Explorer Endpoints (/workspace/files|
                                       +--------------------------------------------+
```

## Feature Inventory
| # | Feature | Description | Milestone | Source |
|---|---------|-------------|-----------|--------|
| 1 | WebChannel Core | `WebChannel` inheriting from `BaseChannel` with lifecycle (`start()`, `stop()`, `on_config_reload()`, `send_proactive_message()`) | M1 | R1, survey |
| 2 | ChannelManager Registration | Register `WebChannel` in `ChannelManager` alongside `CliChannel` and `TelegramChannel` in `core/main.py` | M1 | R1, survey |
| 3 | Standalone Web Runner | Dedicated standalone launcher (`run_web.bat`, `run_web.sh`, `python -m core.channels.web_channel`) | M1 | R1, survey |
| 4 | Single Active llama-server Binary | Remove per-model backend folders; track single globally active binary for all local models in `InferenceEngineSupervisor` | M1 | R5, survey |
| 5 | Binary Discovery & Swapping | `discover_binaries()`, `set_active_binary()`, `get_active_binary()` in supervisor with `/api/engine/binaries` endpoints | M1 | R5, survey |
| 6 | Backward-Compatible resolve_binary | Retain `resolve_binary()` method signature to prevent breaking existing 556 unit / 300 E2E tests | M1 | R5, survey |
| 7 | SandboxAgentRunner REACT Loop | Real multi-turn REACT loop executing in sandboxes with physical tool calls via `ToolDispatcher` | M2 | R2, survey |
| 8 | Sandbox Security & Default-Deny | Confinement via `ToolExecutionContext(is_sandbox=True, workspace_dir=sandbox_ws)` and `SecurityGuard.assert_sandbox_safe` | M2 | R2, survey |
| 9 | Sandbox Benchmark Sessions | Complete session persistence (transcription, tool calls, tool results) in `sandboxes/<sandbox_id>/sessions/<nome_benchmark>.json` | M2 | R2, survey |
| 10 | Finanza Sandbox Path Support | Adjust `tools/finanza/lib.py` (`get_data_paths`) to resolve `data/Contabilità/transactions.csv` within sandbox workspace | M2 | R2, R6, survey |
| 11 | Sandbox File Explorer APIs | `GET /api/sandboxes/{id}/workspace/files` (tree listing) and `GET /api/sandboxes/{id}/workspace/file` (content reader) | M2 | R3, survey |
| 12 | Sandbox Sessions & Config APIs | `GET /api/sandboxes/{id}/sessions`, `GET /api/sandboxes/{id}/sessions/{name}`, `POST /api/sandboxes/{id}/config` | M2 | R3, R4, survey |
| 13 | Web Station Prototype Scraping | Remove legacy 6-tab prototype, sniffer database, and old JS/CSS assets | M3 | R4, survey |
| 14 | Web Station SPA Header | VRAM Gauge, Master Switch (`ACTIVE`/`STANDBY`), Eject VRAM, Model Quick Switcher (`Ctrl+L`) modal | M3 | R4, survey |
| 15 | Web Station SPA Tab 1 (Hub) | Hub Produzione displaying Kernel state (PID, uptime, memory, default agent) and active channels | M3 | R4, survey |
| 16 | Web Station SPA Tab 2 (Playground)| 3-Column Sandbox Laboratory: Left saved sessions, Center chat with `<think>` accordion & tool bubbles, Right 3-tab drawer | M3 | R4, survey |
| 17 | Web Station SPA Tab 3 (Models) | Model Library GGUF catalog, 3-tab inspector (Info, Load, Inference), and HuggingFace downloader | M3 | R4, survey |
| 18 | E2E Sandbox Validation Test | New E2E test verifying real tool execution (finanza) in sandbox writing to `data/Contabilità/transactions.csv` and zero prod changes | M4 | R6, survey |
| 19 | Full Test Suite Integrity | Verification of all 556 unit tests (`test/`) and 300 E2E tests (`test/e2e/`) passing green with zero regressions | M4 | R6, survey |

## Milestones
| # | Name | Scope | Dependencies | Status |
|---|------|-------|-------------|--------|
| 1 | M1: Core Channels & Single Binary | R1 (WebChannel, standalone runner, ChannelManager) & R5 (single active llama-server binary in supervisor) | none | DONE |
| 2 | M2: Sandbox REACT Runner & File APIs | R2 (SandboxAgentRunner, REACT loop, session JSON, finanza path) & R3 (workspace files and session endpoints) | M1 | DONE |
| 3 | M3: Web Station SPA (Port 8055) | R4 (Clean dark theme SPA, 3-column playground, 3-tab drawer, header controls, GGUF catalog) | M1, M2 | DONE |
| 4 | M4: E2E Validation & Suite Integrity | R6 (New E2E sandbox validation test + 556 unit and 300 E2E existing test verification) | M1, M2, M3 | DONE |

## Interface Contracts

### WebChannel <-> ChannelManager
- `WebChannel` inherits from `BaseChannel`.
- Properties: `name -> "web"`, `is_running -> bool`.
- Methods:
  - `async def start(self) -> None`: starts uvicorn ASGI server as a managed asyncio task.
  - `async def stop(self) -> None`: sets server `should_exit = True` and gracefully awaits shutdown.
  - `async def on_config_reload(self) -> None`: reloads web station host/port settings if necessary.
  - `async def send_proactive_message(self, agent_name: str, text: str, **kwargs) -> bool`: broadcasts notification to connected web clients via WebSocket or SSE.

### InferenceEngineSupervisor <-> Model & Server Consumers
- `supervisor.discover_binaries() -> List[Dict[str, Any]]`: scans `bin/llama` and returns discovered compiled binaries with metadata.
- `supervisor.set_active_binary(binary_identifier_or_path: Union[str, Path]) -> Path`: sets the global single active binary.
- `supervisor.get_active_binary() -> Path`: returns the currently active binary path.
- `supervisor.resolve_binary(backend: Optional[str] = None, must_exist: bool = False) -> Path`: backward-compatible method; if `backend` is passed, safely returns the active binary or resolves fallback without throwing error when binary is absent.

### SandboxAgentRunner <-> ToolDispatcher & Sandbox Workspace
- `SandboxAgentRunner(sandbox: SandboxInstance, dispatcher: ToolDispatcher, provider_router: ProviderRouter, max_iterations: int = 25)`
- `async def run(self, prompt: str, benchmark_name: str, model: Optional[str] = None, profile: Optional[SamplingProfile] = None) -> Dict[str, Any]`
  - Runs multi-turn loop. Emitted tool calls dispatched via `ToolDispatcher.get_tool_config(name).func(tool_args, agent_name=sandbox.sandbox_id, execution_context=ctx)`.
  - Confinement enforced by `SecurityGuard.assert_sandbox_safe(path, ctx)` where `ctx = ToolExecutionContext(is_sandbox=True, workspace_dir=sandbox.workspace_dir, sandbox_id=sandbox.sandbox_id)`.
  - Serializes session into `sandboxes/<sandbox_id>/sessions/<nome_benchmark>.json` containing `transcription`, `tool_calls` (name, args, output, success), `system_prompt`, `final_response`, `"status": "completed"|"failed"`.
  - Concurrency-safe atomic writes via `atomic_write_json`.

### Sandbox Workspace File Explorer Endpoints
- `GET /api/sandboxes/{sandbox_id}/workspace/files?path=...`: returns JSON `{"sandbox_id": str, "base_path": str, "files": [{"name": str, "path": str, "is_dir": bool, "size": int, "modified_at": str}]}`
- `GET /api/sandboxes/{sandbox_id}/workspace/file?path=...`: returns JSON `{"sandbox_id": str, "path": str, "content": str, "size": int, "modified_at": str}`
- `GET /api/sandboxes/{sandbox_id}/sessions`: returns JSON `{"sessions": [{"name": str, "path": str, "size": int, "modified_at": str}]}`
- `GET /api/sandboxes/{sandbox_id}/sessions/{benchmark_name}`: returns loaded benchmark JSON content.
- `POST /api/sandboxes/{sandbox_id}/config`: accepts `{"system_prompt": str, "parameters": dict, "tools": list}` and updates `meta.json`.
- `POST /api/sandboxes/{sandbox_id}/run`: accepts prompt and runs benchmark with `SandboxAgentRunner`.

## Code Layout
- `core/channels/web_channel.py`: Official `WebChannel` implementation.
- `core/channels/__init__.py`: Export `WebChannel`.
- `core/main.py`: Channel registration and cleanup.
- `run_web.bat`, `run_web.sh`: Standalone web channel runners.
- `core/engine/supervisor.py`: Single active `llama-server` binary management.
- `core/sandbox/runner.py`: `SandboxAgentRunner` multi-turn REACT loop and benchmark persistence.
- `tools/finanza/lib.py`: Sandbox path resolution for `data/Contabilità/transactions.csv`.
- `core/inference_monitor/app.py`: Web Station FastAPI backend, file explorer, session endpoints, binary endpoints.
- `core/inference_monitor/static/index.html`: Web Station SPA entrypoint (dark theme, zero npm build).
- `core/inference_monitor/static/web/app.js`: Clean ES2022 frontend client script.
- `core/inference_monitor/static/web/app.css`: Web Station layout styles.
- `test/e2e/test_sandbox_validation.py`: New E2E validation test for sandbox tool execution and strict isolation.
