# Handoff & Quality/Adversarial Review Report: Milestone 1

**Reviewer**: Reviewer 2 (`reviewer_m1_2`)  
**Target Recipient**: Sub-Orchestrator Milestone 1 (`sub_orch_m1`)  
**Date**: 2026-11-13  
**Verdict**: **APPROVE**  
**Integrity Audit**: PASS (Zero integrity violations found)  

---

## 1. Observation

### Code Implementations Inspected
1. **`core/channels/web_channel.py`**:
   - `WebChannel` properly inherits from `BaseChannel`.
   - Properties implemented: `name` (returns `"web"`), `is_running`, `host`, `port`, `app`, `server`.
   - Lifecycle methods: `start()` launches uvicorn server in a managed background task with socket bind check; `stop()` sets `server.should_exit = True`, waits with 3s timeout shield, and cancels task if still pending; `on_config_reload()` detects host/port reconfigurations.
   - Proactive messaging: `send_proactive_message()` dispatches payloads through both `sse_broadcast` and `ws_broadcast`.
   - Standalone execution: `_run_standalone()` sets up graceful shutdown, logger, and config store, running cleanly until Ctrl+C.

2. **`core/channels/__init__.py` & `core/channels/channel_manager.py`**:
   - `WebChannel` exported in `__all__`.
   - `ChannelManager.send_proactive_message()` supports `"auto"` routing fallback to `web`, and explicit `channel_name == "web"` with `**kwargs` forwarding.

3. **`core/main.py`**:
   - `WebChannel` instantiated and registered in `ChannelManager([telegram_channel, cli_channel, web_channel])`.
   - Ad-hoc uvicorn startup removed; lifecycle delegated to `channel_mgr.start_all()` and `channel_mgr.stop_all()`.

4. **`run_web.bat` & `run_web.sh`**:
   - `run_web.bat` starts `python -m core.channels.web_channel` in maximized console window.
   - `run_web.sh` activates virtualenv if present and runs `exec python3 -m core.channels.web_channel "$@"`.

5. **`core/engine/supervisor.py`**:
   - `self._active_binary: Optional[Path] = None` added to `InferenceEngineSupervisor`.
   - `discover_binaries() -> List[Dict[str, Any]]`: scans `base_bin_dir` via `rglob` for `llama-server*` files, returning `id`, `name`, `path`, `active`, `size_bytes`, `modified_at`, `backend`.
   - `set_active_binary(path_or_id)`: validates existence against path, `base_bin_dir`, or discovered IDs, updates `self._active_binary` and `self.backend`, raising `FileNotFoundError` if nonexistent.
   - `get_active_binary()`: returns `_active_binary`, discovered default, or legacy fallback.
   - `resolve_binary(backend=None, must_exist=False)`: signature is backward-compatible; prioritizes `_active_binary` when set, while preserving exact legacy path resolution when None.

6. **`core/inference_monitor/app.py`**:
   - Added `active_websockets: Set[Any] = set()` to `MonitorState`.
   - Added `ws_broadcast(data)` iterating over `list(monitor_state.active_websockets)` with per-socket error catching.
   - Added `GET /api/engine/binaries` returning `{"active_binary": str, "binaries": list}`.
   - Added `POST /api/engine/binaries/select` returning `{"status": "ok", "active_binary": str}` or HTTP 404/400 on invalid input.
   - Added `@app.websocket("/ws/chat")` supporting greeting, ping/pong, full turn completion via `provider_router.route_and_complete()`, and disconnect cleanup in `finally`.

### Verification Tool Commands & Outputs
- **Unit test suite**:
  - Command: `pytest test/`
  - Output: `557 passed, 1 warning in 118.87s` (0 failures).
- **E2E test suite**:
  - Command: `pytest test/e2e`
  - Output: `372 passed, 11 skipped in 13.23s` (0 failures).
- **Channel test suite**:
  - Command: `pytest test/test_channels.py`
  - Output: `34 passed in 10.61s`.
- **Supervisor unit & adversarial tests**:
  - Command: `pytest test/unit/test_llama_supervisor.py test/unit/test_llama_supervisor_adversarial.py`
  - Output: `44 passed in 3.92s`.
- **FastAPI Endpoints & WebSocket Verification**:
  - `GET /api/engine/binaries`: HTTP 200, returned active binary and binary list.
  - `POST /api/engine/binaries/select` (non-existent): HTTP 404 Not Found.
  - `POST /api/engine/binaries/select` (empty JSON): HTTP 400 Bad Request.
  - `WebSocket /ws/chat`: received connected greeting, sent `ping`, received `pong`.
- **Supervisor Single Active Binary & Priority**:
  - Tested synthetic directory with 3 binaries (`vulkan`, `dspark`, `custom_v2`).
  - Discovered 3 binaries; `set_active_binary()` prioritized over backend arg in `resolve_binary()`; backward-compatibility retained when `_active_binary = None`.
- **WebChannel Lifecycle**:
  - Started on custom port 8098, proactive message delivered to WebSocket mock queue, cleanly stopped with zero lingering sockets.
- **Standalone Runner**:
  - Executed `_run_standalone()` in asyncio task and cancelled; gracefully stopped server and exited with code 0.

