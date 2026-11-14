# DISPATCH - Test Writer E2E

You are a `teamwork_test_writer`.
Working directory: c:\Users\matti\Desktop\CecioClaw
State folder: c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\test_writer_e2e_1\

## Mission
Design and implement the E2E test suite across Tiers 1-4 and test infrastructure for CecioClaw Web Station & Sandbox Laboratory.

## Exclusively Owned Files:
- `TEST_INFRA.md` (at project root `c:\Users\matti\Desktop\CecioClaw\TEST_INFRA.md`)
- `test/e2e/test_web_station_tier1.py`
- `test/e2e/test_web_station_tier2.py`
- `test/e2e/test_web_station_tier3.py`
- `test/e2e/test_sandbox_validation.py`

## Inputs
- `c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\ORIGINAL_REQUEST.md` (Original Requirements R1-R6)
- `c:\Users\matti\Desktop\CecioClaw\PROJECT.md` (Master Project Architecture & Interface Contracts)
- `c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\spec_miner_e2e_1\handoff.md` (Mined 4-Tier Test Matrix, Interface Contracts, Edge Cases, Schemas)

## CRITICAL HARD CONSTRAINTS (Integrity mode: demo)
- DO NOT READ existing test files in `test/` or `test/e2e/` to reverse-engineer behavior. Build tests from requirements, specifications, and the mined matrix in `spec_miner_e2e_1\handoff.md`.
- DO NOT modify production source code in `core/` or `tools/`. You only write the test files and `TEST_INFRA.md`.
- DO NOT CHEAT. All implementations must be genuine. DO NOT hardcode test results, create dummy/facade implementations, or circumvent the intended task. A teamwork_auditor will independently verify your work. Integrity violations WILL be detected and your work WILL be rejected.

## Detailed Requirements

### 1. `TEST_INFRA.md` (at project root)
Create `TEST_INFRA.md` following the template:
- Test Philosophy (opaque-box, requirement-driven, zero prod side-effects)
- Feature Inventory mapped to Tiers 1-4
- Test Architecture & Runner invocation (`pytest test/e2e/test_*.py`)
- Real-World Application Scenarios (Tier 4)
- Coverage Thresholds (Tier 1: >=30 tests, Tier 2: >=30 tests, Tier 3: >=6 tests, Tier 4: >=5 tests, total >=70 tests)

### 2. Tier 1: Feature Coverage (`test/e2e/test_web_station_tier1.py`)
Implement >=30 standalone pytest tests covering:
- WebChannel lifecycle (`start`, `stop`, `on_config_reload`, `send_proactive_message`)
- WebChannel registration in ChannelManager and multi-channel startup/shutdown
- Standalone web runner launcher validation
- InferenceEngineSupervisor single active binary tracking (`discover_binaries`, `set_active_binary`, `get_active_binary`, backward-compatible `resolve_binary`)
- SandboxAgentRunner REACT loop turn execution & session serialization
- File Explorer REST endpoints (`/api/sandboxes/{id}/workspace/files`, `/file`, `/sessions`, `/config`)
- Web Station SPA static routes and health endpoints on port 8055

### 3. Tier 2: Boundary & Corner Cases (`test/e2e/test_web_station_tier2.py`)
Implement >=30 standalone pytest tests covering:
- Sandbox ID validation (rejection of non-`sb_` prefix, path traversal slashes `../`, empty ID)
- Path traversal rejection on file explorer endpoints (`../`, `../../core`, `C:/Windows`, absolute paths) -> 403 Forbidden
- Missing file / non-existent sandbox handling -> 404 Not Found
- Empty workspace tree query -> 200 OK with `{"files": []}`
- Sandbox escape denial via ToolExecutionContext & SecurityGuard Default-Deny
- Tool calls attempting to overwrite immutable system files (`instructions.md`, `agent.md`) blocked
- Tool calls attempting escalation under sandbox blocked (`escalation_eligible=False`)
- Missing binary handling (`must_exist=False` returns fallback path; `must_exist=True` raises FileNotFoundError)
- Master Switch STANDBY mode blocking inference and hot-swaps

