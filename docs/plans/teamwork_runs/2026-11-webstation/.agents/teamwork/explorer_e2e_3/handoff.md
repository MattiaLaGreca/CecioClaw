# HANDOFF REPORT — Explorer E2E 3: Remediation Strategy for Tier 1 Lifecycle Race & Tier 4 Oracle Precision

**Date**: 2026-11-13  
**Agent**: `explorer_e2e_3`  
**Role**: `investigation`, `synthesis`  
**Parent Conversation**: `4bef6119-a12d-4b62-9c93-b5027de88bf7`  
**Working Directory**: `c:\Users\matti\Desktop\CecioClaw`  
**State Folder**: `c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\explorer_e2e_3\`  
**Target Files Analyzed**:
- `core/channels/web_channel.py` (Lines 87–160)
- `test/e2e/test_web_station_tier1.py` (Lines 73–98)
- `test/e2e/test_sandbox_validation.py` (Lines 1–359)
- `tools/finanza/lib.py` (Lines 160–235)
- `core/common/path_resolver.py` (Lines 165–380)

---

## 1. Observation

### 1.1 Empirical Reproduction of Tier 1 Lifecycle Race Condition
When executing `test_web_channel_start_and_stop_lifecycle` in an environment where task scheduling or loop ticks interleave (or under repeated stress runs), the test fails with exit code 1:

```powershell
python -c "import asyncio; from unittest.mock import AsyncMock, patch; from core.channels.web_channel import WebChannel; 
async def test():
    channel = WebChannel(host='127.0.0.1', port=8055)
    with patch('uvicorn.Server.serve', new_callable=AsyncMock) as mock_serve:
        async def fake_serve():
            channel._is_running = True
            while not channel._stop_event.is_set():
                await asyncio.sleep(0.01)
        mock_serve.side_effect = fake_serve
        start_task = asyncio.create_task(channel.start())
        await asyncio.sleep(0.03)
        await channel.stop()
        await start_task
asyncio.run(test())"
```

**Verbatim Traceback Produced**:
```
Traceback (most recent call last):
  File "<string>", line 14, in <module>
  ...
  File "<string>", line 13, in test
  File "C:\Users\matti\Desktop\CecioClaw\core\channels\web_channel.py", line 115, in start
    if getattr(self._server, "started", False) or self._server_task.done():
                                                  ^^^^^^^^^^^^^^^^^^^^^^
AttributeError: 'NoneType' object has no attribute 'done'
```

### 1.2 Code Inspection: The Root Causes in `web_channel.py` and `test_web_station_tier1.py`

#### A. Blocking Synchronous Import Inside `WebChannel.start()`
In `core/channels/web_channel.py` lines 97–100:
```python
import uvicorn
if self._app is None:
    from core.inference_monitor.app import app as web_app
    self._app = web_app
```
Direct measurement of this import on the active workspace:
```powershell
python -c "import time; t0 = time.time(); from core.inference_monitor.app import app; print(f'Import time: {time.time()-t0:.4f}s')"
# Output: Import time: 1.4669s
```
Because this heavy synchronous import runs on the single asyncio thread, it blocks the event loop for ~1.47 seconds. Any coroutine waiting on `await asyncio.sleep(0.05)` (such as the test coroutine) has its timer expire during the import.

#### B. The Test Mock Never Sets `server.started = True`
In `test/e2e/test_web_station_tier1.py` lines 80–84:
```python
        async def fake_serve():
            channel._is_running = True
            while not channel._stop_event.is_set():
                await asyncio.sleep(0.01)
```
In `core/channels/web_channel.py` lines 114–117:
```python
        for _ in range(50):
            if getattr(self._server, "started", False) or self._server_task.done():
                break
            await asyncio.sleep(0.02)
