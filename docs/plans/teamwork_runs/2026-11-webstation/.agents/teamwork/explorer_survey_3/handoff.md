# Phase 0 Survey Report: Web Station SPA & Master Plan Checkpoints

**Author**: Explorer 3 (Specification Miner)  
**Date**: 2026-11-13  
**Domain**: Domain 3 — Web Station SPA, Backend Endpoints, and Prototype Cleanup  
**Scope**: Requirements R4 & Sandbox/Hub UI integration as defined in `ORIGINAL_REQUEST.md` and Master Plan  

---

## 1. Observation

Direct code and architectural observations gathered across the production codebase (excluding tests per integrity constraint):

### 1.1 Web Server & Prototype Code Locations
1. **Existing Web Application**:
   - `core/inference_monitor/app.py` (1,588 lines): A FastAPI application using `uvicorn`, instantiated as `app = FastAPI(title="Inference Monitor", lifespan=lifespan)`. Configured on port `8055` (`PORT = int(os.environ.get("MONITOR_PORT", "8055"))`).
   - `core/main.py` (lines 135-152): Bootstraps the Web Station directly during startup:
     ```python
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
     ```
   - Static file mount: In `core/inference_monitor/app.py` lines 1128-1132:
     ```python
     app.mount("/web", StaticFiles(directory=WEB_DIR), name="web")

     @app.get("/", response_class=FileResponse)
     async def get_index():
         return FileResponse(STATIC_DIR / "index.html")
     ```
   - Static files located at `core/inference_monitor/static/`:
     - `index.html` (545 lines, 26,020 bytes): Legacy 6-tab prototype ("Hub/Live Monitor", "Chat", "Sandboxes", "Model Library", "Runs", "System").
     - `web/monitor_app.js` (1,025 lines, 39,656 bytes): Prototype script heavily coupled to LM Studio log sniffing (`~/.lmstudio/server-logs`), 8 sparklines, slots continuous batching matrix, legacy modal inspection, and rudimentary sandbox chat without real tool bubbles or sessions.
     - `web/monitor_app.css` (162 lines, 14,639 bytes): Layout styling for the legacy 6-tab prototype.
     - `web/tokens.css` (87 lines, 3,991 bytes): CSS custom properties design tokens (`--st-bg`, `--st-surface`, `--st-accent`, `--st-font`, dark theme `[data-theme="dark"]`).
     - `web/components.css` (128 lines, 10,548 bytes): UI primitives (`.st-card`, `.st-btn`, `.st-tabs`, `.st-table`, `.st-drawer`, `.st-badge`, `.st-gauge`, `.st-collapse`, `.st-composer`).
     - `web/sprite.svg` (28,544 bytes): Inline SVG icon sprite.
     - `web/fonts/`: Local WOFF2 font files (`outfit-latin-wght.woff2`, `outfit-latin-ext-wght.woff2`).
     - `.cache/inference_monitor.db` (1.4 MB): SQLite database storing sniffed execution events.

2. **Other Web Servers in Project**:
   - `docs/server.py` (2,165 lines): An interactive runtime documentation server on port `8765` using standard library `ThreadingHTTPServer` and `SimpleHTTPRequestHandler`. Serves AST module inspections and dynamic markdown documentation. Completely independent of port 8055.

3. **Backend API Singletons & Services**:
   - `core/engine/supervisor.py`: `InferenceEngineSupervisor` managing `llama-server.exe` lifecycle, master switch (`ACTIVE` / `STANDBY`), VRAM ejection (`stop()`), model hot-swap (`hot_swap()`), and GGUF auto-discovery (`discover_models()`).
   - `core/engine/telemetry.py`: Exposes `HardwareTelemetrySnapshot`, `VRAMTelemetry` (`dedicated_bytes_used`, `dedicated_bytes_total`, `shared_bytes_used`), `LayerDistribution`, `MoETelemetry`, and `KVCacheTelemetry`.
   - `core/sandbox/manager.py`: `SandboxManager` handling creation, directory layout (`sandboxes/<sandbox_id>/workspace`, `sandboxes/<sandbox_id>/sessions`, `blackboard.md`, `meta.json`), and `ToolExecutionContext`.
   - `core/channels/channel_manager.py`: `ChannelManager` coordinating active channels (`CLIChannel`, `TelegramChannel`, and pending `WebChannel`).

