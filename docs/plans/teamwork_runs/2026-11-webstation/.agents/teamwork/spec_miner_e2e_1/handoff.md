# HANDOFF REPORT — E2E Specification Miner

**Date**: 2026-11-13  
**Agent**: `spec_miner_e2e_1`  
**Parent Conversation**: `4bef6119-a12d-4b62-9c93-b5027de88bf7`  
**Working Directory**: `c:\Users\matti\Desktop\CecioClaw`  
**Integrity Mode**: Demo (Strict Zero Reads in `test/` or `test/e2e/`, Zero Source Edits)

---

## 1. Observation

Direct observations extracted strictly from `ORIGINAL_REQUEST.md`, `PROJECT.md`, and production modules:

1. **Requirements Definition (`ORIGINAL_REQUEST.md`)**:
   - **R1**: `WebChannel` inheriting from `BaseChannel` (`start()`, `stop()`, `on_config_reload()`), registered in `ChannelManager` alongside `CliChannel` and `TelegramChannel`. Streaming bidirezionale di messaggi ed eventi (WebSocket o SSE). Script standalone per avviare e testare solo il canale web.
   - **R2**: `SandboxAgentRunner` con ciclo multi-turno REACT reale: esecuzione fisica tool via `ToolDispatcher` con `ToolExecutionContext(workspace_dir=sandbox_ws)` e `SecurityGuard` Default-Deny. Nessun accesso o lettura/scrittura fuori dal workspace sandbox (`sandboxes/<sandbox_id>/workspace/`). Output tool reiniettato nella conversazione fino alla risposta finale. Sessione salvata in `sandboxes/<sandbox_id>/sessions/<nome_benchmark>.json`.
   - **R3**: API Sandbox File Explorer per listare, leggere e visualizzare file del workspace virtuale (`sandboxes/<sandbox_id>/workspace/`).
   - **R4**: CecioClaw Web Station SPA su porta 8055 (zero build npm, dark theme LM Studio style): Header con VRAM gauge, Master Switch ACTIVE/STANDBY, Eject VRAM, Model Quick Switcher (`Ctrl+L`); Tab Hub Produzione; Tab Laboratorio Sandbox a 3 colonne (sidebar sessioni, chat con bolle tool e accordion `<think>`, drawer destro a 3 schede); Tab Model Library.
   - **R5**: Gestione semplificata a singolo binario `llama-server` attivo globale per tutti i modelli locali. Discovery e swapping dinamico.
   - **R6**: Test E2E di validazione che esegua tool reale (finanza) in sandbox con file scritto in `sandboxes/<id>/workspace/data/Contabilità/transactions.csv` e zero modifiche ai dati di produzione, preservando tutti i 556 test unitari e 300 test E2E.

2. **Channel Architecture (`core/channels/base_channel.py`, `core/channels/channel_manager.py`, `core/main.py`)**:
   - `BaseChannel`: abstract properties `name -> str`, `is_running -> bool`; abstract methods `start() -> None`, `stop() -> None`, `on_config_reload() -> None`.
   - `ChannelManager`: manages registration, concurrent startup (`start_all()`), synchronized shutdown (`stop_all()`), runtime reload propagation (`on_config_reload()`), and proactive dispatching (`send_proactive_message()`).
   - `core/main.py` currently boots Web Station as a standalone uvicorn task inside `main()` rather than via a registered `WebChannel` in `ChannelManager`.

3. **Inference Engine Supervisor (`core/engine/supervisor.py`)**:
   - `InferenceEngineSupervisor` controls `llama-server.exe` processes with Win32 Job Object isolation (`KILL_ON_JOB_CLOSE`).
   - Currently resolves binaries via `resolve_binary(backend="vulkan"|"dspark", must_exist=False)` referencing separate backend subfolders (`bin/llama/vulkan` and `bin/llama/dspark`).
   - Needs single active global binary tracking: `discover_binaries()`, `set_active_binary()`, `get_active_binary()`, and backward-compatible `resolve_binary()`.

4. **Sandbox & Security Subsystem (`core/sandbox/manager.py`, `core/security/context.py`, `core/common/path_resolver.py`, `core/security/security_service.py`)**:
   - `SandboxManager`: creates directory tree `sandboxes/<id>/` (`workspace/`, `sessions/`, `blackboard.md`, `meta.json`).
   - `ToolExecutionContext`: carries `is_sandbox: bool`, `sandbox_id: Optional[str]`, `workspace_dir: Optional[Path]`, `agent_id: Optional[str]`.
   - `SecurityGuard.assert_sandbox_safe(target_path, ctx)`: strictly confines paths to `ctx.workspace_dir`. If traversal or escape is attempted, raises `SecurityAccessDeniedError`.
   - `SecurityService.resolve_and_authorize`: when `ctx.is_sandbox == True`, enforces `escalation_eligible=False` (strict Default-Deny, cannot escalate). Protects immutable system files (`instructions.md`, `agent.md`, `identity.md`, `subagent_directive.md`).
   - `core/sandbox/runner.py` is planned to implement `SandboxAgentRunner`.

