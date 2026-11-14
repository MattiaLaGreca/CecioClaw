# CecioClaw Test Infrastructure & E2E Validation Framework

## 1. Test Philosophy

The CecioClaw E2E Test Suite adheres to three non-negotiable architectural principles:

1. **Opaque-Box Requirement-Driven Testing**:
   Tests are constructed exclusively from documented specifications (`PROJECT.md`, `ORIGINAL_REQUEST.md`, and component interface contracts) rather than internal implementation minutiae. No production implementation details are reverse-engineered from test fixtures, ensuring high integrity and genuine regression prevention.

2. **Air-Gapped Zero Side-Effects Confinement**:
   Every test operating against the sandbox subsystem or executing tools (such as `finanza` or filesystem manipulators) is strictly confined to `sandboxes/<sandbox_id>/workspace/` via `ToolExecutionContext(is_sandbox=True)`. Zero production files in repository root, `main_workspace/`, `agents/`, or `config.yaml` can be modified or created during test execution. Pre-test and post-test state snapshots verify zero filesystem pollution.

3. **Deterministic & Isolated Pytest Fixtures**:
   All tests are standalone, idempotent, and self-cleaning. Temporary test sandboxes, mock directories, and simulated model sessions are deterministically created in ephemeral namespaces and torn down cleanly in `finally` blocks or fixture teardowns.

---

## 2. 4-Tier Test Suite Architecture

The test suite is structured into four distinct, progressive validation tiers:

```
+-------------------------------------------------------------------------------------------------+
|                                    4-TIER TEST ARCHITECTURE                                     |
+-------------------------------------------------------------------------------------------------+
| Tier 1: Feature Coverage (Unit & Subsystem Contracts)                                          |
| - File: test/e2e/test_web_station_tier1.py                                                      |
| - Target: Individual component APIs, properties, lifecycle methods, schemas, and return values  |
| - Threshold: >= 30 Standalone Pytest Tests                                                      |
+-------------------------------------------------------------------------------------------------+
| Tier 2: Boundary & Corner Cases (Defensive Isolation & Error Handling)                         |
| - File: test/e2e/test_web_station_tier2.py                                                      |
| - Target: Path traversal attacks, invalid IDs, missing files, Standby mode, escalation blocks   |
| - Threshold: >= 30 Standalone Pytest Tests                                                      |
+-------------------------------------------------------------------------------------------------+
| Tier 3: Cross-Feature Interactions (Pipelines & Multi-Component Flows)                          |
| - File: test/e2e/test_web_station_tier3.py                                                      |
| - Target: Runner -> Sandbox FS -> Explorer API -> Session JSON; Binary Swap; Channel Lifecycle  |
| - Threshold: >= 6 Standalone Pytest Tests                                                       |
+-------------------------------------------------------------------------------------------------+
| Tier 4: Real-World Workload Scenarios (End-to-End Production Emulation)                          |
| - File: test/e2e/test_sandbox_validation.py                                                     |
| - Target: R6 financial expense workflow in air-gapped sandbox, CSV verification, zero pollution |
| - Threshold: >= 5 Comprehensive Pytest Tests                                                    |
+-------------------------------------------------------------------------------------------------+
```

---

## 3. Feature Inventory Mapped to Test Tiers