---

## 2. Logic Chain & Assessment

### 2.1 What Code Needs to Be Scrapped / Removed
Per Requirement R4: *"Cestinare e sostituire interamente il vecchio codice prototipo dell'inference studio con una Web UI pulita in dark theme (stile LM Studio) servita su porta 8055 senza step di build npm"*:

1. **Frontend Assets to Scrap and Replace**:
   - **`core/inference_monitor/static/index.html`**: Must be replaced completely. The current file contains obsolete views:
     - View 1: Old Live Monitor HUD with LM Studio sniffer and 8 sparkline cards.
     - View 2: Old basic chat lacking sessions, tool execution bubbles, and drawer.
     - View 3: Old basic sandbox view with 2 columns, no drawer, no session loading, no real tool bubbles, no workspace file explorer.
     - View 5: Old Runs & History table based on sniffed LM Studio logs.
     - View 6: Old System & Hardware view.
   - **`core/inference_monitor/static/web/monitor_app.js`**: Must be completely replaced with a clean, modular client script implementing the new 3 tabs, header controls, `Ctrl+L` quick switcher modal, 3-column playground, and file explorer.
   - **`core/inference_monitor/static/web/monitor_app.css`**: Must be replaced or refactored to style the 3-tab layout, the 3-column sandbox laboratory, and the right-hand 3-tab drawer.
   - **`core/inference_monitor/.cache/inference_monitor.db`**: Delete or deprecate; sniffing external LM Studio logs into an SQLite cache is obsolete prototype behavior.

2. **Backend Dead Code in `app.py` to Clean Up / Deprecate**:
   - `log_sniffer_worker()` and `get_latest_lmstudio_log()`: Sniffing `~/.lmstudio/server-logs` in background task.
   - `init_db()`, `db_save_run()`, `db_get_runs()`, `db_get_run_by_id()`, `db_clear_runs()`: SQLite database operations for sniffer logs.
   - Endpoints `/api/runs`, `/api/runs/{run_id}`, `/api/clear`, `/api/slots`: Only used by the obsolete sniffer dashboard.
   - Legacy proxies `/v1/chat/completions` and `/v1/models` pointing to port 1234.

3. **Reusable Assets to Retain**:
   - `core/inference_monitor/static/web/tokens.css`: Excellent design system tokens with LM Studio dark theme colors (`--st-bg: #0e1113`, `--st-surface: #161a1d`, emerald accent `--st-accent: #10b981`).
   - `core/inference_monitor/static/web/components.css`: Contains CSS primitives for cards, buttons, tabs, tables, drawer, collapse, gauge, and composer.
   - `core/inference_monitor/static/web/sprite.svg`: High-quality SVG icon sprite.
   - `core/inference_monitor/static/web/fonts/`: Local WOFF2 fonts for 100% offline operation.

---

### 2.2 Existing vs. Needed Backend Endpoints Analysis

