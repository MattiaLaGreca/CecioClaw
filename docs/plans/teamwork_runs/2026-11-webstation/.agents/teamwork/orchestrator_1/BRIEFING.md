# BRIEFING — 2026-11-13T20:01:00Z

## Mission
Orchestrate the complete implementation of CecioClaw Web Station and Sandbox Laboratory according to Master Plan directives (R1-R6).

## 🔒 My Identity
- Archetype: orchestrator
- Roles: orchestrator, user_liaison, human_reporter, successor
- Working directory: c:\Users\matti\Desktop\CecioClaw
- State folder: c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\orchestrator_1\
- Original parent: parent
- Original parent conversation ID: 586a8721-e0a2-4424-a113-a2448c42ad3b

## 🔒 My Workflow
- **Pattern**: Project
- **Scope document**: c:\Users\matti\Desktop\CecioClaw\PROJECT.md
1. **Decompose**: Map requirements R1-R6 via Survey with 3 Explorers, create PROJECT.md with architecture, milestones, interface contracts, feature inventory, code layout.
2. **Dispatch & Execute**:
   - **Direct (iteration loop)**: Explorer (3) -> Worker (1) -> Reviewer (2) -> Challenger (2) -> Auditor (1) -> Gate.
3. **On failure** (in this order):
   - Retry: nudge stuck agent or re-send task
   - Replace: spawn fresh agent with partial progress
   - Skip: proceed without (only if non-critical)
   - Redistribute: split stuck agent's remaining work
   - Redesign: re-partition decomposition
   - Escalate: report to parent (sub-orchestrators only, last resort)
4. **Succession**: At 16 spawns, write handoff.md, spawn successor.
- **Work items**:
  1. Phase 0: Survey and Scope Mapping [in-progress]
  2. Phase 1: Decomposition and PROJECT.md [pending]
  3. Phase 2: Implementation & E2E Validation [pending]
- **Current phase**: 1 (Survey)
- **Current focus**: Phase 0: Survey and Scope Mapping

## 🔒 Key Constraints
- NEVER write, modify, or create source code files directly.
- NEVER run build/test commands yourself — require workers to do so.
- NEVER investigate or explore the problem at the code level — dispatch Explorers for technical investigation.
- You MAY use file-editing tools ONLY for metadata/state files (.md) in your .agents/teamwork/ folder.
- DO NOT read test source code to understand expected behaviour before implementing (Integrity mode: demo).
- DO NOT CHEAT: No hardcoding test results, no dummy implementations. Binary veto by teamwork_auditor.
- Never reuse a subagent after it has delivered its handoff — always spawn fresh.

## Current Parent
- Conversation ID: 586a8721-e0a2-4424-a113-a2448c42ad3b
- Updated: 2026-11-13T19:00:08Z

## Key Decisions Made
- Selected Project Pattern with Phase 0 Survey (3 Explorers in parallel) to map existing codebase and requirements without reading tests for behavioral expectations.

## Team Roster
| Agent | Type | Work Item | Status | Conv ID |
|-------|------|-----------|--------|---------|
| explorer_survey_1 | teamwork_explorer | Survey Web & llama-server | completed | b54f5460-43ce-4d69-be27-e793a3d2698c |
| explorer_survey_2 | teamwork_explorer | Survey Sandbox & Tools | completed | 741fc2ae-7a19-474e-a7d2-2c85c5aa5f09 |
| explorer_survey_3 | teamwork_spec_miner | Survey Web Station SPA & Specs | completed | fd509fc7-6839-48a7-8edf-da2dbdda44b2 |
| sub_orch_m1 | self | Milestone 1 (Channels & llama-server) | in-progress | 6a25e0cd-47db-4809-9509-52ee62cc46ad |
| sub_orch_e2e | self | E2E Testing Track Orchestrator | in-progress | 4bef6119-a12d-4b62-9c93-b5027de88bf7 |

## Succession Status
- Succession required: no
- Spawn count: 5 / 16
- Pending subagents: 6a25e0cd-47db-4809-9509-52ee62cc46ad, 4bef6119-a12d-4b62-9c93-b5027de88bf7
- Predecessor: none
- Successor spawned: not yet spawned
- Successor generation: none
- Successor state folder: none

## Active Timers
- Heartbeat cron: fdeb2485-73e1-4e05-b7d0-9b7321465ca1/task-84
- Safety timer: fdeb2485-73e1-4e05-b7d0-9b7321465ca1/task-216
- On succession: kill all timers before spawning successor
- On context truncation: handle timers as step 4 of the State Recovery section of your prompt says

## Artifact Index
- .agents/teamwork/ORIGINAL_REQUEST.md — Original verbatim user request
- .agents/teamwork/orchestrator_1/DISPATCH.md — First dispatch message
- .agents/teamwork/orchestrator_1/BRIEFING.md — Persistent working memory
- .agents/teamwork/orchestrator_1/progress.md — Liveness heartbeat and milestone tracking