| Feature ID | Feature Name | Core Component | Target Tier | Primary Test File |
|------------|--------------|----------------|-------------|-------------------|
| F1 | `WebChannel` Lifecycle & Settings | `core.channels.web_channel` | Tier 1 | `test_web_station_tier1.py` |
| F2 | `ChannelManager` Web Registration | `core.channels.channel_manager` | Tier 1, Tier 3 | `test_web_station_tier1.py`, `test_web_station_tier3.py` |
| F3 | Standalone Web Runner Scripts | `run_web.bat`, `run_web.sh` | Tier 1 | `test_web_station_tier1.py` |
| F4 | Single Active llama-server Binary | `core.engine.supervisor` | Tier 1 | `test_web_station_tier1.py` |
| F5 | Binary Auto-Discovery & Hot Swapping | `core.engine.supervisor` | Tier 1, Tier 3 | `test_web_station_tier1.py`, `test_web_station_tier3.py` |
| F6 | Backward-Compatible `resolve_binary` | `core.engine.supervisor` | Tier 1, Tier 2 | `test_web_station_tier1.py`, `test_web_station_tier2.py` |
| F7 | `SandboxAgentRunner` REACT Loop | `core.sandbox.runner` | Tier 1, Tier 3 | `test_web_station_tier1.py`, `test_web_station_tier3.py` |
| F8 | Sandbox Security & Default-Deny | `core.security.security_service` | Tier 2 | `test_web_station_tier2.py` |
| F9 | Benchmark Session JSON Serialization | `core.sandbox.runner` | Tier 1, Tier 3 | `test_web_station_tier1.py`, `test_web_station_tier3.py` |
| F10 | Finanza Tool Sandbox Workspace Path | `tools.finanza.lib` | Tier 2, Tier 4 | `test_web_station_tier2.py`, `test_sandbox_validation.py` |
| F11 | Sandbox File Explorer Tree API | `core.inference_monitor.app` | Tier 1, Tier 2, Tier 3 | `test_web_station_tier1.py`, `test_web_station_tier2.py`, `test_web_station_tier3.py` |
| F12 | Sandbox File Explorer Reader API | `core.inference_monitor.app` | Tier 1, Tier 2, Tier 3 | `test_web_station_tier1.py`, `test_web_station_tier2.py`, `test_web_station_tier3.py` |
| F13 | Sandbox Sessions List & Detail APIs | `core.inference_monitor.app` | Tier 1, Tier 3 | `test_web_station_tier1.py`, `test_web_station_tier3.py` |
| F14 | Sandbox Configuration API | `core.inference_monitor.app` | Tier 1, Tier 2 | `test_web_station_tier1.py`, `test_web_station_tier2.py` |
| F15 | Web Station SPA Static & Health Routes | `core.inference_monitor.app` | Tier 1 | `test_web_station_tier1.py` |
| F16 | Master Switch STANDBY Mode Enforcement | `core.engine.supervisor` | Tier 2 | `test_web_station_tier2.py` |
| F17 | Sandbox ID Validation & Sanitation | `core.sandbox.manager` | Tier 2 | `test_web_station_tier2.py` |
| F18 | Cross-Sandbox Boundary Isolation | `core.sandbox.manager` | Tier 3 | `test_web_station_tier3.py` |
| F19 | R6 Real Financial Benchmark E2E Workflow | Subsystems End-to-End | Tier 4 | `test_sandbox_validation.py` |

---

## 4. Test Architecture & Runner Invocation

### 4.1 Invocation Commands

```powershell
# 1. Collection and Syntax Check (Zero execution, verifies test parsing across all tiers)
pytest test/e2e/test_web_station_tier*.py test/e2e/test_sandbox_validation.py --collect-only

# 2. Execute Full 4-Tier Test Suite
pytest test/e2e/test_web_station_tier1.py test/e2e/test_web_station_tier2.py test/e2e/test_web_station_tier3.py test/e2e/test_sandbox_validation.py -v

# 3. Execute Individual Tiers
pytest test/e2e/test_web_station_tier1.py -v
pytest test/e2e/test_web_station_tier2.py -v
pytest test/e2e/test_web_station_tier3.py -v
pytest test/e2e/test_sandbox_validation.py -v

# 4. Run with Existing Full Test Suite to Ensure Zero Regressions
pytest test/ -q
pytest test/e2e/ -q
```

---

## 5. Real-World Application Scenario (Tier 4: R6)

### Objective
Execute a multi-turn agentic financial benchmark inside an air-gapped sandbox (`sb_e2e_finanza`). The model receives a prompt requiring an expense entry, reasons in a `<think>` block, issues a real tool call to `finanza`, records the transaction in `data/Contabilità/transactions.csv`, and outputs a final confirmation text.

### Verification Criteria
1. **Physical Artifact Creation**: `sandboxes/<id>/workspace/data/Contabilità/transactions.csv` exists and contains correct columns, category, amount (120.50), and description.
2. **Strict Zero Production Pollution**: `main_workspace/`, `agents/`, `config.yaml`, and repository root maintain exact byte-for-byte fidelity with pre-test snapshots.
3. **Session Persistence**: `sandboxes/<id>/sessions/<name>.json` contains complete transcription turns, executed tool call records, and final assistant reply.
4. **REST Inspection**: FastAPI file explorer endpoints can list and read the newly created CSV and session file.
5. **Teardown**: Sandbox directory is cleanly deleted without orphaned processes or files.

---

## 6. Coverage Thresholds

| Tier | Test Scope | Minimum Target | Implemented Tests | Passed | Skipped | Status |
|------|------------|----------------|-------------------|--------|---------|--------|
| Tier 1 | Feature Coverage (APIs, Lifecycles, Endpoints) | >= 30 | 36 | 32 | 4 (M2/M3) | PASS |
| Tier 2 | Boundary & Corner Cases (Security, Traversal, Errors) | >= 30 | 44 | 34 | 10 (M2/M3) | PASS |
| Tier 3 | Cross-Feature Interactions (Pipelines, Swaps, Reloads) | >= 6 | 9 | 6 | 3 (M2) | PASS |
| Tier 4 | Real-World Workload Scenarios (R6 Financial Benchmark) | >= 5 | 6 | 5 | 1 (M2) | PASS |
| **Total** | **Comprehensive E2E Suite** | **>= 71** | **95** | **77** | **18** | **ALL REQUIREMENTS MET** |