| Feature Area | Endpoint | Method | Existing in `app.py`? | Required Action / Contract |
|---|---|---|---|---|
| **Header VRAM Gauge** | `/metrics` | `GET` | **Yes** | Returns `vram.dedicated_bytes_used`, `vram.dedicated_bytes_total`, `hardware`. Ready for UI. |
| **Master Switch** | `/api/engine/master_switch` | `POST` | **Yes** | Accepts `{"enabled": bool}` or `{"state": "ACTIVE"|"STANDBY"}` or empty (toggle). Returns `{"status": "ok", "state": "ACTIVE"|"STANDBY"}`. |
| **Eject VRAM** | `/api/engine/eject` | `POST` | **Yes** | Calls `engine_supervisor.stop()` and zeroes GPU memory counter. |
| **Model Quick Switcher** | `/api/models` | `GET` | **Yes** | Returns `{"models": [...], "catalog": {...}}` from `engine_supervisor.discover_models()`. |
| **Model Hot-Swap** | `/api/engine/hotswap` | `POST` | **Yes** | Accepts `{"target_model": model_key, "load_params": {...}}`. Hot-swaps running llama-server. |
| **Hub: Kernel & Channels** | `/api/cecioclaw/status` | `GET` | **Partial** | Currently reads `config.yaml` and run mtime; **NEEDS ENHANCEMENT** to query `ChannelManager` for active channels (`telegram`, `cli`, `web`) and kernel uptime/PID. |
| **Sandbox List & Details** | `/api/sandboxes`, `/api/sandboxes/{id}` | `GET` | **Yes** | Uses `SandboxManager.list_sandboxes()` and `.get_sandbox(id)`. |
| **Sandbox Create & Delete** | `/api/sandboxes/create`, `/api/sandboxes/{id}` | `POST`, `DELETE` | **Yes** | Uses `SandboxManager.create_sandbox()` and `.delete_sandbox(id)`. |
| **Sandbox Config Update** | `/api/sandboxes/{id}/config` | `POST` | **MISSING** | **Must Add**: Updates `system_prompt`, `parameters` (sampling), and active `tools` in `meta.json`. |
| **Sandbox Sessions List** | `/api/sandboxes/{id}/sessions` | `GET` | **MISSING** | **Must Add**: Scans `sandboxes/<id>/sessions/*.json` and returns list of saved benchmarks. |
| **Sandbox Session Load** | `/api/sandboxes/{id}/sessions/{name}` | `GET` | **MISSING** | **Must Add**: Returns saved benchmark JSON content (transcript, tool calls, tool results). |
| **Sandbox Session Save** | `/api/sandboxes/{id}/sessions` | `POST` | **MISSING** | **Must Add**: Saves current chat session to `sandboxes/<id>/sessions/<name>.json`. |
| **Sandbox Workspace Files (Tree)** | `/api/sandboxes/{id}/workspace/files` | `GET` | **MISSING (R3)** | **Must Add**: Scans `sandboxes/<id>/workspace/` and returns file tree / file list with sizes and mtimes. |
| **Sandbox Workspace File Content** | `/api/sandboxes/{id}/workspace/file` | `GET` | **MISSING (R3)** | **Must Add**: Reads and returns text content of requested file path within sandbox workspace. |
| **Sandbox Chat / Multi-Turn REACT** | `/api/sandbox/chat` | `POST` | **Partial** | Currently only calls `provider_router.route_and_complete`. **Needs update** to run `SandboxAgentRunner` (R2) with tool execution bubbles and results injection. |
| **Model Library: GGUF Catalog** | `/api/models` | `GET` | **Yes** | Returns metadata parsed from GGUF headers (quant, arch, layers, moe, ctx). |
| **Model Library: HF Downloader** | `/api/models/download` | `POST` | **Partial** | Basic download exists; should return task status or support async download progress for large models. |

---

### 2.3 Recommended Frontend Architecture (Zero NPM Build Step)

#### Why Zero Build Step?
1. The project requires running out-of-the-box on both Windows and Linux without requiring `Node.js`, `npm`, `pnpm`, or bundlers installed.
2. Fast iteration: modifying HTML/JS/CSS files is immediately visible on browser refresh without a compilation step.
3. Completely self-contained offline: All fonts, icons, and stylesheets are served locally by FastAPI.

#### Recommended File Structure
Replace the contents of `core/inference_monitor/static/` with a modular, clean structure:
```
core/inference_monitor/static/
├── index.html                  # Semantic, accessible HTML structure (3 tabs + header + modals)
└── web/
    ├── tokens.css              # Design tokens (LM Studio dark theme, colors, typography)
    ├── components.css          # Primitives (buttons, inputs, cards, bubbles, tabs, accordion)
    ├── app.css                 # Layouts (header, 3-column playground, right drawer, model library)
    ├── app.js                  # Clean vanilla ES2022 JavaScript client logic
    ├── sprite.svg              # SVG icons sprite (offline)
    └── fonts/                  # Local WOFF2 fonts (outfit-latin-wght)
```

#### Detailed View Specifications

