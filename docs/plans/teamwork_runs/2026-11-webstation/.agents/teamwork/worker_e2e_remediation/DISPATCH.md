# DISPATCH - Worker E2E Remediation

You are a `teamwork_worker`.
Working directory: c:\Users\matti\Desktop\CecioClaw
State folder: c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\worker_e2e_remediation\

## Mission
Apply the comprehensive remediation fixes to the E2E test suite across Tiers 1-4 and test infrastructure, addressing all Forensic Audit integrity violations, Challenger findings, and Reviewer findings.

## Exclusively Owned Files for Modification:
1. `c:\Users\matti\Desktop\CecioClaw\test\e2e\test_web_station_tier1.py`
2. `c:\Users\matti\Desktop\CecioClaw\test\e2e\test_web_station_tier2.py`
3. `c:\Users\matti\Desktop\CecioClaw\test\e2e\test_web_station_tier3.py`
4. `c:\Users\matti\Desktop\CecioClaw\test\e2e\test_sandbox_validation.py`
5. `c:\Users\matti\Desktop\CecioClaw\TEST_INFRA.md`
6. `c:\Users\matti\Desktop\CecioClaw\core\channels\web_channel.py` (defensive lifecycle race fix only)
7. `c:\Users\matti\Desktop\CecioClaw\core\security\security_service.py` (defensive null byte handling only)

## Reference Remediation Specifications:
Read the full recommendations and ready-to-implement code in:
- `c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\explorer_e2e_1\handoff.md` (unified code for all 4 tiers)
- `c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\explorer_e2e_2\handoff.md` (Tier 2 & Tier 3 specifications)
- `c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\explorer_e2e_3\handoff.md` (Tier 1 & Tier 4 specifications)
- `c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\auditor_e2e_1\handoff.md` (forensic audit findings)

## CRITICAL HARD CONSTRAINTS (Integrity mode: demo):
- DO NOT CHEAT. All implementations must be genuine. DO NOT hardcode test results, create dummy/facade implementations, or circumvent the intended task. A teamwork_auditor will independently verify your work. Integrity violations WILL be detected and your work WILL be rejected.
- DO NOT read existing pre-existing test files in `test/` or `test/e2e/`.

## Key Remediations to Execute:

### 1. Tier 1 (`test/e2e/test_web_station_tier1.py` & `core/channels/web_channel.py`)
- In `core/channels/web_channel.py:start()`, defend against `self._server_task` being None or stop event being set (`if getattr(self._server, "started", False) or self._stop_event.is_set() or (self._server_task is not None and self._server_task.done()): break`, etc.).
- In `test/e2e/test_web_station_tier1.py:test_web_channel_start_and_stop_lifecycle`, set `channel._server.started = True` inside `fake_serve`.

### 2. Tier 2 (`test/e2e/test_web_station_tier2.py` & `core/security/security_service.py`)
- In `core/security/security_service.py`, handle null characters or `(SecurityAccessDeniedError, ValueError)` gracefully, returning `PathAuthResult(is_authorized=False, error_type="SandboxEscapeDenied")`.
- In `test/e2e/test_web_station_tier2.py`:
  * Replace router-level 404 assertions on unmounted M2 routes (`/api/sandboxes/{id}/workspace/files`, `/file`, `/sessions/{name}`) with explicit `pytest.skip("planned for M2")` contracts.
  * Add genuine boundary tests: null-byte path rejection, Windows backslash traversal rejection, UNC path rejection, duplicate sandbox ID handling, non-existent sandbox `get_sandbox` returning None. Ensure Tier 2 has >= 30 passing tests.

### 3. Tier 3 (`test/e2e/test_web_station_tier3.py`)
- Completely ELIMINATE all vacuous `if status_code == 200:` blocks. Tests must execute strict, unconditional assertions.
- Provide 6 genuine, unconditionally passing cross-feature interaction tests between mounted components:
  1. `test_interaction_api_sandbox_lifecycle_and_execution_context`: REST API `/api/sandboxes/create`, `/api/sandboxes/{id}`, `DELETE` + `SandboxManager` + `SecurityGuard.assert_sandbox_safe`.
  2. `test_interaction_supervisor_master_switch_and_api_coordination`: FastAPI `/api/engine/master_switch` (STANDBY/ACTIVE) + `InferenceEngineSupervisor.state` + `/api/engine/binaries`.
  3. `test_interaction_channel_manager_multi_channel_lifecycle_and_reload`: `ChannelManager` + `WebChannel` + `CliChannel` startup, reload, and proactive broadcast.
  4. `test_interaction_binary_discovery_swap_and_command_generation`: Supervisor binary discovery + active binary swap + launch command generation.
  5. `test_interaction_sandbox_metadata_and_security_service_authorization`: `SandboxManager` metadata persistence + `SecurityService.resolve_and_authorize` Default-Deny and immutable prompt protection.
  6. `test_interaction_concurrent_sandboxes_mutual_isolation`: Concurrent sandboxes mutual isolation + zero root/production pollution.
- (Optional: provide explicit `pytest.skip()` contract tests for unmounted M2 file explorer and session endpoints).
- Ensure Tier 3 has >= 6 passing tests.

### 4. Tier 4 (`test/e2e/test_sandbox_validation.py`)
- Replace tautological `assert not A or not B` with cryptographic SHA-256 pre vs post hash comparison of `main_workspace/Contabilità/transactions.csv`.
- Replace inverted containment `pre.issubset(post)` with exact set equality: `post_root_files == pre_root_files`.
- Remove unmounted file explorer API checks from `test_r6_real_financial_benchmark_workflow_in_sandbox` (physical CSV and session checks on disk already fully validate R6).
- Link session fidelity to `SandboxAgentRunner` import contract (`pytest.skip("planned for M2")`).
- In `test_r6_zero_production_pollution_hash_verification`, execute real `FinanzaTool` actions inside sandbox workspace before asserting production directory immutability.
- Add multi-transaction balance calculation test in sandbox workspace to ensure Tier 4 has >= 5 passing tests.

### 5. `TEST_INFRA.md`
- Update coverage thresholds table to reflect remediated test counts (Tier 1: >=30, Tier 2: >=30, Tier 3: >=6, Tier 4: >=5).

### 6. Validation
- Run:
  ```powershell
  pytest test/e2e/test_web_station_tier1.py test/e2e/test_web_station_tier2.py test/e2e/test_web_station_tier3.py test/e2e/test_sandbox_validation.py -v
  ```
- Ensure 0 failures, all 4 tier requirements met, and 0 vacuous passes.
- Document changes and verification outputs in `c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\worker_e2e_remediation\handoff.md`.
