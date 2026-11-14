## 2026-11-13T19:42:10Z
You are the Remediation Explorer for Milestone 1 (Iteration 2).

Working directory: c:\Users\matti\Desktop\CecioClaw
Your state folder: c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\explorer_m1_2\
Parent state folder: c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\sub_orch_m1\

Read these scope, gate status, and failure reports:
- Scope: c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\sub_orch_m1\SCOPE.md
- Gate Status: c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\sub_orch_m1\GATE_STATUS.md
- Challenger 2 Handoff: c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\challenger_m1_2\handoff.md
- Challenger 1 Handoff: c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\challenger_m1_1\handoff.md

HARD CONSTRAINT (Integrity mode: demo):
Do not read test source code to understand expected behaviour before implementing. Base your analysis on specifications, failure feedback, and production code.

Your mission:
Formulate an exact, robust remediation strategy for the issues discovered during Iteration 1 verification:
1. `InferenceEngineSupervisor.discover_binaries()`:
   - Problem: `name_lower.startswith("llama-server")` matches non-executable files (`.log`, `.txt`, `.pdb`, `.lib`, `.exp`, etc.), causing `llama-server.log` to be sorted first and auto-selected as active binary.
   - Design clean filtering so only genuine executable files (e.g. `.exe` on Windows, or executables without non-executable extensions on POSIX) are discovered.
2. `InferenceEngineSupervisor.set_active_binary()`:
   - Problem: accepts arbitrary non-binary files (`.txt`, `.json`, etc.) if `target.is_file()`.
   - Design validation ensuring `resolved_path` is a valid executable candidate and does not have non-executable extensions.
3. Resilience hardenings:
   - `core/channels/web_channel.py` `start()`: Add a quick socket pre-bind probe or catch OSError to avoid uvicorn's internal `sys.exit(1)`.
   - `core/channels/channel_manager.py` `start_all()`: Catch `BaseException` so `self.stop_all()` is executed even on `SystemExit`.
   - `core/inference_monitor/app.py`: Validate `isinstance(profile_data, dict)` before passing to `SamplingProfile.from_dict()`.

Output:
Write your remediation plan and code specifications to `c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\explorer_m1_2\handoff.md`.
Notify your parent via send_message when complete.
