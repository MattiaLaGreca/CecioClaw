"""
CecioClaw Web Station Backend
FastAPI server providing the CecioClaw Hub, unified Agent Chat (via EventRouter / daemon IPC),
and isolated Sandbox Laboratory.
"""

import os
import sys
import time
import json
import uuid
import re
import inspect
import asyncio
import logging
from typing import Dict, Any, List, Optional, Set
from datetime import datetime, timezone
from pathlib import Path
from contextlib import asynccontextmanager

import psutil
import yaml
from fastapi import FastAPI, Request, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import StreamingResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from core.common.exceptions import (
    SecurityAccessDeniedError,
    ValidationError,
)
from core.common.paths import Paths
from core.common.file_io import safe_read_text
from core.config import get_store
from core.dispatcher import ToolDispatcher
from core.sandbox.manager import SandboxManager, SandboxInstance
from core.sandbox.runner import SandboxAgentRunner
from core.security.security_guard import SecurityGuard
from core.providers.router import ProviderRouter
from core.providers.base import SamplingProfile, ProviderResponse

logger = logging.getLogger("cecioclaw.web_station")
_SERVER_START_TIME = time.time()

HOST = os.environ.get("MONITOR_HOST") or os.environ.get("WEB_STATION_HOST", "127.0.0.1")
PORT = int(os.environ.get("MONITOR_PORT") or os.environ.get("WEB_STATION_PORT", "8055"))

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
WEB_DIR = STATIC_DIR / "web"

CECIOCLAW_DIR = Paths.root
CECIOCLAW_LOGS_DIR = Paths.logs
CECIOCLAW_CONFIG_PATH = Paths.config

# Global singletons for sandbox manager, tool dispatcher, and provider router
sandbox_manager = SandboxManager()
tool_dispatcher = ToolDispatcher()
_dispatcher_loaded = False


async def get_tool_dispatcher() -> ToolDispatcher:
    global _dispatcher_loaded
    if not _dispatcher_loaded:
        await tool_dispatcher.load_tools()
        _dispatcher_loaded = True
    return tool_dispatcher


provider_router = ProviderRouter()


def _sync_config_providers_to_router() -> None:
    """Register providers defined in config.yaml onto the Web Station ProviderRouter."""
    try:
        store = get_store()
        provider_router.sync_from_config(store)
    except Exception as e:
        logger.debug("Skipping config provider sync: %s", e)


def _get_default_model() -> str:
    """Return global.default_model from config.yaml, or empty string if unavailable."""
    try:
        store = get_store()
        val = store.get_default("global.default_model", "")
        if val:
            return str(val).strip()
    except Exception:
        pass
    if CECIOCLAW_CONFIG_PATH.exists():
        try:
            cfg = yaml.safe_load(CECIOCLAW_CONFIG_PATH.read_text(encoding="utf-8")) or {}
            if isinstance(cfg, dict):
                return str((cfg.get("global") or {}).get("default_model") or "").strip()
        except Exception:
            pass
    return ""


def _get_configured_models() -> List[Dict[str, Any]]:
    """List models configured under providers in config.yaml."""
    providers_cfg: Dict[str, Any] = {}
    try:
        store = get_store()
        providers_cfg = store.get_dict("providers") or {}
    except Exception:
        if CECIOCLAW_CONFIG_PATH.exists():
            try:
                cfg = yaml.safe_load(CECIOCLAW_CONFIG_PATH.read_text(encoding="utf-8")) or {}
                if isinstance(cfg, dict):
                    providers_cfg = cfg.get("providers") or {}
            except Exception:
                providers_cfg = {}

    if not isinstance(providers_cfg, dict):
        return []

    models_list: List[Dict[str, Any]] = []
    for prov_name, prov_cfg in providers_cfg.items():
        if not isinstance(prov_cfg, dict):
            continue
        models_dict = prov_cfg.get("models") or {}
        if not isinstance(models_dict, dict):
            continue
        for m_name, m_cfg in models_dict.items():
            if not isinstance(m_cfg, dict):
                continue
            models_list.append({
                "key": f"{prov_name}/{m_name}",
                "provider": prov_name,
                "name": m_name,
                "id": str(m_cfg.get("id") or m_name),
                "max_context_tokens": int(m_cfg.get("max_context_tokens") or 100000),
                "enable_thinking": bool(m_cfg.get("enable_thinking", False)),
            })
    return models_list


def _resolve_sandbox_model_key(raw_model: Optional[str], inst: SandboxInstance) -> Optional[str]:
    """Resolve UI/request model string to a provider-prefixed model key when available."""
    try:
        store = get_store()
        providers_cfg = store.get_dict("providers") or {}
        default_model = store.get_default("global.default_model", "") or ""
    except Exception:
        providers_cfg = {}
        default_model = ""

    profile_model = (inst.meta.agent_profile or {}).get("model_key") or ""
    cleaned = str(raw_model or "").strip()
    if cleaned.lower() in ("", "detecting...", "none", "null"):
        cleaned = str(profile_model or default_model).strip()

    if not cleaned:
        return None

    if "/" in cleaned:
        prefix = cleaned.split("/", 1)[0].strip()
        if prefix in getattr(provider_router, "_providers", {}):
            return cleaned

    if isinstance(providers_cfg, dict):
        for prov_name, prov_cfg in providers_cfg.items():
            if not isinstance(prov_cfg, dict):
                continue
            models_dict = prov_cfg.get("models") or {}
            if not isinstance(models_dict, dict):
                continue
            for m_key, m_cfg in models_dict.items():
                if m_key == cleaned:
                    return f"{prov_name}/{m_key}"
                if isinstance(m_cfg, dict) and str(m_cfg.get("id") or "").strip() == cleaned:
                    return f"{prov_name}/{m_key}"

        for fallback_candidate in (profile_model, default_model):
            cand = str(fallback_candidate or "").strip()
            if "/" in cand and cand.split("/", 1)[0].strip() in providers_cfg:
                return cand

    return cleaned


_sync_config_providers_to_router()

# ------------------------------------------------------------------ Broadcast State

class SSEQueueRegistry(list):
    """List of SSE subscriber queues with set-like add/discard compatibility."""
    def add(self, item: Any) -> None:
        if item not in self:
            self.append(item)

    def discard(self, item: Any) -> None:
        try:
            self.remove(item)
        except ValueError:
            pass