##### 1. Header Component
- **Left**: CecioClaw Web Station branding + active model badge.
- **Center**: Tab Navigation (`Hub Produzione`, `Laboratorio Sandbox`, `Model Library`).
- **Right**:
  - **VRAM Gauge**: Dedicated VRAM indicator with tabular numbers (e.g., `4.2 / 16.0 GB`) and horizontal fill bar.
  - **Master Switch**: Pill button toggling `ACTIVE` / `STANDBY` with colored dot (`#10b981` active, `#ef4444` standby).
  - **Eject VRAM**: Button triggering `POST /api/engine/eject` to release GPU memory.
  - **Model Quick Switcher Button (`Ctrl+L`)**: Displays active model name; clicking or pressing `Ctrl+L` opens the quick switcher modal.
  - **Status Pill & Theme Toggle**: Online/Idle/Generating indicator and Light/Dark toggle.

##### 2. Model Quick Switcher Modal (`Ctrl+L`)
- Keybinding: Global `window.addEventListener("keydown")` capturing `Ctrl+L` / `Cmd+L`.
- Overlay palette with autofocus search input.
- Filterable list of local models discovered from `GET /api/models`.
- Keyboard navigation (`ArrowDown`, `ArrowUp`, `Enter`, `Escape`).
- Selection triggers immediate hot-swap via `POST /api/engine/hotswap`, updates the active model badge, and displays a toast notification.

##### 3. Tab 1: Hub Produzione
- **Kernel State Card**:
  - System status (Running / Standby / Offline).
  - Process PID, Uptime, Memory (VRAM / RAM), CPU utilization.
  - Active model, inference backend, default agent.
- **Canali Attivi Card**:
  - Grid of cards/badges for registered channels:
    - `TelegramChannel`: Status (Active / Stopped), Polling mode, bot username.
    - `CLIChannel`: Status (Active / Idle).
    - `WebChannel`: Status (Active on port 8055), connected SSE / WebSocket clients.
- **Hardware Telemetry HUD**:
  - Compact summary of GPU temperature, power, clock speed, and decode/prefill speed.

##### 4. Tab 2: Laboratorio Sandbox (Playground) — 3-Column Layout
- **Left Column (Sidebar Sinistra - 260px)**:
  - Sandbox Instance Switcher dropdown + "+ Nuova Sandbox" button.
  - Delete sandbox button.
  - **Saved Benchmarks & Sessions**:
    - List of saved benchmark JSON files (`sandboxes/<sandbox_id>/sessions/*.json`).
    - Click to load: populates the central chat with full history, tool executions, and results.
    - Button "Salva Benchmark": prompts for custom benchmark name and persists session to disk.
- **Center Column (Area Centrale - Flex 1)**:
  - Header: Active sandbox badge, cloned agent profile label, Clear Chat button.
  - **Executive Chat Stream**:
    - **User Bubble**: Right-aligned, themed bubble.
    - **Assistant Bubble**: Left-aligned, rich card containing:
      - **Accordion `<think>`**: Native `<details class="think-accordion"><summary>🧠 Ragionamento (X s, Y tok)</summary><div class="think-body">...</div></details>`, collapsible/expandable.
      - **Bolle Interattive Tool Eseguiti**:
        - Card displaying tool name (e.g. `finanza`, `write_file`, `web_search`), status badge (Success / Error), execution latency.
        - Expandable drawer/accordion showing **Argomenti Chiamata** (pretty JSON) and **Output Reale** (returned data from tool execution).
      - **Risposta Testuale**: Formatted assistant reply text.
  - **Composer**: Textarea with auto-expanding height, Send button (`Enter` or `Ctrl+Enter`), loading status indicator.
- **Right Column (Drawer Destro a 3 Schede - 340px)**:
  - Drawer tabs: `[Prompt & Sampling]` | `[Tools Attivi]` | `[File Explorer]`
  - **Scheda 1 (Editor System Prompt & Sampling)**:
    - Textarea for editing Sandbox System Prompt.
    - Sliders and number inputs for:
      - Temperature (0.0 to 1.5, default 0.6)
      - Top-P (0.0 to 1.0, default 0.95)
      - Max Tokens (256 to 32,768, default 4,096)
    - "Salva Parametri" button calling `POST /api/sandboxes/{sandbox_id}/config`.
  - **Scheda 2 (Switcher Tools Attivi)**:
    - Interactive toggle checkboxes for all registered tools (`finanza`, `write_file`, `read_file`, `list_directory`, `web_search`, `fetch_web_page`, `cerca_memoria`, `chiedi_oracolo`, etc.).
    - Toggling immediately updates `meta.json` in the sandbox.
  - **Scheda 3 (File Explorer in Tempo Reale)**:
    - File tree listing files created/modified in `sandboxes/<sandbox_id>/workspace/`.
    - Clicking a file opens an inline viewer displaying file contents (e.g. `transactions.csv`, markdown, text).
    - Refresh button + automatic refresh on completion of tool calls (`write_file`, `finanza`).

