# Adversarial Challenge Report: Milestone 1 — Single Active Binary & Engine Supervisor

**Agent**: Challenger 2 (`challenger_m1_2`)  
**Role**: Empirical Adversarial Challenger (Critic / Specialist)  
**Target Recipient**: Sub-Orchestrator Milestone 1 (`sub_orch_m1`)  
**Verdict**: **REQUEST_CHANGES**  
**Date**: 2026-11-13  

---

## 1. Observation

### A. Adversarial Test Suite Execution
Created and executed comprehensive empirical test suite: `test/unit/test_single_active_binary_adversarial.py` (22 tests across 6 failure-oriented categories).
Command:
```powershell
pytest test/unit/test_single_active_binary_adversarial.py
```
Result:
```
============================= test session starts =============================
platform win32 -- Python 3.12.10, pytest-9.0.3, pluggy-1.6.0
rootdir: C:\Users\matti\Desktop\CecioClaw
configfile: pytest.ini
plugins: anyio-4.12.1, asyncio-1.3.0
asyncio: mode=Mode.STRICT, debug=False, asyncio_default_fixture_loop_scope=None, asyncio_default_test_loop_scope=function
collected 22 items

test\unit\test_single_active_binary_adversarial.py .....x........x...... [ 95%]
.                                                                        [100%]

======================== 20 passed, 2 xfailed in 2.17s ========================
```

### B. Defect 1: `discover_binaries()` Non-Executable Discovery & Active Binary Poisoning
In `core/engine/supervisor.py`, lines 345-350:
```python
name_lower = p.name.lower()
if (
    name_lower in ("llama-server.exe", "llama-server")
    or name_lower.startswith("llama-server")
):
    candidate_files.append(p)
```
**Observed Behavior**:
Because `name_lower.startswith("llama-server")` matches any filename prefix without checking the file extension, non-executable artifacts (e.g. `llama-server.log`, `llama-server.txt`, MSVC debug symbols `llama-server.pdb`, libraries `llama-server.lib`, export files `llama-server.exp`, or backups `llama-server.bak`) are matched as runnable llama-server engine binaries.

Furthermore, line 352 sorts candidates by relative path:
```python
candidate_files.sort(key=lambda p: str(p.relative_to(self.base_bin_dir)))
```
Because `"llama-server.log"` or `"llama-server.bak"` alphabetically precedes `"vulkan/llama-server.exe"`, the non-executable file is placed at index 0 of the discovered list!
Under line 377:
```python
if active_path is None and binaries:
    binaries[0]["active"] = True
```
And under line 431 in `get_active_binary()`:
```python
if self.base_bin_dir and self.base_bin_dir.exists():
    discovered = self.discover_binaries()
    if discovered:
        self._active_binary = Path(discovered[0]["path"])
        return self._active_binary
```
The non-executable log/text file is marked `active: True` and auto-selected as the system's active engine binary!

**Empirical Reproduction**:
```python
import tempfile
from pathlib import Path
from core.engine.supervisor import InferenceEngineSupervisor

with tempfile.TemporaryDirectory() as td:
    base = Path(td)
    (base / 'llama-server.log').write_text('Log output from previous run')
    vul = base / 'vulkan' / 'llama-server.exe'
    vul.parent.mkdir(parents=True)
    vul.write_text('actual-binary')

    sup = InferenceEngineSupervisor(base_bin_dir=base)
    bins = sup.discover_binaries()
    active = sup.get_active_binary()
    print('Discovered count:', len(bins))
    for b in bins:
        print('  -', b['id'], 'active=', b['active'])
    print('Active binary auto-selected:', active)
```
**Output**:
```
Discovered count: 2
  - llama-server.log active= True
  - vulkan/llama-server.exe active= False
Active binary auto-selected: C:\...\AppData\Local\Temp\...\llama-server.log
```
When `build_launch_command()` is subsequently executed, it generates `["C:\\...\\llama-server.log", "--model", ...]` and process spawn will crash with `WinError 193 (%1 is not a valid Win32 application)`.

Captured as strict xfail test: `test_discover_binaries_non_executable_extensions_excluded`.

---

### C. Defect 2: Arbitrary File Acceptance in `set_active_binary()`
In `core/engine/supervisor.py`, lines 391-393:
```python
# 1. Direct path check
if target.is_file():
    resolved_path = target.resolve()
```
**Observed Behavior**:
If a caller supplies a path to a non-executable file (e.g. `document.txt`, `config.json`, or arbitrary files), `target.is_file()` returns True and sets `_active_binary` to that path without checking whether it is an executable or a llama-server binary.

**Empirical Reproduction**:
```python
txt_file = base / "notes.txt"
txt_file.write_text("random notes")
sup.set_active_binary(txt_file)
# Output:
# Active llama-server binary set to: .../notes.txt (backend: notes)
```
Captured as strict xfail test: `test_set_active_binary_non_executable_file_rejected`.

---

### D. Full Test Suite & Existing Suite Regression Check
Ran:
1. `pytest test/e2e`:
   - 372 passed, 11 skipped in 3.24s (0 failures).