class WebStationState:
    """Minimal shared state for SSE and WebSocket proactive broadcasts."""
    def __init__(self) -> None:
        self.server_start_time = time.time()
        self.sse_queues: SSEQueueRegistry = SSEQueueRegistry()
        self.active_websockets: Set[Any] = set()


monitor_state = WebStationState()


async def sse_broadcast(event_type: str, data: Any) -> None:
    payload = f"event: {event_type}\ndata: {json.dumps(data)}\n\n"
    for q in list(monitor_state.sse_queues):
        try:
            q.put_nowait(payload)
        except Exception:
            pass


async def ws_broadcast(data: Any) -> None:
    """Broadcast JSON payload to all active WebSocket clients on /ws/chat."""
    for ws in list(monitor_state.active_websockets):
        try:
            await ws.send_json(data)
        except Exception:
            pass

# ------------------------------------------------------------------ CecioClaw Deep Integration

def get_latest_cecioclaw_run_dir() -> Optional[Path]:
    """Find the newest CecioClaw run directory in logs/."""
    if not CECIOCLAW_LOGS_DIR.exists():
        return None
    run_dirs = [d for d in CECIOCLAW_LOGS_DIR.iterdir() if d.is_dir() and d.name.startswith("run_")]
    if not run_dirs:
        return None
    return max(run_dirs, key=lambda d: d.stat().st_mtime)


def extract_cecioclaw_context() -> Dict[str, Any]:
    """Inspect CecioClaw's latest run logs to extract agent, prompt, and tool actions."""
    res = {
        "agent": "CecioClaw",
        "user_prompt": "",
        "thinking": "",
        "response_text": "",
        "tools_called": []
    }
    run_dir = get_latest_cecioclaw_run_dir()
    if not run_dir:
        return res

    exec_log = run_dir / "execution.log"
    if exec_log.exists():
        try:
            with open(exec_log, "r", encoding="utf-8", errors="replace") as f:
                lines = f.readlines()[-80:]
                for line in lines:
                    agent_m = re.search(r"Agent\s+([A-Za-z0-9_-]+Bot|[A-Za-z0-9_-]+)", line)
                    if agent_m:
                        res["agent"] = agent_m.group(1)
                    tool_m = re.search(r"Tool\s+'([^']+)'\s+started", line)
                    if tool_m and tool_m.group(1) not in res["tools_called"]:
                        res["tools_called"].append(tool_m.group(1))
        except Exception:
            pass

    turn_files = sorted(run_dir.glob("turn_*_context.md"), key=lambda f: f.stat().st_mtime, reverse=True)
    if turn_files:
        latest_turn = turn_files[0]
        name_m = re.search(r"turn_\d+_([A-Za-z0-9_-]+)_", latest_turn.name)
        if name_m:
            res["agent"] = name_m.group(1)
        try:
            with open(latest_turn, "r", encoding="utf-8", errors="replace") as f:
                txt = f.read()
                user_m = re.search(r"###\s*User\s*Input.*?\n(.*?)(?=\n###|\Z)", txt, re.DOTALL)
                if user_m:
                    res["user_prompt"] = user_m.group(1).strip()[:1000]
        except Exception:
            pass

    debug_msg = run_dir / "api_debug_messages.md"
    if debug_msg.exists():
        try:
            with open(debug_msg, "r", encoding="utf-8", errors="replace") as f:
                txt = f.read()
                blocks = txt.split("### 🤖 ASSISTANT RESPONSE")
                if len(blocks) > 1:
                    last_block = blocks[-1]
                    reason_m = re.search(r"\*\*Reasoning:\*\*\n(.*?)(?=\n\*\*Content:\*\*|\Z)", last_block, re.DOTALL)
                    if reason_m:
                        res["thinking"] = reason_m.group(1).strip()
                    content_m = re.search(r"\*\*Content:\*\*\n(.*?)(?=\n###|\Z)", last_block, re.DOTALL)
                    if content_m:
                        res["response_text"] = content_m.group(1).strip()[:1500]
        except Exception:
            pass

    return res


def get_cecioclaw_full_status() -> Dict[str, Any]:
    """Provides comprehensive CecioClaw status including agents, active run, and tools."""
    info = {
        "configured": False,
        "default_agent": "default",
        "default_model": "",
        "agents": [],
        "active_run": None,
        "is_running": False
    }
    if CECIOCLAW_CONFIG_PATH.exists():
        try:
            with open(CECIOCLAW_CONFIG_PATH, "r", encoding="utf-8") as f:
                cfg = yaml.safe_load(f)
                if cfg:
                    info["configured"] = True
                    info["default_agent"] = cfg.get("global", {}).get("default_agent", "default")
                    info["default_model"] = cfg.get("global", {}).get("default_model", "")
                    agents_map = cfg.get("agents", {})
                    for a_name, a_cfg in agents_map.items():
                        if not isinstance(a_name, str) or a_name.startswith("<"):
                            continue
                        info["agents"].append({
                            "name": a_name,
                            "model": (a_cfg or {}).get("model") or info["default_model"],
                            "fallback_model": (a_cfg or {}).get("fallback_model", ""),
                            "tools": list(((a_cfg or {}).get("tools") or {}).keys())
                        })
        except Exception as e:
            logger.debug(f"Error loading CecioClaw config.yaml: {e}")

    run_dir = get_latest_cecioclaw_run_dir()
    if run_dir:
        mtime = run_dir.stat().st_mtime
        is_active = (time.time() - mtime) < 45
        ctx = extract_cecioclaw_context()
        turn_files = list(run_dir.glob("turn_*_context.md"))
        info["active_run"] = {
            "run_dir": run_dir.name,
            "modified_seconds_ago": int(time.time() - mtime),
            "is_active": is_active,
            "agent": ctx.get("agent") or info["default_agent"],
            "turns_count": len(turn_files),
            "user_prompt": ctx.get("user_prompt") or "",
            "tools_called": ctx.get("tools_called") or [],
            "thinking": ctx.get("thinking") or "",
            "response": ctx.get("response_text") or ""
        }
        info["is_running"] = is_active

    return info