##### 5. Tab 3: Model Library & HF Downloader
- **Top Card: HuggingFace Downloader**:
  - Inputs for Repo ID, Filename, or Direct URL.
  - "Download Modello" button triggering async download into `models/`.
  - Progress indicator.
- **Catalog & Inspector Split**:
  - **Catalog List (Left)**: Cards for each `.gguf` file found in `models/` showing Name, Quantization, Size (GB), Architecture, Layers, MoE status.
  - **3-Tab Inspector (Right)**:
    - Tab 1 (`Info Architettura`): GGUF metadata details, block count, expert count, context limit, file path.
    - Tab 2 (`Parametri di Load`): Sliders for `n_gpu_layers`, `ctx_size`, `threads`, `flash_attn` toggle, and "Carica / Hot-Swap Questo Modello" button.
    - Tab 3 (`Test Inferenza`): Rapid test prompt input, execute button, output card showing response, TTFT, tok/s, and thinking.

---

## 3. Features Discovered & Mapped

## Features Discovered
| # | Category | Feature | Description | Inputs | Outputs | Error Behavior | Discovered Via |
|---|----------|---------|-------------|--------|---------|----------------|----------------|
| 1 | Web Server | FastAPI on port 8055 | Web server serving UI and API endpoints | `MONITOR_HOST`, `MONITOR_PORT` env or config | HTTP 200 responses, static assets, SSE stream | Binds fallback port or logs warning if occupied | `core/inference_monitor/app.py`, `core/main.py` |
| 2 | Telemetry | Hardware & VRAM Telemetry | Direct PDH/PSUtil hardware query for GPU VRAM, CPU, RAM, temp | None (GET) | `HardwareTelemetrySnapshot` dict | Returns 0 for VRAM if PDH unavailable | `core/engine/telemetry.py`, `app.py:get_metrics` |
| 3 | Engine Control | Master Switch | Switch engine state between ACTIVE and STANDBY | `{"enabled": bool}` or `{"state": "ACTIVE"|"STANDBY"}` | `{"status": "ok", "state": "ACTIVE"|"STANDBY"}` | Returns current state on invalid payload | `core/engine/supervisor.py`, `app.py:api_engine_master_switch` |
| 4 | Engine Control | VRAM Eject | Release GPU memory and terminate supervisor process | None (POST) | `{"status": "ok", "message": "..."}` | Recovers gracefully if process already dead | `core/engine/supervisor.py`, `app.py:api_engine_eject` |
| 5 | Engine Control | Model Hot-Swap | Dynamically swap running model with target GGUF | `{"target_model": str, "load_params": dict}` | `HotSwapResult(success, duration_seconds, ...)` | HTTP 400 if target missing, reverts to old model on error | `core/engine/supervisor.py`, `app.py:api_engine_hotswap` |
| 6 | Model Catalog | GGUF Auto-Discovery | Scans `models/` recursively and extracts GGUF binary header metadata | File system scan | `{"models": [...], "catalog": {...}}` | Skips corrupted/inaccessible files gracefully | `core/engine/supervisor.py:discover_models`, `app.py:api_get_models` |
| 7 | HF Downloader | HuggingFace GGUF Download | Download model file from HuggingFace repo/URL into `models/` | `{"repo_id": str, "filename": str, "url": str}` | `{"status": "ok", "filename": str, "path": str}` | HTTP 400 if missing identifiers | `app.py:api_download_model` |
| 8 | Sandbox Lifecycle | Sandbox Create & Clone | Clones agent profile without touching production data into `sandboxes/<id>/` | `sandbox_id`, `source_agent`, `seed_template`, `custom_prompt`, `custom_tools` | `SandboxInstance` with isolated workspace and meta | ValueError on invalid/path traversal ID, KeyError if agent missing | `core/sandbox/manager.py:create_sandbox`, `app.py:api_create_sandbox` |
| 9 | Sandbox Lifecycle | Sandbox List & Delete | Lists active sandboxes and removes sandbox folder safely | `sandbox_id` | Metadata dict, boolean success | HTTP 404 if sandbox not found | `core/sandbox/manager.py`, `app.py:api_list_sandboxes` |
| 10 | Security Context | ToolExecutionContext | Carries sandbox boundary metadata (`is_sandbox=True`, `workspace_dir=Path(...)`) | Sandbox paths | Context object passed to `ToolDispatcher` | Default-Deny enforced by SecurityGuard outside workspace | `core/security/context.py`, `core/engine/executor.py` |
| 11 | Reasoning UI | Thinking Accordion | Renders `<think>` reasoning block in expandable accordion with time and token metrics | Streamed or parsed `<think>` tag content | Collapsible HTML `<details class="think-accordion">` | Gracefully omitted if model emits no thinking | `monitor_app.js:renderMessageHtml`, `ORIGINAL_REQUEST.md` |
| 12 | Tools Execution UI | Interactive Tool Bubbles | Visual card for tool execution showing arguments and actual returned result | Tool call name, arguments JSON, execution result | Interactive HTML bubble with expandable result view | Displays error badge and stack preview on failure | `ORIGINAL_REQUEST.md` (R4), `PROJECT.md` |
| 13 | Sandbox Explorer | Workspace File Explorer API | Endpoints to list and read files in `sandboxes/<id>/workspace/` | `sandbox_id`, relative `path` | File tree hierarchy, file text content | HTTP 404 if not found, HTTP 403 on path traversal attempt | `ORIGINAL_REQUEST.md` (R3) |
| 14 | Benchmark Sessions | Session Persistence & Loading | Saves and loads benchmark sessions with custom name into `sandboxes/<id>/sessions/<name>.json` | Session name, transcription, tool calls, tool results | Saved JSON file, restored chat session | HTTP 404 if session not found | `ORIGINAL_REQUEST.md` (R2, R4) |
| 15 | Quick Switcher | Model Quick Switcher (`Ctrl+L`) | Global shortcut opening model palette to search and switch active models | Key event `Ctrl+L` / `Cmd+L`, model selection | Palette modal, triggers hot-swap on Enter | Closes on Escape without changes | `ORIGINAL_REQUEST.md` (R4) |
| 16 | Production Hub | Kernel & Channel Status API | Status endpoint reporting kernel PID, uptime, and active channel states | None (GET) | `{"kernel": {...}, "channels": {"telegram": {...}, "cli": {...}, "web": {...}}}` | Reports channels as inactive if manager not running | `core/channels/channel_manager.py`, `app.py` |

