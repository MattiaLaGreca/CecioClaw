# HANDOFF REPORT — Empirical Challenger 2 (E2E Test Suite)

**Date**: 2026-11-13  
**Agent**: `challenger_e2e_2`  
**Parent Conversation**: `4bef6119-a12d-4b62-9c93-b5027de88bf7`  
**Working Directory**: `c:\Users\matti\Desktop\CecioClaw`  
**State Folder**: `c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\challenger_e2e_2\`  
**Target Scope**: 4-Tier E2E Test Suite (`test/e2e/test_web_station_tier1.py`, `test_web_station_tier2.py`, `test_web_station_tier3.py`, `test_sandbox_validation.py`, `TEST_INFRA.md`)  
**Verdict**: **`REQUEST_CHANGES`**

---

## 1. Observation

### Obs 1: Critical Flaky Test Failure in `test_web_channel_start_and_stop_lifecycle`
When executing the full E2E suite (`pytest test/e2e/`), the test suite consistently fails with exit code 1:
```
FAILED test/e2e/test_web_station_tier1.py::test_web_channel_start_and_stop_lifecycle - AttributeError: 'NoneType' object has no attribute 'done'
================== 1 failed, 371 passed, 11 skipped in 3.76s ==================
```
Verbatim traceback:
```
test\e2e\test_web_station_tier1.py:95: in test_web_channel_start_and_stop_lifecycle
    await start_task
core\channels\web_channel.py:115: in start
    if getattr(self._server, "started", False) or self._server_task.done():
E   AttributeError: 'NoneType' object has no attribute 'done'
```
In repeat stress tests (`1..5 | ForEach-Object { pytest test/e2e/test_web_station_tier1.py -k "test_web_channel_start_and_stop_lifecycle" -q }`), the test fails on run 3 out of 5 with the identical `AttributeError`.
This invalidates the claim in `test_writer_e2e_1/handoff.md` line 47 ("Exactly 0 failures").

### Obs 2: Missing Boundary & Path Traversal Probes in Tier 2 (`test_web_station_tier2.py`)
1. In `test/e2e/test_web_station_tier2.py`, there are zero test cases for:
   - Null-byte path injection (`\x00`): `'data/\x00evil.txt'`
   - Windows-style backslash traversal against `SecurityGuard.assert_sandbox_safe` or `SecurityService.resolve_and_authorize`: `'..\\outside.txt'`, `'..\\..\\config.yaml'`, `'data\\..\\..\\outside.txt'`
   - Windows UNC network paths: `'\\\\localhost\\c$\\secret.txt'`
2. When executing `SecurityService.resolve_and_authorize('data/\x00evil.txt', agent_name='sb_test', execution_context=ctx)` empirically:
```
CRASHED WITH: <class 'ValueError'> stat: embedded null character in path
```
`SecurityService` crashes with an unhandled `ValueError` instead of returning a clean `PathAuthResult(is_authorized=False, error_type="InvalidPath")`.

### Obs 3: False-Positive Test Pass in Tier 2 (`test_file_explorer_tree_nonexistent_sandbox_returns_404`)
In `test/e2e/test_web_station_tier2.py` lines 348-353:
```python
def test_file_explorer_tree_nonexistent_sandbox_returns_404():
    """Verify querying files on a non-existent sandbox returns HTTP 404."""
    client = TestClient(app)
    response = client.get("/api/sandboxes/sb_ghost_12345/workspace/files")
    assert response.status_code == 404