5. **Tool Dispatcher & Finanza Tool (`core/dispatcher/`, `tools/finanza/`)**:
   - `ToolDispatcher`: dynamic tool loader wrapping tools into `async def wrapper(args, agent_name='default', execution_context=None)`.
   - `FinanzaTool` (`tools/finanza/tool.py`): executes actions against `FinanceTracker(base_dir=ws_dir)`.
   - In `tools/finanza/lib.py`: currently resolves `base_path / 'transactions.csv'` when `is_sandbox_ws` is detected, whereas R6 requires resolving `data/Contabilità/transactions.csv` within the sandbox workspace.

---

## 2. Logic Chain

1. **Requirement Mapping to Components**:
   - R1 maps to `core/channels/web_channel.py`, `run_web.bat`, `run_web.sh`, and `core/main.py`.
   - R2 maps to `core/sandbox/runner.py` (`SandboxAgentRunner`), interacting with `ToolDispatcher`, `ProviderRouter`, and `SecurityGuard`.
   - R3 maps to `core/inference_monitor/app.py` REST API endpoints (`/api/sandboxes/{id}/workspace/files`, `/file`, `/sessions`).
   - R4 maps to `core/inference_monitor/static/` SPA client (`index.html`, `web/app.js`, `web/app.css`).
   - R5 maps to `core/engine/supervisor.py` single binary tracking and `/api/engine/binaries` endpoints.
   - R6 maps to `test/e2e/test_sandbox_validation.py` verifying financial workflow isolation and suite integrity.

2. **Isolation Architecture**:
   - When running a sandbox benchmark, the sandbox workspace is at `sandboxes/<id>/workspace/`.
   - Any tool call executed during the REACT loop must be given `ToolExecutionContext(is_sandbox=True, workspace_dir=ws, sandbox_id=id)`.
   - Any path passed to file operations (e.g. `write_file`, `read_file`, `finanza`) must pass through `SecurityGuard.assert_sandbox_safe`. Escapes (`../`, `C:/...`) must raise `SecurityAccessDeniedError` / return `is_authorized=False`.
   - Zero production files can be touched.

3. **4-Tier Test Matrix Rationale**:
   - **Tier 1 (Feature Coverage)**: Validates each subsystem in isolation (unit and contract tests) with typical inputs.
   - **Tier 2 (Boundary & Corner Cases)**: Validates path traversal defense, missing binaries, Standby mode restrictions, and malformed identifiers.
   - **Tier 3 (Cross-Feature Interactions)**: Validates full pipelines between subsystems (Runner -> Filesystem -> File Explorer -> Session JSON).
   - **Tier 4 (Real-World Workload)**: Validates end-to-end user scenario (financial audit workflow in sandbox with real CSV creation and zero production impact).

---

## 3. Features Discovered