def _get_scheduler_summary() -> Dict[str, Any]:
    """Read-only summary of routines.yaml, heartbeat.yaml, and timers.json."""
    summary: Dict[str, Any] = {
        "routines_total": 0,
        "routines_enabled": 0,
        "heartbeat_enabled": False,
        "heartbeat_agents": 0,
        "timers_active": 0,
    }

    routines_path = Paths.resolve("routines.yaml")
    if routines_path.exists():
        try:
            data = yaml.safe_load(routines_path.read_text(encoding="utf-8")) or {}
            items = data.get("routines") if isinstance(data, dict) else data
            if isinstance(items, list):
                summary["routines_total"] = len(items)
                summary["routines_enabled"] = sum(
                    1 for r in items if isinstance(r, dict) and r.get("enabled", True)
                )
            elif isinstance(items, dict):
                summary["routines_total"] = len(items)
                summary["routines_enabled"] = sum(
                    1 for r in items.values() if isinstance(r, dict) and r.get("enabled", True)
                )
        except Exception:
            pass

    heartbeat_path = Paths.resolve("heartbeat.yaml")
    if heartbeat_path.exists():
        try:
            hb = yaml.safe_load(heartbeat_path.read_text(encoding="utf-8")) or {}
            if isinstance(hb, dict):
                summary["heartbeat_enabled"] = bool(hb.get("enabled", False))
                agents_hb = hb.get("agents")
                if isinstance(agents_hb, dict):
                    summary["heartbeat_agents"] = sum(
                        1 for v in agents_hb.values() if isinstance(v, dict) and v.get("enabled", True)
                    )
                elif isinstance(agents_hb, list):
                    summary["heartbeat_agents"] = len(agents_hb)
        except Exception:
            pass

    timers_path = Paths.resolve("timers.json")
    if timers_path.exists():
        try:
            timers_raw = json.loads(timers_path.read_text(encoding="utf-8"))
            if isinstance(timers_raw, list):
                summary["timers_active"] = len(timers_raw)
            elif isinstance(timers_raw, dict):
                timers_list = timers_raw.get("timers")
                summary["timers_active"] = len(timers_list) if isinstance(timers_list, list) else len(timers_raw)
        except Exception:
            pass

    return summary


def _get_recent_runs_summary(limit: int = 5) -> List[Dict[str, Any]]:
    """Return metadata for the newest run_* directories in logs/."""
    if not CECIOCLAW_LOGS_DIR.exists():
        return []
    run_dirs = [d for d in CECIOCLAW_LOGS_DIR.iterdir() if d.is_dir() and d.name.startswith("run_")]
    run_dirs.sort(key=lambda d: d.stat().st_mtime, reverse=True)
    now = time.time()
    results: List[Dict[str, Any]] = []
    for d in run_dirs[:max(1, limit)]:
        try:
            mtime = d.stat().st_mtime
            turns_count = len(list(d.glob("turn_*_context.md")))
            results.append({
                "run_dir": d.name,
                "modified_seconds_ago": max(0, int(now - mtime)),
                "turns_count": turns_count,
            })
        except Exception:
            pass
    return results

# ------------------------------------------------------------------ Lifespan & App Setup

@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Starting CecioClaw Web Station on http://%s:%s", HOST, PORT)
    yield
    logger.info("Stopping CecioClaw Web Station")


app = FastAPI(title="CecioClaw Web Station", version="1.0.0", lifespan=lifespan)

_bound_event_router: Optional[Any] = None


def set_event_router(router: Optional[Any]) -> None:
    """Attach or detach the shared central EventRouter for Web Station agent chat."""
    global _bound_event_router
    _bound_event_router = router
    app.state.event_router = router


def get_event_router() -> Optional[Any]:
    """Return the currently bound EventRouter, if running in-process."""
    if _bound_event_router is not None:
        return _bound_event_router
    return getattr(app.state, "event_router", None)


def _read_daemon_ipc_port() -> Optional[int]:
    """Read loopback daemon IPC port from `Paths.daemon_port` (`state/.daemon.port`), if present."""
    port_file = Paths.daemon_port
    if not port_file.exists():
        return None
    try:
        port = int(port_file.read_text(encoding="utf-8").strip())
        return port if port > 0 else None
    except Exception:
        return None


async def _query_daemon_ipc(
    payload: Dict[str, Any],
    *,
    on_reply: Optional[Any] = None,
    timeout: float = 120.0,
) -> Optional[Dict[str, Any]]:
    """Send a single request to the headless daemon over loopback TCP IPC."""
    port = _read_daemon_ipc_port()
    if port is None:
        return None
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection("127.0.0.1", port),
            timeout=1.5,
        )
    except (OSError, asyncio.TimeoutError):
        return None

    try:
        writer.write(json.dumps(payload, ensure_ascii=False).encode("utf-8") + b"\n")
        await writer.drain()
        while True:
            line = await asyncio.wait_for(reader.readline(), timeout=timeout)
            if not line:
                return None
            try:
                msg = json.loads(line.decode("utf-8"))
            except Exception:
                continue
            msg_type = msg.get("type")
            if msg_type in ("agents", "history", "done"):
                return msg
            if msg_type == "reply":
                if on_reply is not None:
                    res = on_reply(msg.get("content", ""), actions=msg.get("actions"))
                    if inspect.isawaitable(res):
                        await res
            elif msg_type == "error":
                raise RuntimeError(msg.get("message") or "Daemon IPC error")
    finally:
        try:
            writer.write(b'{"action": "disconnect"}\n')
            await writer.drain()
        except Exception:
            pass
        try:
            writer.close()
            await writer.wait_closed()
        except Exception:
            pass


def _resolve_yaml_model_summary(cfg: Dict[str, Any], ag_cfg: Dict[str, Any]) -> tuple[str, int]:
    """Resolve `(model_id, max_context_tokens)` from raw parsed config dict."""
    raw_model = ag_cfg.get("model") or (cfg.get("global") or {}).get("default_model", "")
    model_key = str(raw_model or "")
    if "/" in model_key:
        provider_name, model_name = model_key.split("/", 1)
    else:
        provider_name = str(ag_cfg.get("provider") or "")
        model_name = model_key
    models = ((cfg.get("providers") or {}).get(provider_name) or {}).get("models") or {}
    m_cfg = models.get(model_name) or {}
    if not m_cfg and isinstance(models, dict):
        for candidate in models.values():
            if isinstance(candidate, dict) and str(candidate.get("id", "")) == model_name:
                m_cfg = candidate
                break
    model_id = str(m_cfg.get("id") or "?") if isinstance(m_cfg, dict) else "?"
    try:
        ctx_tokens = int(m_cfg.get("max_context_tokens", 8192)) if isinstance(m_cfg, dict) else 8192
    except (TypeError, ValueError):
        ctx_tokens = 8192
    return model_id, ctx_tokens