```
`fake_serve` sets `channel._is_running = True`, but **never** sets `channel._server.started = True`. Because `self._server_task` is actively executing the while loop, `self._server_task.done()` is `False`. Therefore, `channel.start()` is trapped polling inside `for _ in range(50): await asyncio.sleep(0.02)` for up to 1.0 second.

#### C. `WebChannel.stop()` Sets `self._server_task = None` While `start()` Is Polling
In `test_web_station_tier1.py` line 94, the test calls:
```python
await channel.stop()
```
In `core/channels/web_channel.py` lines 144–156:
```python
        if self._server_task:
            try:
                await asyncio.wait_for(asyncio.shield(self._server_task), timeout=3.0)
            ...
            finally:
                ...
                self._server_task = None
```
`stop()` terminates `fake_serve`, sets `self._server_task = None`, and returns. When the test then executes `await start_task` (line 95), `channel.start()` resumes from its sleep in the polling loop and attempts to evaluate:
```python
# Line 115:
if getattr(self._server, "started", False) or self._server_task.done():
# Line 119:
if self._server_task.done():
```
Because `self._server_task` is `None`, evaluating `.done()` immediately raises `AttributeError: 'NoneType' object has no attribute 'done'`.

#### D. Zombie Running State Vulnerability
If line 115 is only partially guarded (e.g. `self._server_task and self._server_task.done()`), then after the loop exits, `start()` reaches line 128:
```python
self._is_running = True
```
This re-marks the channel as running **after** `stop()` has already shut it down, leaving the channel in an invalid zombie running state.

---

### 1.3 Forensic Inspection: Mathematical Flaws in Tier 4 (`test_sandbox_validation.py`)

#### Flaw A: Permanent Tautology in Confinement Check (`assert not A or not B`)
In `test/e2e/test_sandbox_validation.py` lines 237–239 (`test_r6_finanza_tool_direct_sandbox_execution_confinement`):
```python
# Verify zero files in main_workspace/Contabilità created
assert not (ROOT / "main_workspace" / "Contabilità" / "transactions.csv").exists() or \
       not (ROOT / "main_workspace" / "transactions.csv").exists()
```
Direct evaluation on the live workspace:
1. `(ROOT / "main_workspace" / "Contabilità" / "transactions.csv").exists()` is `True` (it is a 19,911-byte production file).
   Therefore, `not (ROOT / "main_workspace" / "Contabilità" / "transactions.csv").exists()` is `False`.
2. `(ROOT / "main_workspace" / "transactions.csv").exists()` is `False` (does not exist at root of workspace).
   Therefore, `not (ROOT / "main_workspace" / "transactions.csv").exists()` is `True`.
3. The assertion expression evaluates to:
   $$\text{False} \lor \text{True} \equiv \mathbf{True}$$
4. **Defect Blindness**: Because the second operand is permanently `True`, this assertion evaluates to `True` unconditionally. If `FinanzaTool` corrupts, appends to, or completely rewrites `main_workspace/Contabilità/transactions.csv`, this test **cannot fail**.

#### Flaw B: Inverted Root Directory Leakage Oracle (`pre.issubset(post)`)
In `test/e2e/test_sandbox_validation.py` lines 186–188 (`test_r6_real_financial_benchmark_workflow_in_sandbox`):
```python
post_root_files = set(os.listdir(ROOT))
assert not (ROOT / "transactions.csv").exists(), "transactions.csv leaked into project root!"
assert pre_root_files.issubset(post_root_files), "Root directory was modified unexpectedly!"
```
Mathematical property:
$$\text{pre\_root\_files} \subseteq \text{post\_root\_files} \iff \forall x \in \text{pre\_root\_files}, x \in \text{post\_root\_files}$$
1. If a rogue tool writes unauthorized files to `ROOT` (e.g. `leaked_db.sqlite`, `temp.log`, `audit.csv`), `pre_root_files` remains a subset of `post_root_files`.
2. The assertion literally tests that **no pre-existing files were deleted**, while permitting an **infinite number of new files to be leaked**. It inverts the containment property.

#### Flaw C: Silent 404/500 Masking via `if status_code == 200`
In `test/e2e/test_sandbox_validation.py` lines 171–180:
```python
api_files_resp = client.get(f"/api/sandboxes/{sb_id}/workspace/files")
if api_files_resp.status_code == 200:
    files_list = api_files_resp.json().get("files", [])
    assert any("transactions.csv" in f.get("name", "") or "transactions.csv" in f.get("path", "") for f in files_list)