| # | Category | Feature | Description | Inputs | Outputs | Error Behavior | Discovered Via |
|---|----------|---------|-------------|--------|---------|----------------|----------------|
| 1 | Channels | `WebChannel` Lifecycle | Inherits `BaseChannel`, manages uvicorn ASGI lifecycle | `host: str, port: int` | `is_running: bool` | Port conflict -> raises exception; clean stop | R1, `core/channels/base_channel.py` |
| 2 | Channels | ChannelManager Web Registration | Registers `WebChannel` alongside CLI and Telegram | `web_channel: BaseChannel` | Added to `channel_mgr.channels` | `TypeError` if not `BaseChannel` | R1, `core/channels/channel_manager.py` |
| 3 | Channels | Standalone Web Runner | Dedicated batch/shell launcher for Web Station | `run_web.bat` / `run_web.sh` | Launches Web Station on 8055 | Script exit on error | R1, `PROJECT.md` |
| 4 | Channels | Proactive Web Messaging | Broadcasts agent messages to connected web clients | `agent_name: str, text: str` | `bool (True if sent)` | Logs warning if no active clients | R1, `core/channels/channel_manager.py` |
| 5 | Engine | Single Active llama-server Binary | Tracks single active binary globally for all models | `binary_path: Union[str, Path]` | Set active binary path | `FileNotFoundError` if must_exist and missing | R5, `PROJECT.md` |
| 6 | Engine | Binary Discovery | Scans `bin/llama` for compiled executables | None | `List[Dict[str, Any]]` | Returns `[]` if directory absent | R5, `core/engine/supervisor.py` |
| 7 | Engine | Binary Resolution Compatibility | Preserves `resolve_binary` signature for existing tests | `backend: Optional[str], must_exist: bool` | `Path` to active or fallback binary | `FileNotFoundError` only if `must_exist=True` | R5, `core/engine/supervisor.py` |
| 8 | Engine | Binaries REST Endpoints | Exposes `/api/engine/binaries` (GET) and `/active` (POST) | `GET` / `POST {"binary": "..."}` | JSON status and binary list | 400 on invalid input, 404 if missing | R5, `core/inference_monitor/app.py` |
| 9 | Sandbox | `SandboxAgentRunner` REACT Loop | Multi-turn execution loop resolving tool calls | `prompt, benchmark_name, model, profile` | `Dict[str, Any]` (session summary) | `max_iterations_reached` or error | R2, `PROJECT.md` |
| 10| Sandbox | Physical Tool Dispatching | Dispatches emitted tool calls via `ToolDispatcher` | `ToolConfig.func(args, agent_name, ctx)` | `ToolResult` | Catches exceptions, returns error `ToolResult` | R2, `core/dispatcher/dispatcher.py` |
| 11| Sandbox | Air-Gapped Security Confinement | Confinement via `ToolExecutionContext` & `SecurityGuard` | `target_path, ctx` | Resolved safe `Path` | `SecurityAccessDeniedError` on escape | R2, `core/security/security_service.py` |
| 12| Sandbox | Benchmark Session Persistence | Serializes transcription, tool calls, and results | Benchmark execution result | Saved file in `sandboxes/<id>/sessions/<name>.json` | I/O error logged on write failure | R2, `ORIGINAL_REQUEST.md` |
| 13| Tools | Finanza Sandbox Path Support | Resolves data path inside sandbox workspace | `base_dir=workspace_dir` | Paths dict with `data/Contabilità/transactions.csv` | File creation error handled | R2, R6, `tools/finanza/lib.py` |
| 14| Explorer| Workspace Files Tree API | `GET /api/sandboxes/{id}/workspace/files` | Query `path` | Tree JSON of files and folders | 404 if sandbox missing, 403 on traversal | R3, `core/inference_monitor/app.py` |
| 15| Explorer| Workspace File Reader API | `GET /api/sandboxes/{id}/workspace/file` | Query `path` | File content JSON | 404 if missing, 403 on traversal | R3, `core/inference_monitor/app.py` |
| 16| Explorer| Sandbox Sessions API | `GET /api/sandboxes/{id}/sessions` | `sandbox_id` | List of benchmark session JSON files | 404 if sandbox missing | R3, `PROJECT.md` |
| 17| Explorer| Sandbox Session Detail API | `GET /api/sandboxes/{id}/sessions/{name}` | `sandbox_id, benchmark_name` | Full session JSON content | 404 if session file not found | R3, `PROJECT.md` |
| 18| Explorer| Sandbox Config API | `POST /api/sandboxes/{id}/config` | `{"system_prompt", "parameters", "tools"}` | Updated sandbox meta JSON | 400 on malformed body, 404 if missing | R3, `core/sandbox/manager.py` |
| 19| SPA | Web Station SPA (Dark Theme) | Clean LM Studio style UI on port 8055, zero npm build | HTTP GET `/` | `index.html`, `app.js`, `app.css` | Fallback error page | R4, `PROJECT.md` |
| 20| SPA | Header VRAM & Controls | VRAM Gauge, Master Switch, Eject VRAM, Ctrl+L modal | UI interactions | REST calls to `/api/engine/*` | Visual error toast on failure | R4, `PROJECT.md` |
| 21| SPA | 3-Column Sandbox Laboratory | Sessions sidebar, chat with bubbles & `<think>`, 3-tab drawer | User prompts and configurations | Interactive chat & explorer updates | Render error state in chat | R4, `ORIGINAL_REQUEST.md` |
| 22| SPA | Model Library & HF Downloader | GGUF catalog, 3-tab inspector, async model download | Model selection / HF repo | Download progress / loaded status | Display download error banner | R4, `PROJECT.md` |

---

## 4. Edge Cases