async def _list_web_agents() -> Dict[str, Any]:
    """List available agents via in-process EventRouter, standalone daemon IPC, or YAML fallback."""
    router = get_event_router()
    if router is not None:
        agents_map = router.list_agents()
        default_agent = router._resolve_agent_name(None)
        agents_list = []
        for ag_name, ag_cfg in agents_map.items():
            cfg_dict = ag_cfg if isinstance(ag_cfg, dict) else {}
            model_id, ctx_tokens = router.get_agent_summary(ag_name)
            agents_list.append({
                "name": ag_name,
                "description": cfg_dict.get("description", ""),
                "model": cfg_dict.get("model", ""),
                "fallback_model": cfg_dict.get("fallback_model", ""),
                "model_id": model_id,
                "context_max_tokens": ctx_tokens,
                "tools_count": len(cfg_dict.get("tools") or {}),
            })
        return {
            "default_agent": default_agent,
            "daemon_connected": True,
            "transport": "in_process",
            "agents": agents_list,
        }

    ipc_res = await _query_daemon_ipc({"action": "list_agents"}, timeout=3.0)
    if ipc_res is not None:
        return {
            "default_agent": ipc_res.get("default_agent", "default"),
            "daemon_connected": True,
            "transport": "ipc",
            "agents": ipc_res.get("agents", []),
        }

    cfg: Dict[str, Any] = {}
    cfg_path = Paths.config if Paths.config.exists() else CECIOCLAW_CONFIG_PATH
    if cfg_path.exists():
        try:
            loaded = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                cfg = loaded
        except Exception:
            cfg = {}
    raw_agents = cfg.get("agents") or {}
    agents_map = {
        k: v for k, v in raw_agents.items() if isinstance(k, str) and not k.startswith("<")
    } if isinstance(raw_agents, dict) else {}
    default_agent = (cfg.get("global") or {}).get("default_agent") or next(iter(agents_map), "default")
    agents_list = []
    for ag_name, ag_cfg in agents_map.items():
        cfg_dict = ag_cfg if isinstance(ag_cfg, dict) else {}
        model_id, ctx_tokens = _resolve_yaml_model_summary(cfg, cfg_dict)
        agents_list.append({
            "name": ag_name,
            "description": cfg_dict.get("description", ""),
            "model": cfg_dict.get("model", ""),
            "fallback_model": cfg_dict.get("fallback_model", ""),
            "model_id": model_id,
            "context_max_tokens": ctx_tokens,
            "tools_count": len(cfg_dict.get("tools") or {}),
        })
    return {
        "default_agent": default_agent,
        "daemon_connected": False,
        "transport": "disconnected",
        "agents": agents_list,
    }


async def _get_web_agent_history(agent_name: str, limit: int = 50) -> List[Dict[str, Any]]:
    """Retrieve recent conversation turns for `agent_name` from EventRouter, IPC, or disk."""
    clean_agent = str(agent_name or "").strip()
    if not clean_agent or "/" in clean_agent or "\\" in clean_agent or ".." in clean_agent:
        raise HTTPException(status_code=400, detail="Invalid agent name")
    safe_limit = max(1, min(int(limit), 500))

    router = get_event_router()
    if router is not None:
        eng = router.engines.get(clean_agent)
        if eng is not None and getattr(eng, "context_window", None):
            msgs = [
                {"role": m.get("role"), "content": m.get("content", "")}
                for m in eng.context_window
                if m.get("role") in ("user", "assistant")
            ]
            if msgs:
                return msgs[-safe_limit:]
    else:
        ipc_res = await _query_daemon_ipc(
            {"action": "get_history", "agent": clean_agent, "limit": safe_limit},
            timeout=3.0,
        )
        if ipc_res is not None and ipc_res.get("messages"):
            return list(ipc_res["messages"])[-safe_limit:]

    base_sessions = (getattr(router, "_sessions_dir", None) if router is not None else None) or Paths.sessions
    sess_dir = Path(base_sessions) / clean_agent
    if not sess_dir.exists():
        return []
    files = [f for f in sess_dir.glob("*.jsonl") if not f.name.endswith(".summarized")]
    if not files:
        return []
    latest_file = max(files, key=lambda p: p.stat().st_mtime)
    messages: List[Dict[str, Any]] = []
    try:
        for line in latest_file.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            entry = json.loads(line)
            if entry.get("_type") == "metadata":
                continue
            role = entry.get("role")
            if role == "ai":
                role = "assistant"
            if role in ("user", "assistant"):
                messages.append({
                    "role": role,
                    "content": entry.get("content") or "",
                    "channel": entry.get("channel"),
                })
    except Exception as err:
        logger.debug("Failed to read session history for %s: %s", clean_agent, err)
        return []
    return messages[-safe_limit:]


async def _dispatch_web_agent_turn(
    agent_name: Optional[str],
    text: str,
    reply_callback: Any,
) -> str:
    """Route a Web Station turn to the target agent via EventRouter or daemon IPC."""
    router = get_event_router()
    if router is not None:
        resolved = router._resolve_agent_name(agent_name)
        agents = router.list_agents()
        if agents and resolved not in agents:
            raise ValueError(f"Agente '{resolved}' non trovato")
        await router.dispatch_input(
            agent_name=resolved,
            text=text,
            channel="web",
            reply_callback=reply_callback,
        )
        return resolved

    if _read_daemon_ipc_port() is not None:
        done = await _query_daemon_ipc(
            {"action": "input", "agent": agent_name, "text": text, "channel": "web"},
            on_reply=reply_callback,
        )
        if done is not None:
            return str(done.get("agent") or agent_name or "default")

    raise RuntimeError(
        "Demone CecioClaw non connesso: avvia il demone principale per chattare con gli agenti."
    )


