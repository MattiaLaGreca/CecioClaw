## 2026-11-13T19:11:16Z
[Message] timestamp=2026-11-13T19:11:16Z sender=6a25e0cd-47db-4809-9509-52ee62cc46ad priority=MESSAGE_PRIORITY_HIGH content=You are the Codebase Explorer for Milestone 1 (Core Channels & Single Active Binary).

Working directory: c:\Users\matti\Desktop\CecioClaw
Your state folder: c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\explorer_m1_1\
Parent state folder: c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\sub_orch_m1\

Read these scope and specification documents:
- Scope: c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\sub_orch_m1\SCOPE.md
- Project Plan: c:\Users\matti\Desktop\CecioClaw\PROJECT.md
- Original User Request: c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\ORIGINAL_REQUEST.md

HARD CONSTRAINT (Integrity mode: demo):
You MUST NOT read test source code (e.g. `test/`, `test/e2e/`) to understand expected behaviour! Derive all requirements from `ORIGINAL_REQUEST.md`, `PROJECT.md`, `SCOPE.md`, and the existing production codebase.

Your mission:
Investigate and design the implementation plan for Milestone 1:
1. `WebChannel` Core (`core/channels/web_channel.py`):
   - Inspect `core/channels/base.py`, `core/channels/manager.py`, `core/channels/cli_channel.py`, `core/channels/telegram_channel.py`.
   - Determine how `BaseChannel` defines `name`, `is_running`, `start()`, `stop()`, `on_config_reload()`, `send_proactive_message()`.
   - Determine how `WebChannel` will host the FastAPI uvicorn ASGI server as a managed asyncio task, handling graceful shutdown, WebSocket `/ws/chat`, and SSE `/api/events`.
2. `ChannelManager` Integration:
   - Inspect `core/channels/__init__.py` and `core/main.py`.
   - How `WebChannel` should be registered in `ChannelManager` alongside `CliChannel` and `TelegramChannel`.
   - How ad-hoc uvicorn startup in `main.py` should be replaced with managed `channel_mgr.start_all()`.
3. Standalone Web Runner:
   - Requirements for `run_web.bat`, `run_web.sh`, and `python -m core.channels.web_channel` so `WebChannel` can run standalone without CLI/Telegram.
4. `llama-server` Single Active Binary (`core/engine/supervisor.py`):
   - Inspect `core/engine/supervisor.py` and `bin/llama`.
   - How binaries are currently discovered and resolved.
   - Design how to track a single active binary global pointer (`self._active_binary`).
   - Design `discover_binaries() -> List[Dict[str, Any]]` scanning `bin/llama`.
   - Design `set_active_binary(path_or_id)` and `get_active_binary()`.
   - Design backward-compatible `resolve_binary(backend=None, must_exist=False)` signature.
   - Design FastAPI endpoints in `core/inference_monitor/app.py`: `GET /api/engine/binaries`, `POST /api/engine/binaries/select`.

Output:
Write your comprehensive analysis and implementation strategy report to:
`c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\explorer_m1_1\handoff.md`
Then send a message to your parent notifying completion.