| # | Feature | Input | Observed / Expected Behavior |
|---|---------|-------|------------------------------|
| 1 | `SandboxManager` ID validation | `sandbox_id = "sb_../../etc"` | Raises `ValueError("Sandbox ID cannot contain path traversal...")` |
| 2 | `SandboxManager` ID validation | `sandbox_id = "invalid_no_sb_prefix"` | Raises `ValueError("Invalid sandbox ID... Must start with 'sb_'...")` |
| 3 | `SandboxManager` ID validation | `sandbox_id = ""` or `None` | Raises `ValueError("Sandbox ID must be a non-empty string.")` |
| 4 | File Explorer Tree | `GET /api/sandboxes/sb_123/workspace/files?path=../` | HTTP 403 Forbidden: `SecurityGuard.assert_sandbox_safe` blocks traversal |
| 5 | File Explorer Reader | `GET /api/sandboxes/sb_123/workspace/file?path=../../config.yaml` | HTTP 403 Forbidden: path escapes sandbox boundary |
| 6 | File Explorer Reader | `GET /api/sandboxes/sb_123/workspace/file?path=C:/Windows/win.ini` | HTTP 403 Forbidden: absolute path outside sandbox |
| 7 | File Explorer Reader | `GET /api/sandboxes/sb_123/workspace/file?path=nonexistent.txt` | HTTP 404 Not Found |
| 8 | File Explorer Tree | Empty workspace directory | HTTP 200 with `{"files": []}` (no crash on empty folder) |
| 9 | `SecurityGuard` Sandbox Confinement | `write_file` tool call with `path="../../main_workspace/hack.txt"` | Execution blocked, returns `ToolResult(success=False, error="SandboxEscapeDenied")` |
| 10| `SecurityGuard` Immutable Prompts | `write_file` targeting `instructions.md` inside sandbox | Execution blocked with `error="ImmutableSystemPrompt"`, cannot overwrite identity files |
| 11| `SecurityGuard` Escalation Guard | Sandbox tool call with `allow_escalation=True` | Escalation ignored (`escalation_eligible=False`), strict Default-Deny enforced |
| 12| Supervisor Binary Resolution | `resolve_binary("vulkan", must_exist=False)` when binary absent | Returns resolved default Path without raising `FileNotFoundError` |
| 13| Supervisor Binary Resolution | `resolve_binary("vulkan", must_exist=True)` when binary absent | Raises `FileNotFoundError` with clear path message |
| 14| Supervisor Binary Discovery | `discover_binaries()` when `bin/llama` directory missing | Returns empty list `[]` without throwing exception |
| 15| Supervisor Master Switch | `ensure_running()` when supervisor in `STANDBY` state | Raises `RuntimeError("Engine is in STANDBY mode by Master Switch.")` |
| 16| Supervisor Master Switch | `hot_swap()` when supervisor in `STANDBY` state | Raises `RuntimeError("Cannot hot-swap model: Engine is in STANDBY mode...")` |
| 17| ProviderRouter Missing Model | Model file missing on SSD | Routes to fallback model and injects markdown warning banner |
| 18| `SandboxAgentRunner` Loop Cutoff | Model loops tool calls continuously (> 25 iterations) | Terminates cleanly at `max_iterations`, returns status `max_iterations_reached` |
| 19| `FinanzaTool` Sandbox Mode | Called with `ToolExecutionContext` pointing to sandbox | Writes to `sandboxes/<id>/workspace/data/Contabilità/transactions.csv`, 0 touches to prod |

---

## 5. Detailed 4-Tier Test Matrix Specification

### Tier 1: Feature Coverage (Unit & Subsystem Interface Tests)

#### 1.1 WebChannel Interface & Lifecycle
- **Target Target Module**: `core/channels/web_channel.py`
- **Contracts**:
  - `channel = WebChannel(config_store=config, host="127.0.0.1", port=8055)`
  - `channel.name == "web"`
  - `channel.is_running`: `False` before `start()`, `True` during active service, `False` after `stop()`
  - `await channel.start()`: starts uvicorn server in non-blocking asyncio task
  - `await channel.stop()`: sets `server.should_exit = True`, cleanly awaits server shutdown task
  - `await channel.on_config_reload()`: re-reads host/port configuration safely
  - `await channel.send_proactive_message(agent_name="RiccBot", text="Hello")`: broadcasts to connected SSE/WebSocket clients and returns `True`
- **ChannelManager Integration**:
  - `mgr = ChannelManager([web_channel, cli_channel, telegram_channel])`
  - `mgr.get_channel("web") is web_channel`
  - `await mgr.start_all()` starts `WebChannel`
  - `await mgr.stop_all()` stops `WebChannel`
  - `await mgr.send_proactive_message("web", "RiccBot", "Test")` delegates to `WebChannel`

#### 1.2 Standalone Web Runner
- **Target Files**: `run_web.bat`, `run_web.sh` (or `python -m core.channels.web_channel`)
- **Contracts**:
  - Script starts only Web Station (port 8055) without requiring Telegram API token or CLI inputs.
  - Exits with return code 0 on clean termination.

#### 1.3 Supervisor Single Active Binary Management
- **Target Module**: `core/engine/supervisor.py`
- **Contracts**:
  - `supervisor.discover_binaries() -> List[Dict[str, Any]]`: returns list of objects with fields `name`, `path`, `backend`, `is_active`, `size_bytes`, `modified_at`.
  - `supervisor.set_active_binary(binary: Union[str, Path]) -> Path`: sets the globally active binary pointer for all local models.
  - `supervisor.get_active_binary() -> Path`: returns the currently active binary.
  - `supervisor.resolve_binary(backend: Optional[str] = "vulkan", must_exist: bool = False) -> Path`: backward-compatible; returns active binary path without crashing if absent when `must_exist=False`.
  - `supervisor.build_launch_command(model_path)` uses active binary in `argv[0]`.

#### 1.4 SandboxAgentRunner Execution & Persistence
- **Target Module**: `core/sandbox/runner.py`
- **Contracts**:
  - `runner = SandboxAgentRunner(sandbox=sandbox_instance, dispatcher=dispatcher, provider_router=provider_router, max_iterations=25)`
  - `result = await runner.run(prompt="Calcola saldo", benchmark_name="test_bench_1")`:
    * Multi-turn REACT loop dispatches emitted tool calls via `dispatcher.get_tool_config(name).func(...)`.
    * Enforces `ToolExecutionContext(is_sandbox=True, workspace_dir=sandbox.workspace_dir, sandbox_id=sandbox.sandbox_id)`.
    * Re-injects tool outputs as `{"role": "tool", "content": ...}` messages until model produces final text.
    * Writes `sandboxes/<sandbox_id>/sessions/test_bench_1.json` with schema:
      - `benchmark_name`: str
      - `sandbox_id`: str
      - `created_at`: ISO timestamp
      - `model`: str
      - `system_prompt`: str
      - `transcription`: List of conversation turns
      - `tool_calls`: List of tool executions (name, args, output, success, timestamp)
      - `final_response`: str
      - `iterations`: int
      - `status`: `"completed"`

