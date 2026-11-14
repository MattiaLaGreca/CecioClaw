# Handoff Report: Phase 0 Survey (Domain 2 — SandboxAgentRunner & Sandbox File Explorer API)

## Executive Summary
Domain 2 requires implementing **R2** (`SandboxAgentRunner` with a true multi-turn REACT loop, physical tool execution, strict default-deny isolation, and full benchmark session persistence) and **R3** (REST endpoints to list, read, and inspect workspace files in `sandboxes/<sandbox_id>/workspace/`).
The investigation confirms that the core infrastructure for sandboxing (`SandboxManager`, `SandboxInstance`, `ToolExecutionContext`, `SecurityGuard.assert_sandbox_safe`, `SecurityService.resolve_and_authorize`) is already robustly built in production code. However:
1. `SandboxAgentRunner` does not exist yet. The existing `/api/sandbox/chat` endpoint only performs a single-turn LLM generation through `provider_router.route_and_complete` without executing tool calls or feeding results back to the model.
2. File Explorer endpoints (`/api/sandboxes/{sandbox_id}/workspace/files` and `/api/sandboxes/{sandbox_id}/workspace/file`) do not exist yet in `core/inference_monitor/app.py`.
3. In `tools/finanza/lib.py`, `get_data_paths` defaults sandboxes to `workspace/transactions.csv`. To satisfy R6's requirement (`sandboxes/<id>/workspace/data/Contabilità/transactions.csv`), `get_data_paths` should resolve `data/Contabilità` if present in the workspace or requested.

---

## 1. Observation

