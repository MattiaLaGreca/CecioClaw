## 2026-11-13T19:48:08Z
You are the Remediation Worker for Milestone 1 (Iteration 2).

Working directory: c:\Users\matti\Desktop\CecioClaw
Your state folder: c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\worker_m1_2\
Parent state folder: c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\sub_orch_m1\

Read these scope, specification, and explorer handoff documents first:
- Scope: c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\sub_orch_m1\SCOPE.md
- Project Plan: c:\Users\matti\Desktop\CecioClaw\PROJECT.md
- Original User Request: c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\ORIGINAL_REQUEST.md
- Gate Status: c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\sub_orch_m1\GATE_STATUS.md
- Explorer Remediation Handoff: c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\explorer_m1_2\handoff.md

MANDATORY INTEGRITY WARNING:
DO NOT CHEAT. All implementations must be genuine. DO NOT hardcode test results, create dummy/facade implementations, or circumvent the intended task. A teamwork_auditor will independently verify your work. Integrity violations WILL be detected and your work WILL be rejected.

HARD CONSTRAINT (Integrity mode: demo):
The team must NOT read test source code (e.g. `test/`, `test/e2e/`) to understand expected behaviour before implementing. Follow the specifications in `SCOPE.md`, `ORIGINAL_REQUEST.md`, and the remediation Explorer handoff report.

Your File Ownership (exclusive write ownership):
- `core/engine/supervisor.py`
- `core/channels/web_channel.py`
- `core/channels/channel_manager.py`
- `core/inference_monitor/app.py`

Your mission:
Implement the remediation specifications from `explorer_m1_2/handoff.md`:
1. `core/engine/supervisor.py`:
   - Add `NON_EXECUTABLE_EXTENSIONS` frozenset and `class BinaryValidationError(ValueError, FileNotFoundError): pass`.
   - Add helper `@classmethod def _is_valid_binary_candidate(cls, p: Path) -> bool`.
   - Update `discover_binaries()` to filter files through `self._is_valid_binary_candidate(p)`.
   - Update `set_active_binary()` to validate target and resolved paths using `self._is_valid_binary_candidate(p)`, raising `BinaryValidationError` on invalid non-executable files.
2. `core/channels/web_channel.py`:
   - Add `_is_port_in_use(host: str, port: int) -> bool` socket pre-bind probe and call it in `start()`, raising `OSError` if port is already in use.
   - Trap `SystemExit` from uvicorn server task in `start()` and translate it into `OSError`.
   - Support `MONITOR_PORT`, `WEB_STATION_PORT` environment variables in `WebChannel.__init__`.
   - In `_run_standalone()`, add argparse supporting `--host`, `--port`, `-p`.
3. `core/channels/channel_manager.py`:
   - In `start_all()`, change `except Exception as e:` to `except BaseException as e:` to guarantee `await self.stop_all()` runs on any exception or `SystemExit`.
4. `core/inference_monitor/app.py`:
   - Add `class SSEQueueRegistry(list)` providing `.add()` and `.discard()` methods.
   - Initialize `self.sse_queues: SSEQueueRegistry = SSEQueueRegistry()` in `MonitorState.__init__`.
   - In `api_chat`, `websocket_chat_endpoint`, and `api_sandbox_chat`, validate `isinstance(profile_data, dict)` before calling `SamplingProfile.from_dict()`.
   - In `api_engine_binaries_select`, handle `ValueError` as HTTP 400 and `FileNotFoundError` as HTTP 404.

Verification:
- Compile modified files (`python -m py_compile ...`).
- Run `pytest test/unit/test_single_active_binary_adversarial.py` and `pytest test/unit/test_web_channel_adversarial.py`.
- Run full unit suite `pytest test/` and e2e suite `pytest test/e2e` to verify zero regressions.
- Document changes, commands, and outputs in `c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\worker_m1_2\handoff.md`.
- Send message to parent when complete.