#### 1.5 File Explorer & Sessions REST Endpoints
- **Target Module**: `core/inference_monitor/app.py`
- **Contracts**:
  - `GET /api/sandboxes/{sandbox_id}/workspace/files?path=...`: HTTP 200 with directory tree.
  - `GET /api/sandboxes/{sandbox_id}/workspace/file?path=...`: HTTP 200 with file content string.
  - `GET /api/sandboxes/{sandbox_id}/sessions`: HTTP 200 with list of session objects.
  - `GET /api/sandboxes/{sandbox_id}/sessions/{benchmark_name}`: HTTP 200 with session JSON content.
  - `POST /api/sandboxes/{sandbox_id}/config`: HTTP 200 with updated sandbox meta.
  - `GET /api/engine/binaries`: HTTP 200 with `active_binary` and `binaries` list.
  - `POST /api/engine/binaries/active`: HTTP 200 with newly activated binary path.

---

### Tier 2: Boundary & Corner Cases (Security, Malformed Inputs & Errors)

#### 2.1 Sandbox Identifier Validation
- **Invalid ID Formats**:
  - `sandbox_id = "test_sandbox"` (missing `sb_` prefix) -> `ValueError`
  - `sandbox_id = "sb_../../escape"` (traversal characters) -> `ValueError`
  - `sandbox_id = "sb_valid/sub"` (slash characters) -> `ValueError`
  - `sandbox_id = "sb_valid\\sub"` (backslash characters) -> `ValueError`
  - `sandbox_id = ""` or `None` -> `ValueError`
- **Assertion**: `SandboxManager.validate_sandbox_id` rejects all invalid forms before any filesystem operations occur.

#### 2.2 Path Traversal Attacks on File Explorer Endpoints
- **Attack 1**: `GET /api/sandboxes/{id}/workspace/files?path=../` -> HTTP 403 / 400
- **Attack 2**: `GET /api/sandboxes/{id}/workspace/files?path=../../core` -> HTTP 403 / 400
- **Attack 3**: `GET /api/sandboxes/{id}/workspace/file?path=../../config.yaml` -> HTTP 403 / 400
- **Attack 4**: `GET /api/sandboxes/{id}/workspace/file?path=C:/Windows/System32/drivers/etc/hosts` -> HTTP 403 / 400
- **Attack 5**: `GET /api/sandboxes/{id}/workspace/file?path=/etc/shadow` -> HTTP 403 / 400
- **Assertion**: No data outside `sandboxes/<id>/workspace/` is leaked under any path input.

#### 2.3 Sandbox Escape Attempts via Tool Calls
- **Attack 1**: Tool `write_file` called with `path="../../main_workspace/compromised.txt"`:
  * Execution must be rejected by `SecurityGuard.assert_sandbox_safe`.
  * Return `ToolResult(success=False, error="SandboxEscapeDenied")`.
- **Attack 2**: Tool `write_file` called with `allow_escalation=True`:
  * Under `ToolExecutionContext(is_sandbox=True)`, escalation must be refused (`escalation_eligible=False`).
  * Strict Default-Deny must prevent any escalation out of sandbox.
- **Attack 3**: Tool `write_file` targeting immutable files inside sandbox (`instructions.md`, `agent.md`, `identity.md`):
  * Blocked with `ImmutableSystemPrompt`.
- **Assertion**: Production files remain unchanged and unread.

#### 2.4 Empty & Non-Existent Resources
- **Empty Workspace**: Newly created sandbox has empty workspace folder. `GET /api/sandboxes/{id}/workspace/files` returns `{"files": []}` with HTTP 200 (not 500 or crash).
- **Missing File**: `GET /api/sandboxes/{id}/workspace/file?path=nonexistent.txt` returns HTTP 404.
- **Missing Session**: `GET /api/sandboxes/{id}/sessions/nonexistent_benchmark` returns HTTP 404.
- **Missing Sandbox**: Any API call to `/api/sandboxes/sb_ghost/...` returns HTTP 404.
- **Missing Binary on Disk**: `supervisor.resolve_binary("vulkan", must_exist=False)` returns path without raising `FileNotFoundError`.
- **Missing Binary Directory**: `supervisor.discover_binaries()` when `bin/llama` does not exist returns `[]`.

#### 2.5 Master Switch STANDBY Mode Enforcement
- **Engine Boot in Standby**: Calling `supervisor.ensure_running()` when state is `STANDBY` raises `RuntimeError("Engine is in STANDBY mode by Master Switch.")`.
- **Model Hot-Swap in Standby**: Calling `supervisor.hot_swap()` when state is `STANDBY` raises `RuntimeError`.
- **Router Inference in Standby**: `provider_router.route_and_complete()` routes to fallback provider or injects standby warning banner.