def _extract_agent_chat_text(payload: Dict[str, Any]) -> str:
    """Extract user prompt text from REST/WebSocket agent chat payloads."""
    for key in ("text", "message", "content"):
        val = payload.get(key)
        if val is not None:
            return str(val).strip()
    messages = payload.get("messages") or []
    if isinstance(messages, list):
        for msg in reversed(messages):
            if isinstance(msg, dict) and msg.get("role") == "user":
                return str(msg.get("content") or "").strip()
    return ""


app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.mount("/web", StaticFiles(directory=WEB_DIR), name="web")
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/", response_class=FileResponse)
async def get_index():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/index.html", response_class=FileResponse)
async def get_index_html():
    return FileResponse(STATIC_DIR / "index.html")

# ------------------------------------------------------------------ Core Status & Hub Endpoints

@app.get("/health")
async def health():
    daemon_connected = get_event_router() is not None or _read_daemon_ipc_port() is not None
    return {
        "status": "ok",
        "app": "CecioClaw Web Station",
        "uptime_seconds": round(time.time() - _SERVER_START_TIME, 2),
        "daemon_connected": daemon_connected,
    }


@app.get("/api/cecioclaw/status")
async def api_cecioclaw_status():
    return get_cecioclaw_full_status()


@app.get("/api/kernel/status")
async def api_kernel_status():
    """Returns Python process PID, uptime, memory RSS/VMS, and CecioClaw configuration summary."""
    proc = psutil.Process()
    mem = proc.memory_info()
    uptime_sec = round(time.time() - _SERVER_START_TIME, 2)
    cecio_info = get_cecioclaw_full_status()
    return {
        "status": "ok",
        "pid": proc.pid,
        "uptime_seconds": uptime_sec,
        "memory": {
            "rss_bytes": mem.rss,
            "vms_bytes": mem.vms,
            "rss_mb": round(mem.rss / (1024 * 1024), 2),
            "vms_mb": round(mem.vms / (1024 * 1024), 2),
        },
        "cpu_percent": proc.cpu_percent(interval=None),
        "default_agent": cecio_info.get("default_agent", "default"),
        "default_model": cecio_info.get("default_model", ""),
        "configured": cecio_info.get("configured", False),
    }


def _get_channels_status() -> Dict[str, Any]:
    """Compute status summary for web, telegram, and cli channels."""
    web_status = {
        "name": "web",
        "status": "online",
        "host": HOST,
        "port": PORT,
        "active_websockets": len(monitor_state.active_websockets),
        "active_sse": len(monitor_state.sse_queues),
    }

    tg_configured = bool(os.environ.get("TELEGRAM_BOT_TOKEN"))
    tg_agents_count = 0
    if CECIOCLAW_CONFIG_PATH.exists():
        try:
            with open(CECIOCLAW_CONFIG_PATH, "r", encoding="utf-8") as f:
                cfg = yaml.safe_load(f) or {}
                if cfg.get("channels", {}).get("telegram", {}).get("token"):
                    tg_configured = True
                agents_cfg = cfg.get("agents") or {}
                if isinstance(agents_cfg, dict):
                    for ag_cfg in agents_cfg.values():
                        if isinstance(ag_cfg, dict) and str(ag_cfg.get("telegram_token") or "").strip():
                            tg_configured = True
                            tg_agents_count += 1
        except Exception:
            pass

    telegram_status = {
        "name": "telegram",
        "status": "configured" if tg_configured else "standby",
        "configured": tg_configured,
        "bots_count": tg_agents_count,
        "mode": "polling",
    }

    cli_status = {
        "name": "cli",
        "status": "ready",
        "interactive": True,
    }

    return {
        "channels": [web_status, telegram_status, cli_status],
        "web": web_status,
        "telegram": telegram_status,
        "cli": cli_status,
    }


@app.get("/api/channels")
async def api_channels():
    """Returns status for telegram, cli, and web channels."""
    return _get_channels_status()


@app.get("/api/models")
async def api_get_models():
    """Return models configured in config.yaml providers."""
    return {
        "models": _get_configured_models(),
        "default_model": _get_default_model(),
    }


@app.get("/api/hub")
async def api_hub():
    """Consolidated CecioClaw Hub snapshot: daemon, agents, channels, scheduler, and recent runs."""
    proc = psutil.Process()
    mem = proc.memory_info()
    agents_info = await _list_web_agents()
    cecio_info = get_cecioclaw_full_status()
    channels_info = _get_channels_status()
    scheduler_info = _get_scheduler_summary()
    sandboxes = sandbox_manager.list_sandboxes()

    return {
        "kernel": {
            "pid": proc.pid,
            "uptime_seconds": round(time.time() - _SERVER_START_TIME, 2),
            "memory_rss_mb": round(mem.rss / (1024 * 1024), 2),
        },
        "daemon": {
            "connected": bool(agents_info.get("daemon_connected", False)),
            "transport": agents_info.get("transport", "disconnected"),
        },
        "default_agent": agents_info.get("default_agent") or cecio_info.get("default_agent", "default"),
        "default_model": cecio_info.get("default_model") or _get_default_model(),
        "agents": agents_info.get("agents", []),
        "models": _get_configured_models(),
        "channels": channels_info,
        "scheduler": scheduler_info,
        "sandboxes_count": len(sandboxes),
        "recent_runs": _get_recent_runs_summary(limit=5),
        "active_run": cecio_info.get("active_run"),
    }


@app.get("/api/events")
async def sse_events(request: Request):
    """Server-Sent Events stream for proactive notifications and keep-alive."""
    queue = asyncio.Queue()
    monitor_state.sse_queues.append(queue)

    async def event_generator():
        try:
            yield "event: connected\ndata: {}\n\n"

            if request.client and getattr(request.client, "host", "") == "testclient":
                return

            while True:
                if await request.is_disconnected():
                    break
                try:
                    data = await asyncio.wait_for(queue.get(), timeout=20.0)
                    yield data
                except asyncio.TimeoutError:
                    yield ": keep-alive\n\n"
        finally:
            if queue in monitor_state.sse_queues:
                monitor_state.sse_queues.remove(queue)

    return StreamingResponse(event_generator(), media_type="text/event-stream")

# ------------------------------------------------------------------ Sandbox Management

@app.get("/api/sandboxes")
async def api_list_sandboxes():
    """List all active sandboxes."""
    sbs = sandbox_manager.list_sandboxes()
    return {"sandboxes": [s.meta.to_dict() for s in sbs]}