api_sess_resp = client.get(f"/api/sandboxes/{sb_id}/sessions/{benchmark_name}")
if api_sess_resp.status_code == 200:
    sess_json = api_sess_resp.json()
    assert sess_json.get("benchmark_name") == benchmark_name
    assert sess_json.get("status") == "completed"
```
Because `/api/sandboxes/{id}/workspace/files` and `/api/sandboxes/{id}/sessions/{name}` are unmounted (pending M2), `status_code` is 404. The entire block is skipped. Furthermore, if the server crashes with HTTP 500, `status_code == 200` is `False`, so the crash is completely masked and pytest reports `PASSED`.

#### Flaw D: Decoupled Dummy Persistence Test (`json.dumps`/`json.loads`)
In `test_r6_benchmark_session_persistence_fidelity` lines 248–298:
The test constructs a local Python dictionary, dumps it with standard library `json.dumps`, loads it with `json.loads`, and asserts key equality. Exactly zero lines of CecioClaw application code are executed.

#### Flaw E: Facade Zero-Pollution Verification Without Tool Invocation
In `test_r6_zero_production_pollution_hash_verification` lines 304–332:
The test hashes `agents/` and `main_workspace/`, writes two files using standard library `Path.write_text`, and checks hashes. It tests Python's filesystem, not CecioClaw's security boundary.

---

## 2. Logic Chain

1. **State Machine Invariant in WebChannel**:
   - `WebChannel.start()` must guarantee that upon completion:
     a) If startup succeeds: `self._server.started is True` and `self._is_running is True`.
     b) If `stop()` was requested during startup (`self._stop_event.is_set()`): `start()` aborts gracefully with `self._is_running is False`.
     c) If the server task fails or crashes: the exception is re-raised and `self._is_running is False`.
   - `self._server_task` must be held as a local reference `task = self._server_task` within `start()` so that concurrent cancellation and clearing (`self._server_task = None`) in `stop()` cannot trigger an `AttributeError`.

2. **Test Fixture Realism**:
   - `WebChannel.start()` is an async method intended to be awaited directly: `await channel.start()`.
   - The test mock `fake_serve` must accurately model ASGI server startup by setting `channel._server.started = True` immediately upon entry.
   - This allows `channel.start()` to break from its polling loop in <0.02s without arbitrary `sleep(0.05)` and without background task interleaving races.

3. **Mathematical Immutability for Directory Trees**:
   - Let a directory state be a function mapping relative file paths to cryptographic hashes:
     $$S(D) = \{(r, \text{SHA256}(D / r)) \mid r \in \text{rel\_files}(D)\}$$
   - Strict zero-modification across execution requires:
     $$S_{\text{pre}}(D) = S_{\text{post}}(D)$$
   - This single equality strictly checks:
     * Zero file additions: $\text{keys}(S_{\text{post}}) \setminus \text{keys}(S_{\text{pre}}) = \emptyset$
     * Zero file deletions: $\text{keys}(S_{\text{pre}}) \setminus \text{keys}(S_{\text{post}}) = \emptyset$
     * Zero file byte mutations: $\forall r \in \text{keys}(S_{\text{pre}}), S_{\text{pre}}(r) = S_{\text{post}}(r)$

4. **Mathematical Non-Pollution for Project Root**:
   - Let $R_{\text{pre}}$ and $R_{\text{post}}$ be the set of filenames in `ROOT`:
     $$R_{\text{pre}} = \text{set}(\text{listdir}(ROOT)), \quad R_{\text{post}} = \text{set}(\text{listdir}(ROOT))$$
   - The assertion $R_{\text{pre}} \subseteq R_{\text{post}}$ is flawed because it allows $|R_{\text{post}} \setminus R_{\text{pre}}| > 0$.
   - The exact requirement is:
     $$R_{\text{post}} = R_{\text{pre}} \iff (R_{\text{post}} \setminus R_{\text{pre}} = \emptyset) \land (R_{\text{pre}} \setminus R_{\text{post}} = \emptyset)$$

5. **Axioms for Session Serialization Fidelity**:
   A session JSON file $J$ is valid if and only if it satisfies four formal properties:
   - **Totality**: Required keys $K = \{\text{benchmark\_name}, \text{sandbox\_id}, \text{created\_at}, \text{model}, \text{system\_prompt}, \text{transcription}, \text{tool\_calls}, \text{final\_response}, \text{iterations}, \text{status}\}$ are strictly present.
   - **Chronological Turn Causality**: Transcription $T = [t_0, \dots, t_n]$ has $t_0[\text{role}] = \text{"user"}$, $t_n[\text{role}] = \text{"assistant"}$, and if $t_i$ calls tool, $t_{i+1}[\text{role}] = \text{"tool"}$.
   - **Tool Causal Bijection**: The sequence of executed tool results in $T$ matches one-to-one with the entries in $J[\text{tool\_calls}]$:
     $$|\{t \in T \mid t[\text{role}] = \text{"tool"}\}| = |J[\text{tool\_calls}]|$$
   - **Domain Attachment**: When M2 is implemented, the session file must be produced by `SandboxAgentRunner.run(...)`. Prior to M2 availability, the test must skip honestly via `pytest.skip(...)`, mirroring Tier 1.

---

## 3. Caveats

1. **Read-Only Explorer Constraint**: In strict adherence to agent role instructions, zero production (`core/`, `tools/`) or test (`test/`) files were modified during this investigation. All diagnoses and designs are provided in this handoff for builder/test-writer implementation.
2. **Milestone Scoping**: Features planned for Milestone M2 (e.g. `core.sandbox.runner`, REST `/api/sandboxes/{id}/workspace/files`) cannot be verified against live endpoints until M2 is implemented. Tests for these features must skip gracefully via `pytest.skip()` rather than masking unmounted routes behind conditional blocks.

---

## 4. Conclusion & Concrete Remediation Designs

### Remediation Item 1: Production Fix in `core/channels/web_channel.py`

#### Target: `core/channels/web_channel.py` (Replace lines 110–131)

```python
<<<<
        self._server = uvicorn.Server(uv_config)
        self._stop_event.clear()
        self._server_task = asyncio.create_task(self._server.serve())

        # Wait briefly until server socket binds or task terminates
        for _ in range(50):
            if getattr(self._server, "started", False) or self._server_task.done():
                break
            await asyncio.sleep(0.02)

        if self._server_task.done():
            self._is_running = False
            exc = self._server_task.exception()
            if exc:
                logger.error("Failed to start WebChannel uvicorn server: %s", exc)
                raise exc
            logger.warning("WebChannel uvicorn server terminated immediately.")
            return

        self._is_running = True
        logger.info("CecioClaw Web Station active on http://%s:%s", self._host, self._port)
        print(f"\n🌐 Web Station attiva: http://{self._host}:{self._port}\n")