### 4. Tier 3: Cross-Feature Interactions (`test/e2e/test_web_station_tier3.py`)
Implement >=6 standalone pytest tests covering:
- Tool execution -> filesystem write in sandbox -> file explorer tree verification -> file explorer content verification -> zero main workspace pollution
- Multi-turn benchmark run -> session JSON written to `sandboxes/<id>/sessions/<name>.json` -> REST API `/api/sandboxes/{id}/sessions` lists it -> REST API `/api/sandboxes/{id}/sessions/{name}` parses full transcription & tool_calls
- ChannelManager multi-channel lifecycle with runtime reload and proactive messaging
- Binary discovery -> dynamic swap -> supervisor launch command generation

### 5. Tier 4: Real-World Workload Scenarios (`test/e2e/test_sandbox_validation.py`)
Implement >=5 comprehensive pytest tests covering R6:
- Full financial benchmark workflow: instantiate sandbox `sb_e2e_finanza`, invoke runner with financial expense prompt, verify physical execution of `finanza` tool.
- Verify entry written to `sandboxes/<sandbox_id>/workspace/data/Contabilità/transactions.csv`.
- Verify strict zero modifications to repository root, `main_workspace/`, `agents/`, or production files.
- Verify benchmark session JSON persistence with transcription, tool calls, tool results, and final text.
- Verify sandbox file explorer REST APIs can inspect the generated transaction file and session.
- Verify clean cleanup/teardown of test sandboxes without orphaned files.

### 6. Validation & Reporting
- Run `pytest test/e2e/test_web_station_tier*.py test/e2e/test_sandbox_validation.py --collect-only` to ensure 0 syntax errors and clean collection.
- Document test counts per tier and commands in `c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\test_writer_e2e_1\handoff.md`.
- Send message back upon completion.


## 2026-11-13T19:19:33Z
You are an E2E Test Writer implementing the comprehensive 4-Tier test suite and TEST_INFRA.md for CecioClaw Web Station & Sandbox Laboratory.
Working directory: c:\Users\matti\Desktop\CecioClaw
State folder: c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\test_writer_e2e_1\
Original user request: c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\ORIGINAL_REQUEST.md
Project plan: c:\Users\matti\Desktop\CecioClaw\PROJECT.md
Specification Report: c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\spec_miner_e2e_1\handoff.md
Dispatch instructions: c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\test_writer_e2e_1\DISPATCH.md

CRITICAL HARD CONSTRAINTS (Integrity mode: demo):
- DO NOT read existing test files in `test/` or `test/e2e/` to reverse-engineer behavior. Build tests purely from requirements, specifications, and the mined matrix in `spec_miner_e2e_1\handoff.md`.
- DO NOT modify production source code in `core/` or `tools/`. You only write the test files and `TEST_INFRA.md`.

MANDATORY INTEGRITY WARNING:
DO NOT CHEAT. All implementations must be genuine. DO NOT hardcode test results, create dummy/facade implementations, or circumvent the intended task. A teamwork_auditor will independently verify your work. Integrity violations WILL be detected and your work WILL be rejected.

Exclusively Owned Files:
1. `TEST_INFRA.md` (at project root: `c:\Users\matti\Desktop\CecioClaw\TEST_INFRA.md`)
2. `test/e2e/test_web_station_tier1.py` (Tier 1: >=30 standalone pytest tests covering feature coverage across WebChannel, ChannelManager, standalone runner, single active binary supervisor, SandboxAgentRunner REACT loop, file explorer APIs, Web Station SPA endpoints)
3. `test/e2e/test_web_station_tier2.py` (Tier 2: >=30 standalone pytest tests covering boundary, corner cases, sandbox ID validation, path traversal defense, missing files, empty workspaces, Default-Deny isolation, Master Switch standby mode)
4. `test/e2e/test_web_station_tier3.py` (Tier 3: >=6 standalone pytest tests covering cross-feature interactions: runner -> sandbox filesystem -> file explorer -> session JSON; multi-channel reload; dynamic binary swap)
5. `test/e2e/test_sandbox_validation.py` (Tier 4: >=5 comprehensive pytest tests covering R6: real financial benchmark workflow in sandbox writing `sandboxes/<id>/workspace/data/Contabilità/transactions.csv`, zero prod modifications, session JSON persistence, API inspection, cleanup)

Run `pytest test/e2e/test_web_station_tier*.py test/e2e/test_sandbox_validation.py --collect-only` to verify collection and syntax.
Write your handoff report to `c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\test_writer_e2e_1\handoff.md` and send a message back when completed.