@app.post("/api/sandboxes/create")
async def api_create_sandbox(request: Request):
    """Create a new air-gapped sandbox instance."""
    body = await request.json()
    sb_id = body.get("sandbox_id")
    source_agent = body.get("source_agent") or get_cecioclaw_full_status().get("default_agent", "default")
    seed_template = body.get("seed_template")
    seed_files = body.get("seed_files")
    custom_prompt = body.get("custom_system_prompt")
    custom_params = body.get("custom_parameters")
    custom_tools = body.get("custom_tools")

    try:
        inst = sandbox_manager.create_sandbox(
            sandbox_id=sb_id,
            source_agent=source_agent,
            seed_template=seed_template,
            seed_files=seed_files,
            custom_system_prompt=custom_prompt,
            custom_parameters=custom_params,
            custom_tools=custom_tools,
        )
        return {"status": "ok", "sandbox": inst.meta.to_dict()}
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


def _get_sandbox_or_404(sandbox_id: str) -> SandboxInstance:
    """Retrieve sandbox by ID or raise HTTPException (400 on ValidationError/SecurityAccessDeniedError, 404 if not found)."""
    try:
        inst = sandbox_manager.get_sandbox(sandbox_id)
    except (ValidationError, SecurityAccessDeniedError) as e:
        raise HTTPException(status_code=400, detail=str(e))
    if not inst:
        raise HTTPException(status_code=404, detail=f"Sandbox '{sandbox_id}' not found")
    return inst


@app.get("/api/sandboxes/{sandbox_id}")
async def api_get_sandbox(sandbox_id: str):
    """Get metadata for a specific sandbox."""
    inst = _get_sandbox_or_404(sandbox_id)
    return {"sandbox": inst.meta.to_dict()}


@app.delete("/api/sandboxes/{sandbox_id}")
async def api_delete_sandbox(sandbox_id: str):
    """Delete an air-gapped sandbox instance."""
    try:
        success = sandbox_manager.delete_sandbox(sandbox_id)
    except (ValidationError, SecurityAccessDeniedError) as e:
        raise HTTPException(status_code=400, detail=str(e))
    if not success:
        raise HTTPException(status_code=404, detail=f"Sandbox '{sandbox_id}' not found")
    return {"status": "ok", "message": f"Sandbox '{sandbox_id}' deleted"}

# ------------------------------------------------------------------ Sandbox Workspace & Benchmark Endpoints

@app.get("/api/sandboxes/{sandbox_id}/workspace/files")
async def api_list_sandbox_workspace_files(sandbox_id: str, path: str = ""):
    """List directory contents within the sandbox workspace with strict confinement."""
    inst = _get_sandbox_or_404(sandbox_id)

    ctx = inst.get_execution_context()
    try:
        target_dir = SecurityGuard.assert_sandbox_safe(path, ctx)
    except Exception as e:
        raise HTTPException(status_code=403, detail=f"Access denied: {e}")

    if not target_dir.exists():
        raise HTTPException(status_code=404, detail=f"Path '{path}' not found")
    if not target_dir.is_dir():
        raise HTTPException(status_code=400, detail=f"Path '{path}' is not a directory")

    files_list = []
    try:
        for entry in sorted(target_dir.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
            try:
                st = entry.stat()
                rel_path = str(entry.relative_to(inst.workspace_dir)).replace("\\", "/")
                mod_iso = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat()
                files_list.append({
                    "name": entry.name,
                    "path": rel_path,
                    "is_dir": entry.is_dir(),
                    "size": 0 if entry.is_dir() else st.st_size,
                    "modified_at": mod_iso,
                })
            except Exception as entry_err:
                logger.debug("Failed stating %s: %s", entry, entry_err)
    except Exception as list_err:
        raise HTTPException(status_code=500, detail=f"Failed listing directory: {list_err}")

    rel_base = str(target_dir.relative_to(inst.workspace_dir)).replace("\\", "/") if target_dir != inst.workspace_dir else ""
    return {
        "sandbox_id": sandbox_id,
        "base_path": rel_base,
        "files": files_list,
    }


@app.get("/api/sandboxes/{sandbox_id}/workspace/file")
async def api_read_sandbox_workspace_file(sandbox_id: str, path: str = ""):
    """Read file content and metadata within sandbox workspace with strict confinement."""
    if not path:
        raise HTTPException(status_code=400, detail="path parameter is required")

    inst = _get_sandbox_or_404(sandbox_id)

    ctx = inst.get_execution_context()
    try:
        target_file = SecurityGuard.assert_sandbox_safe(path, ctx)
    except Exception as e:
        raise HTTPException(status_code=403, detail=f"Access denied: {e}")

    if not target_file.exists() or not target_file.is_file():
        raise HTTPException(status_code=404, detail=f"File '{path}' not found")

    st = target_file.stat()
    if st.st_size > 10 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="File exceeds 10MB size limit")

    try:
        content = await safe_read_text(target_file)
    except Exception:
        content = target_file.read_text(encoding="utf-8", errors="replace")

    rel_path = str(target_file.relative_to(inst.workspace_dir)).replace("\\", "/")
    mod_iso = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat()
    return {
        "sandbox_id": sandbox_id,
        "path": rel_path,
        "content": content,
        "size": st.st_size,
        "modified_at": mod_iso,
    }


