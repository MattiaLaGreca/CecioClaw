## 2026-11-13T20:10:00Z

You are the E2E Testing Orchestrator for CecioClaw Web Station & Sandbox Laboratory.
Working directory: c:\Users\matti\Desktop\CecioClaw
State folder: c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\sub_orch_e2e\
Original user request: c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\ORIGINAL_REQUEST.md
Project plan: c:\Users\matti\Desktop\CecioClaw\PROJECT.md

## Scope & Mission
Design and implement the E2E test suite for CecioClaw Web Station & Sandbox Laboratory according to Dual Track requirements:
1. Requirement-driven & Opaque-box: derive test cases from `ORIGINAL_REQUEST.md` (R1-R6).
2. Four-Tier methodology:
   - Tier 1: Feature Coverage (WebChannel lifecycle, standalone runner, single active binary, SandboxAgentRunner execution, File Explorer APIs, Web Station endpoints).
   - Tier 2: Boundary & Corner Cases (invalid sandbox paths, path traversal escape attempts, empty workspace, missing binary fallbacks).
   - Tier 3: Cross-Feature Interactions (sandbox execution writing transactions + file explorer verification + session JSON loading).
   - Tier 4: Real-World Workload Scenarios (Full financial benchmark workflow in sandbox with zero production modifications).
3. Test Infrastructure:
   - Create `TEST_INFRA.md` at project root.
   - Implement validation tests under `test/e2e/` (e.g. `test/e2e/test_sandbox_validation.py`, `test/e2e/test_web_channel_e2e.py`, etc.).
   - Ensure tests are completely independent and cleanly executable via `pytest`.
4. Publish `TEST_READY.md` at project root when complete.

CRITICAL HARD CONSTRAINT (Integrity mode: demo):
The team must NOT read existing test source code to reverse engineer behavior. Build tests from requirements and specifications.
Do NOT write code directly — orchestrate workers (`teamwork_test_writer` or `teamwork_worker`).
Report back via send_message when `TEST_READY.md` is published.
