# Task Assignment: Survey Domain 2 (SandboxAgentRunner & Sandbox File Explorer API)

## Context
Survey Phase for CecioClaw Web Station and Sandbox Laboratory.

## Scope & Objective
Investigate existing codebase for:
1. R2: Existing sandbox execution, runner, REACT loop, `ToolDispatcher`, `ToolExecutionContext`, `SecurityGuard` (Default-Deny), how tools (`finanza`, `write_file`, etc.) are declared and executed. How workspace directory isolation is enforced, how session saving works or should work (`sandboxes/<sandbox_id>/sessions/<nome_benchmark>.json` with transcription, tool calls, and results).
2. R3: Existing file explorer APIs or workspace manipulation endpoints, and how to list, read, and display files in `sandboxes/<sandbox_id>/workspace/`.
3. Check relevant docs, core agent loop, tool execution context, and sandbox structures in the repo.

## HARD CONSTRAINT (Integrity mode: demo)
DO NOT read test source code (e.g. `test/**`, `test/e2e/**`) to understand expected behaviour. Investigate ONLY production code, docs, configuration files, and specs.

## Output
Write your findings to `handoff.md` in your state folder (`.agents/teamwork/explorer_survey_2/handoff.md`). Include:
- Current architecture and file locations
- Concrete recommendations for R2 and R3
- Extracted feature list with inputs, outputs, interfaces, and dependencies