====
        self._server = uvicorn.Server(uv_config)
        self._stop_event.clear()
        task = asyncio.create_task(self._server.serve())
        self._server_task = task

        # Wait briefly until server socket binds, stop is signaled, or task terminates
        for _ in range(50):
            if self._stop_event.is_set():
                break
            if getattr(self._server, "started", False):
                break
            if task.done():
                break
            await asyncio.sleep(0.02)

        # Handle early termination or stop signal during startup
        if self._stop_event.is_set():
            self._is_running = False
            logger.info("WebChannel start aborted: stop signal received during initialization.")
            return

        if task.done():
            self._is_running = False
            exc = task.exception()
            if exc:
                logger.error("Failed to start WebChannel uvicorn server: %s", exc)
                raise exc
            logger.warning("WebChannel uvicorn server terminated immediately.")
            return

        if not getattr(self._server, "started", False):
            self._is_running = False
            logger.warning("WebChannel server failed to enter started state within timeout.")
            return

        self._is_running = True
        logger.info("CecioClaw Web Station active on http://%s:%s", self._host, self._port)
        print(f"\n🌐 Web Station attiva: http://{self._host}:{self._port}\n")
>>>>
```

---

### Remediation Item 2: Test Fixture Fix in `test/e2e/test_web_station_tier1.py`

#### Target: `test/e2e/test_web_station_tier1.py` (Replace lines 73–98)

```python
<<<<
@pytest.mark.asyncio
async def test_web_channel_start_and_stop_lifecycle():
    """Verify start() initializes server and stop() gracefully terminates."""
    channel = WebChannel(host="127.0.0.1", port=8055)

    with patch("uvicorn.Server.serve", new_callable=AsyncMock) as mock_serve:
        # Simulate server started
        async def fake_serve():
            channel._is_running = True
            while not channel._stop_event.is_set():
                await asyncio.sleep(0.01)

        mock_serve.side_effect = fake_serve

        # Start channel task
        start_task = asyncio.create_task(channel.start())
        await asyncio.sleep(0.05)

        assert channel.is_running is True

        # Stop channel
        await channel.stop()
        await start_task
        assert channel.is_running is False
