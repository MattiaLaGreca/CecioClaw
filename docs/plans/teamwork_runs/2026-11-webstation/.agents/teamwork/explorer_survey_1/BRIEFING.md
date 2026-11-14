# BRIEFING — 2026-11-13T19:07:00Z

## Mission
Survey codebase for R1 (WebChannel, BaseChannel, ChannelManager, lifecycle, standalone runner, streaming) and R5 (llama-server single binary management and switching), plus repo docs.

## 🔒 My Identity
- Archetype: explorer
- Roles: investigator, analyzer, synthesizer
- Working directory: c:\Users\matti\Desktop\CecioClaw
- State folder: c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\explorer_survey_1
- Original parent: fdeb2485-73e1-4e05-b7d0-9b7321465ca1
- Milestone: Phase 0 Survey

## 🔒 Key Constraints
- Read-only investigation — do NOT implement
- Integrity mode: demo — DO NOT read test source code (e.g. `test/**`, `test/e2e/**`)
- Output report in `handoff.md` within state folder
- Use `send_message` to communicate results to parent agent

## Current Parent
- Conversation ID: fdeb2485-73e1-4e05-b7d0-9b7321465ca1
- Updated: 2026-11-13T19:07:00Z

## Investigation State
- **Explored paths**:
  - `core/channels/` (`base_channel.py`, `channel_manager.py`, `cli_channel.py`, `telegram_channel.py`, `__init__.py`)
  - `core/main.py`
  - `core/engine/` (`supervisor.py`, `llm_client.py`, `executor.py`)
  - `core/providers/` (`local_llama.py`, `router.py`)
  - `core/common/` (`path_resolver.py`, `task_tracker.py`)
  - `core/inference_monitor/` (`app.py`, `static/index.html`, `run.bat`)
  - `docs/plans/` (`master_plan.md`, `milestone_3/M3.1_channel_architecture.md`, `milestone_7/M7_inference_slot_pinning_cloud_oracle_escalation.md`)
  - `config.yaml`, `templates/config.template.yaml`
- **Key findings**:
  - `WebChannel` does not exist yet. Web server is currently bootstrapped ad-hoc inside `core/main.py` (lines 136-152) and stopped manually. It must be encapsulated as a `BaseChannel` subclass in `core/channels/web_channel.py` and registered into `ChannelManager`.
  - For streaming, WebSocket provides true full-duplex interactive bidirectional streaming (chat, tokens, thinking, tool calls/results, telemetry, and cancellation aborts) over a single persistent connection with native vanilla JS support. SSE can be preserved for REST API and telemetry.
  - A standalone runner script (`run_web.bat` / `run_web.sh` or `python -m core.channels.web_channel`) will allow launching only the web station.
  - `InferenceEngineSupervisor` currently hardcodes dual backend folders (`vulkan` vs `dspark`) in `resolve_binary(backend="vulkan")` and passes `backend` through `ensure_running` and `_spawn_process`. To achieve R5, the supervisor should manage a single globally active binary pointer (`active_binary`), provide `discover_binaries()` to scan compiled builds, and support `set_active_binary(id_or_path)` to hot-swap binaries globally for all local models without per-model logic.
- **Unexplored areas**: None for Domain 1 (R1 & R5).

## Key Decisions Made
- Recommending WebSocket for interactive bidirectional communication with SSE as companion/telemetry endpoint.
- Preserving backwards compatibility of `resolve_binary()` signature to safeguard existing test suite while defaulting to single global binary.

## Artifact Index
- DISPATCH.md — Task assignment and instructions
- BRIEFING.md — Working memory and identity
- progress.md — Liveness heartbeat
- handoff.md — Final investigation report
