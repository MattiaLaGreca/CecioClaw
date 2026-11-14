# Scope: E2E Testing Track

## Architecture
The E2E Testing Track provides opaque-box, requirement-driven end-to-end tests validating the CecioClaw Web Station & Sandbox Laboratory against user requirements R1-R6:
- WebChannel lifecycle & standalone runner (`core/channels/web_channel.py`, `run_web.bat`, `run_web.sh`)
- Single active llama-server binary in `InferenceEngineSupervisor` (`core/engine/supervisor.py`)
- Real REACT loop in `SandboxAgentRunner` with strict sandboxing and tool execution (`core/sandbox/runner.py`)
- Sandbox File Explorer endpoints and session persistence (`core/inference_monitor/app.py`)
- Web Station SPA endpoints & static asset serving (Port 8055, dark theme, zero npm build)
- E2E Sandbox validation (real tool execution writing to `sandboxes/<id>/workspace/data/Contabilità/transactions.csv` with zero prod modifications)

## Feature Inventory (from Requirements R1-R6)
| # | Feature | Description | Milestone | Source |
|---|---------|-------------|-----------|--------|
| 1 | WebChannel Lifecycle & Registration | BaseChannel inheritance, start, stop, reload, ChannelManager integration | E2E-M1 | R1 |
| 2 | Standalone Web Runner | Standalone launcher functionality & direct module entrypoint | E2E-M1 | R1 |
| 3 | Single Active Binary Supervisor | Global active binary, discovery, swapping, backward-compatible fallback | E2E-M1 | R5 |
| 4 | SandboxAgentRunner REACT Execution | Multi-turn REACT loop, physical tool dispatch with ToolExecutionContext | E2E-M2 | R2 |
| 5 | Sandbox Confinement & Isolation | Default-Deny isolation, zero access outside workspace dir | E2E-M2 | R2 |
| 6 | Sandbox Benchmark Sessions | Persistence to `sandboxes/<id>/sessions/<name>.json` with full transcripts | E2E-M2 | R2 |
| 7 | Sandbox File Explorer APIs | Listing and reading files in `sandboxes/<id>/workspace/` via REST APIs | E2E-M2 | R3 |
| 8 | Web Station Endpoints & Static Serving | Port 8055, Dark theme SPA, Hub, Sandbox, Models | E2E-M3 | R4 |
| 9 | Real Financial Benchmark E2E | Real tool execution in sandbox writing transactions.csv, zero prod modification | E2E-M4 | R6 |

## Milestones
| # | Name | Scope | Dependencies | Status |
|---|------|-------|-------------|--------|
| 1 | E2E-M1: Test Infra & Methodology | Create `TEST_INFRA.md`, define test execution harness, pytest configuration | none | PLANNED |
| 2 | E2E-M2: Tier 1 Feature Coverage Tests | >=5 tests per feature for R1-R5 core features (`test_web_station_tier1.py`) | E2E-M1 | PLANNED |
| 3 | E2E-M3: Tier 2 Boundary & Corner Tests | >=5 tests per feature on edge cases, path traversal, missing files (`test_web_station_tier2.py`) | E2E-M1 | PLANNED |
| 4 | E2E-M4: Tier 3 Cross-Feature & Tier 4 Scenarios | Pairwise feature combinations and full real-world sandbox benchmark validation (`test_sandbox_validation.py`) | E2E-M2, E2E-M3 | PLANNED |
| 5 | E2E-M5: Suite Verification & TEST_READY | Execute test suite, ensure green pass, publish `TEST_READY.md` at project root | E2E-M4 | PLANNED |

## Interface Contracts
- Tests must be executable with `pytest test/e2e/` (or specific test file).
- Tests must not alter production databases or files outside temporary / sandbox workspaces.
- Tests derive expected behavior purely from user requirements R1-R6 and specifications, NOT reverse-engineered test code.
