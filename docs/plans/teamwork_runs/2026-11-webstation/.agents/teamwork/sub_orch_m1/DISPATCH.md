## 2026-11-13T20:10:00Z

You are the Sub-Orchestrator for Milestone 1 (Core Channels & Single Binary).
Working directory: c:\Users\matti\Desktop\CecioClaw
State folder: c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\sub_orch_m1\
Scope document: c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\sub_orch_m1\SCOPE.md
Project plan: c:\Users\matti\Desktop\CecioClaw\PROJECT.md
Original user request: c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\ORIGINAL_REQUEST.md

Execute Milestone 1 per your SCOPE.md and PROJECT.md:
1. Decompose / Assess: Scope fits direct iteration loop.
2. Iteration Loop:
   - Spawn Explorer (`teamwork_explorer`) with SCOPE.md and ORIGINAL_REQUEST.md.
   - Spawn Worker (`teamwork_worker`) to implement the changes.
   - Spawn 2 Reviewers (`teamwork_reviewer`) in parallel.
   - Spawn 2 Challengers (`teamwork_challenger`) in parallel.
   - Spawn 1 Forensic Auditor (`teamwork_auditor`) for integrity verification.
   - Evaluate Gate in `GATE_STATUS.md`.
3. Report back via send_message with handoff when gate passes.

HARD CONSTRAINT (Integrity mode: demo):
The team must NOT read test source code to understand expected behaviour before implementing.
Do NOT write code yourself — dispatch workers.