2. Full unit suite: `pytest`:
   - 562 passed, 3 failed, 1 warning in 107.92s.
   - The 3 failures are in `test/unit/test_web_channel_adversarial.py` (Challenger 1 suite):
     - `FAILED test/unit/test_web_channel_adversarial.py::test_web_channel_port_collision_resilience` (uvicorn triggers `sys.exit(1)` on port bind collision instead of handling gracefully)
     - `FAILED test/unit/test_web_channel_adversarial.py::test_proactive_broadcast_concurrency_and_broken_clients` (`AttributeError: 'list' object has no attribute 'add'` on `monitor_state.sse_queues`)
     - `FAILED test/unit/test_web_channel_adversarial.py::test_standalone_runner_invocation` (subprocess failed to bind port within 6s)

---

## 2. Logic Chain

1. **Premise 1 (Discovery Scope & Integrity)**:
   The interface contract in `SCOPE.md` and `PROJECT.md` dictates that `discover_binaries()` must scan `bin/llama` and return compiled executable binaries with metadata.
2. **Premise 2 (File Extension Disparity)**:
   `llama.cpp` builds and operational logs commonly place non-executable files (`llama-server.log`, MSVC `llama-server.pdb`, `llama-server.lib`, `llama-server.exp`, `llama-server.bak`) in the `bin/llama` directory.
3. **Inference 1 (Defect 1 Mechanism)**:
   Because line 348 tests `name_lower.startswith("llama-server")` without filtering out non-executable extensions, any log or debug file matching the prefix is treated as a compiled executable binary.
4. **Inference 2 (Blast Radius of Defect 1)**:
   Alphabetical sorting places files like `llama-server.log` before `vulkan/llama-server.exe`. `get_active_binary()` automatically binds the log file as the primary engine binary. Any attempt to start local inference fails at process spawn time.
5. **Inference 3 (Defect 2 Mechanism)**:
   `set_active_binary()` does not validate that the target file has an executable extension or name pattern before storing it as `_active_binary`.
6. **Inference 4 (Full Suite State)**:
   While all 372 e2e tests and 20 of our stress tests pass, full suite verification reveals 3 failures in `test/unit/test_web_channel_adversarial.py`.
7. **Conclusion**:
   Milestone 1 cannot be approved in its current state. The worker must resolve Defect 1, Defect 2, and the 3 WebChannel failures.

---

## 3. Caveats

- In `set_active_binary()`, allowing external paths outside `base_bin_dir` is desirable for users who build `llama.cpp` in custom build directories (e.g. `C:\build\llama-server.exe`). However, it should still validate that the target file is an executable (e.g. `.exe` on Windows or executable bit / `llama-server*` naming on POSIX) and not a text or data file.
- The 3 failures in `test_web_channel_adversarial.py` are in `WebChannel` (Challenger 1's domain), but suite-wide zero regression is a gating requirement for Milestone 1.

---

## 4. Conclusion

**Verdict: REQUEST_CHANGES**

The single active binary management logic is largely functional:
- Dynamic switching correctly overrides the `backend` argument in `resolve_binary()` and `build_launch_command()`.
- Missing directories, empty directories, and unknown IDs raise `FileNotFoundError` in Python and HTTP 404 in FastAPI `POST /api/engine/binaries/select`.
- `resolve_binary(must_exist=True)` vs `resolve_binary(must_exist=False)` semantics work correctly across all edge cases.

However, changes are required before gate approval:
1. **Fix `discover_binaries()`**: Ignore files with non-executable extensions (e.g. `p.suffix.lower() in ('.log', '.txt', '.pdb', '.lib', '.exp', '.obj', '.o', '.c', '.cpp', '.h', '.hpp', '.json', '.yaml', '.yml', '.md', '.bak')`). On Windows, candidate files should have suffix `.exe` or no suffix.
2. **Fix `set_active_binary()`**: Ensure `resolved_path` does not have a non-executable extension and is a valid binary candidate.
3. **Fix the 3 WebChannel failures** reported in `test/unit/test_web_channel_adversarial.py`.

---

## 5. Verification Method

To independently verify these findings:

1. **Run Challenger 2's adversarial suite**:
   ```powershell
   pytest test/unit/test_single_active_binary_adversarial.py -v
   ```
   *Expected*: 20 passed, 2 xfailed. The 2 xfailed tests pinpoint Defect 1 and Defect 2.

2. **Run non-executable file discovery reproduction**:
   ```powershell
   python -c "
   import tempfile
   from pathlib import Path
   from core.engine.supervisor import InferenceEngineSupervisor

   with tempfile.TemporaryDirectory() as td:
       base = Path(td)
       (base / 'llama-server.log').write_text('log')
       (base / 'vulkan').mkdir()
       (base / 'vulkan' / 'llama-server.exe').write_text('bin')
       sup = InferenceEngineSupervisor(base_bin_dir=base)
       print('Discovered:', [b['id'] for b in sup.discover_binaries()])
       print('Active:', sup.get_active_binary())
   "
   ```
   *Current Output*: Active binary is `llama-server.log` (Defect confirmed).  
   *Invalidation Condition*: When fixed, `llama-server.log` is ignored and active binary is `vulkan/llama-server.exe`.

3. **Verify WebChannel test suite**:
   ```powershell
   pytest test/unit/test_web_channel_adversarial.py
   ```
   *Current Output*: 3 failed, 5 passed.
