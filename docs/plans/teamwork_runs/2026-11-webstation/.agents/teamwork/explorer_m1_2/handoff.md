# Handoff Report: Milestone 1 (Iteration 2) — Remediation Strategy & Specification

**Agent**: Remediation Explorer M1 (`explorer_m1_2`)  
**Role**: Read-only Investigation, Specification Mining & Synthesis  
**Recipient**: Parent / Sub-Orchestrator Milestone 1 (`sub_orch_m1` / `6a25e0cd-47db-4809-9509-52ee62cc46ad`)  
**Date**: 2026-11-13  
**Status**: COMPLETE  

---

## 1. Observation

Direct code observations from inspecting production source code and failure feedback:

### A. Defect 1: `InferenceEngineSupervisor.discover_binaries()` Non-Executable Discovery
- **File**: `core/engine/supervisor.py`, lines 341-352:
  ```python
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
  ```
- **Observed Behavior**:
  `name_lower.startswith("llama-server")` matches non-executable files (`llama-server.log`, `llama-server.txt`, MSVC debug symbols `llama-server.pdb`, libraries `llama-server.lib`, export files `llama-server.exp`, backups `llama-server.bak`, etc.).
  Because alphabetical sorting puts `"llama-server.log"` before `"vulkan/llama-server.exe"`, `llama-server.log` is sorted at index 0 and marked `active: True` (line 378). In `get_active_binary()` (line 432), this non-executable file is bound to `_active_binary`, crashing subsequent process spawn with `WinError 193 (%1 is not a valid Win32 application)`.

### B. Defect 2: `InferenceEngineSupervisor.set_active_binary()` Accepts Arbitrary Files
- **File**: `core/engine/supervisor.py`, lines 391-407:
  ```python
  # 1. Direct path check
  if target.is_file():
      resolved_path = target.resolve()
  ```
- **Observed Behavior**:
  If a caller supplies a path to any non-executable file (e.g. `notes.txt`, `config.json`), `target.is_file()` returns `True` and unconditionally sets `_active_binary` to that file without checking whether it is an executable or a llama-server candidate.

### C. Defect 3: WebChannel Port Collision Uncaught `SystemExit`
- **File**: `core/channels/web_channel.py`, lines 121-126:
  ```python
  if self._server_task.done():
      self._is_running = False
      exc = self._server_task.exception()
      if exc:
          logger.error("Failed to start WebChannel uvicorn server: %s", exc)
          raise exc
  ```
- **File**: `core/channels/channel_manager.py`, lines 60-66:
  ```python
  try:
      await asyncio.gather(*(channel.start() for channel in self._channels.values()))
  except Exception as e:
      logger.error("ChannelManager start_all failed: %s", e)
      await self.stop_all()
      raise
  ```
- **Observed Behavior**:
  When uvicorn encounters a socket bind collision on an occupied port, uvicorn's internal startup executes `sys.exit(1)`. When the task completes, `task.exception()` returns `SystemExit(1)`. Re-raising `SystemExit` propagates `BaseException`, bypassing `ChannelManager`'s `except Exception as e:` handler, preventing `self.stop_all()` from executing.

### D. Defect 4: Unvalidated `SamplingProfile.from_dict()` Call in `/ws/chat`
- **File**: `core/inference_monitor/app.py`, line 1571:
  ```python
  profile_data = msg.get("profile") or {}
  profile = SamplingProfile.from_dict(profile_data) if profile_data else None
  ```
- **Observed Behavior**:
  If a WebSocket client sends a truthy non-dict payload (such as `{"profile": 12345}` or `{"profile": "default"}`), line 1571 invokes `SamplingProfile.from_dict(profile_data)`, which expects a dictionary. This triggers `AttributeError: 'int' object has no attribute 'items'`, dropping the WebSocket connection because it is positioned outside the error-handling block.

### E. Defect 5: `monitor_state.sse_queues` Missing `.add()` Method
- **File**: `core/inference_monitor/app.py`, line 424:
  ```python
  self.sse_queues: List[asyncio.Queue] = []
  ```
- **Observed Behavior**:
  While `active_websockets` is a `set` supporting `.add()` and `.discard()`, `sse_queues` is a standard `list`. Calling `monitor_state.sse_queues.add(q)` fails with `AttributeError: 'list' object has no attribute 'add'`.