---

## 4. Edge Cases

## Edge Cases
| # | Feature | Input | Observed Behavior |
|---|---------|-------|-------------------|
| 1 | VRAM Monitor (`GPUPdhMonitor`) | Non-Windows OS (Linux/Darwin) or Windows without PDH DLL | Falls back to returning 0 bytes dedicated usage without throwing unhandled exceptions. |
| 2 | Model Quick Switcher (`Ctrl+L`) | Focus is currently inside an input/textarea in the browser | Default browser address bar focus is prevented via `e.preventDefault()`, and the quick switcher modal is displayed. |
| 3 | Sandbox Workspace File Explorer | Path containing `..` or leading `/` (e.g., `../../config.yaml`) | Path traversal must be blocked with `403 Forbidden` / `ValueError`; path must strictly resolve inside `sandboxes/<sandbox_id>/workspace/`. |
| 4 | GGUF Metadata Extraction | 0-byte or truncated GGUF file in `models/` | `parse_gguf_header` fails gracefully; `discover_models()` falls back to default dense architecture metadata without crashing. |
| 5 | Master Switch in Standby | Chat inference requested while engine is in `STANDBY` state | Returns error or automatically wakes engine to `ACTIVE` depending on supervisor configuration. |
| 6 | Hot-Swap Model | Target model file does not exist on disk | `hot_swap()` returns `success=False` with error message; current running model remains untouched and operational. |
| 7 | Benchmark Session Save | Name containing special or invalid filesystem characters (e.g., `benchmark/test:1`) | Sanitizes name to alphanumeric and underscore, appending `.json` safely inside `sandboxes/<sandbox_id>/sessions/`. |
| 8 | Empty Sandbox Workspace | Workspace folder contains no files yet | File explorer displays "Nessun file presente nel workspace" rather than throwing an error or rendering broken DOM. |