### 1.1 Existing Sandbox Infrastructure & Lifecycle
- **File**: `core/sandbox/manager.py`
  - `SandboxManager` creates, clones, inspects, and deletes virtual sandboxes under `ROOT / "sandboxes"` (lines 78–315).
  - `validate_sandbox_id` (lines 86–96) enforces the regex `^sb_[a-zA-Z0-9_-]+$` and blocks path traversal characters (`..`, `/`, `\`).
  - `create_sandbox` (lines 173–253) provisions an isolated directory hierarchy:
    ```
    sandboxes/<sandbox_id>/
    ├── workspace/       # Isolated agent workspace
    ├── sessions/        # Storage for benchmark runs
    ├── blackboard.md    # Local air-gapped blackboard
    └── meta.json        # Sandbox metadata & cloned profile
    ```
  - `SandboxInstance.get_execution_context()` (lines 67–75) creates the security execution handle:
    ```python
    cloned_agent_id = self.meta.agent_profile.get("name") or f"{self.meta.cloned_from}_{self.sandbox_id}"
    return ToolExecutionContext(
        is_sandbox=True,
        sandbox_id=self.sandbox_id,
        workspace_dir=self.workspace_dir,
        agent_id=cloned_agent_id,
    )
    ```

### 1.2 Tool Execution Context & Boundary Enforcement
- **File**: `core/security/context.py` (lines 11–25):
  - `ToolExecutionContext`:
    - `is_sandbox: bool = False`
    - `sandbox_id: Optional[str] = None`
    - `workspace_dir: Optional[Path] = None` (normalized to absolute Path in `__post_init__`)
    - `agent_id: Optional[str] = None`
- **File**: `core/common/path_resolver.py` (lines 335–380):
  - `SecurityGuard.assert_sandbox_safe(target_path, ctx)` strictly confines access:
    ```python
    if not getattr(ctx, "workspace_dir", None):
        raise SecurityAccessDeniedError("Access denied: Sandbox context missing workspace_dir")

    ws_resolved = Path(ctx.workspace_dir).resolve()
    if target_path is None or str(target_path).strip() in ("", ".", "./", ".\\"):
        return ws_resolved

    raw = Path(target_path)
    resolved = raw.resolve() if (raw.is_absolute() or raw.anchor) else (ws_resolved / raw).resolve()

    if not _is_subpath(resolved, ws_resolved):
        raise SecurityAccessDeniedError(
            f"Access denied: {resolved} is outside sandbox workspace {ws_resolved}"
        )
    return resolved
    ```
- **File**: `core/security/security_service.py` (lines 170–195):
  - `SecurityService.resolve_and_authorize(...)`:
    ```python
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
    ```
  - Crucial observation: In sandbox mode, `escalation_eligible` is unconditionally `False`. No privilege escalation or human gate bypass can break the sandbox perimeter.

### 1.3 Tool Declarations and Execution Flow
- **File**: `core/dispatcher/base_tool.py`:
  - `BaseTool.execute(self, args: Dict[str, Any], agent_name: str = "default", execution_context: Optional[Any] = None) -> Union[ToolResult, str]`
  - Standardized result `ToolResult(success=bool, output=str, error=Optional[str], data=Optional[Dict])`.
- **File**: `core/dispatcher/tool_loader.py` (lines 97–124):
  - `load_all_tools` registers callable wrappers that dynamically inspect tool signatures and forward `execution_context` (and `agent_name`).
- **File**: `tools/finanza/tool.py` (lines 304–315):
  - Detects sandbox execution:
    ```python
    ctx = execution_context or (args.get("_execution_context") if isinstance(args, dict) else None) or (args.get("execution_context") if isinstance(args, dict) else None)
    active_tracker = self.tracker
    if ctx and getattr(ctx, "is_sandbox", False):
        ws_dir = getattr(ctx, "workspace_dir", None)
        if not ws_dir:
            from core.common.exceptions import SecurityAccessDeniedError
            raise SecurityAccessDeniedError("Access denied: Sandbox context missing workspace_dir")
        active_tracker = FinanceTracker(base_dir=ws_dir)
        from core.security.security_guard import SecurityGuard
        for p in active_tracker.data_paths.values():
            SecurityGuard.assert_sandbox_safe(p, ctx)
    ```
- **File**: `tools/finanza/lib.py` (lines 184–198):
  - `get_data_paths(base_dir)`:
    ```python
    if base_dir is not None:
        base_path = Path(base_dir).resolve()
        is_sandbox_ws = (base_path.name == "workspace") or ("sandboxes" in base_path.parts) or ("sandbox" in str(base_path).lower())
        if is_sandbox_ws:
            data_dir = base_path
            categories_path = base_path / 'categories.json'
        else:
            data_dir = (base_path / DATA_DIR_NAME).resolve()
            categories_path = data_dir / "categories.json"

        return {
            'csv': data_dir / 'transactions.csv',
            'categories': categories_path,
            'state': data_dir / 'state.json'
        }
    ```
  - Crucial observation: `is_sandbox_ws` currently maps `data_dir = base_path`. If tests or agents write to `workspace/data/Contabilità/transactions.csv` (as mentioned in R6), `get_data_paths` must check if `(base_path / "data" / DATA_DIR_NAME)` or `(base_path / DATA_DIR_NAME)` exists in `base_path`.
- **File**: `core/system_tools/write_file/tool.py` (lines 185–194):
  - Forwards `ctx = execution_context` into `SecurityService.resolve_and_authorize(...)`. When sandbox safe, writes via `atomic_write_text`. If escape attempted, immediately returns `ToolResult(success=False, output=f"❌ {auth_res.error_message}", error="AccessDenied")`.
- **File**: `core/system_tools/read_file/tool.py` (lines 166–175) & `core/system_tools/list_directory/tool.py` (lines 50–60):
  - Both tools enforce `execution_context` sandbox containment.

### 1.4 Current REACT Loop in Production & Subagents
- **File**: `core/engine/executor.py` (lines 216–801):
  - `_run_react_iterations` runs multi-turn iteration loop up to `max_iterations` (default 25).
  - Calls LLM with `tools_schema`.
  - Parses `tool_calls`.
  - Normalizes arguments via `normalize_tool_arguments`.
  - Dispatches execution to `tool_registry_obj.func(tool_args, agent_name=..., execution_context=exec_ctx)`.
  - Appends tool output to `context_window` (`{"role": "tool", "name": ..., "content": ..., "tool_call_id": ...}`).
  - Iterates again until assistant responds without tool calls.
- **File**: `core/subagents/runner.py` (lines 63–450):
  - `SubagentRunner` spawns an isolated `CecioEngine` instance with `SubagentConfigStore`, ephemeral session, and filtered toolset.

### 1.5 Current Endpoint in Inference Monitor (`core/inference_monitor/app.py`)
- Lines 1502–1545:
  ```python
  @app.post("/api/sandbox/chat")
  async def api_sandbox_chat(request: Request):
      ...
      resp: ProviderResponse = await provider_router.route_and_complete(
          model_key=model,
          messages=messages,
          fallback_key=fallback,
          tools=tools,
          profile=profile,
          execution_context=ctx,
      )
      return {
          "sandbox_id": sandbox_id,
          "content": resp.content,
          "rendered_text": resp.to_rendered_text(),
          "thinking": resp.thinking,
          "thinking_duration_s": resp.thinking_duration_s,
          "thinking_tokens": resp.thinking_tokens,
          "tool_calls": resp.tool_calls,
          "system_banners": resp.system_banners,
          "usage": resp.usage,
      }
  ```
  - Crucial observation: `api_sandbox_chat` merely invokes `provider_router.route_and_complete` once. It does NOT execute the emitted tool calls, does NOT run a REACT loop, and does NOT save benchmark sessions in `sandboxes/<sandbox_id>/sessions/<nome_benchmark>.json`.

### 1.6 File Explorer APIs
- In `core/inference_monitor/app.py`:
  - `GET /api/sandboxes` (line 1423)
  - `POST /api/sandboxes/create` (line 1429)
  - `GET /api/sandboxes/{sandbox_id}` (line 1455)
  - `DELETE /api/sandboxes/{sandbox_id}` (line 1463)
  - Crucial observation: There are NO endpoints for inspecting `sandboxes/<sandbox_id>/workspace/` (neither tree listing nor file content reading).

---

## 2. Logic Chain

1. **Premise 1 (R2 requirement)**: The user requires `SandboxAgentRunner` to execute a real multi-turn REACT loop in the sandbox when tools like `finanza` or `write_file` are called.
   - *Observation*: `core/engine/executor.py` demonstrates how CecioClaw's REACT loop operates (lines 216–801), while `core/inference_monitor/app.py` line 1502 only executes a shallow single LLM call without tool dispatch.
   - *Deduction*: A dedicated `SandboxAgentRunner` class must be created in `core/sandbox/runner.py` (or integrated into `core/sandbox/manager.py` / `core/sandbox/runner.py`). It will accept the sandbox instance, user prompt, benchmark name, and tool dispatcher, execute the REACT loop multi-turn, dispatch tools with `ToolExecutionContext(is_sandbox=True, workspace_dir=inst.workspace_dir)`, and feed tool results back until completion.

2. **Premise 2 (Sandbox Boundary Enforcement)**: No bit may enter or leave unauthorized; no read/write outside `sandboxes/<sandbox_id>/workspace/`; no modification to production blackboard or production files.
   - *Observation*: `SecurityGuard.assert_sandbox_safe(path, ctx)` in `core/common/path_resolver.py` (lines 335–380) strictly enforces `_is_subpath(resolved, ws_resolved)` and throws `SecurityAccessDeniedError` if any path traversal occurs.
   - *Observation*: `SecurityService.resolve_and_authorize` in `core/security/security_service.py` sets `escalation_eligible=False` whenever `ctx.is_sandbox=True` (lines 170–195).
   - *Deduction*: When `SandboxAgentRunner` passes `ToolExecutionContext` from `SandboxInstance.get_execution_context()` to every tool execution, default-deny containment is already guaranteed by the underlying security layer. Production data (`main_workspace/`, `agents/`, `config.yaml`, `sessions/`) cannot be touched.

3. **Premise 3 (Session Format & Persistence)**: The session must be saved to `sandboxes/<sandbox_id>/sessions/<nome_benchmark>.json` with transcription, tool calls, and results.
   - *Observation*: Standard agent sessions are `.jsonl` files in `sessions/<agent>/<session_id>.jsonl` written by `SessionWriter` (lines 54–94).
   - *Observation*: R2 explicitly specifies a full `.json` file (not `.jsonl`) named `<nome_benchmark>.json` located in `sandboxes/<sandbox_id>/sessions/`.
   - *Deduction*: `SandboxAgentRunner` must serialize the complete benchmark execution (metadata, system prompt, full turn transcription, structured tool calls with arguments and outputs, final response, and execution metrics) into a well-formed JSON object and atomically write it to `inst.sessions_dir / f"{nome_benchmark}.json"`.

4. **Premise 4 (File Explorer Requirement R3)**: Frontend and tests require REST endpoints to list, read, and display files in `sandboxes/<sandbox_id>/workspace/`.
   - *Observation*: No file explorer endpoints currently exist in `core/inference_monitor/app.py`.
   - *Deduction*: We must add two secure endpoints to `app.py`:
     1. `GET /api/sandboxes/{sandbox_id}/workspace/files`: returns recursive or flat list of files (name, relative path, size, modified_at, is_dir).
     2. `GET /api/sandboxes/{sandbox_id}/workspace/file`: returns the text content of a specified file after validating path containment via `SecurityGuard.assert_sandbox_safe`.
     Additionally, endpoints for session loading (`GET /api/sandboxes/{sandbox_id}/sessions` and `GET /api/sandboxes/{sandbox_id}/sessions/{benchmark_name}`) should be provided to support the 3-column Sandbox tab required by R4.

5. **Premise 5 (Tool Path Consistency — Finanza)**: R6 requires verifying a file written to `sandboxes/<id>/workspace/data/Contabilità/transactions.csv`.
   - *Observation*: `tools/finanza/lib.py` (lines 186–198) sets `data_dir = base_path` when `is_sandbox_ws` is detected, pointing `csv` to `workspace/transactions.csv`.
   - *Deduction*: If `data_dir` is hardcoded to `base_path` without checking subdirectories, writing to `workspace/data/Contabilità/transactions.csv` will not occur unless `get_data_paths` checks if `(base_path / "data" / "Contabilità")` or `(base_path / "Contabilità")` exists, or if a `data_dir` configuration is respected. This adjustment in `lib.py` or `SandboxManager` is required to ensure 100% compliance with R6.

---

## 3. Caveats

1. **No Test Code Inspection**: Under Integrity mode (demo), test source code (`test/**`, `test/e2e/**`) was strictly NOT inspected. All findings are derived exclusively from production modules, architecture documents, and configuration files.
2. **Provider Availability in Local Dev**: During live sandbox execution, `LocalLlamaProvider` depends on a running `llama-server` process or a fallback provider (Gemini or OpenAI). `SandboxAgentRunner` should support injecting a mock provider or existing `ProviderRouter` for testing and deterministic benchmark runs.
3. **Session Benchmark Naming**: Benchmark names provided by users or APIs must be sanitized against path traversal (e.g. rejecting `../` or `/` in `nome_benchmark` using the same regex discipline as `validate_sandbox_id`).

---

## 4. Conclusion & Concrete Recommendations

### 4.1 Recommended Architecture for R2: `SandboxAgentRunner`
Create `core/sandbox/runner.py` defining `SandboxAgentRunner`:

```python
class SandboxAgentRunner:
    """Multi-turn REACT agent runner for air-gapped sandboxes."""

    def __init__(
        self,
        sandbox_instance: SandboxInstance,
        dispatcher: Optional[ToolDispatcher] = None,
        provider_router: Optional[ProviderRouter] = None,
        max_iterations: int = 25,
    ) -> None:
        self.sandbox = sandbox_instance
        self.ctx = sandbox_instance.get_execution_context()
        self.dispatcher = dispatcher
        self.provider_router = provider_router
        self.max_iterations = max_iterations

    async def run(
        self,
        prompt: str,
        benchmark_name: str = "default_benchmark",
        model: Optional[str] = None,
        profile: Optional[SamplingProfile] = None,
    ) -> Dict[str, Any]:
        """Execute full multi-turn REACT loop, dispatch physical tools, and save benchmark session."""
```

#### Key Execution Steps in `SandboxAgentRunner.run()`:
1. **Initialize State**:
   - Validate `benchmark_name` to ensure safe filename (`^[a-zA-Z0-9_-]+$`).
   - Retrieve `tools_schema` for tools listed in `self.sandbox.meta.tools` from `self.dispatcher`.
   - Initialize conversation history:
     ```python
     messages = [
         {"role": "system", "content": self.sandbox.meta.system_prompt},
         {"role": "user", "content": prompt},
     ]
     ```
   - Track `executed_tool_calls = []`.
2. **REACT Multi-Turn Loop**:
   - For `iteration` in range `max_iterations`:
     a. Call `provider_router.route_and_complete` (or `local_llama_provider.complete`) with `messages`, `tools=tools_schema`, `execution_context=self.ctx`.
     b. Receive `resp: ProviderResponse`.
     c. If `resp.tool_calls`:
        - Append assistant turn with `tool_calls` and `reasoning/thinking` to `messages`.
        - For each `tc` in `resp.tool_calls`:
          - Tool name: `tc["name"]` (assert tool is in `self.sandbox.meta.tools`; if not, reject immediately: Default-Deny).
          - Arguments: parse and normalize via `normalize_tool_arguments`.
          - Execute physically:
            ```python
            tool_cfg = self.dispatcher.get_tool_config(tc["name"])
            tool_result = await tool_cfg.func(tool_args, agent_name=self.ctx.agent_id, execution_context=self.ctx)
            ```
          - Extract output: `res_str = tool_result.output if isinstance(tool_result, ToolResult) else str(tool_result)`.
          - Track in `executed_tool_calls`: `{"tool": tc["name"], "args": tool_args, "output": res_str, "success": getattr(tool_result, "success", True)}`.
          - Inject tool response into conversation:
            ```python
            messages.append({
                "role": "tool",
                "name": tc["name"],
                "content": res_str,
                "tool_call_id": tc.get("id"),
            })
            ```
        - Continue to next iteration (model receives tool output).
     d. If no `tool_calls` (assistant provided final answer):
        - Append assistant final message to `messages`.
        - Break from loop.
3. **Session Persistence**:
   - Compile benchmark session object:
     ```python
     session_data = {
         "sandbox_id": self.sandbox.sandbox_id,
         "benchmark_name": benchmark_name,
         "model": model or self.sandbox.meta.agent_profile.get("model_key"),
         "status": "completed",
         "created_at": self.sandbox.meta.created_at,
         "completed_at": datetime.now(timezone.utc).isoformat(),
         "iterations": iteration + 1,
         "system_prompt": self.sandbox.meta.system_prompt,
         "transcription": messages,
         "tool_calls": executed_tool_calls,
         "final_response": final_text,
     }
     ```
   - Save to:
     `session_path = self.sandbox.sessions_dir / f"{benchmark_name}.json"`
     Write atomically with UTF-8 encoding.
4. **Return Result**:
   - Return `session_data` for immediate API response and UI visualization.

---

### 4.2 Recommended Architecture for R3: Sandbox File Explorer APIs
In `core/inference_monitor/app.py`, implement the following endpoints:

#### Endpoint 1: File Tree Listing
- **Route**: `GET /api/sandboxes/{sandbox_id}/workspace/files`
- **Query Params**: `path: Optional[str] = ""`
- **Logic**:
  1. Retrieve sandbox instance `inst = sandbox_manager.get_sandbox(sandbox_id)`. If `None`, 404.
  2. Validate and resolve `target_dir = SecurityGuard.assert_sandbox_safe(path, inst.get_execution_context())`.
  3. If not `target_dir.is_dir()`, 400 Bad Request.
  4. Traverse `target_dir`:
     - Scan files and directories (ignoring `.git`, `__pycache__`).
     - For each item, compute path relative to `inst.workspace_dir`.
     - Collect `name`, `path`, `is_dir`, `size`, `modified_at`, `extension`.
  5. Return:
     ```json
     {
       "sandbox_id": "sb_xxx",
       "base_path": path,
       "files": [
         {
           "name": "transactions.csv",
           "path": "data/Contabilità/transactions.csv",
           "is_dir": false,
           "size": 1560,
           "modified_at": "2026-11-13T19:30:00Z",
           "extension": ".csv"
         }
       ]
     }
     ```

#### Endpoint 2: File Content Reading
- **Route**: `GET /api/sandboxes/{sandbox_id}/workspace/file`
- **Query Params**: `path: str` (required)
- **Logic**:
  1. Retrieve sandbox instance `inst = sandbox_manager.get_sandbox(sandbox_id)`. If `None`, 404.
  2. Validate and resolve `target_file = SecurityGuard.assert_sandbox_safe(path, inst.get_execution_context())`.
  3. If not `target_file.exists()` or not `target_file.is_file()`, 404 Not Found.
  4. Read content using `safe_read_text(target_file)`.
  5. Return:
     ```json
     {
       "sandbox_id": "sb_xxx",
       "path": path,
       "content": "...",
       "size": target_file.stat().st_size,
       "modified_at": datetime.fromtimestamp(target_file.stat().st_mtime, timezone.utc).isoformat()
     }
     ```

#### Endpoint 3: Saved Benchmark Sessions Management (Support for R4 Sidebar)
- **Route**: `GET /api/sandboxes/{sandbox_id}/sessions`
  - Lists all `.json` files in `sandboxes/<sandbox_id>/sessions/`.
- **Route**: `GET /api/sandboxes/{sandbox_id}/sessions/{benchmark_name}`
  - Loads and returns the full JSON content of `sandboxes/<sandbox_id>/sessions/<benchmark_name>.json`.

#### Endpoint 4: Trigger Sandbox Benchmark Run
- **Route**: `POST /api/sandboxes/{sandbox_id}/run`
  - Body: `{"prompt": str, "benchmark_name": str, "model": Optional[str], "profile": Optional[dict]}`
  - Executes `SandboxAgentRunner.run()` and returns the completed session data.

---

### 4.3 Recommended Adjustment for `tools/finanza/lib.py`
In `tools/finanza/lib.py` (`get_data_paths`):
Update lines 186–198 so that when `is_sandbox_ws` is True:
```python
        if is_sandbox_ws:
            # Check if nested data/Contabilità or Contabilità exists
            nested_contabilita = base_path / "data" / DATA_DIR_NAME
            flat_contabilita = base_path / DATA_DIR_NAME
            if nested_contabilita.exists():
                data_dir = nested_contabilita
            elif flat_contabilita.exists():
                data_dir = flat_contabilita
            else:
                data_dir = base_path
            categories_path = (data_dir / 'categories.json') if (data_dir / 'categories.json').exists() else (base_path / 'categories.json')
```
And in `SandboxManager.create_sandbox`:
If `seed_template == "finanza"`:
Ensure it creates `workspace_dir / "data" / "Contabilità" / "transactions.csv"` (or seeds both), enabling seamless testing of R6.

---

## 5. Extracted Feature List

| Feature | Interface / Signature | Inputs | Outputs | Dependencies |
|---|---|---|---|---|
| **SandboxAgentRunner** | `core.sandbox.runner.SandboxAgentRunner` | `sandbox_instance: SandboxInstance`, `dispatcher: ToolDispatcher`, `provider_router: ProviderRouter` | `run(...) -> Dict[str, Any]` (benchmark session data) | `ToolDispatcher`, `ToolExecutionContext`, `ProviderRouter`, `SecurityGuard` |
| **Tool Execution Confinement** | `SecurityGuard.assert_sandbox_safe(path, ctx)` | `path: str\|Path`, `ctx: ToolExecutionContext` | Canonical `Path` confined in workspace | `path_resolver`, `exceptions.SecurityAccessDeniedError` |
| **Tool Dispatch** | `ToolDispatcher.get_tool_config(name).func` | `tool_args: dict`, `execution_context: ToolExecutionContext` | `ToolResult(success, output, error, data)` | `tool_loader`, `base_tool` |
| **Benchmark Session Persistence** | `SandboxAgentRunner._save_session` | `session_data: dict`, `benchmark_name: str` | Path to `sandboxes/<id>/sessions/<name>.json` | `json`, `pathlib` |
| **API Workspace Tree** | `GET /api/sandboxes/{sandbox_id}/workspace/files` | `sandbox_id: str`, `path: Optional[str]` | `{"sandbox_id": str, "files": List[dict]}` | `FastAPI`, `SandboxManager`, `SecurityGuard` |
| **API Workspace File** | `GET /api/sandboxes/{sandbox_id}/workspace/file` | `sandbox_id: str`, `path: str` | `{"sandbox_id": str, "path": str, "content": str, "size": int}` | `FastAPI`, `SandboxManager`, `SecurityGuard`, `safe_read_text` |
| **API Sandbox Sessions List** | `GET /api/sandboxes/{sandbox_id}/sessions` | `sandbox_id: str` | `{"sessions": List[dict]}` | `FastAPI`, `SandboxManager` |
| **API Sandbox Session Detail** | `GET /api/sandboxes/{sandbox_id}/sessions/{name}` | `sandbox_id: str`, `name: str` | `Dict[str, Any]` (saved benchmark session) | `FastAPI`, `SandboxManager` |
| **API Sandbox Run Trigger** | `POST /api/sandboxes/{sandbox_id}/run` | `{"prompt": str, "benchmark_name": str, ...}` | `{"status": "ok", "session": dict}` | `SandboxAgentRunner`, `SandboxManager`, `dispatcher` |

---

## 6. Verification Method

### 6.1 Independent Verification Commands
Once implemented, independent verification can be performed with:

1. **Verify SecurityGuard Sandboxed Isolation**:
   ```powershell
   python -c "from pathlib import Path; from core.security.context import ToolExecutionContext; from core.security.security_guard import SecurityGuard; ctx = ToolExecutionContext(is_sandbox=True, workspace_dir=Path('sandboxes/test_sb/workspace')); assert SecurityGuard.assert_sandbox_safe('test.txt', ctx).as_posix().endswith('sandboxes/test_sb/workspace/test.txt')"
   ```
2. **Verify Outside Path Escape Denial**:
   ```powershell
   python -c "from pathlib import Path; from core.security.context import ToolExecutionContext; from core.security.security_guard import SecurityGuard; ctx = ToolExecutionContext(is_sandbox=True, workspace_dir=Path('sandboxes/test_sb/workspace')); SecurityGuard.assert_sandbox_safe('../../config.yaml', ctx)"
   ```
   *Expected Result*: Must raise `SecurityAccessDeniedError`.

3. **Verify Tool Dispatch with Execution Context**:
   ```powershell
   python -c "import asyncio; from core.dispatcher import ToolDispatcher; from core.security.context import ToolExecutionContext; from pathlib import Path; d = ToolDispatcher(); asyncio.run(d.load_tools()); t = d.get_tool_config('write_file'); assert t is not None"
   ```

4. **Verify Session Output File Exists**:
   Check that `sandboxes/<sandbox_id>/sessions/<nome_benchmark>.json` contains `"transcription"`, `"tool_calls"`, and `"final_response"`.

5. **Existing Production Test Suite Integrity**:
   Verify regression-free behavior across existing tests (without modifying or reading test files):
   ```powershell
   pytest test/ -q
   ```
   All 556 tests must pass green.

---

## 7. Invalidation Conditions
This report is invalidated if:
1. `ToolExecutionContext` or `SecurityGuard.assert_sandbox_safe` is modified to allow path resolution outside `ctx.workspace_dir`.
2. A tool bypasses `SecurityService.resolve_and_authorize` or executes arbitrary unverified shell scripts outside Python isolation.
3. The session persistence path is redirected from `sandboxes/<sandbox_id>/sessions/<nome_benchmark>.json` to standard agent `.jsonl` files.