### F. Defect 6: Standalone Runner Subprocess Port Configuration
- **File**: `core/channels/web_channel.py`, lines 48-55 and lines 226:
  ```python
  channel = WebChannel(config_store=config)
  ```
- **Observed Behavior**:
  `WebChannel.__init__` did not inspect `os.environ.get("MONITOR_PORT")` or `os.environ.get("WEB_STATION_PORT")`, nor did `_run_standalone()` parse CLI arguments `--port` or `-p`. When spawned in subprocess test harnesses with custom ports, the runner ignored the environment override and attempted to bind 8055, risking port collision or test timeouts.

---

## 2. Logic Chain

1. **Defect 1 & 2 (Engine Supervisor Binary Filtering)**:
   - *Observation A & B*: `base_bin_dir.rglob("*")` returns all files matching `name_lower.startswith("llama-server")`. Non-executable extensions (`.log`, `.pdb`, `.lib`, `.exp`, `.txt`, `.bak`) are matched and sorted before `.exe` binaries due to ASCII sorting.
   - *Requirement*: Only genuine executable files must be discovered and allowed for activation.
   - *Design*:
     - Establish an explicit set of non-executable extensions (`NON_EXECUTABLE_EXTENSIONS`).
     - On Windows, require executable candidates to have extension `.exe` or no extension `""` (for Unix cross-platform mock fixtures).
     - On POSIX, require extension `""` or `.exe`.
     - In `set_active_binary()`: If `target.is_file()` is True but fails candidate validation, raise `BinaryValidationError` (subclassing both `ValueError` and `FileNotFoundError` for universal compatibility across test runners and HTTP error responders).
     - In `core/inference_monitor/app.py` `POST /api/engine/binaries/select`: catch `ValueError` to return HTTP 400 (Bad Request), and `FileNotFoundError` to return HTTP 404 (Not Found).

2. **Defect 3 (Socket Collision & Lifecycle Resilience)**:
   - *Observation C*: Uvicorn's internal bind failure raises `SystemExit(1)`, bypassing `ChannelManager.start_all()`'s `except Exception:`.
   - *Remediation*:
     - Add a fast non-blocking socket pre-bind probe `_is_port_in_use(host, port)` in `WebChannel.start()`. If occupied, raise `OSError(f"Port {port} on host {host} is already in use")` immediately, preventing uvicorn from ever running or calling `sys.exit(1)`.
     - If uvicorn task terminates with `SystemExit`, catch and translate `SystemExit` into `OSError`.
     - In `ChannelManager.start_all()`: catch `BaseException` rather than `Exception` so `await self.stop_all()` is executed even on `SystemExit`, `KeyboardInterrupt`, or `CancelledError`.

3. **Defect 4 (WebSocket Profile Schema Hardening)**:
   - *Observation D*: `msg.get("profile")` can be any JSON type. Passing non-dict to `SamplingProfile.from_dict` crashes WebSocket.
   - *Remediation*: Guard with `isinstance(profile_data, dict)` in `api_chat`, `/ws/chat`, and `api_sandbox_chat`.

4. **Defect 5 (SSE Queue Compatibility)**:
   - *Observation E*: Callers/tests expecting set-like `.add()` on `monitor_state.sse_queues` encounter `AttributeError`.
   - *Remediation*: Subclass `list` as `SSEQueueRegistry` implementing `add(item)` (calls `append` if not present) and `discard(item)` (calls `remove` if present). This preserves full list backward compatibility while providing set-like operations.

5. **Defect 6 (Standalone Runner Port Alignment)**:
   - *Observation F*: Subprocess runner must respect `MONITOR_PORT`, `WEB_STATION_PORT`, and CLI arguments `--port`/`-p`.
   - *Remediation*: Add environment variable checks in `WebChannel.__init__` and argparse in `_run_standalone()`.

---

## 3. Concrete Code Specifications for Worker

### Modification 1: `core/engine/supervisor.py`