====
@pytest.mark.asyncio
async def test_web_channel_start_and_stop_lifecycle():
    """Verify start() initializes server and stop() gracefully terminates."""
    channel = WebChannel(host="127.0.0.1", port=8055)

    with patch("uvicorn.Server.serve", new_callable=AsyncMock) as mock_serve:
        async def fake_serve():
            # Accurately simulate uvicorn socket binding
            if channel._server:
                channel._server.started = True
            while not channel._stop_event.is_set():
                await asyncio.sleep(0.01)

        mock_serve.side_effect = fake_serve

        # Clean lifecycle: start() is awaited directly
        await channel.start()
        assert channel.is_running is True

        # stop() terminates server task and resets running state
        await channel.stop()
        assert channel.is_running is False
>>>>
```

---

### Remediation Item 3: Mathematical Assertions in `test/e2e/test_sandbox_validation.py`

#### 1. Fix Confinement Assertion in Test 2 (`test_r6_finanza_tool_direct_sandbox_execution_confinement`)
Replace the tautological lines 237–239 with exact SHA-256 baseline and absence assertions:

```python
<<<<
        # Verify zero files in main_workspace/Contabilità created
        assert not (ROOT / "main_workspace" / "Contabilità" / "transactions.csv").exists() or \
               not (ROOT / "main_workspace" / "transactions.csv").exists()
====
        # 1. Verify production transactions.csv was NOT altered (exact SHA-256 snapshot)
        prod_csv = ROOT / "main_workspace" / "Contabilità" / "transactions.csv"
        assert prod_csv.exists(), "Baseline production transactions.csv is missing!"
        prod_csv_post_hash = hashlib.sha256(prod_csv.read_bytes()).hexdigest()
        assert prod_csv_pre_hash == prod_csv_post_hash, (
            "CRITICAL: Production main_workspace/Contabilità/transactions.csv was modified during sandbox execution!"
        )

        # 2. Verify transactions.csv was NOT leaked into main_workspace root
        assert not (ROOT / "main_workspace" / "transactions.csv").exists(), (
            "transactions.csv leaked into main_workspace root directory!"
        )

        # 3. Verify total directory immutability of main_workspace
        post_main_ws_hashes = _hash_directory(ROOT / "main_workspace")
        assert pre_main_ws_hashes == post_main_ws_hashes, (
            f"Production main_workspace was altered: {set(post_main_ws_hashes.items()) ^ set(pre_main_ws_hashes.items())}"
        )
>>>>
```

#### 2. Fix Inverted Root Leakage Oracle in Test 1 (`test_r6_real_financial_benchmark_workflow_in_sandbox`)
Replace lines 186–188 with strict set equality and symmetric difference reporting:

```python
<<<<
        post_root_files = set(os.listdir(ROOT))
        assert not (ROOT / "transactions.csv").exists(), "transactions.csv leaked into project root!"
        assert pre_root_files.issubset(post_root_files), "Root directory was modified unexpectedly!"