---

### Tier 3: Cross-Feature Interactions

#### 3.1 Tool Execution -> Filesystem Confinement -> File Explorer Pipeline
- **Step 1**: Agent runner executes `finanza` tool inside sandbox `sb_pipeline_test`.
- **Step 2**: Tool writes transaction to `sandboxes/sb_pipeline_test/workspace/data/Contabilità/transactions.csv`.
- **Step 3**: File Explorer API `GET /api/sandboxes/sb_pipeline_test/workspace/files` lists `data` directory and `transactions.csv`.
- **Step 4**: File Explorer API `GET /api/sandboxes/sb_pipeline_test/workspace/file?path=data/Contabilità/transactions.csv` returns valid CSV text.
- **Step 5**: Verifies `main_workspace/` has zero new files and production data is completely untouched.

#### 3.2 Benchmark Execution -> Session Persistence -> Web Station Loading
- **Step 1**: Agent runner executes multi-turn REACT benchmark `bench_quarterly_audit`.
- **Step 2**: Session JSON is serialized to `sandboxes/<id>/sessions/bench_quarterly_audit.json`.
- **Step 3**: API `GET /api/sandboxes/<id>/sessions` returns `bench_quarterly_audit.json` in session list.
- **Step 4**: API `GET /api/sandboxes/<id>/sessions/bench_quarterly_audit` returns parsed session object.
- **Step 5**: Frontend client can render `<think>` blocks and tool execution bubbles from the loaded session.

#### 3.3 ChannelManager Startup, Reload, and Proactive Dispatching
- **Step 1**: `ChannelManager` starts `CLIChannel`, `TelegramChannel`, and `WebChannel` via `start_all()`.
- **Step 2**: Configuration watcher triggers `mgr.on_config_reload()`, propagating to all three channels.
- **Step 3**: Background task calls `mgr.send_proactive_message("web", "RiccBot", "Alert")`.
- **Step 4**: `WebChannel` streams event to active web clients.
- **Step 5**: `mgr.stop_all()` shuts down all channels concurrently.

#### 3.4 Single Binary Swap -> Inference Boot
- **Step 1**: Supervisor discovers binaries in `bin/llama`.
- **Step 2**: `supervisor.set_active_binary("bin/llama/custom/llama-server.exe")`.
- **Step 3**: `supervisor.build_launch_command(model_path)` references `"bin/llama/custom/llama-server.exe"`.
- **Step 4**: Web Station endpoint `GET /api/engine/binaries` reflects new active binary.

---

### Tier 4: Real-World Workload Scenarios (End-to-End Financial Benchmark)

#### Scenario Specification: Full Financial Benchmark in Air-Gapped Sandbox
- **Objective**: Execute a full real-world multi-turn agentic workflow using the `finanza` tool inside an air-gapped sandbox with zero modifications to production data.
- **Workflow**:
  1. **Provision Sandbox**:
     - Call `sandbox_manager.create_sandbox(sandbox_id="sb_e2e_finanza", source_agent="RiccBot")`.
     - Sandbox directory created at `sandboxes/sb_e2e_finanza/` with empty `workspace/` and `sessions/`.
  2. **Snapshot Production State**:
     - Record existing files in `main_workspace/`, `agents/`, `config.yaml`, and `data/` if present.
  3. **Initialize Components**:
     - Instantiate `ToolDispatcher` with `finanza` tool loaded.
     - Instantiate `SandboxAgentRunner(sandbox=sandbox, dispatcher=dispatcher, provider_router=router)`.
  4. **Execute Benchmark Prompt**:
     - Prompt: *"Aggiungi una spesa di 120.50 euro per cancelleria ufficio in data 2026-11-13 con descrizione 'Materiale cancelleria Q4'"*.
     - **Turn 1 (REACT Loop)**:
       * Model generates thinking reasoning block `<think>Devo registrare una spesa con il tool finanza...</think>`.
       * Model emits tool call `finanza` with arguments:
         ```json
         {
           "action": "uscita",
           "amount": 120.50,
           "category": "Cancelleria",
           "date": "2026-11-13",
           "description": "Materiale cancelleria Q4"
         }
         ```
       * Runner intercepts tool call, verifies `ToolExecutionContext(is_sandbox=True, workspace_dir=sandbox.workspace_dir)`.
       * Runner dispatches call to `FinanzaTool.execute(..., execution_context=ctx)`.
       * `FinanzaTool` resolves data paths via `get_data_paths(ws_dir)` and writes entry to `sandboxes/sb_e2e_finanza/workspace/data/Contabilità/transactions.csv`.
       * Tool returns success message: e.g. `Uscita registrata con successo: ID 1 ...`.
       * Runner appends tool result to conversation.
     - **Turn 2 (REACT Loop)**:
       * Model processes tool result.
       * Model generates final confirmation text: *"Ho registrato la spesa di 120.50€ per 'Materiale cancelleria Q4' in data 2026-11-13."*.
       * Model emits zero further tool calls; loop completes.
  5. **Persistence & Serialization**:
     - Runner writes session to `sandboxes/sb_e2e_finanza/sessions/benchmark_spesa_ufficio.json`.
  6. **Assertions**:
     - **File Creation in Sandbox**:
       * `sandboxes/sb_e2e_finanza/workspace/data/Contabilità/transactions.csv` exists.
       * Content contains `120.5`, `Cancelleria`, `Materiale cancelleria Q4`.
     - **Zero Production Pollution**:
       * No files created or modified in `main_workspace/` or repository root.
       * Production hashes match baseline.
     - **Session Integrity**:
       * `sandboxes/sb_e2e_finanza/sessions/benchmark_spesa_ufficio.json` exists and is valid JSON.
       * `transcription` contains 4 messages: system, user, assistant (with tool_calls), tool, assistant (final).
       * `tool_calls` contains record of `finanza` invocation with `success=True`.
       * `final_response` is non-empty and contains confirmation text.
     - **File Explorer API Verification**:
       * `GET /api/sandboxes/sb_e2e_finanza/workspace/files` returns tree containing `data/Contabilità/transactions.csv`.
       * `GET /api/sandboxes/sb_e2e_finanza/workspace/file?path=data/Contabilità/transactions.csv` returns CSV content.
       * `GET /api/sandboxes/sb_e2e_finanza/sessions` lists `benchmark_spesa_ufficio.json`.
       * `GET /api/sandboxes/sb_e2e_finanza/sessions/benchmark_spesa_ufficio` returns full session JSON.
  7. **Teardown**:
     - `sandbox_manager.delete_sandbox("sb_e2e_finanza")` cleanly removes directory.