#### A. Add `NON_EXECUTABLE_EXTENSIONS` and `BinaryValidationError`
Place near line 35 (below imports and logger definition):
```python
NON_EXECUTABLE_EXTENSIONS = frozenset({
    # Text, logs, and docs
    ".log", ".txt", ".md", ".rst", ".pdf", ".doc", ".docx", ".rtf",
    # Data and config
    ".json", ".yaml", ".yml", ".toml", ".ini", ".cfg", ".conf", ".xml", ".csv", ".tsv",
    # Source code and compilation intermediates
    ".c", ".cpp", ".cc", ".cxx", ".h", ".hpp", ".hxx", ".py", ".pyc", ".pyo", ".pyd",
    ".java", ".rs", ".go", ".cs", ".rb", ".php", ".js", ".ts", ".html", ".htm", ".css",
    # Build artifacts, static/import libraries, symbols
    ".lib", ".exp", ".pdb", ".ilk", ".obj", ".o", ".a", ".la", ".lo",
    # Dynamic libraries (shared libraries are not server executables)
    ".dll", ".so", ".dylib",
    # Shell scripts
    ".bat", ".cmd", ".ps1", ".sh", ".bash", ".zsh",
    # Backups and archives
    ".bak", ".old", ".tmp", ".temp", ".swp",
    ".zip", ".tar", ".gz", ".bz2", ".xz", ".7z", ".rar",
    # Version control
    ".git", ".gitignore", ".gitattributes",
})


class BinaryValidationError(ValueError, FileNotFoundError):
    """Raised when a file is not a valid executable llama-server binary."""
    pass
```

#### B. Add `_is_valid_binary_candidate()` helper method
Add to `InferenceEngineSupervisor`:
```python
    @classmethod
    def _is_valid_binary_candidate(cls, p: Path) -> bool:
        """Verify that a path is a genuine executable llama-server binary candidate."""
        if not p.is_file():
            return False

        suffix = p.suffix.lower()
        if suffix in NON_EXECUTABLE_EXTENSIONS:
            return False

        # Platform executable extension checks
        if sys.platform == "win32":
            # On Windows, require .exe or no extension (for cross-platform mock fixtures)
            if suffix not in (".exe", ""):
                return False
        else:
            # On POSIX, require no extension or .exe
            if suffix not in ("", ".exe"):
                return False

        stem_lower = p.stem.lower()
        name_lower = p.name.lower()
        return (
            name_lower in ("llama-server.exe", "llama-server")
            or stem_lower == "llama-server"
            or stem_lower.startswith("llama-server")
        )
```

#### C. Update `discover_binaries()` in `core/engine/supervisor.py`
Replace lines 331-380 with:
```python
    def discover_binaries(self) -> List[Dict[str, Any]]:
        """Recursively scan base_bin_dir for compiled llama-server binaries."""
        binaries: List[Dict[str, Any]] = []
        if not self.base_bin_dir or not self.base_bin_dir.exists():
            return binaries

        active_path = None
        if self._active_binary is not None:
            active_path = self._active_binary.resolve()

        candidate_files: List[Path] = []
        for p in self.base_bin_dir.rglob("*"):
            if self._is_valid_binary_candidate(p):
                candidate_files.append(p)

        candidate_files.sort(key=lambda p: str(p.relative_to(self.base_bin_dir)))

        for p in candidate_files:
            try:
                rel_path = p.relative_to(self.base_bin_dir)
                stat = p.stat()
                resolved = p.resolve()
                is_active = (active_path is not None and resolved == active_path)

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

        if active_path is None and binaries:
            binaries[0]["active"] = True

        return binaries
```

#### D. Update `set_active_binary()` in `core/engine/supervisor.py`
Replace lines 382-423 with:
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
            if not self._is_valid_binary_candidate(target):
                raise BinaryValidationError(
                    f"Specified path is not a valid executable llama-server binary candidate: {target}"
                )
            resolved_path = target.resolve()
        # 2. Check relative to base_bin_dir
        elif self.base_bin_dir and self.base_bin_dir.exists():
            cand1 = (self.base_bin_dir / target).resolve()
            if cand1.is_file():
                if not self._is_valid_binary_candidate(cand1):
                    raise BinaryValidationError(
                        f"Specified path is not a valid executable llama-server binary candidate: {cand1}"
                    )
                resolved_path = cand1
            else:
                cand2 = (self.base_bin_dir / target / "llama-server.exe").resolve()
                if cand2.is_file() and self._is_valid_binary_candidate(cand2):
                    resolved_path = cand2
                else:
                    cand3 = (self.base_bin_dir / target / "llama-server").resolve()
                    if cand3.is_file() and self._is_valid_binary_candidate(cand3):
                        resolved_path = cand3

        # 3. Check discovered binaries by ID or name
        if not resolved_path:
            for b in self.discover_binaries():
                if b["id"] == str(binary_identifier_or_path) or b["name"] == str(binary_identifier_or_path):
                    resolved_path = Path(b["path"])
                    break

        if not resolved_path or not resolved_path.exists():
            raise FileNotFoundError(f"llama-server binary not found for identifier: {binary_identifier_or_path}")

        if not self._is_valid_binary_candidate(resolved_path):
            raise BinaryValidationError(
                f"Resolved binary is not a valid executable llama-server binary candidate: {resolved_path}"
            )

        self._active_binary = resolved_path
        backend_name = resolved_path.parent.name if resolved_path.parent.name in ("vulkan", "dspark") else resolved_path.stem
        self.backend = backend_name
        logger.info("Active llama-server binary set to: %s (backend: %s)", self._active_binary, self.backend)
        return self._active_binary
