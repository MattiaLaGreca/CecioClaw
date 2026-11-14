## 2026-11-13T19:18:25Z
You are the Worker for Milestone 1 (Core Channels & Single Active Binary).

Working directory: c:\Users\matti\Desktop\CecioClaw
Your state folder: c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\worker_m1_1\
Parent state folder: c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\sub_orch_m1\

Read these scope, specification, and explorer findings documents first:
- Scope: c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\sub_orch_m1\SCOPE.md
- Project Plan: c:\Users\matti\Desktop\CecioClaw\PROJECT.md
- Original User Request: c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\ORIGINAL_REQUEST.md
- Explorer Handoff: c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\explorer_m1_1\handoff.md

MANDATORY INTEGRITY WARNING:
DO NOT CHEAT. All implementations must be genuine. DO NOT hardcode test results, create dummy/facade implementations, or circumvent the intended task. A teamwork_auditor will independently verify your work. Integrity violations WILL be detected and your work WILL be rejected.

HARD CONSTRAINT (Integrity mode: demo):
The team must NOT read test source code (e.g. `test/`, `test/e2e/`) to understand expected behaviour before implementing. Follow the specifications in `SCOPE.md`, `ORIGINAL_REQUEST.md`, and the Explorer handoff report.

Your File Ownership (you have exclusive write ownership of these files):
- `core/channels/web_channel.py` (new)
- `core/channels/__init__.py`
- `core/channels/channel_manager.py`
- `core/main.py`
- `run_web.bat` (new)
- `run_web.sh` (new)
- `core/engine/supervisor.py`
- `core/inference_monitor/app.py`

Your mission:
Implement the Milestone 1 features per the Explorer's detailed specifications:
1. `core/channels/web_channel.py`:
   - Implement `WebChannel(BaseChannel)` with properties `name -> "web"`, `is_running`, `host`, `port`, `app`, `server`.
   - Implement lifecycle: `async def start(self)`, `async def stop(self)`, `async def on_config_reload(self)`.
   - Host uvicorn ASGI server as a managed asyncio task.
   - Implement `async def send_proactive_message(self, agent_name: str, text: str, **kwargs: Any) -> bool` broadcasting to both SSE (`sse_broadcast`) and WebSocket (`ws_broadcast`).
   - Implement standalone runner entry point `_run_standalone()` and `if __name__ == "__main__":` block.
2. `core/channels/__init__.py` & `core/channels/channel_manager.py`:
   - Export `WebChannel` in `__all__`.
   - Update `send_proactive_message()` in `channel_manager.py` to route to `web` if requested or in auto-detection fallback.
3. `core/main.py`:
   - Import and instantiate `WebChannel`, register it in `ChannelManager` alongside CLI and Telegram.
   - Replace ad-hoc `uvicorn.Server` creation and `web_task` with managed `channel_mgr.start_all()`.
   - Clean up `stop_web_and_supervisor()`.
4. Standalone Runners:
   - Create `run_web.bat` (running `python -m core.channels.web_channel`).
   - Create `run_web.sh` (running `python3 -m core.channels.web_channel "$@"`).
5. `core/engine/supervisor.py`:
   - Add single active binary tracking via `self._active_binary: Optional[Path] = None`.
   - Implement `discover_binaries() -> List[Dict[str, Any]]` scanning `self.base_bin_dir` for `llama-server*` executables, returning metadata dicts.
   - Implement `set_active_binary(binary_identifier_or_path: Union[str, Path]) -> Path`.
   - Implement `get_active_binary() -> Path`.
   - Update `resolve_binary(self, backend: Optional[str] = "vulkan", must_exist: bool = False) -> Path` to prioritize `self._active_binary` when set, while preserving backward compatibility with legacy calls.
6. `core/inference_monitor/app.py`:
   - Add `active_websockets: Set[Any]` to `MonitorState`.
   - Add `async def ws_broadcast(data: Any)`.
   - Add endpoints `GET /api/engine/binaries` and `POST /api/engine/binaries/select`.
   - Add `@app.websocket("/ws/chat")` supporting connect, ping/pong, turn execution, and broadcast.

Verification requirement:
After implementation:
- Run syntax/compilation checks (`python -m py_compile ...`).
- Run python one-liners verifying imports, supervisor binary methods, and endpoints.
- Run `pytest` to verify that all existing unit and E2E tests continue to pass without regression!
- Document your changes, verification commands, and test outputs in `c:\Users\matti\Desktop\CecioClaw\.agents\teamwork\worker_m1_1\handoff.md`.
- Send a message to your parent notifying completion.
