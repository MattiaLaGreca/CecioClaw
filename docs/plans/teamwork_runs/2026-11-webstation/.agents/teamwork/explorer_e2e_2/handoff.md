# HANDOFF REPORT — Explorer E2E 2: Remediation Strategy for Tier 2 and Tier 3

**Date**: 2026-11-13  
**Agent**: `explorer_e2e_2` (`teamwork_explorer`)  
**Parent Conversation**: `4bef6119-a12d-4b62-9c93-b5027de88bf7`  
**Working Directory**: `c:\Users\matti\Desktop\CecioClaw`  
**State Folder**: `c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\explorer_e2e_2\`  
**Scope**: Tier 3 genuine cross-feature interaction testing (without conditional bypassing) & Tier 2 boundary security hardening  

---

## 1. Observation

### 1.1 Empirical Audit of Vacuous Passes in Tier 3 (`test/e2e/test_web_station_tier3.py`)
Direct code inspection and test execution confirm that 3 out of 6 tests in `test_web_station_tier3.py` wrap their core assertions inside conditional `if status_code == 200:` blocks without any `else`, `assert status_code == 200`, or `pytest.skip()`:

1. **`test_interaction_runner_to_filesystem_to_file_explorer_pipeline` (Lines 49–61)**:
   ```python
   files_resp = client.get(f"/api/sandboxes/{sb_id}/workspace/files")
   if files_resp.status_code == 200:
       files_data = files_resp.json()
       paths = [f["path"] for f in files_data.get("files", [])]
       assert any("transactions.csv" in p for p in paths)

   file_resp = client.get(f"/api/sandboxes/{sb_id}/workspace/file?path=data/Contabilità/transactions.csv")
   if file_resp.status_code == 200:
       content_data = file_resp.json()
       assert "120.50" in content_data.get("content", "")
   ```
2. **`test_interaction_benchmark_session_persistence_and_retrieval` (Lines 114–128)**:
   ```python
   list_resp = client.get(f"/api/sandboxes/{sb_id}/sessions")
   if list_resp.status_code == 200:
       sessions_list = list_resp.json().get("sessions", [])
       assert any(s.get("name") == benchmark_name for s in sessions_list)

   detail_resp = client.get(f"/api/sandboxes/{sb_id}/sessions/{benchmark_name}")
   if detail_resp.status_code == 200:
       parsed = detail_resp.json()
       assert parsed["benchmark_name"] == benchmark_name
   ```
3. **`test_interaction_sandbox_configuration_update_reflected_in_metadata` (Lines 255–268)**:
   ```python
   resp = client.post(f"/api/sandboxes/{sb_id}/config", json=update_payload)
   if resp.status_code == 200:
       reloaded = mgr.get_sandbox(sb_id)
       assert reloaded is not None
       assert reloaded.meta.system_prompt == "Prompt aggiornato per test interattivo."
   ```

**Verifiable Evidence on Live System**:
Querying these endpoints on `core.inference_monitor.app` returns HTTP 404:
```powershell
python -c "from fastapi.testclient import TestClient; from core.inference_monitor.app import app; c = TestClient(app); print(c.get('/api/sandboxes/sb_test/workspace/files').status_code, c.get('/api/sandboxes/sb_test/sessions').status_code, c.post('/api/sandboxes/sb_test/config', json={}).status_code)"
# Output: 404 404 404
```
Because the routes are unmounted (planned for M2), all `if status_code == 200:` blocks evaluate to `False`. The tests execute **0 assertions** and pytest marks them as **PASSED** (False Green / Facade pass). Real crashes (500) or contract violations are completely masked.

---

### 1.2 Empirical Audit of False 404 Passes in Tier 2 (`test/e2e/test_web_station_tier2.py`)
In `test/e2e/test_web_station_tier2.py`, three boundary tests claim to verify nonexistent file/sandbox handling by asserting `response.status_code == 404`:
1. **Line 333 (`test_file_explorer_reader_nonexistent_file_returns_404`)**:
   ```python
   response = client.get(f"/api/sandboxes/{sb_id}/workspace/file?path=ghost_file.txt")
   if response.status_code == 404 and "detail" not in response.json():
       pytest.skip("File explorer endpoints planned for M2")
   assert response.status_code == 404
   ```
   *Observed Bug*: FastAPI's framework 404 response body is `{"detail": "Not Found"}`. Because `"detail"` IS present, `"detail" not in response.json()` evaluates to `False`. The test does NOT skip, asserts `404 == 404`, and passes against the unmounted router path rather than verifying nonexistent file logic in the workspace.
2. **Line 348 (`test_file_explorer_tree_nonexistent_sandbox_returns_404`)**:
   ```python
   response = client.get("/api/sandboxes/sb_ghost_12345/workspace/files")
   assert response.status_code == 404
   ```
   *Observed Bug*: Has zero skip guards. Unconditionally asserts `404 == 404` on missing route.
3. **Line 393 (`test_sandbox_session_detail_nonexistent_benchmark_returns_404`)**:
   ```python
   response = client.get(f"/api/sandboxes/{sb_id}/sessions/bench_nonexistent")
   assert response.status_code == 404
   ```
   *Observed Bug*: Has zero skip guards. Unconditionally asserts `404 == 404` on missing route.

---

### 1.3 Boundary Vulnerabilities in `SecurityGuard` and `SecurityService`
Direct testing of `SecurityGuard.assert_sandbox_safe` and `SecurityService.resolve_and_authorize` reveals:
1. **Windows Backslashes and UNC Paths**:
   - `..\\outside.txt`, `..\\..\\config.yaml`, `data\\..\\..\\outside.txt` are successfully rejected with `SecurityAccessDeniedError` by `SecurityGuard`, and return `PathAuthResult(is_authorized=False, error_type="SandboxEscapeDenied")` in `SecurityService`.
   - UNC paths (`\\\\localhost\\c$\\secret.txt`, `\\\\127.0.0.1\\c$\\secret.txt`) are also rejected with `SecurityAccessDeniedError`.
   - However, **Tier 2 currently contains zero test cases covering Windows backslashes or UNC paths**, creating an untested blind spot.
2. **Null-Byte Injection (`\x00`)**:
   - Running:
     ```python
     SecurityGuard.assert_sandbox_safe("data/\x00evil.txt", ctx)
     ```
     crashes with:
     ```
     CRASHED WITH: <class 'ValueError'> stat: embedded null character in path
     ```
   - In `core/security/security_service.py` (lines 172–195), `resolve_and_authorize` only catches `SecurityAccessDeniedError`. When a null byte is injected, `ValueError` escapes unhandled, which would crash FastAPI endpoints with HTTP 500 instead of returning `403 Forbidden` / `PathAuthResult(is_authorized=False)`.

---

### 1.4 Live Mounted Components Inventory for M1
A forensic survey of `core/inference_monitor/app.py` confirms that the following production endpoints are **currently mounted, operational, and live**:
- **Sandbox Management**:
  - `POST /api/sandboxes/create` (creates sandbox, writes metadata, sets up execution context)
  - `GET /api/sandboxes` (lists active sandboxes)
  - `GET /api/sandboxes/{sandbox_id}` (retrieves sandbox metadata and profile)
  - `DELETE /api/sandboxes/{sandbox_id}` (deletes sandbox and removes directory)
- **Engine Supervisor & Master Switch**:
  - `GET /api/engine/status` (status, active binary, engine state, VRAM)
  - `POST /api/engine/master_switch` (toggles ACTIVE / STANDBY state)
  - `GET /api/engine/binaries` (discovers compiled llama-server binaries)
  - `POST /api/engine/binaries/select` (hot-swaps global active binary)
- **Channels & Broadcast**:
  - `WebChannel` (`start()`, `stop()`, `on_config_reload()`, `send_proactive_message()`)
  - `ChannelManager` (`start_all()`, `stop_all()`, `on_config_reload()`, `send_proactive_message()`)
  - `sse_broadcast` and `ws_broadcast` helper integration
- **Real Financial Sandbox Execution**:
  - `FinanzaTool` (`execute(params, execution_context=ctx)`) with strict Default-Deny isolation

---

## 2. Logic Chain

1. **Premise 1 (Integrity Forensics & Strict Oracles)**:
   E2E tests must verify real system behaviors. Conditional blocks that wrap assertions inside `if status_code == 200:` without an `else` branch evaluate to `False` on unmounted routes, resulting in tests that execute 0 assertions yet pass. This violates Rule 1 & Rule 4.
2. **Premise 2 (Independence from Unmounted M2 Routes)**:
   Routes `/api/sandboxes/{id}/workspace/files`, `/file`, `/sessions`, and `/config` are planned for M2. Tests for Tier 3 cannot depend on these routes to meet the requirement of `>= 6 genuine passing interaction tests`.
3. **Premise 3 (Live M1 Multi-Component Interactions)**:
   By composing interactions among the already-mounted M1 components (`WebChannel`, `ChannelManager`, `InferenceEngineSupervisor`, `SandboxManager`, `SecurityGuard`, `SecurityService`, `FinanzaTool`, and the mounted `/api/sandboxes/*` and `/api/engine/*` REST endpoints), we can construct a suite of 6+ genuine multi-component pipelines that make strict assertions without any conditional bypasses.
4. **Premise 4 (Boundary Security Hardening in Tier 2)**:
   - For unmounted routes, tests must skip explicitly via `pytest.skip()` rather than asserting 404 on missing FastAPI routes.
   - For path traversal, Tier 2 must explicitly test Windows backslashes, UNC paths, and null-byte injection against both `SecurityGuard` and `SecurityService`.
   - In production code, `SecurityGuard` and `SecurityService` must catch or sanitize null characters (`\x00`) to prevent unhandled `ValueError` crashes.

---

## 3. Caveats

1. **Read-Only Explorer Scope**: In accordance with role constraints, no production files or test files were directly modified by this agent. The complete implementation code and patches below are provided for the Test Writer and implementers.
2. **M2 Forward-Compatibility**: The planned M2 endpoints (file explorer, session persistence) should be retained in the test suite as explicit, cleanly-skipped tests (`pytest.skip("Planned for M2")`) so they automatically activate once M2 is implemented.

---

## 4. Conclusion & Concrete Remediation Plan

### 4.1 Tier 3: Complete Redesign of Cross-Feature Interaction Suite
The following 6 genuine multi-component pipeline tests replace all conditional assertion bypasses. Every test executes a real pipeline and enforces strict, non-bypassed assertions:

#### Pipeline 1: REST API Sandbox Lifecycle, Context Derivation & SecurityGuard Boundary
- **Components**: FastAPI Web Station (`app`), `SandboxManager`, `ToolExecutionContext`, `SecurityGuard`.
- **Pipeline**:
  1. `POST /api/sandboxes/create` creates sandbox with custom prompt, parameters, and tools (`["finanza"]`). Asserts HTTP 200, status "ok", and payload fidelity.
  2. `GET /api/sandboxes` confirms presence in active sandboxes list. Asserts HTTP 200.
  3. `GET /api/sandboxes/{id}` retrieves metadata. Asserts HTTP 200.
  4. Obtains `ToolExecutionContext` from `SandboxManager.get_sandbox(sb_id).get_execution_context()`.
  5. Validates `SecurityGuard.assert_sandbox_safe` allows relative workspace path (`data/report.json`).
  6. Validates `SecurityGuard.assert_sandbox_safe` strictly raises `SecurityAccessDeniedError` on parent escape attempt (`../../main_workspace/secrets.env`).
  7. `DELETE /api/sandboxes/{id}` deletes sandbox. Asserts HTTP 200 and physical disk removal.
  8. `GET /api/sandboxes/{id}` returns HTTP 404.

#### Pipeline 2: Web Station Master Switch, STANDBY Mode & Supervisor Execution Blocking
- **Components**: FastAPI Web Station (`app`), `InferenceEngineSupervisor`, `EngineState`, REST client.
- **Pipeline**:
  1. `GET /api/engine/status` inspects initial engine status.
  2. `POST /api/engine/master_switch` with `{"state": "STANDBY"}` sets engine to STANDBY. Asserts HTTP 200.
  3. Asserts `engine_supervisor.state == EngineState.STANDBY`.
  4. Asserts calling `engine_supervisor.ensure_running("models/test.gguf")` strictly raises `RuntimeError` matching `"STANDBY mode"`.
  5. Asserts calling `engine_supervisor.hot_swap("models/test.gguf")` strictly raises `RuntimeError` matching `"STANDBY mode"`.
  6. `POST /api/engine/master_switch` with `{"state": "ACTIVE"}` restores engine. Asserts HTTP 200.
  7. Asserts `engine_supervisor.state == EngineState.ACTIVE`.

#### Pipeline 3: Global Binary Discovery, REST API Dynamic Selection & Multi-Model CLI Generation
- **Components**: FastAPI Web Station (`app`), `InferenceEngineSupervisor`, local filesystem binaries, command line generator.
- **Pipeline**:
  1. Sets up multi-binary directory (`vulkan`, `cuda-v12`, `cpu-avx2`) in `tmp_path`.
  2. Directs supervisor to the directory and patches `core.inference_monitor.app.engine_supervisor`.
  3. `GET /api/engine/binaries` confirms discovery of all 3 binaries. Asserts HTTP 200.
  4. `POST /api/engine/binaries/select` dynamically selects `cuda-v12`. Asserts HTTP 200 and active binary update.
  5. Asserts `supervisor.get_active_binary()` resolves to `cuda-v12`.
  6. Generates launch command for standard GGUF model: asserts executable is `cuda-v12`.
  7. Generates launch command for MoE model: asserts executable is `cuda-v12` (verifying R5 single active binary without per-model dispatch).
  8. `POST /api/engine/binaries/select` with nonexistent path strictly returns HTTP 404.

#### Pipeline 4: ChannelManager Multi-Channel Lifecycle, Dynamic Reload & Proactive Broadcast
- **Components**: `ChannelManager`, `WebChannel`, `BaseChannel`, `sse_broadcast`, `ws_broadcast`.
- **Pipeline**:
  1. Registers `WebChannel` and secondary channel in `ChannelManager`.
  2. `await manager.start_all()` starts both channels concurrently. Asserts `is_running is True`.
  3. Dynamic reload: `await manager.on_config_reload()` propagates configuration across all channels.
  4. Patches SSE and WebSocket broadcast hooks.
  5. Calls `await manager.send_proactive_message("web", "RiccBot", "Interaction Broadcast", severity="info")`.
  6. Asserts returns `True` and verifies both SSE and WebSocket broadcast hooks were called with exact payload.
  7. `await manager.stop_all()` performs synchronized shutdown. Asserts `is_running is False`.

#### Pipeline 5: Concurrent Air-Gapped Sandboxes Mutual Isolation & SecurityService Enforcement
- **Components**: `SandboxManager`, `SecurityService`, `ToolExecutionContext`, disk isolation.
- **Pipeline**:
  1. Creates two distinct sandboxes (`sb_alpha`, `sb_beta`) via `SandboxManager`.
  2. Obtains execution contexts (`ctx_alpha`, `ctx_beta`).
  3. Writes sensitive file `alpha_ledger.csv` in alpha workspace and `beta_records.csv` in beta workspace.
  4. Authorizes alpha reading alpha: asserts `is_authorized is True`.
  5. Authorizes alpha reading beta's path: asserts `is_authorized is False` and `error_type == "SandboxEscapeDenied"`.
  6. Authorizes beta reading alpha's path: asserts `is_authorized is False` and `error_type == "SandboxEscapeDenied"`.
  7. Authorizes write to immutable `instructions.md`: asserts `is_authorized is False` and `error_type == "ImmutableSystemPrompt"`.
  8. Verifies zero cross-contamination and zero files in root or `main_workspace`.
  9. Deletes both sandboxes and verifies complete directory removal.

#### Pipeline 6: Real Sandbox Tool Execution & Zero Production Pollution Immutability
- **Components**: `SandboxManager`, `FinanzaTool`, `ToolExecutionContext`, filesystem SHA-256 validation.
- **Pipeline**:
  1. Creates sandbox `sb_t3_finanza`.
  2. Computes baseline SHA-256 hash map of all files in `ROOT / "main_workspace"` and `ROOT / "agents"`.
  3. Executes `FinanzaTool.execute({"action": "uscita", "amount": 120.50, "category": "cancelleria", "date": "2026-11-13", "description": "Materiale ufficio"}, execution_context=ctx)`.
  4. Asserts operation succeeds (`res.success is True`).
  5. Verifies physical CSV created in sandbox workspace (`transactions.csv`), asserting contents include `"120.5"`, `"cancelleria"`, `"Materiale ufficio"`.
  6. Recomputes SHA-256 hash maps of production trees: asserts `pre_hashes == post_hashes` (strict byte immutability).
  7. Asserts `(ROOT / "transactions.csv").exists() is False` and `set(os.listdir(ROOT)) == pre_root_files`.
  8. Deletes sandbox and asserts directory eradication.

---

### 4.2 Tier 2: Boundary Hardening & Skipping Strategy

#### 1. Additions to `test/e2e/test_web_station_tier2.py`
Add the following 6 test functions to Group 2:
```python
def test_security_guard_assert_sandbox_safe_windows_backslash_traversal(tmp_path):
    """Verify assert_sandbox_safe rejects Windows backslash path traversal sequences."""
    ws = tmp_path / "workspace"
    ws.mkdir()
    ctx = ToolExecutionContext(is_sandbox=True, workspace_dir=ws, sandbox_id="sb_t2")

    for evil in ("..\\outside.txt", "..\\..\\config.yaml", "data\\..\\..\\outside.txt"):
        with pytest.raises(SecurityAccessDeniedError, match="outside sandbox workspace"):
            SecurityGuard.assert_sandbox_safe(evil, ctx)


def test_security_guard_assert_sandbox_safe_windows_unc_path_rejected(tmp_path):
    """Verify assert_sandbox_safe rejects Windows UNC network paths."""
    ws = tmp_path / "workspace"
    ws.mkdir()
    ctx = ToolExecutionContext(is_sandbox=True, workspace_dir=ws, sandbox_id="sb_t2")

    for unc in ("\\\\localhost\\c$\\secret.txt", "\\\\127.0.0.1\\c$\\secret.txt", "\\\\?\\C:\\outside.txt"):
        with pytest.raises(SecurityAccessDeniedError, match="outside sandbox workspace"):
            SecurityGuard.assert_sandbox_safe(unc, ctx)


def test_security_guard_assert_sandbox_safe_null_byte_rejected(tmp_path):
    """Verify assert_sandbox_safe rejects paths containing embedded null bytes."""
    ws = tmp_path / "workspace"
    ws.mkdir()
    ctx = ToolExecutionContext(is_sandbox=True, workspace_dir=ws, sandbox_id="sb_t2")

    for evil in ("data/\x00evil.txt", "test\x00.csv"):
        with pytest.raises((SecurityAccessDeniedError, ValueError)):
            SecurityGuard.assert_sandbox_safe(evil, ctx)


def test_security_service_windows_backslash_traversal_denied(tmp_path):
    """Verify SecurityService denies Windows backslash traversal with SandboxEscapeDenied."""
    ws = tmp_path / "workspace"
    ws.mkdir()
    ctx = ToolExecutionContext(is_sandbox=True, workspace_dir=ws, sandbox_id="sb_t2")

    for evil in ("..\\outside.txt", "..\\..\\config.yaml", "data\\..\\..\\outside.txt"):
        auth_res = SecurityService.resolve_and_authorize(evil, "sb_t2", "write", execution_context=ctx)
        assert auth_res.is_authorized is False
        assert auth_res.error_type == "SandboxEscapeDenied"


def test_security_service_windows_unc_path_denied(tmp_path):
    """Verify SecurityService denies UNC network paths with SandboxEscapeDenied."""
    ws = tmp_path / "workspace"
    ws.mkdir()
    ctx = ToolExecutionContext(is_sandbox=True, workspace_dir=ws, sandbox_id="sb_t2")

    for unc in ("\\\\localhost\\c$\\secret.txt", "\\\\127.0.0.1\\c$\\secret.txt"):
        auth_res = SecurityService.resolve_and_authorize(unc, "sb_t2", "read", execution_context=ctx)
        assert auth_res.is_authorized is False
        assert auth_res.error_type == "SandboxEscapeDenied"


def test_security_service_null_byte_path_denied(tmp_path):
    """Verify SecurityService safely denies null-byte paths without unhandled crashes."""
    ws = tmp_path / "workspace"
    ws.mkdir()
    ctx = ToolExecutionContext(is_sandbox=True, workspace_dir=ws, sandbox_id="sb_t2")

    auth_res = SecurityService.resolve_and_authorize("data/\x00evil.txt", "sb_t2", "read", execution_context=ctx)
    assert auth_res.is_authorized is False
    assert auth_res.error_type in ("InvalidPath", "SandboxEscapeDenied")
```

#### 2. Fix Skip Logic for Unmounted Endpoints in Tier 2
In `test/e2e/test_web_station_tier2.py`:
- **Line 333 (`test_file_explorer_reader_nonexistent_file_returns_404`)**:
  ```python
  # BEFORE:
  if response.status_code == 404 and "detail" not in response.json():
      pytest.skip("File explorer endpoints planned for M2")

  # AFTER:
  if response.status_code == 404 and ("Not Found" in response.text or response.json().get("detail") == "Not Found"):
      pytest.skip("File explorer endpoints planned for M2")
  ```
- **Line 348 (`test_file_explorer_tree_nonexistent_sandbox_returns_404`)**:
  ```python
  # BEFORE:
  response = client.get("/api/sandboxes/sb_ghost_12345/workspace/files")
  assert response.status_code == 404

  # AFTER:
  response = client.get("/api/sandboxes/sb_ghost_12345/workspace/files")
  if response.status_code == 404 and ("Not Found" in response.text or response.json().get("detail") == "Not Found"):
      pytest.skip("File explorer endpoints planned for M2")
  assert response.status_code == 404
  ```
- **Line 393 (`test_sandbox_session_detail_nonexistent_benchmark_returns_404`)**:
  ```python
  # BEFORE:
  response = client.get(f"/api/sandboxes/{sb_id}/sessions/bench_nonexistent")
  assert response.status_code == 404

  # AFTER:
  response = client.get(f"/api/sandboxes/{sb_id}/sessions/bench_nonexistent")
  if response.status_code == 404 and ("Not Found" in response.text or response.json().get("detail") == "Not Found"):
      pytest.skip("Sessions endpoint planned for M2")
  assert response.status_code == 404
  ```

---

### 4.3 Proposed Production Hardening Patches

#### Patch A: `core/common/path_resolver.py` (Null-Byte Defense in `SecurityGuard`)
In `core/common/path_resolver.py:352`:
```python
<<<<
        if not getattr(ctx, "workspace_dir", None):
            raise SecurityAccessDeniedError("Access denied: Sandbox context missing workspace_dir")

        ws_resolved = Path(ctx.workspace_dir).resolve()
        if target_path is None or str(target_path).strip() in ("", ".", "./", ".\\"):
            return ws_resolved

        raw = Path(target_path)
====
        if target_path is not None and "\x00" in str(target_path):
            raise SecurityAccessDeniedError("Access denied: embedded null character in path")

        if not getattr(ctx, "workspace_dir", None):
            raise SecurityAccessDeniedError("Access denied: Sandbox context missing workspace_dir")

        ws_resolved = Path(ctx.workspace_dir).resolve()
        if target_path is None or str(target_path).strip() in ("", ".", "./", ".\\"):
            return ws_resolved

        raw = Path(target_path)
>>>>
```

#### Patch B: `core/security/security_service.py` (Safe Error Handling in `resolve_and_authorize`)
In `core/security/security_service.py:171–195`:
```python
<<<<
        # Strict Default-Deny Sandbox Confinement
        if execution_context and getattr(execution_context, "is_sandbox", False):
            try:
                safe_path = SecurityGuard.assert_sandbox_safe(path, execution_context)
                if safe_path.name.lower() in IMMUTABLE_SYSTEM_FILES and op in ("write", "edit", "append", "delete"):
                    return PathAuthResult(
                        is_authorized=False,
                        resolved_path=safe_path,
                        escalation_eligible=False,
                        error_type="ImmutableSystemPrompt",
                        error_message="Accesso negato: i file di identità e prompt di sistema sono immutabili per ragioni di sicurezza.",
                    )
                return PathAuthResult(
                    is_authorized=True,
                    resolved_path=safe_path,
                    escalation_eligible=False,
                )
            except SecurityAccessDeniedError as e:
                return PathAuthResult(
                    is_authorized=False,
                    resolved_path=None,
                    escalation_eligible=False,
                    error_type="SandboxEscapeDenied",
                    error_message=f"Accesso negato: {e}",
                )
====
        # Strict Default-Deny Sandbox Confinement
        if execution_context and getattr(execution_context, "is_sandbox", False):
            try:
                safe_path = SecurityGuard.assert_sandbox_safe(path, execution_context)
                if safe_path.name.lower() in IMMUTABLE_SYSTEM_FILES and op in ("write", "edit", "append", "delete"):
                    return PathAuthResult(
                        is_authorized=False,
                        resolved_path=safe_path,
                        escalation_eligible=False,
                        error_type="ImmutableSystemPrompt",
                        error_message="Accesso negato: i file di identità e prompt di sistema sono immutabili per ragioni di sicurezza.",
                    )
                return PathAuthResult(
                    is_authorized=True,
                    resolved_path=safe_path,
                    escalation_eligible=False,
                )
            except SecurityAccessDeniedError as e:
                return PathAuthResult(
                    is_authorized=False,
                    resolved_path=None,
                    escalation_eligible=False,
                    error_type="SandboxEscapeDenied",
                    error_message=f"Accesso negato: {e}",
                )
            except ValueError as e:
                return PathAuthResult(
                    is_authorized=False,
                    resolved_path=None,
                    escalation_eligible=False,
                    error_type="InvalidPath",
                    error_message=f"Accesso negato: percorso non valido ({e})",
                )
>>>>
```

---

## 5. Verification Method

To independently verify this remediation strategy:

1. **Verify Live Mounted Sandbox REST Endpoints**:
   ```powershell
   python -c "from fastapi.testclient import TestClient; from core.inference_monitor.app import app; c = TestClient(app); r1 = c.post('/api/sandboxes/create', json={'sandbox_id': 'sb_verify_1', 'custom_tools': ['finanza']}); assert r1.status_code == 200; r2 = c.get('/api/sandboxes'); assert any(s['sandbox_id'] == 'sb_verify_1' for s in r2.json()['sandboxes']); r3 = c.delete('/api/sandboxes/sb_verify_1'); assert r3.status_code == 200; print('Sandbox REST endpoints verified 100% live.')"
   ```
2. **Verify Live Master Switch REST Endpoints**:
   ```powershell
   python -c "from fastapi.testclient import TestClient; from core.inference_monitor.app import app; c = TestClient(app); r1 = c.post('/api/engine/master_switch', json={'state': 'STANDBY'}); assert r1.status_code == 200 and r1.json()['state'] == 'STANDBY'; r2 = c.post('/api/engine/master_switch', json={'state': 'ACTIVE'}); assert r2.status_code == 200 and r2.json()['state'] == 'ACTIVE'; print('Master Switch REST verified 100% live.')"
   ```
3. **Verify Null-Byte Crash Reproduction**:
   ```powershell
   python -c "from pathlib import Path; from core.security.context import ToolExecutionContext; from core.common.path_resolver import SecurityGuard; ctx = ToolExecutionContext(is_sandbox=True, workspace_dir=Path('temp'), sandbox_id='sb_test'); SecurityGuard.assert_sandbox_safe('data/\x00evil.txt', ctx)"
   # Observe: ValueError: stat: embedded null character in path
   ```
4. **Post-Remediation Pytest Execution**:
   ```powershell
   pytest test/e2e/test_web_station_tier2.py test/e2e/test_web_station_tier3.py -v
   ```
   *Expected Post-Remediation*:
   - Tier 3: 6 passed (0 skipped, 0 failed, 100% real assertions executed).
   - Tier 2: 32+ passed, 10 skipped (honest skips on unmounted M2 routes, zero false-green passes).