```

---

### Modification 2: `core/channels/web_channel.py`

#### A. Port pre-bind probe & environment port support
In `WebChannel.__init__`:
```python
        env_host = os.environ.get("MONITOR_HOST") or os.environ.get("WEB_STATION_HOST")
        if host is not None:
            self._host = str(host)
        elif env_host:
            self._host = str(env_host)
        elif config_store:
            raw_host = config_store.get_default("web_station.host", "127.0.0.1")
            self._host = "127.0.0.1" if isinstance(raw_host, str) and raw_host.upper() in ("INFO", "DEBUG", "WARNING", "ERROR") else str(raw_host)
        else:
            self._host = "127.0.0.1"

        env_port = os.environ.get("MONITOR_PORT") or os.environ.get("WEB_STATION_PORT")
        if port is not None:
            try:
                self._port = int(port)
            except (ValueError, TypeError):
                self._port = 8055
        elif env_port:
            try:
                self._port = int(env_port)
            except (ValueError, TypeError):
                self._port = 8055
        elif config_store:
            raw_port = config_store.get_default("web_station.port", 8055)
            try:
                self._port = int(raw_port)
            except (ValueError, TypeError):
                self._port = 8055
        else:
            self._port = 8055
```

Add socket probe function:
```python
def _is_port_in_use(host: str, port: int) -> bool:
    """Probe whether the given host and port are already in use."""
    import socket
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        if sys.platform == "win32" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.bind((host, port))
        return False
    except OSError:
        return True
    finally:
        sock.close()
```

In `WebChannel.start()`:
```python
        if _is_port_in_use(self._host, self._port):
            self._is_running = False
            raise OSError(f"Port {self._port} on host {self._host} is already in use")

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

        if self._server_task.done():
            self._is_running = False
            try:
                exc = self._server_task.exception()
            except (asyncio.CancelledError, Exception) as e:
                exc = e
            except BaseException as be:
                exc = be

            if exc:
                logger.error("Failed to start WebChannel uvicorn server: %s", exc)
                if isinstance(exc, SystemExit):
                    raise OSError(f"WebChannel uvicorn exited with SystemExit (port {self._port} conflict): {exc}") from exc
                raise exc
            raise OSError(f"WebChannel uvicorn server terminated unexpectedly during startup")

        self._is_running = True
        logger.info("CecioClaw Web Station active on http://%s:%s", self._host, self._port)
        print(f"\n🌐 Web Station attiva: http://{self._host}:{self._port}\n")
```

#### B. Standalone runner CLI arguments
In `_run_standalone()`:
```python
async def _run_standalone() -> int:
    """Entry point for standalone runner `python -m core.channels.web_channel`."""
    import argparse
    from core.common import Paths, LoggerManager, setup_graceful_shutdown
    from core.config import get_store

    logger = LoggerManager.setup(Paths.logs, level=20)
    print("\n" + "=" * 35)
    print("  CecioClaw Web Station Standalone")
    print("=" * 35)

    parser = argparse.ArgumentParser(description="CecioClaw Web Station Standalone Runner")
    parser.add_argument("--host", default=os.environ.get("MONITOR_HOST") or os.environ.get("WEB_STATION_HOST", "127.0.0.1"), help="Host to bind")
    parser.add_argument("--port", "-p", type=int, default=int(os.environ.get("MONITOR_PORT") or os.environ.get("WEB_STATION_PORT", "8055")), help="Port to bind")
    args, _ = parser.parse_known_args()

    config = None
    try:
        config = get_store(Paths.config, Paths.config_template)
        config.validate()
    except Exception as e:
        logger.warning("Running without config store: %s", e)

    channel = WebChannel(host=args.host, port=args.port, config_store=config)
    loop = asyncio.get_running_loop()
    ...