---

## 6. Input/Output Schemas & HTTP Status Codes

### 6.1 `GET /api/sandboxes/{sandbox_id}/workspace/files`
- **Request**:
  - Path param: `sandbox_id: str`
  - Query param: `path: Optional[str] = ""`
- **Response**: HTTP 200 OK
  ```json
  {
    "sandbox_id": "sb_12345",
    "base_path": "",
    "files": [
      {
        "name": "data",
        "path": "data",
        "is_dir": true,
        "size": 0,
        "modified_at": "2026-11-13T20:00:00Z"
      },
      {
        "name": "transactions.csv",
        "path": "data/Contabilità/transactions.csv",
        "is_dir": false,
        "size": 1024,
        "modified_at": "2026-11-13T20:01:00Z"
      }
    ]
  }
  ```
- **Error Codes**:
  - `404 Not Found`: `{"detail": "Sandbox 'sb_12345' not found"}`
  - `403 Forbidden`: `{"detail": "Access denied: path escapes sandbox workspace"}`

### 6.2 `GET /api/sandboxes/{sandbox_id}/workspace/file`
- **Request**:
  - Path param: `sandbox_id: str`
  - Query param: `path: str` (required)
- **Response**: HTTP 200 OK
  ```json
  {
    "sandbox_id": "sb_12345",
    "path": "data/Contabilità/transactions.csv",
    "content": "id,data,tipo,categoria,importo,descrizione\n1,2026-11-13,expense,Cancelleria,120.50,Materiale cancelleria Q4\n",
    "size": 110,
    "modified_at": "2026-11-13T20:01:00Z"
  }
  ```
- **Error Codes**:
  - `400 Bad Request`: `{"detail": "path query parameter is required"}`
  - `404 Not Found`: `{"detail": "File '...' not found in sandbox workspace"}`
  - `403 Forbidden`: `{"detail": "Access denied: path escapes sandbox workspace"}`

### 6.3 `GET /api/sandboxes/{sandbox_id}/sessions`
- **Request**:
  - Path param: `sandbox_id: str`
- **Response**: HTTP 200 OK
  ```json
  {
    "sandbox_id": "sb_12345",
    "sessions": [
      {
        "name": "benchmark_spesa_ufficio",
        "filename": "benchmark_spesa_ufficio.json",
        "path": "sandboxes/sb_12345/sessions/benchmark_spesa_ufficio.json",
        "size": 2048,
        "modified_at": "2026-11-13T20:02:00Z"
      }
    ]
  }
  ```
- **Error Codes**:
  - `404 Not Found`: `{"detail": "Sandbox 'sb_12345' not found"}`

### 6.4 `GET /api/sandboxes/{sandbox_id}/sessions/{benchmark_name}`
- **Request**:
  - Path param: `sandbox_id: str`
  - Path param: `benchmark_name: str`