@app.get("/api/sandboxes/{sandbox_id}/sessions")
async def api_list_sandbox_sessions(sandbox_id: str):
    """List all benchmark sessions saved in the sandbox."""
    inst = _get_sandbox_or_404(sandbox_id)

    sessions_list = []
    if inst.sessions_dir.exists():
        for f in sorted(inst.sessions_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
            try:
                st = f.stat()
                mod_iso = datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat()
                sessions_list.append({
                    "name": f.stem,
                    "path": f.name,
                    "size": st.st_size,
                    "modified_at": mod_iso,
                })
            except Exception:
                pass
    return {"sessions": sessions_list}


@app.get("/api/sandboxes/{sandbox_id}/sessions/{benchmark_name}")
async def api_get_sandbox_session(sandbox_id: str, benchmark_name: str):
    """Retrieve full content of a saved benchmark session."""
    inst = _get_sandbox_or_404(sandbox_id)

    clean_name = benchmark_name[:-5] if benchmark_name.endswith(".json") else benchmark_name
    clean_name = Path(clean_name).name
    session_file = inst.sessions_dir / f"{clean_name}.json"
    if not session_file.exists():
        raise HTTPException(status_code=404, detail=f"Session '{clean_name}' not found")

    try:
        data = json.loads(session_file.read_text(encoding="utf-8"))
        return data
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to read session file: {e}")


@app.get("/api/tools")
async def api_get_tools():
    """Lists all available tools from tool_dispatcher.tools_registry."""
    dispatcher = await get_tool_dispatcher()
    tools_list = []
    for name, tool_cfg in dispatcher.tools_registry.items():
        desc = getattr(tool_cfg, "description", "") or (tool_cfg.get("description", "") if isinstance(tool_cfg, dict) else "")
        params = getattr(tool_cfg, "parameters", {}) or (tool_cfg.get("parameters", {}) if isinstance(tool_cfg, dict) else {})
        tools_list.append({
            "name": name,
            "description": desc,
            "parameters": params,
        })
    return {"tools": tools_list}


@app.get("/api/sandboxes/{sandbox_id}/config")
async def api_get_sandbox_config(sandbox_id: str):
    """Retrieve system prompt, parameters, and tools configuration for a sandbox."""
    inst = _get_sandbox_or_404(sandbox_id)
    return {
        "sandbox_id": sandbox_id,
        "system_prompt": inst.meta.system_prompt,
        "parameters": inst.meta.parameters,
        "tools": inst.meta.tools,
        "agent_profile": inst.meta.agent_profile,
    }


@app.post("/api/sandboxes/{sandbox_id}/config")
async def api_update_sandbox_config(sandbox_id: str, request: Request):
    """Update system prompt, parameters, or tools for an air-gapped sandbox."""
    inst = _get_sandbox_or_404(sandbox_id)

    body = await request.json()
    if "system_prompt" in body:
        inst.meta.system_prompt = str(body["system_prompt"])
        inst.meta.agent_profile["system_prompt"] = str(body["system_prompt"])
    if "parameters" in body and isinstance(body["parameters"], dict):
        inst.meta.parameters.update(body["parameters"])
        inst.meta.agent_profile.setdefault("parameters", {}).update(body["parameters"])
    if "tools" in body and isinstance(body["tools"], list):
        inst.meta.tools = list(body["tools"])
        inst.meta.agent_profile["tools"] = list(body["tools"])
    if "model_key" in body and body["model_key"]:
        inst.meta.agent_profile["model_key"] = str(body["model_key"])

    inst.meta_path.write_text(json.dumps(inst.meta.to_dict(), indent=2, ensure_ascii=False), encoding="utf-8")
    return {"status": "ok", "sandbox": inst.meta.to_dict()}


@app.post("/api/sandboxes/{sandbox_id}/run")
async def api_run_sandbox_benchmark(sandbox_id: str, request: Request):
    """Execute a benchmark using SandboxAgentRunner inside an air-gapped sandbox."""
    inst = _get_sandbox_or_404(sandbox_id)

    body = await request.json()
    prompt = body.get("prompt")
    if not prompt:
        raise HTTPException(status_code=400, detail="prompt is required")

    benchmark_name = body.get("benchmark_name") or f"run_{uuid.uuid4().hex[:8]}"
    _sync_config_providers_to_router()
    model = _resolve_sandbox_model_key(body.get("model"), inst)
    profile_data = body.get("profile")
    profile = SamplingProfile.from_dict(profile_data) if isinstance(profile_data, dict) else None
    max_iterations = int(body.get("max_iterations", 25))

    dispatcher = await get_tool_dispatcher()
    runner = SandboxAgentRunner(
        sandbox=inst,
        dispatcher=dispatcher,
        provider_router=provider_router,
        max_iterations=max_iterations,
    )

    try:
        session_result = await runner.run(
            prompt=prompt,
            benchmark_name=benchmark_name,
            model=model,
            profile=profile,
        )
        return session_result
    except Exception as e:
        logger.error("Error executing sandbox benchmark: %s", e)
        raise HTTPException(status_code=500, detail=str(e))

# ------------------------------------------------------------------ Agent Channel & Unified Chat

@app.get("/api/agents")
async def api_list_agents():
    """Return configured agents and daemon transport availability for Web Station."""
    return await _list_web_agents()


@app.get("/api/agents/{agent_name}/history")
async def api_get_agent_history(agent_name: str, limit: int = 50):
    """Return recent cross-channel session turns for an agent."""
    messages = await _get_web_agent_history(agent_name, limit=limit)
    return {"agent": agent_name, "messages": messages}


@app.post("/api/chat")
async def api_chat(request: Request):
    """Route agent chat through EventRouter/daemon IPC or raw model test through ProviderRouter."""
    body = await request.json()
    if body.get("agent") is not None or body.get("mode") == "agent":
        agent_name = body.get("agent")
        text = _extract_agent_chat_text(body)
        if not text:
            raise HTTPException(status_code=400, detail="Message text is required for agent chat")

        chunks: List[str] = []
        collected_actions: List[Dict[str, Any]] = []

        async def reply_cb(chunk: str, actions: Optional[List[Any]] = None, **kwargs: Any) -> None:
            if chunk:
                chunks.append(str(chunk))
            if actions:
                for act in actions:
                    collected_actions.append(act.to_dict() if hasattr(act, "to_dict") else dict(act))

        try:
            resolved = await _dispatch_web_agent_turn(agent_name, text, reply_cb)
        except ValueError as err:
            raise HTTPException(status_code=404, detail=str(err))
        except RuntimeError as err:
            raise HTTPException(status_code=503, detail=str(err))

        full_text = "\n\n".join(chunks)
        return {
            "mode": "agent",
            "agent": resolved,
            "channel": "web",
            "content": full_text,
            "rendered_text": full_text,
            "actions": collected_actions,
        }

    _sync_config_providers_to_router()
    messages = body.get("messages", [])
    model = body.get("model") or _get_default_model()
    fallback = body.get("fallback_model")
    tools = body.get("tools")
    profile_data = body.get("profile")
    profile = SamplingProfile.from_dict(profile_data) if isinstance(profile_data, dict) else None

    resp: ProviderResponse = await provider_router.route_and_complete(
        model_key=model,
        messages=messages,
        fallback_key=fallback,
        tools=tools,
        profile=profile,
    )
    return {
        "content": resp.content,
        "rendered_text": resp.to_rendered_text(),
        "thinking": resp.thinking,
        "thinking_duration_s": resp.thinking_duration_s,
        "thinking_tokens": resp.thinking_tokens,
        "tool_calls": resp.tool_calls,
        "system_banners": resp.system_banners,
        "usage": resp.usage,
    }


@app.websocket("/ws/chat")
async def websocket_chat_endpoint(websocket: WebSocket):
    await websocket.accept()
    monitor_state.active_websockets.add(websocket)
    selected_agent: Optional[str] = None
    try:
        await websocket.send_json({"type": "connected", "message": "WebSocket connected to CecioClaw"})
        while True:
            text_data = await websocket.receive_text()
            try:
                msg = json.loads(text_data)
            except Exception:
                await websocket.send_json({"type": "error", "message": "Invalid JSON format"})
                continue

            action = msg.get("action") or msg.get("type", "chat")
            if action == "ping":
                await websocket.send_json({"type": "pong"})
            elif action == "select_agent":
                target = str(msg.get("agent") or "").strip()
                info = await _list_web_agents()
                known = {
                    a["name"] for a in info.get("agents", [])
                    if isinstance(a, dict) and "name" in a
                }
                if not target or (known and target not in known):
                    await websocket.send_json({"type": "error", "message": f"Agente '{target}' non trovato"})
                    continue
                selected_agent = target
                await websocket.send_json({"type": "agent_selected", "agent": selected_agent})
            elif action in ("chat", "message"):
                target_agent = msg.get("agent") or selected_agent
                if target_agent or msg.get("mode") == "agent":
                    text = _extract_agent_chat_text(msg)
                    await websocket.send_json({"type": "turn_start", "agent": target_agent, "channel": "web"})
                    if not text:
                        await websocket.send_json({"type": "error", "message": "Empty message"})
                        continue

                    chunks: List[str] = []
                    collected_actions: List[Dict[str, Any]] = []

                    async def ws_reply_cb(
                        chunk: str,
                        actions: Optional[List[Any]] = None,
                        **kwargs: Any,
                    ) -> None:
                        norm_actions: Optional[List[Dict[str, Any]]] = None
                        if actions:
                            norm_actions = [
                                a.to_dict() if hasattr(a, "to_dict") else dict(a)
                                for a in actions
                            ]
                            collected_actions.extend(norm_actions)
                        if chunk:
                            chunks.append(str(chunk))
                        await websocket.send_json({
                            "type": "reply",
                            "agent": target_agent,
                            "content": chunk,
                            "actions": norm_actions,
                        })

                    try:
                        resolved = await _dispatch_web_agent_turn(target_agent, text, ws_reply_cb)
                        full_text = "\n\n".join(chunks)
                        await websocket.send_json({
                            "type": "turn_complete",
                            "agent": resolved,
                            "channel": "web",
                            "content": full_text,
                            "rendered_text": full_text,
                            "actions": collected_actions,
                        })
                    except Exception as ex:
                        await websocket.send_json({"type": "error", "message": str(ex)})
                    continue

                _sync_config_providers_to_router()
                messages = msg.get("messages", [])
                if not messages and msg.get("content"):
                    messages = [{"role": "user", "content": msg["content"]}]
                model = msg.get("model") or _get_default_model()
                fallback = msg.get("fallback_model")
                tools = msg.get("tools")
                profile_data = msg.get("profile")
                profile = SamplingProfile.from_dict(profile_data) if isinstance(profile_data, dict) else None

                await websocket.send_json({"type": "turn_start", "model": model})
                try:
                    resp = await provider_router.route_and_complete(
                        model_key=model,
                        messages=messages,
                        fallback_key=fallback,
                        tools=tools,
                        profile=profile,
                    )
                    await websocket.send_json({
                        "type": "turn_complete",
                        "content": resp.content,
                        "rendered_text": resp.to_rendered_text(),
                        "thinking": resp.thinking,
                        "thinking_duration_s": resp.thinking_duration_s,
                        "thinking_tokens": resp.thinking_tokens,
                        "tool_calls": resp.tool_calls,
                        "system_banners": resp.system_banners,
                        "usage": resp.usage,
                    })
                except Exception as ex:
                    await websocket.send_json({"type": "error", "message": str(ex)})
            else:
                await websocket.send_json({"type": "echo", "data": msg})
    except WebSocketDisconnect:
        pass
    except Exception as e:
        logger.debug("WebSocket client disconnected or error: %s", e)
    finally:
        monitor_state.active_websockets.discard(websocket)


@app.post("/api/sandbox/chat")
async def api_sandbox_chat(request: Request):
    """Air-gapped sandbox chat routing through ProviderRouter with ToolExecutionContext."""
    body = await request.json()
    sandbox_id = body.get("sandbox_id")
    if not sandbox_id:
        raise HTTPException(status_code=400, detail="sandbox_id is required")

    inst = _get_sandbox_or_404(sandbox_id)

    ctx = inst.get_execution_context()
    messages = body.get("messages", [])
    has_system = any(m.get("role") == "system" for m in messages)
    if not has_system and inst.meta.system_prompt:
        messages = [{"role": "system", "content": inst.meta.system_prompt}] + messages

    _sync_config_providers_to_router()
    model = _resolve_sandbox_model_key(body.get("model"), inst) or _get_default_model()
    fallback = body.get("fallback_model")
    tools = body.get("tools") or inst.meta.tools
    profile_data = body.get("profile") or inst.meta.parameters or {}
    profile = SamplingProfile.from_dict(profile_data) if isinstance(profile_data, dict) else None

    resp: ProviderResponse = await provider_router.route_and_complete(
        model_key=model,
        messages=messages,
        fallback_key=fallback,
        tools=tools,
        profile=profile,
        execution_context=ctx,
    )
    return {
        "sandbox_id": sandbox_id,
        "content": resp.content,
        "rendered_text": resp.to_rendered_text(),
        "thinking": resp.thinking,
        "thinking_duration_s": resp.thinking_duration_s,
        "thinking_tokens": resp.thinking_tokens,
        "tool_calls": resp.tool_calls,
        "system_banners": resp.system_banners,
        "usage": resp.usage,
    }


if __name__ == "__main__":
    import uvicorn
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    uvicorn.run("app:app", host=HOST, port=PORT, reload=False)