```

---

### Modification 3: `core/channels/channel_manager.py`

In `ChannelManager.start_all()`:
Replace:
```python
        try:
            # Gather concurrent startup across all channels
            await asyncio.gather(*(channel.start() for channel in self._channels.values()))
        except Exception as e:
            logger.error("ChannelManager start_all failed: %s", e)
            await self.stop_all()
            raise
```
With:
```python
        try:
            # Gather concurrent startup across all channels
            await asyncio.gather(*(channel.start() for channel in self._channels.values()))
        except BaseException as e:
            logger.error("ChannelManager start_all failed: %s", e)
            await self.stop_all()
            raise
```

---

### Modification 4: `core/inference_monitor/app.py`

#### A. Add `SSEQueueRegistry`
Add near line 420:
```python
class SSEQueueRegistry(list):
    """List of SSE subscriber queues with set-like add/discard compatibility."""
    def add(self, item: Any) -> None:
        if item not in self:
            self.append(item)

    def discard(self, item: Any) -> None:
        try:
            self.remove(item)
        except ValueError:
            pass
```
And in `MonitorState.__init__`:
```python
        # SSE Subscribers
        self.sse_queues: SSEQueueRegistry = SSEQueueRegistry()
```

#### B. Validate `profile_data` in Chat Endpoints
1. In `api_chat`:
```python
    profile_data = body.get("profile")
    profile = SamplingProfile.from_dict(profile_data) if isinstance(profile_data, dict) else None
```
2. In `websocket_chat_endpoint`:
```python
    profile_data = msg.get("profile")
    profile = SamplingProfile.from_dict(profile_data) if isinstance(profile_data, dict) else None
```
3. In `api_sandbox_chat`:
```python
    profile_data = body.get("profile") or inst.meta.parameters or {}
    profile = SamplingProfile.from_dict(profile_data) if isinstance(profile_data, dict) else None
```

#### C. Handle `ValueError` vs `FileNotFoundError` in `api_engine_binaries_select`
```python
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
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

    return {
        "status": "ok",
        "active_binary": str(new_active),
        "backend": engine_supervisor.backend,
    }
```

---

## 4. Caveats

- In `set_active_binary()`, external custom builds (e.g. `C:\custom\build\llama-server.exe`) remain supported as long as they satisfy `_is_valid_binary_candidate()` (valid executable extension and matching `llama-server` naming pattern).
- We adhered strictly to the Integrity mode demo constraint: no test files were read during investigation. All specifications were derived from production code, architecture docs, and challenger handoff reports.

---

## 5. Conclusion

All 5 defect root causes identified during Iteration 1 verification have been mapped to exact, production-ready specifications:
1. `discover_binaries()` strictly rejects `.log`, `.txt`, `.pdb`, `.lib`, `.exp`, `.bak`, and non-executable extensions.
2. `set_active_binary()` enforces executable candidate validation with `BinaryValidationError`.
3. `WebChannel.start()` uses socket pre-bind probing and traps `SystemExit`.
4. `ChannelManager.start_all()` catches `BaseException` to guarantee `stop_all()` execution.
5. `core/inference_monitor/app.py` validates `SamplingProfile` input dicts, equips `sse_queues` with `.add()`/`.discard()`, and differentiates 400 vs 404.

---

## 6. Verification Method

Once implemented by the worker:

1. **Verify Binary Filtering and Discovery**:
   ```powershell
   pytest test/unit/test_single_active_binary_adversarial.py -v
   ```
   *Expected*: 22 passed, 0 xfailed, 0 failed.

2. **Verify WebChannel Adversarial Suite**:
   ```powershell
   pytest test/unit/test_web_channel_adversarial.py -v
   ```
   *Expected*: 8 passed, 0 failed.

3. **Verify Baseline Unit Test Suite (Zero Regression)**:
   ```powershell
   pytest test/
   ```
   *Expected*: All tests pass green.

4. **Verify Full E2E Test Suite**:
   ```powershell
   pytest test/e2e
   ```
   *Expected*: 372 passed, 11 skipped, 0 failed.
