"""Interactive Command Line Interface (CLI) channel for CecioClaw with decoupled lifecycle."""

import asyncio
import inspect
import json
import logging
import socket
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from core.channels.base_channel import BaseChannel
from core.channels.event_router import EventRouter, resolve_agent_model_summary
from core.common import Paths
from core.common.actions import InteractiveAction, format_cli_actions_hint, normalize_actions
from core.engine import CecioEngine, CommandRouter
from core.engine.commands import send_command_output

logger = logging.getLogger(__name__)


def _find_free_port(start_port: int = 8765) -> int:
    """Find an available TCP port starting from start_port."""
    for p in range(start_port, start_port + 50):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", p))
                return p
            except OSError:
                continue
    return start_port


class CLIChannel(BaseChannel):
    """Encapsulates the CLI interactive loop, IPC stream server, and decoupled lifecycle."""

    def __init__(
        self,
        config_store: Optional[Any] = None,
        dispatcher: Optional[Any] = None,
        memory_mgr: Optional[Any] = None,
        engine: Optional[CecioEngine] = None,
        input_func: Optional[Callable[..., Any]] = None,
        on_exit_callback: Optional[Callable[..., Any]] = None,
        print_banner: bool = True,
        event_router: Optional[Any] = None,
        ipc_port: Optional[int] = None,
        enable_ipc: bool = True,
        headless: bool = False,
    ) -> None:
        """Initialize the CLIChannel.

        Args:
            config_store: Optional configuration store.
            dispatcher: Optional ToolDispatcher for tool invocation.
            memory_mgr: Optional MemoryManager for turn history.
            engine: Optional pre-configured CecioEngine instance.
            input_func: Optional custom input callable (e.g. for testing or piping).
            on_exit_callback: Optional callback invoked on /disconnetti.
            print_banner: Whether to print startup banner upon start.
            event_router: Optional central EventRouter instance.
            ipc_port: Optional port for local loopback TCP server.
            enable_ipc: Whether to start local loopback IPC server.
            headless: If True, do not start interactive stdin loop.
        """
        self._config_store = config_store
        self._engine = engine
        self._input_func = input_func
        self._on_exit_callback = on_exit_callback
        self._print_banner = print_banner
        self._owns_event_router = event_router is None
        self._event_router = (
            event_router
            if event_router is not None
            else EventRouter(config_store=config_store, dispatcher=dispatcher, memory_mgr=memory_mgr)
        )
        self._dispatcher = dispatcher
        self._memory_mgr = memory_mgr
        self._ipc_port_override = ipc_port
        self._enable_ipc = enable_ipc
        self._headless = headless

        self._is_running = False
        self._is_interactive_running = False
        self._read_task: Optional[asyncio.Task] = None
        self._turn_task: Optional[asyncio.Task] = None
        self._interactive_task: Optional[asyncio.Task] = None
        self._ipc_server: Optional[asyncio.Server] = None
        self._active_ipc_port: Optional[int] = None
        self._ipc_clients: Set[asyncio.StreamWriter] = set()
        self._pending_actions: List[InteractiveAction] = []
        self._active_agent: Optional[str] = None

        if engine is not None:
            initial_agent = self._resolve_default_agent()
            self._active_agent = initial_agent
            self._event_router.register_engine(initial_agent, engine)

    @property
    def _dispatcher(self) -> Optional[Any]:
        return self.__dispatcher

    @_dispatcher.setter
    def _dispatcher(self, value: Optional[Any]) -> None:
        self.__dispatcher = value
        if getattr(self, "_owns_event_router", False) and getattr(self, "_event_router", None) is not None:
            self._event_router._dispatcher = value

    @property
    def _memory_mgr(self) -> Optional[Any]:
        return self.__memory_mgr

    @_memory_mgr.setter
    def _memory_mgr(self, value: Optional[Any]) -> None:
        self.__memory_mgr = value
        if getattr(self, "_owns_event_router", False) and getattr(self, "_event_router", None) is not None:
            self._event_router._memory_mgr = value

    def _resolve_default_agent(self) -> str:
        """Resolve initial active agent focus without mutating any shared engine."""
        if self._active_agent:
            return self._active_agent
        if isinstance(getattr(self._engine, "current_agent", None), str) and self._engine.current_agent:
            return str(self._engine.current_agent)
        if self._config_store is not None:
            default_agent = None
            if hasattr(self._config_store, "get_default"):
                default_agent = self._config_store.get_default("global.default_agent", None)
            elif hasattr(self._config_store, "get"):
                default_agent = self._config_store.get("global.default_agent", None)
            if default_agent:
                return str(default_agent)
            if hasattr(self._config_store, "get_dict"):
                agents = self._config_store.get_dict("agents") or {}
                first_agent = next(iter(agents), None)
                if first_agent:
                    return str(first_agent)
        return "default"

    @property
    def active_agent(self) -> str:
        """Currently focused agent name for the interactive CLI channel."""
        if not self._active_agent:
            self._active_agent = self._resolve_default_agent()
        return self._active_agent

    def set_active_agent(self, agent_name: str) -> None:
        """Move CLI channel focus to `agent_name` without mutating any shared engine."""
        self._active_agent = agent_name
        self._engine = self._event_router.get_engine(agent_name)

    def _get_active_engine(self) -> CecioEngine:
        """Return the engine for the currently focused agent."""
        self._engine = self._event_router.get_engine(self.active_agent)
        return self._engine

    async def _deliver_cli_output(
        self,
        text: str,
        *,
        reply_callback: Optional[Callable[..., Any]] = None,
        markdown: bool = False,
        actions: Optional[List[Any]] = None,
    ) -> None:
        """Send CLI command output via IPC callback or local stdout/engine printer."""
        if reply_callback is not None or (
            self._engine is not None
            and hasattr(self._engine, "_print")
            and hasattr(self._engine, "_print_markdown")
        ):
            await send_command_output(
                text,
                reply_callback=reply_callback,
                engine=self._engine,
                markdown=markdown,
                actions=actions,
            )
            if reply_callback is None and actions:
                self._pending_actions = normalize_actions(actions)
            return

        print(text)
        if actions:
            self._pending_actions = normalize_actions(actions)
            hint = format_cli_actions_hint(actions)
            if hint:
                print(hint)

    def _list_available_agents(self) -> Dict[str, Dict[str, Any]]:
        """List configured agents in read-only form via EventRouter or config fallback."""
        if self._event_router is not None and hasattr(self._event_router, "list_agents"):
            return self._event_router.list_agents()
        cfg = self._config_store or (getattr(self._engine, "config", None) if self._engine is not None else None)
        if cfg is not None and hasattr(cfg, "get_dict"):
            return dict(cfg.get_dict("agents") or {})
        return {}

    def _get_agent_summary(self, agent_name: str) -> Tuple[str, int]:
        """Return `(model_id, max_context_tokens)` for `agent_name`."""
        if self._event_router is not None and hasattr(self._event_router, "get_agent_summary"):
            return self._event_router.get_agent_summary(agent_name)
        cfg = self._config_store or (getattr(self._engine, "config", None) if self._engine is not None else None)
        return resolve_agent_model_summary(cfg, agent_name)

    async def _handle_cli_local_command(
        self,
        raw_cmd: str,
        *,
        current_agent: str,
        set_agent: Callable[[str], None],
        reply_callback: Optional[Callable[..., Any]] = None,
    ) -> Optional[str]:
        """Handle CLI-owned control commands (`/disconnetti`, `/chiudi`, `/agente`)."""
        stripped = raw_cmd.strip()
        if not stripped.startswith("/"):
            return None

        parts = stripped.split(None, 1)
        cmd = parts[0][1:].split("@", 1)[0].strip().lower()
        args = parts[1].strip() if len(parts) > 1 else ""

        if cmd == "disconnetti":
            logger.info("CLI requested disconnect")
            if reply_callback is None:
                print("👋 Client CLI disconnesso. Il demone CecioClaw rimane attivo.")
            return "disconnect"

        if cmd == "chiudi":
            logger.info("CLI requested daemon shutdown")
            await self._deliver_cli_output(
                "🛑 Spegnimento del demone CecioClaw in corso...",
                reply_callback=reply_callback,
            )
            if CommandRouter.shutdown_callback:
                try:
                    res = CommandRouter.shutdown_callback()
                    if inspect.isawaitable(res):
                        await res
                except Exception as e:
                    logger.error("Error executing shutdown callback: %s", e)
            else:
                await self._deliver_cli_output(
                    "⚠️ Callback di spegnimento non configurata.",
                    reply_callback=reply_callback,
                )
            return "shutdown"

        if cmd == "agente":
            agents = self._list_available_agents()
            if not args:
                if not agents:
                    await self._deliver_cli_output(
                        "⚠️ Nessun agente configurato in `config.yaml`.",
                        reply_callback=reply_callback,
                        markdown=True,
                    )
                    return "handled"

                lines = [f"👤 **Agente attivo:** `{current_agent}`\n", "**Agenti disponibili:**"]
                actions: List[Dict[str, Any]] = []
                for idx, ag_name in enumerate(agents.keys()):
                    marker = "🟢" if ag_name == current_agent else "⚪"
                    desc = (agents[ag_name] or {}).get("description", "") if isinstance(agents[ag_name], dict) else ""
                    suffix = f" — {desc}" if desc else ""
                    lines.append(f"- {marker} `{ag_name}`{suffix}")
                    actions.append(
                        InteractiveAction(
                            id=f"agent_{ag_name}",
                            label=f"{'✅ ' if ag_name == current_agent else ''}{ag_name}",
                            command=f"/agente {ag_name}",
                            row=idx // 2,
                        ).to_dict()
                    )
                lines.append("\nUsa `/agente <nome>` o scegli un'opzione:")
                await self._deliver_cli_output(
                    "\n".join(lines),
                    reply_callback=reply_callback,
                    markdown=True,
                    actions=actions,
                )
                return "handled"

            target_name = args.strip()
            if not agents or target_name not in agents:
                avail = ", ".join(f"`{k}`" for k in agents.keys())
                await self._deliver_cli_output(
                    f"❌ Agente `{target_name}` non trovato in configurazione.\nAgenti disponibili: {avail}",
                    reply_callback=reply_callback,
                    markdown=True,
                )
                return "handled"

            try:
                if self._event_router is not None and hasattr(self._event_router, "get_engine_async"):
                    target_eng = await self._event_router.get_engine_async(target_name)
                    model_cfg = getattr(target_eng, "model_config", None) or {}
                    model_id = str(model_cfg.get("id", "?"))
                    ctx_tokens = int(getattr(target_eng, "context_max_tokens", 8192))
                else:
                    model_id, ctx_tokens = self._get_agent_summary(target_name)

                set_agent(target_name)
                logger.info("CLI agent focus switched: %s -> %s", current_agent, target_name)
                await self._deliver_cli_output(
                    f"🎯 Focus su agente: {target_name} (modello: {model_id}, ctx: {ctx_tokens})",
                    reply_callback=reply_callback,
                )
            except Exception as exc:
                await self._deliver_cli_output(f"❌ {exc}", reply_callback=reply_callback)
            return "handled"

        return None

    def _resolve_pending_action(
        self,
        raw_cmd: str,
        pending_actions: Optional[List[InteractiveAction]] = None,
    ) -> str:
        """Resolve numeric shortcut (e.g. '1', '2') against latest non-blocking actions."""
        clean = raw_cmd.strip()
        if not clean.isdigit():
            return clean
        idx = int(clean)
        candidates = (
            pending_actions
            if pending_actions
            else (self._pending_actions or list(getattr(self._engine, "_last_actions", []) or []))
        )
        if 1 <= idx <= len(candidates):
            return candidates[idx - 1].command
        return clean

    @property
    def name(self) -> str:
        """Channel identifier."""
        return "cli"

    @property
    def is_running(self) -> bool:
        """True if the CLI channel or IPC server is active."""
        return self._is_running

    @property
    def is_interactive_running(self) -> bool:
        """True if the interactive stdin reader loop is actively running."""
        return self._is_interactive_running

    @property
    def ipc_port(self) -> Optional[int]:
        """Bound TCP port of the local IPC server, if running."""
        return self._active_ipc_port

    @property
    def engine(self) -> Optional[CecioEngine]:
        """Access the underlying CecioEngine instance."""
        return self._engine

    def _get_or_create_engine(self) -> CecioEngine:
        """Ensure an active engine is available through EventRouter."""
        if self._engine is None:
            self._engine = self._event_router.get_engine(self.active_agent)
        if not self._active_agent and isinstance(getattr(self._engine, "current_agent", None), str):
            self._active_agent = str(self._engine.current_agent)
        return self._engine

    async def _read_line(self, loop: asyncio.AbstractEventLoop) -> Optional[str]:
        """Read a single line of input asynchronously."""
        try:
            if self._input_func is not None:
                if inspect.iscoroutinefunction(self._input_func):
                    return await self._input_func("\n> ")
                if callable(self._input_func):
                    res = self._input_func("\n> ")
                    if inspect.isawaitable(res):
                        return await res
                    return res
                return next(self._input_func)
            return await loop.run_in_executor(None, input, "\n> ")
        except (EOFError, StopIteration):
            return None

    async def _handle_ipc_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        """Handle communication with a connected local CLI client."""
        self._ipc_clients.add(writer)
        client_active_agent: str = self.active_agent
        client_pending_actions: List[InteractiveAction] = []
        logger.debug("Local CLI client connected via IPC")
        try:
            while self._is_running:
                line = await reader.readline()
                if not line:
                    break
                try:
                    payload = json.loads(line.decode("utf-8").strip())
                except Exception:
                    payload = {"action": "input", "text": line.decode("utf-8").strip()}

                action = payload.get("action") or "input"
                if action == "ping":
                    writer.write(b'{"type": "pong"}\n')
                    await writer.drain()
                elif action in ("/disconnetti", "disconnect", "detach"):
                    writer.write(b'{"type": "disconnected"}\n')
                    await writer.drain()
                    break
                elif action == "list_agents":
                    agents_map = self._list_available_agents()
                    default_agent = self._resolve_default_agent()
                    agents_list: List[Dict[str, Any]] = []
                    for ag_name, ag_cfg in agents_map.items():
                        cfg_dict = ag_cfg if isinstance(ag_cfg, dict) else {}
                        model_id, ctx_tokens = self._get_agent_summary(ag_name)
                        agents_list.append({
                            "name": ag_name,
                            "description": cfg_dict.get("description", ""),
                            "model": cfg_dict.get("model", ""),
                            "model_id": model_id,
                            "context_max_tokens": ctx_tokens,
                        })
                    writer.write(
                        json.dumps(
                            {
                                "type": "agents",
                                "default_agent": default_agent,
                                "agents": agents_list,
                            },
                            ensure_ascii=False,
                        ).encode("utf-8")
                        + b"\n"
                    )
                    await writer.drain()
                elif action == "get_history":
                    target = str(payload.get("agent") or client_active_agent)
                    try:
                        limit = max(1, min(int(payload.get("limit", 50)), 500))
                    except (TypeError, ValueError):
                        limit = 50
                    messages: List[Dict[str, Any]] = []
                    if self._event_router is not None:
                        eng = self._event_router.engines.get(target)
                        if eng is not None:
                            for msg in getattr(eng, "context_window", []):
                                role = msg.get("role")
                                if role in ("user", "assistant"):
                                    messages.append({"role": role, "content": msg.get("content", "")})
                            messages = messages[-limit:]
                    writer.write(
                        json.dumps(
                            {"type": "history", "agent": target, "messages": messages},
                            ensure_ascii=False,
                        ).encode("utf-8")
                        + b"\n"
                    )
                    await writer.drain()
                elif action in ("input", "message"):
                    req_channel = str(payload.get("channel") or "cli").strip().lower()
                    raw_text = str(payload.get("text", ""))
                    text = (
                        self._resolve_pending_action(raw_text, pending_actions=client_pending_actions)
                        if req_channel == "cli"
                        else raw_text
                    )
                    agent = payload.get("agent") or client_active_agent

                    async def reply_cb(
                        token_or_text: str,
                        markup: Optional[Any] = None,
                        actions: Optional[List[Any]] = None,
                    ) -> None:
                        nonlocal client_pending_actions
                        resp_data: Dict[str, Any] = {"type": "reply", "content": token_or_text}
                        if actions:
                            norm = normalize_actions(actions)
                            if norm:
                                if req_channel == "cli":
                                    client_pending_actions = norm
                                    self._pending_actions = norm
                                resp_data["actions"] = [a.to_dict() for a in norm]
                        writer.write(json.dumps(resp_data, ensure_ascii=False).encode("utf-8") + b"\n")
                        await writer.drain()

                    def on_switch(new_agent: str) -> None:
                        nonlocal client_active_agent
                        client_active_agent = new_agent
                        self.set_active_agent(new_agent)

                    try:
                        if req_channel == "cli":
                            local_status = await self._handle_cli_local_command(
                                text,
                                current_agent=agent,
                                set_agent=on_switch,
                                reply_callback=reply_cb,
                            )
                            if local_status == "disconnect":
                                writer.write(b'{"type": "disconnected"}\n')
                                await writer.drain()
                                break
                            if local_status == "shutdown":
                                done_payload = {"type": "done", "agent": client_active_agent}
                                writer.write(json.dumps(done_payload, ensure_ascii=False).encode("utf-8") + b"\n")
                                await writer.drain()
                                break
                            if local_status == "handled":
                                done_payload = {"type": "done", "agent": client_active_agent}
                                writer.write(json.dumps(done_payload, ensure_ascii=False).encode("utf-8") + b"\n")
                                await writer.drain()
                                continue

                        await self._event_router.dispatch_input(
                            agent_name=agent,
                            text=text,
                            channel=req_channel,
                            reply_callback=reply_cb,
                        )
                        done_payload = {
                            "type": "done",
                            "agent": agent if req_channel != "cli" else client_active_agent,
                        }
                        writer.write(json.dumps(done_payload, ensure_ascii=False).encode("utf-8") + b"\n")
                        await writer.drain()
                    except Exception as err:
                        err_payload = {"type": "error", "message": str(err)}
                        writer.write(json.dumps(err_payload).encode("utf-8") + b"\n")
                        await writer.drain()
        except (asyncio.CancelledError, ConnectionResetError, BrokenPipeError):
            pass
        finally:
            self._ipc_clients.discard(writer)
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass
            logger.debug("Local CLI client disconnected")

    async def _start_ipc_server(self) -> None:
        """Start the loopback TCP IPC server."""
        port = self._ipc_port_override
        if port is None and self._config_store and hasattr(self._config_store, "get_default"):
            port = self._config_store.get_default("channels.cli.port", None)
        if port is None:
            port = _find_free_port(8765)

        try:
            self._ipc_server = await asyncio.start_server(
                self._handle_ipc_client,
                host="127.0.0.1",
                port=port,
            )
            self._active_ipc_port = port
            logger.info("CLI IPC stream server listening on 127.0.0.1:%d", port)
            port_file = Paths.daemon_port
            port_file.parent.mkdir(parents=True, exist_ok=True)
            port_file.write_text(str(port), encoding="utf-8")
        except Exception as e:
            logger.warning("Could not start CLI IPC stream server on port %d: %s", port, e)

    async def _run_interactive_loop(self) -> None:
        """Execute the interactive CLI loop reading standard input."""
        eng = self._get_or_create_engine()
        self._is_interactive_running = True
        loop = asyncio.get_running_loop()

        if self._print_banner:
            print("\n" + "=" * 25)
            print("  CecioClaw Ready")
            print("=" * 25)
            print(f"  Agent: {self.active_agent}")
            print("  (Config file watching: ON)")
            print("=" * 25 + "\n")

        while self._is_interactive_running and self._is_running:
            try:
                self._read_task = asyncio.create_task(self._read_line(loop))
                raw_input = await self._read_task
            except KeyboardInterrupt:
                logger.info("CLI received KeyboardInterrupt at prompt, disconnecting")
                print("\n👋 CLI disconnected.")
                break
            except asyncio.CancelledError:
                logger.debug("CLIChannel input reading task cancelled")
                break
            finally:
                self._read_task = None

            if raw_input is None:
                break

            cmd = self._resolve_pending_action(raw_input.strip())
            if not cmd:
                continue

            local_status = await self._handle_cli_local_command(
                cmd,
                current_agent=self.active_agent,
                set_agent=self.set_active_agent,
                reply_callback=None,
            )
            if local_status == "disconnect":
                if self._on_exit_callback:
                    try:
                        res = self._on_exit_callback()
                        if inspect.isawaitable(res):
                            await res
                    except Exception as e:
                        logger.error("Error in on_exit_callback: %s", e)
                break
            if local_status == "shutdown":
                break
            if local_status == "handled":
                continue

            if cmd.lower() == "/riavvia":
                if CommandRouter.restart_callback:
                    try:
                        res = CommandRouter.restart_callback()
                        if inspect.isawaitable(res):
                            await res
                    except Exception as e:
                        logger.error("Error executing restart callback: %s", e)
                continue

            if cmd.lower() == "/ferma":
                active_eng = self._get_active_engine()
                was_aborted = await active_eng.abort_current_turn()
                if was_aborted:
                    print("\n🛑 Elaborazione interrotta.")
                else:
                    print("ℹ️ Nessuna operazione in corso da interrompere.")
                continue

            self._turn_task = asyncio.create_task(
                self._event_router.dispatch_input(
                    agent_name=self.active_agent,
                    text=cmd,
                    channel="cli",
                )
            )

            try:
                await self._turn_task
            except (KeyboardInterrupt, asyncio.CancelledError):
                logger.info("Turn interrupted in CLI by user")
                await self._get_active_engine().abort_current_turn()
                try:
                    if self._turn_task and not self._turn_task.done():
                        await self._turn_task
                except (asyncio.CancelledError, Exception, KeyboardInterrupt):
                    pass
                print("\n🛑 Elaborazione interrotta.")
            except Exception as e:
                logger.error("CLI process error: %s", e)
                print(f"❌ Error: {e}")
            finally:
                self._turn_task = None

        self._is_interactive_running = False
        if self._input_func is not None:
            self._is_running = False

    async def start(self) -> None:
        """Start the CLI channel and IPC server.

        If input_func is provided (e.g. in test suites), executes the loop synchronously.
        In normal headless daemon mode, runs the IPC server and detaches the interactive loop.
        """
        eng = self._get_or_create_engine()

        if self._dispatcher is not None and self._memory_mgr is not None:
            asyncio.create_task(eng.startup_tasks(self._dispatcher, self._memory_mgr))

        self._is_running = True

        if self._input_func is not None:
            await self._run_interactive_loop()
        else:
            if self._enable_ipc:
                await self._start_ipc_server()
            if not self._headless:
                self._interactive_task = asyncio.create_task(self._run_interactive_loop())

    def restart_interactive(self) -> bool:
        """Restart or reconnect the interactive CLI loop on a running daemon."""
        if not self._is_running:
            return False
        if self._interactive_task is None or self._interactive_task.done():
            self._interactive_task = asyncio.create_task(self._run_interactive_loop())
            return True
        return False

    async def stop(self) -> None:
        """Stop the CLI channel, IPC server, and interactive reader cleanly."""
        self._is_running = False
        self._is_interactive_running = False

        if self._ipc_server is not None:
            try:
                self._ipc_server.close()
                await self._ipc_server.wait_closed()
            except Exception as e:
                logger.debug("Error closing IPC server: %s", e)
            self._ipc_server = None

        port_file = Paths.daemon_port
        if port_file.exists():
            try:
                port_file.unlink()
            except Exception:
                pass

        for client in list(self._ipc_clients):
            try:
                client.close()
            except Exception:
                pass
        self._ipc_clients.clear()

        if self._turn_task and not self._turn_task.done():
            if self._engine:
                await self._engine.abort_current_turn()
            try:
                await self._turn_task
            except (asyncio.CancelledError, Exception, KeyboardInterrupt):
                pass
            self._turn_task = None

        if self._read_task and not self._read_task.done():
            self._read_task.cancel()
            try:
                await self._read_task
            except (asyncio.CancelledError, Exception):
                pass
            finally:
                self._read_task = None

        if self._interactive_task and not self._interactive_task.done():
            self._interactive_task.cancel()
            try:
                await self._interactive_task
            except (asyncio.CancelledError, Exception):
                pass
            finally:
                self._interactive_task = None

        if self._owns_event_router:
            try:
                await self._event_router.close()
            except Exception as e:
                logger.error("Error closing CLI EventRouter: %s", e)

    async def on_config_reload(self) -> None:
        """Handle dynamic configuration reload on the CLI engine."""
        if self._engine:
            try:
                old_agent = self._engine.current_agent
                changed = await self._engine.async_refresh_config()
                if changed:
                    logger.warning("Agent changed: %s -> %s", old_agent, self._engine.current_agent)
            except Exception as e:
                logger.error("Failed to refresh CLI engine config: %s", e)

    async def send_proactive_message(
        self,
        agent_name: str,
        text: str,
        actions: Optional[List[Any]] = None,
    ) -> None:
        """Display a proactive notification and optional non-blocking actions on the CLI."""
        import re
        clean_text = re.sub(r'<[^>]+>', '', text)
        hint = ""
        if actions:
            norm = normalize_actions(actions)
            if norm:
                self._pending_actions = norm
                if self._engine is not None:
                    self._engine._last_actions = norm
                hint = format_cli_actions_hint(norm)
        print(f"\n{clean_text}{hint}\n> ", end="", flush=True)
