# Task Assignment: Survey Domain 1 (WebChannel & llama-server single binary)

## Context
Survey Phase for CecioClaw Web Station and Sandbox Laboratory.

## Scope & Objective
Investigate existing codebase for:
1. R1: WebChannel (`core/channels/web_channel.py`), `BaseChannel`, `ChannelManager`, lifecycle (`start()`, `stop()`, `on_config_reload()`), how other channels (`CliChannel`, `TelegramChannel`) are implemented and registered. Streaming options (WebSocket vs SSE/HTTP), standalone script for web channel.
2. R5: Current llama-server management (binaries, dispatch, configuration). How to simplify to a single globally active binary, supporting dynamic swapping/adding of compiled versions.
3. Relevant master plan, architectural docs, or checkpoint files in the repo (e.g. docs/, ARCHITECTURE.md, etc.).

## HARD CONSTRAINT (Integrity mode: demo)
DO NOT read test source code (e.g. `test/**`, `test/e2e/**`) to understand expected behaviour. Investigate ONLY production code, docs, configuration files, and specs.

## Output
Write your findings to `handoff.md` in your state folder (`.agents/teamwork/explorer_survey_1/handoff.md`). Include:
- Current architecture and file locations
- Concrete recommendations for R1 and R5
- Extracted feature list with inputs, outputs, interfaces, and dependencies


## 2026-11-13T19:01:26Z
You are Explorer 1 conducting Phase 0 Survey for CecioClaw.
Working directory: c:\Users\matti\Desktop\CecioClaw
State folder: c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\explorer_survey_1\
Read your task description in: c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\explorer_survey_1\DISPATCH.md
Read the user request in: c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\ORIGINAL_REQUEST.md

CRITICAL HARD CONSTRAINT (Integrity mode: demo):
DO NOT read test source code (e.g., test/**, test/e2e/**) to understand expected behaviour. Investigate ONLY production code, architecture docs, configuration files, and specs.

Investigate:
1. R1: WebChannel (`core/channels/web_channel.py`), `BaseChannel`, `ChannelManager`, lifecycle (`start()`, `stop()`, `on_config_reload()`), registration alongside `CliChannel` and `TelegramChannel`. Streaming architecture (WebSocket vs SSE/HTTP) and standalone runner script for WebChannel.
2. R5: Current llama-server binary management and configuration across models. How to simplify to a single globally active llama-server binary for all local models, supporting easy switching/adding of compiled versions.
3. Master plan / architecture documents in the repository.

Produce a detailed report in your state folder: `c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\explorer_survey_1\handoff.md`.
When done, send a message back with your findings.