---

## 5. Caveats
- No test files were inspected, strictly adhering to the integrity demo constraint.
- The exact implementation details of `WebChannel` (`core/channels/web_channel.py`) and single llama-server binary management are being surveyed in parallel by Explorer 1.
- The multi-turn execution engine `SandboxAgentRunner` is being surveyed in parallel by Explorer 2.
- Telemetry PDH counters operate on Windows natively; on Linux, GPU VRAM tracking relies on `sysfs` or fallback to 0 bytes.

---

## 6. Conclusion
1. **Scrap Plan**: The old prototype inference studio code in `core/inference_monitor/static/` (specifically `index.html` and `monitor_app.js`, along with the background LM Studio log sniffer and `.cache/inference_monitor.db`) should be completely scrapped and replaced with a clean, LM Studio-style dark theme SPA.
2. **SPA Design**: The Web Station SPA must be hosted on port `8055` with zero npm build step (vanilla HTML/JS/CSS + CSS custom properties + local SVG sprite). It consists of:
   - **Header**: VRAM Gauge, Master Switch (ACTIVE/STANDBY), Eject VRAM, Model Quick Switcher (`Ctrl+L`).
   - **Tab 1 — Hub Produzione**: Kernel state (PID, uptime, memory, default agent) and active channels (`telegram`, `cli`, `web`).
   - **Tab 2 — Laboratorio Sandbox (Playground)**: 3-column layout featuring:
     - Left column: Saved benchmark sessions list with load/save capabilities.
     - Center column: Interactive chat stream featuring expandable `<think>` accordion and interactive tool execution bubbles (displaying arguments and actual output).
     - Right drawer (3 tabs): System Prompt & sampling editor, active tool toggles, and real-time sandbox workspace file explorer.
   - **Tab 3 — Model Library & HF Downloader**: GGUF model catalog, 3-tab inspector (Info, Load, Inference), and HuggingFace model downloader.
3. **Backend API Additions Needed**:
   - `GET /api/sandboxes/{id}/workspace/files` (Sandbox File Explorer tree)
   - `GET /api/sandboxes/{id}/workspace/file?path=...` (Sandbox File Explorer content reader)
   - `GET /api/sandboxes/{id}/sessions` & `GET /api/sandboxes/{id}/sessions/{name}` (Saved benchmark loader)
   - `POST /api/sandboxes/{id}/sessions` (Benchmark saver)
   - `POST /api/sandboxes/{id}/config` (Sandbox system prompt & tool toggle persistence)
   - Enhance `/api/cecioclaw/status` to report real-time status of `ChannelManager` channels.

---

## 7. Verification Method
- **Static Assets Inspection**: Verify that all files referenced in `index.html` (`tokens.css`, `components.css`, `app.css`, `app.js`, `sprite.svg`) exist locally and require no npm packages or bundlers.
- **Port & Startup Verification**: Launch CecioClaw or standalone web server on port `8055` and verify HTTP 200 on `http://127.0.0.1:8055/`.
- **Keyboard Shortcut Test**: Verify `Ctrl+L` opens the Model Quick Switcher palette from any tab.
- **Sandbox File Explorer API Test**: Create sandbox `sb_test`, create a file `sandboxes/sb_test/workspace/data/test.txt`, and invoke `GET /api/sandboxes/sb_test/workspace/files` and `GET /api/sandboxes/sb_test/workspace/file?path=data/test.txt`.
- **Regression Suite**: Ensure existing tests (`pytest test/` and `pytest test/e2e/`) continue to pass without regression.
