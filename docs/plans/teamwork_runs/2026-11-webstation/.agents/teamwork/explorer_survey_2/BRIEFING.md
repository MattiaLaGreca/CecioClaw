# BRIEFING — 2026-11-13T19:40:00Z

## Mission
Survey Domain 2 for CecioClaw: SandboxAgentRunner, REACT loop, Tool execution isolation (ToolDispatcher, ToolExecutionContext, SecurityGuard), session saving, and Sandbox File Explorer APIs.

## 🔒 My Identity
- Archetype: explorer
- Roles: investigation, synthesis
- Working directory: c:\Users\matti\Desktop\CecioClaw
- State folder: c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\explorer_survey_2\
- Original parent: fdeb2485-73e1-4e05-b7d0-9b7321465ca1
- Milestone: Phase 0 Survey (Domain 2: SandboxAgentRunner & Sandbox File Explorer API)

## 🔒 Key Constraints
- Read-only investigation — do NOT implement
- Integrity mode: demo. DO NOT read test source code (e.g. `test/**`, `test/e2e/**`). Investigate ONLY production code, docs, configuration files, and specs.
- Write only to state folder: .agents/teamwork/explorer_survey_2/

## Current Parent
- Conversation ID: fdeb2485-73e1-4e05-b7d0-9b7321465ca1
- Updated: not yet

## Investigation State
- **Explored paths**:
  - `core/sandbox/manager.py`
  - `core/security/context.py`, `core/security/security_guard.py`, `core/security/security_service.py`
  - `core/common/path_resolver.py`
  - `core/dispatcher/dispatcher.py`, `core/dispatcher/tool_loader.py`, `core/dispatcher/base_tool.py`
  - `tools/finanza/tool.py`, `tools/finanza/finance_tracker.py`, `tools/finanza/lib.py`
  - `core/system_tools/write_file/tool.py`, `read_file/tool.py`, `list_directory/tool.py`
  - `core/engine/executor.py`, `core/engine/engine_manager.py`, `core/subagents/runner.py`, `core/engine/session_writer.py`
  - `core/inference_monitor/app.py`
  - `sessions/RiccBot/*.jsonl`
- **Key findings**:
  - `SandboxManager` is present in `core/sandbox/manager.py` managing creation, cloning, metadata (`meta.json`), blackboard (`blackboard.md`), and workspace seeding.
  - `SandboxAgentRunner` does NOT exist yet. Current endpoint `/api/sandbox/chat` in `app.py` only does single-turn `provider_router.route_and_complete` without tool execution or REACT loop.
  - Isolation enforcement is already fully supported by `SecurityGuard.assert_sandbox_safe` and `SecurityService.resolve_and_authorize` using `ToolExecutionContext(is_sandbox=True, workspace_dir=...)`.
  - In `finanza`, `FinanceTracker(base_dir=ws_dir)` isolates data, but `lib.py` line 186 currently points `csv` to `base_path / 'transactions.csv'`. Supporting `workspace/data/Contabilità/transactions.csv` requires `lib.py` or `FinanceTracker` to detect `data/Contabilità` if present or configured.
  - No File Explorer APIs exist in `app.py` yet (missing `/api/sandboxes/{sandbox_id}/workspace/files` and `/api/sandboxes/{sandbox_id}/workspace/file`).
  - Session saving for benchmarks in sandboxes should save as `.json` in `sandboxes/<sandbox_id>/sessions/<nome_benchmark>.json` containing full transcription, tool calls, and results.
- **Unexplored areas**: None for Domain 2. All files in scope examined.

## Key Decisions Made
- Analyzed production codebase and specs.
- Formulated clear architectural design for `SandboxAgentRunner` and File Explorer endpoints.
- Authoring `handoff.md`.

## Artifact Index
- BRIEFING.md — persistent memory
- progress.md — liveness heartbeat
- handoff.md — final survey report