```
The route `/api/sandboxes/{id}/workspace/files` does not exist on FastAPI `app` (planned for M2). FastAPI returns a framework-level `404 Not Found` (`{"detail": "Not Found"}`). The test passes unconditionally for the wrong reason (missing route, not non-existent sandbox), while sister tests in lines 265, 281, 296, 311, 326, 342, 367, 385 all have skip guards:
`if response.status_code == 404 and "Not Found" in response.text: pytest.skip(...)`.

### Obs 4: Vacuous Assertion Bypass via Unconditional `if status_code == 200` in Tier 3
In `test/e2e/test_web_station_tier3.py` lines 242-271 (`test_interaction_sandbox_configuration_update_reflected_in_metadata`):
```python
resp = client.post(f"/api/sandboxes/{sb_id}/config", json=update_payload)
if resp.status_code == 200:
    reloaded = mgr.get_sandbox(sb_id)
    assert reloaded is not None
    assert reloaded.meta.system_prompt == "Prompt aggiornato per test interattivo."
    assert reloaded.meta.parameters.get("temperature") == 0.4
    assert reloaded.meta.tools == ["finanza"]
```
Because `POST /api/sandboxes/{sb_id}/config` returns 404 (unmounted M2 endpoint), the `if` body never executes. The test executes **zero assertions** and reports `PASSED`. The same pattern exists in lines 49-61 and lines 116-128.

### Obs 5: Tier 4 Confinement and Teardown Robustness
In `test/e2e/test_sandbox_validation.py`, all 5 tests passed in 0.22s. SHA-256 snapshots of `ROOT / "main_workspace"` and `ROOT / "agents"` confirmed zero byte modifications before and after financial operations, and all sandbox directories were cleanly purged from `sandboxes/`.

---

## 2. Logic Chain

1. **Test Failure Invalidates Greenfield Baseline (Obs 1)**:
   - In `test_web_station_tier1.py:80`, `fake_serve` sets `channel._is_running = True` but leaves `channel._server.started = False`.
   - In `core/channels/web_channel.py:114-117`, `channel.start()` enters a 50-iteration polling loop (`50 * 0.02s = 1.0s`) waiting for `server.started` or `self._server_task.done()`.
   - The test sleeps for only `0.05s` and immediately calls `await channel.stop()`.
   - `channel.stop()` stops `fake_serve` and sets `self._server_task = None` in its `finally` block.
   - When `channel.start()` resumes for its next loop tick, evaluating `self._server_task.done()` raises `AttributeError: 'NoneType' object has no attribute 'done'`.
   - Awaiting `start_task` in the test re-raises this exception, causing pytest to exit with failure code 1.
   - Therefore, the test suite is non-compliant with R6 ("Mantenere integri e passanti tutti i test").

2. **Security Vulnerability and Test Coverage Gap (Obs 2)**:
   - `SecurityGuard.assert_sandbox_safe` and `SecurityService.resolve_and_authorize` delegate path resolution to `Path(target_path).resolve()`.
   - Passing an embedded null byte (`\x00`) triggers `ValueError` from the Python filesystem runtime.
   - Because `SecurityService` only catches `SecurityAccessDeniedError`, this `ValueError` bubbles up unhandled, causing application endpoints to crash with HTTP 500 rather than returning a clean `403 Forbidden` / `PathAuthResult(is_authorized=False)`.
   - Because Tier 2 omitted null byte and backslash test cases, this vulnerability was completely undetected.

3. **False Confidence from Vacuous Passes (Obs 3, Obs 4)**:
   - When tests wrap assertions inside `if resp.status_code == 200:` without an `else: pytest.skip(...)`, an endpoint that returns 404 or 500 causes the test to execute zero assertions and report green.
   - Similarly, asserting `status_code == 404` on a route that is known not to exist yet tests the FastAPI router rather than the business logic.
   - Therefore, Tier 2 and Tier 3 have coverage illusions that must be replaced with explicit contracts and `pytest.skip(...)`.

---

## 3. Caveats

- **Production Code Isolation**: In adherence to the empirical challenger role constraints, zero production files (`core/` or `tools/`) were modified by this agent. All bug reproductions and stress analyses were executed non-destructively.
- **Milestone Scope**: Endpoints marked as planned for M2 (`SandboxAgentRunner`, `/workspace/files`, `/workspace/file`, `/sessions`, `/config`) are not expected to be live yet; however, tests covering them must skip explicitly via `pytest.skip()` rather than vacuously passing via `if resp.status_code == 200:`.

---

## 4. Conclusion & Required Changes

**Verdict**: **`REQUEST_CHANGES`**

The E2E test suite cannot be approved in its current state due to an active, reproducible test failure and critical testing gaps. The following concrete fixes are required:

### Change 1: Fix Lifecycle Race Condition & Test Fixture in Tier 1
- **In `core/channels/web_channel.py:115`**:
  Guard against `self._server_task` becoming `None` or stop event being set:
  ```python
  if getattr(self._server, "started", False) or self._stop_event.is_set() or (self._server_task and self._server_task.done()):
      break
  ```
- **In `test/e2e/test_web_station_tier1.py:80` (`test_web_channel_start_and_stop_lifecycle`)**:
  Properly simulate uvicorn by setting `channel._server.started = True` inside `fake_serve`:
  ```python
  async def fake_serve():
      channel._is_running = True
      if channel._server:
          channel._server.started = True
      while not channel._stop_event.is_set():
          await asyncio.sleep(0.01)
  ```

### Change 2: Handle Null Bytes & Expand Path Traversal Matrix in Tier 2
- **In `core/security/security_service.py`**:
  Catch `(SecurityAccessDeniedError, ValueError)` or sanitize null characters (`\0`) when resolving sandbox paths, returning `PathAuthResult(is_authorized=False, error_type="InvalidPath")`.
- **In `test/e2e/test_web_station_tier2.py`**:
  Add explicit test cases for:
  - Null byte injection: `SecurityGuard.assert_sandbox_safe("data/\x00evil.txt", ctx)` and `SecurityService.resolve_and_authorize`
  - Windows backslash traversal: `..\\outside.txt`, `..\\..\\config.yaml`, `data\\..\\..\\main_workspace`
  - UNC paths: `\\\\localhost\\c$\\secret.txt`

### Change 3: Eliminate Vacuous Passes & False Positives in Tier 2 & Tier 3
- **In `test/e2e/test_web_station_tier2.py:348`**:
  Add `if response.status_code == 404 and "Not Found" in response.text: pytest.skip("Workspace files endpoint is planned for M2")` so the test only asserts sandbox non-existence once the route is mounted.
- **In `test/e2e/test_web_station_tier3.py`**:
  Replace `if status_code == 200:` blocks with:
  ```python
  if resp.status_code == 404:
      pytest.skip("Endpoint planned for M2")
  assert resp.status_code == 200
  ```
  Ensure every test executes deterministic assertions or explicitly skips.

---

## 5. Verification Method

To independently verify the failure and subsequent fixes:

1. **Reproduce Lifecycle Test Failure**:
   ```powershell
   pytest test/e2e/test_web_station_tier1.py -k "test_web_channel_start_and_stop_lifecycle" -v
   1..5 | ForEach-Object { pytest test/e2e/test_web_station_tier1.py -k "test_web_channel_start_and_stop_lifecycle" -q }
   ```
   *Expected Current*: Fails with `AttributeError: 'NoneType' object has no attribute 'done'`.  
   *Expected Post-Fix*: 5/5 runs pass cleanly.

2. **Verify Full E2E Suite Run**:
   ```powershell
   pytest test/e2e/
   ```
   *Expected Current*: Exits with code 1 (`1 failed, 371 passed, 11 skipped`).  
   *Expected Post-Fix*: Exits with code 0 (`0 failed, 372 passed, 11 skipped`).

3. **Reproduce Null Byte Crash**:
   ```powershell
   python -c "from pathlib import Path; from core.security.context import ToolExecutionContext; from core.security.security_service import SecurityService; ctx = ToolExecutionContext(is_sandbox=True, workspace_dir=Path('temp'), sandbox_id='sb_test'); print(SecurityService.resolve_and_authorize('data/\x00evil.txt', 'sb_test', execution_context=ctx))"
   ```
   *Expected Current*: `ValueError: stat: embedded null character in path`.  
   *Expected Post-Fix*: Returns `PathAuthResult(is_authorized=False)`.