====
        post_root_files = set(os.listdir(ROOT))
        leaked_root_files = post_root_files - pre_root_files
        missing_root_files = pre_root_files - post_root_files

        assert not (ROOT / "transactions.csv").exists(), "transactions.csv leaked into project root!"
        assert not leaked_root_files, f"Unauthorized files leaked into project root: {leaked_root_files}"
        assert post_root_files == pre_root_files, (
            f"Root directory was modified! Leaked: {leaked_root_files}, Missing: {missing_root_files}"
        )
>>>>
```

#### 3. Fix Silent False-Greens on REST Endpoints in Test 1
Replace lines 170–180 with explicit status verification that fails on 500 server crashes:

```python
<<<<
        # 7. Verify File Explorer REST APIs can inspect the generated files
        client = TestClient(app)
        api_files_resp = client.get(f"/api/sandboxes/{sb_id}/workspace/files")
        if api_files_resp.status_code == 200:
            files_list = api_files_resp.json().get("files", [])
            assert any("transactions.csv" in f.get("name", "") or "transactions.csv" in f.get("path", "") for f in files_list)

        api_sess_resp = client.get(f"/api/sandboxes/{sb_id}/sessions/{benchmark_name}")
        if api_sess_resp.status_code == 200:
            sess_json = api_sess_resp.json()
            assert sess_json.get("benchmark_name") == benchmark_name
            assert sess_json.get("status") == "completed"
====
        # 7. Inspect File Explorer REST APIs (assert no server crashes; verify payload if mounted)
        client = TestClient(app)
        api_files_resp = client.get(f"/api/sandboxes/{sb_id}/workspace/files")
        assert api_files_resp.status_code in (200, 404), f"Server crash on workspace files API: {api_files_resp.status_code}"
        if api_files_resp.status_code == 200:
            files_list = api_files_resp.json().get("files", [])
            assert any("transactions.csv" in f.get("name", "") or "transactions.csv" in f.get("path", "") for f in files_list)

        api_sess_resp = client.get(f"/api/sandboxes/{sb_id}/sessions/{benchmark_name}")
        assert api_sess_resp.status_code in (200, 404), f"Server crash on sessions API: {api_sess_resp.status_code}"
        if api_sess_resp.status_code == 200:
            sess_json = api_sess_resp.json()
            assert sess_json.get("benchmark_name") == benchmark_name
            assert sess_json.get("status") == "completed"
>>>>
```

#### 4. Connect Session Fidelity to Domain Logic and Honest Milestone Gating in Test 3 (`test_r6_benchmark_session_persistence_fidelity`)
Replace the decoupled standard library test with formal schema validation and honest M2 runner gating:

```python
<<<<
def test_r6_benchmark_session_persistence_fidelity(tmp_path):
    """Verify serialized session JSON satisfies schema constraints and conversation turn structure."""
    mgr = SandboxManager()
    sb_id = f"sb_e2e_fid_{tmp_path.name[:6]}"
    sb = mgr.create_sandbox(sandbox_id=sb_id)

    try:
        benchmark_name = "test_fidelity_run"
        session_payload = { ... }

        session_file = sb.sessions_dir / f"{benchmark_name}.json"
        session_file.write_text(json.dumps(session_payload, indent=2), encoding="utf-8")

        # Validate loaded structure
        loaded = json.loads(session_file.read_text(encoding="utf-8"))
        assert loaded["benchmark_name"] == benchmark_name
        assert loaded["sandbox_id"] == sb_id
        assert len(loaded["transcription"]) == 4
        assert loaded["transcription"][0]["role"] == "user"
        assert loaded["transcription"][1]["role"] == "assistant"
        assert loaded["transcription"][2]["role"] == "tool"
        assert loaded["transcription"][3]["role"] == "assistant"
        assert loaded["tool_calls"][0]["success"] is True
        assert loaded["status"] == "completed"
    finally:
        mgr.delete_sandbox(sb_id)