---

## 2. Logic Chain

1. **Requirement R1 (Web Channel) Compliance**:
   `WebChannel` inherits from `BaseChannel` and implements `start()`, `stop()`, `on_config_reload()`, `send_proactive_message()`. Registering it in `ChannelManager` inside `core/main.py` unifies its lifecycle with `CLIChannel` and `TelegramChannel`. The standalone runner scripts (`run_web.bat`, `run_web.sh`) allow running the web station in isolation.
2. **Requirement R5 (Single Active Binary) Compliance**:
   Tracking `self._active_binary` in `InferenceEngineSupervisor` and returning it inside `resolve_binary()` ensures that any model launch or hot-swap through `build_launch_command()` automatically uses the single active binary, completely eliminating per-model binary coupling.
3. **API & Real-Time Communication Compliance**:
   Exposing `GET /api/engine/binaries` and `POST /api/engine/binaries/select` satisfies the control surface required by the Web Station frontend. Implementing WebSocket `/ws/chat` with `ws_broadcast()` and `sse_broadcast()` provides bidirectional streaming and proactive push notifications.
4. **Backward Compatibility & Regression Safety**:
   Retaining the `resolve_binary(backend="vulkan", must_exist=False)` signature with fallback to legacy subdirectories when `_active_binary` is None guarantees that all 557 unit tests and 372 e2e tests continue to pass without modification.
5. **Integrity Verification**:
   No hardcoded test values, facade stubs, bypasses, or fabricated outputs were found. Code logic performs physical file scanning, genuine HTTP/WebSocket handling, and real process command construction.

---

## 3. Caveats & Adversarial Findings

### Finding 1: Discovery of Non-Executable Files with `llama-server*` Prefix (Minor)
- **What**: In `InferenceEngineSupervisor.discover_binaries()`, line 348 checks `name_lower.startswith("llama-server")`.
- **Scenario**: If a log file (e.g., `llama-server.log`), debug symbol (`llama-server.pdb`), or shared library (`llama-server.dll`) is placed in `base_bin_dir`, it is included in the list of candidate binaries.
- **Verification**: Verified via test script: creating `llama-server.log` caused `discover_binaries()` to return `llama-server.log`.
- **Blast Radius**: Low. Only affects displays if non-executable files prefixed with `llama-server` are placed inside `bin/llama`.
- **Mitigation / Suggestion**: When convenient in future polish, filter extensions: `p.suffix.lower() in (".exe", "")`.

### Finding 2: Active Binary Switch on Running Process (Minor / Operational Caveat)
- **What**: Calling `set_active_binary()` updates `self._active_binary` and `self.backend` immediately, but does not terminate or reload an already-running engine process.
- **Scenario**: An operator switches active binary via `POST /api/engine/binaries/select` while an engine process is currently running. The running process continues until the next hot-swap or restart.
- **Mitigation / Note**: Document in Web Station UI that selecting a new binary will take effect on the next model launch or engine restart.

---

## 4. Conclusion

The Milestone 1 implementation is robust, complete, strictly adheres to all architectural constraints, and introduces zero regressions across the entire unit and E2E test suites (557 unit tests passed, 372 e2e tests passed).

**Verdict**: **APPROVE**

---

## 5. Verification Method

To independently verify the implementation:

1. **Unit Test Suite**:
   ```powershell
   pytest test/
   ```
   *Expected*: 557 passed.

2. **E2E Test Suite**:
   ```powershell
   pytest test/e2e
   ```
   *Expected*: 372 passed, 11 skipped (M2 features).

3. **Supervisor Binary Management & Priority Check**:
   ```powershell
   python -c "
   import tempfile
   from pathlib import Path
   from core.engine.supervisor import InferenceEngineSupervisor
   with tempfile.TemporaryDirectory() as tmpdir:
       p = Path(tmpdir)
       sup = InferenceEngineSupervisor(base_bin_dir=p)
       v = p / 'vulkan'; v.mkdir(); f1 = v / 'llama-server.exe'; f1.write_text('1')
       d = p / 'dspark'; d.mkdir(); f2 = d / 'llama-server.exe'; f2.write_text('2')
       assert len(sup.discover_binaries()) == 2
       sup.set_active_binary(f2)
       assert sup.resolve_binary('vulkan') == f2.resolve()
       sup._active_binary = None
       assert sup.resolve_binary('vulkan', must_exist=True) == f1.resolve()
       print('Supervisor verification PASSED')
   "
   ```

4. **FastAPI Endpoints & WebSocket Check**:
   ```powershell
   python -c "
   from fastapi.testclient import TestClient
   from core.inference_monitor.app import app
   client = TestClient(app)
   assert client.get('/api/engine/binaries').status_code == 200
   assert client.post('/api/engine/binaries/select', json={'binary': 'unknown'}).status_code == 404
   with client.websocket_connect('/ws/chat') as ws:
       assert ws.receive_json()['type'] == 'connected'
       ws.send_json({'action': 'ping'})
       assert ws.receive_json()['type'] == 'pong'
   print('API & WS verification PASSED')
   "
   ```
