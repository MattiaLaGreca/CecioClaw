# Scope: Milestone 1 — Core Channels & llama-server Single Binary

## Mission
Implement official `WebChannel` in `core/channels/web_channel.py` registered in `ChannelManager`, standalone runner scripts, and simplified single active `llama-server` binary management in `InferenceEngineSupervisor`.

## Features Assigned (from PROJECT.md)
1. WebChannel Core (`core/channels/web_channel.py`):
   - Inherit from `BaseChannel` (`name`, `is_running`, `start()`, `stop()`, `on_config_reload()`, `send_proactive_message()`).
   - Run FastAPI uvicorn ASGI server as a managed asyncio task.
   - Support streaming (WebSocket `/ws/chat` and SSE `/api/events`).
2. ChannelManager Integration:
   - Export in `core/channels/__init__.py`.
   - Register in `ChannelManager` in `core/main.py`.
   - Replace ad-hoc `uvicorn` startup in `main.py` with managed `channel_mgr.start_all()`.
3. Standalone Web Runner:
   - `run_web.bat`, `run_web.sh`, and `python -m core.channels.web_channel` to run WebChannel standalone without CLI/Telegram.
4. llama-server Single Active Binary (`core/engine/supervisor.py`):
   - Track single active binary global pointer (`self._active_binary`).
   - Add `discover_binaries() -> List[Dict[str, Any]]` scanning `bin/llama`.
   - Add `set_active_binary(path_or_id)` and `get_active_binary()`.
   - Retain backward-compatible `resolve_binary(backend=None, must_exist=False)` signature.
   - Endpoints in `core/inference_monitor/app.py`: `GET /api/engine/binaries`, `POST /api/engine/binaries/select`.

## Code Layout Ownership for M1
- `core/channels/web_channel.py` (new)
- `core/channels/__init__.py`
- `core/main.py`
- `run_web.bat` (new), `run_web.sh` (new)
- `core/engine/supervisor.py`
- `core/inference_monitor/app.py` (only the binary endpoints and webchannel integration)

## Hard Constraints
- DO NOT read test source code to understand expected behaviour before implementing (Integrity mode: demo).
- DO NOT CHEAT: No hardcoding, no facade implementations.
- All existing tests (`pytest test/` and `pytest test/e2e/`) must continue to pass without regression.

## Execution Pattern
Run the direct iteration loop:
1 Explorer (spec miner/explorer) -> 1 Worker -> 2 Reviewers -> 2 Challengers -> 1 Auditor -> Gate.
Record GATE_STATUS.md and report completion with handoff.md.
