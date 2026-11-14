# Progress - Explorer E2E 3

Last visited: 2026-11-13T19:48:30Z

- Diagnosed exact async race condition in `test_web_channel_start_and_stop_lifecycle`:
  1. Synchronous import of `core.inference_monitor.app` inside `WebChannel.start()` blocks the asyncio event loop for ~1.47 seconds.
  2. The test coroutine sleeps 0.05s while `start()` sleeps 0.02s in a 50-iteration loop.
  3. `fake_serve` in test fixture never sets `channel._server.started = True`, leaving `start()` trapped in its 1-second timeout loop.
  4. The test calls `await channel.stop()`, which shuts down `fake_serve` and sets `self._server_task = None`.
  5. When `await start_task` runs, `start()` wakes up in its loop, evaluates `self._server_task.done()`, and crashes with `AttributeError: 'NoneType' object has no attribute 'done'`.
  6. In addition, if `self._server_task` is checked unsafely, `start()` can re-set `self._is_running = True` after `stop()` has completed.

- Designed remediation for Tier 1:
  - Production `WebChannel.start()`: guard `self._server_task` via local task reference, check `self._stop_event.is_set()` inside loop and post-loop, safely check `task and task.done()`, and ensure `_is_running` is never set to `True` if stop was signaled or server failed.
  - Test fixture: simulate uvicorn socket binding by setting `channel._server.started = True` inside `fake_serve`, allowing clean, direct `await channel.start()` without arbitrary sleeps.

- Designed non-tautological, non-inverted mathematical assertions for Tier 4:
  1. Replace tautological `assert not A or not B` in `test_r6_finanza_tool_direct_sandbox_execution_confinement` with exact SHA-256 pre/post hash comparisons on `main_workspace/Contabilità/transactions.csv` and existence assertions on non-existent paths.
  2. Fix inverted root leakage check `pre.issubset(post)` to strict equality `post_root_files == pre_root_files` and symmetric set difference assertion `assert not (post_root_files - pre_root_files)`.
  3. Replace silent 404/500 masking `if resp.status_code == 200:` with explicit status assertions (`assert resp.status_code in (200, 404)` with crash detection on 500) and keep production immutability verification in the main test flow.
  4. Anchor session persistence fidelity (`test_r6_benchmark_session_persistence_fidelity`) to formal JSON schema totality, conversation turn invariants (alternating roles, tool causal pairs), and honest milestone gating (`try: from core.sandbox.runner ... except ImportError: pytest.skip(...)`).
  5. Upgrade `test_r6_zero_production_pollution_hash_verification` from raw Path writes to real `FinanzaTool` / `SecurityGuard.assert_sandbox_safe` boundary enforcement.