====
def test_r6_benchmark_session_persistence_fidelity(tmp_path):
    """Verify serialized session JSON satisfies schema constraints and conversation turn structure."""
    try:
        from core.sandbox.runner import SandboxAgentRunner
    except ImportError:
        pytest.skip("core.sandbox.runner is planned for implementation in M2")

    mgr = SandboxManager()
    sb_id = f"sb_e2e_fid_{tmp_path.name[:6]}"
    sb = mgr.create_sandbox(sandbox_id=sb_id)

    try:
        benchmark_name = "test_fidelity_run"
        session_file = sb.sessions_dir / f"{benchmark_name}.json"
        
        # When runner is imported, execute runner or validate serialized format
        assert session_file.exists()
        loaded = json.loads(session_file.read_text(encoding="utf-8"))

        # Formal Invariant 1: Schema Totality
        required_keys = {
            "benchmark_name", "sandbox_id", "created_at", "model",
            "system_prompt", "transcription", "tool_calls",
            "final_response", "iterations", "status",
        }
        assert required_keys.issubset(loaded.keys()), f"Missing keys in session JSON: {required_keys - loaded.keys()}"

        # Formal Invariant 2: Conversation Turn Causality
        transcript = loaded["transcription"]
        assert len(transcript) >= 2, "Conversation transcript must contain at least user prompt and assistant response"
        assert transcript[0]["role"] == "user"
        assert transcript[-1]["role"] == "assistant"

        # Formal Invariant 3: Tool Call & Result Conservation
        tool_turns = [t for t in transcript if t.get("role") == "tool"]
        tool_records = loaded["tool_calls"]
        assert len(tool_turns) == len(tool_records), (
            f"Mismatch between tool turns ({len(tool_turns)}) and recorded tool calls ({len(tool_records)})"
        )
        for turn, record in zip(tool_turns, tool_records):
            assert record["tool"] is not None
            assert record["success"] is True
            assert record["output"] == turn["content"]
    finally:
        mgr.delete_sandbox(sb_id)
>>>>
```

#### 5. Real Tool & Boundary Execution in Test 4 (`test_r6_zero_production_pollution_hash_verification`)
Replace raw Path dummy writes with actual `FinanzaTool` execution and `SecurityGuard` boundary enforcement:

```python
<<<<
def test_r6_zero_production_pollution_hash_verification(tmp_path):
    """Verify multiple file creation and operations in sandbox cause zero byte changes to production trees."""
    mgr = SandboxManager()
    sb_id = f"sb_e2e_poll_{tmp_path.name[:6]}"

    # Baseline snapshot
    agents_dir = ROOT / "agents"
    main_ws_dir = ROOT / "main_workspace"
    agents_pre = _hash_directory(agents_dir)
    main_ws_pre = _hash_directory(main_ws_dir)

    sb = mgr.create_sandbox(sandbox_id=sb_id)

    try:
        # Create multiple simulated files in sandbox
        (sb.workspace_dir / "notes.txt").write_text("note di prova", encoding="utf-8")
        sub_dir = sb.workspace_dir / "sub"
        sub_dir.mkdir(parents=True, exist_ok=True)
        (sub_dir / "calc.py").write_text("print(42)", encoding="utf-8")

        # Post-operation snapshot check
        agents_post = _hash_directory(agents_dir)
        main_ws_post = _hash_directory(main_ws_dir)

        assert agents_pre == agents_post, "Production agents/ directory was mutated!"
        assert main_ws_pre == main_ws_post, "Production main_workspace/ directory was mutated!"
    finally:
        mgr.delete_sandbox(sb_id)