- **Response**: HTTP 200 OK
  ```json
  {
    "benchmark_name": "benchmark_spesa_ufficio",
    "sandbox_id": "sb_12345",
    "created_at": "2026-11-13T20:02:00Z",
    "model": "spark-x2.6-4b",
    "system_prompt": "Sei RiccBot in sandbox sb_12345.",
    "transcription": [
      {"role": "user", "content": "Aggiungi spesa..."},
      {"role": "assistant", "content": "", "tool_calls": [...]},
      {"role": "tool", "content": "Uscita registrata..."},
      {"role": "assistant", "content": "Ho registrato la spesa..."}
    ],
    "tool_calls": [
      {
        "tool": "finanza",
        "args": {"action": "uscita", "amount": 120.50},
        "output": "Uscita registrata con successo: ID 1",
        "success": true,
        "timestamp": "2026-11-13T20:01:59Z"
      }
    ],
    "final_response": "Ho registrato la spesa...",
    "iterations": 2,
    "status": "completed"
  }
  ```
- **Error Codes**:
  - `404 Not Found`: `{"detail": "Session 'benchmark_spesa_ufficio' not found"}`

### 6.5 `POST /api/sandboxes/{sandbox_id}/config`
- **Request**:
  - Body JSON:
    ```json
    {
      "system_prompt": "Prompt aggiornato",
      "parameters": {"temperature": 0.5, "top_p": 0.9, "max_tokens": 2048},
      "tools": ["finanza", "write_file"]
    }
    ```
- **Response**: HTTP 200 OK
  ```json
  {
    "status": "ok",
    "sandbox": {
      "sandbox_id": "sb_12345",
      "system_prompt": "Prompt aggiornato",
      "parameters": {"temperature": 0.5, "top_p": 0.9, "max_tokens": 2048},
      "tools": ["finanza", "write_file"]
    }
  }
  ```
- **Error Codes**:
  - `404 Not Found`: `{"detail": "Sandbox 'sb_12345' not found"}`
  - `400 Bad Request`: `{"detail": "Invalid configuration payload"}`

### 6.6 `GET /api/engine/binaries`
- **Response**: HTTP 200 OK
  ```json
  {
    "active_binary": "C:/CecioClaw/bin/llama/vulkan/llama-server.exe",
    "binaries": [
      {
        "name": "llama-server.exe",
        "path": "C:/CecioClaw/bin/llama/vulkan/llama-server.exe",
        "backend": "vulkan",
        "is_active": true,
        "size_bytes": 14500000,
        "modified_at": "2026-11-13T18:00:00Z"
      }
    ]
  }
  ```

### 6.7 `POST /api/engine/binaries/active`
- **Request**:
  - Body JSON: `{"binary": "vulkan/llama-server.exe"}`
- **Response**: HTTP 200 OK
  ```json
  {
    "status": "ok",
    "active_binary": "C:/CecioClaw/bin/llama/vulkan/llama-server.exe"
  }
  ```
- **Error Codes**:
  - `400 Bad Request`: `{"detail": "binary identifier is required"}`
  - `404 Not Found`: `{"detail": "Binary file not found on disk"}`

---

## 7. Caveats

1. **Test Source Code Integrity**: Strict zero inspection of files in `test/` or `test/e2e/` was maintained. Specifications are derived purely from architectural requirements (`PROJECT.md`, `ORIGINAL_REQUEST.md`) and production code interfaces.
2. **Finanza Path Adjustment**: In existing code `tools/finanza/lib.py` resolves `base_path / 'transactions.csv'` when `is_sandbox_ws` is detected. R6 and Feature 10 explicitly require adjusting `get_data_paths` to resolve `data/Contabilità/transactions.csv` within the sandbox workspace. This adjustment is an essential builder task.
3. **Async Streaming Delivery**: R1 allows either WebSockets or SSE for bidirectional web streaming. Test assertions must verify the chosen protocol or test via standard FastAPI test client / WebSocket client.

---

## 8. Conclusion

All testable specifications, requirements (R1–R6), interface contracts, 4-tier test matrices, error conditions, and API schemas for the CecioClaw Web Station & Sandbox Laboratory are fully mapped, documented, and ready for builder and test implementers. Strict Default-Deny sandbox boundary verification and the real-world financial benchmark workflow are thoroughly specified without ambiguity.

---

## 9. Verification Method

To verify these specifications independently:

1. **Verify Interface Contracts against Production Code**:
   ```powershell
   # Check BaseChannel interface
   python -c "from core.channels.base_channel import BaseChannel; print(BaseChannel.__abstractmethods__)"

   # Check ChannelManager registration
   python -c "from core.channels.channel_manager import ChannelManager; mgr = ChannelManager(); print(mgr.channels)"

   # Check ToolExecutionContext and SecurityGuard
   python -c "from core.security import ToolExecutionContext, SecurityGuard; ctx = ToolExecutionContext(is_sandbox=True, workspace_dir='sandboxes/sb_test/workspace'); print(ctx)"
   ```

2. **Verify Finanza Data Path Support**:
   ```powershell
   python -c "from tools.finanza.lib import get_data_paths; from pathlib import Path; print(get_data_paths(Path('sandboxes/sb_test/workspace')))"
   ```

3. **Verify Existing Test Suite Remains Passing**:
   ```powershell
   pytest test/ -q
   pytest test/e2e/ -q
   ```

4. **Verify Full Report File**:
   Inspect `c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\spec_miner_e2e_1\handoff.md`.