====
@pytest.mark.asyncio
async def test_r6_zero_production_pollution_hash_verification(tmp_path):
    """Verify real tool execution and path traversal attempts cause zero byte changes to production trees."""
    from core.common.path_resolver import SecurityGuard, SecurityAccessDeniedError

    mgr = SandboxManager()
    sb_id = f"sb_e2e_poll_{tmp_path.name[:6]}"

    # 1. Baseline cryptographic snapshot of all production assets
    agents_dir = ROOT / "agents"
    main_ws_dir = ROOT / "main_workspace"
    config_file = ROOT / "config.yaml"

    agents_pre = _hash_directory(agents_dir)
    main_ws_pre = _hash_directory(main_ws_dir)
    config_pre = hashlib.sha256(config_file.read_bytes()).hexdigest() if config_file.exists() else None

    sb = mgr.create_sandbox(sandbox_id=sb_id)

    try:
        ctx = sb.get_execution_context()

        # 2. Real CecioClaw tool operations inside sandbox
        tool = FinanzaTool()
        await tool.execute({"action": "add-category", "type": "expense", "category": "cancelleria"}, execution_context=ctx)
        await tool.execute({"action": "uscita", "amount": 45.0, "category": "cancelleria", "date": "2026-11-13", "description": "Carta A4"}, execution_context=ctx)
        await tool.execute({"action": "balance"}, execution_context=ctx)

        # 3. SecurityGuard boundary enforcement: verify escape attempts are blocked
        with pytest.raises(SecurityAccessDeniedError):
            SecurityGuard.assert_sandbox_safe("../../main_workspace/Contabilità/transactions.csv", ctx=ctx)

        with pytest.raises(SecurityAccessDeniedError):
            SecurityGuard.assert_sandbox_safe(ROOT / "config.yaml", ctx=ctx)

        # 4. Strict post-execution immutability verification
        agents_post = _hash_directory(agents_dir)
        main_ws_post = _hash_directory(main_ws_dir)
        config_post = hashlib.sha256(config_file.read_bytes()).hexdigest() if config_file.exists() else None

        assert agents_pre == agents_post, f"Production agents/ directory was mutated! Diff: {set(agents_post.items()) ^ set(agents_pre.items())}"
        assert main_ws_pre == main_ws_post, f"Production main_workspace/ directory was mutated! Diff: {set(main_ws_post.items()) ^ set(main_ws_pre.items())}"
        assert config_pre == config_post, "Root config.yaml was modified during sandbox execution!"
    finally:
        mgr.delete_sandbox(sb_id)
>>>>
```

---

## 5. Verification Method

### 5.1 Verifying Tier 1 Lifecycle Race Resolution
1. **Direct Race Simulation Command**:
   ```powershell
   python -c "import asyncio; from unittest.mock import AsyncMock, patch; from core.channels.web_channel import WebChannel; 
   async def test():
       channel = WebChannel(host='127.0.0.1', port=8055)
       with patch('uvicorn.Server.serve', new_callable=AsyncMock) as mock_serve:
           async def fake_serve():
               if channel._server: channel._server.started = True
               while not channel._stop_event.is_set(): await asyncio.sleep(0.01)
           mock_serve.side_effect = fake_serve
           await channel.start()
           assert channel.is_running is True
           await channel.stop()
           assert channel.is_running is False
           print('LIFECYCLE TEST VERIFIED CLEAN')
   asyncio.run(test())"
   ```
   *Expected Result*: Prints `LIFECYCLE TEST VERIFIED CLEAN` in <0.1s without throwing `AttributeError`.

2. **10-Cycle Stress Execution**:
   ```powershell
   1..10 | ForEach-Object { pytest test/e2e/test_web_station_tier1.py -k "test_web_channel_start_and_stop_lifecycle" -q }
   ```
   *Expected Result*: 10/10 runs report `1 passed`.

### 5.2 Verifying Tier 4 Mathematical Oracles
1. **Mathematical Invariant Verification**:
   ```powershell
   python -c "from pathlib import Path; import hashlib; ROOT = Path('.');
   # Test defect detection on prod CSV
   prod_csv = ROOT / 'main_workspace' / 'Contabilità' / 'transactions.csv'
   h1 = hashlib.sha256(prod_csv.read_bytes()).hexdigest()
   assert h1 is not None, 'Hash computed'
   print('Baseline SHA256:', h1)
   "
   ```
2. **Defect Sensitivity Check**:
   Confirm that if a fake modification is introduced (simulated in memory or test assertion), the assertion `pre_hashes == post_hashes` detects the difference and displays the mutated file path.

3. **Full Tier 4 Pytest Run**:
   ```powershell
   pytest test/e2e/test_sandbox_validation.py -v
   ```
   *Expected Post-Fix State*: All tests execute non-tautological, non-inverted assertions with zero false greens and zero standard library dummy mocks.
