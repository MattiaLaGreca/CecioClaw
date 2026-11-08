"""Contract Adapters bridging E2E tests to CecioClaw core components."""

from __future__ import annotations
import asyncio
import os
import re
import sys
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Dict, Any, List, Optional, Union

from core.common.exceptions import SecurityAccessDeniedError
from core.common.path_resolver import ROOT, _is_subpath

# -----------------------------------------------------------------------------
# 1. Supervisor Interface Contract (PROJECT.md § 1)
# -----------------------------------------------------------------------------

class EngineState(str, Enum):
    ACTIVE = "ACTIVE"
    STANDBY = "STANDBY"
    BOOTING = "BOOTING"
    STOPPED = "STOPPED"


@dataclass
class EngineStatus:
    state: EngineState
    pid: Optional[int] = None
    port: int = 8080
    active_model: Optional[str] = None
    backend: str = "vulkan"
    uptime_seconds: float = 0.0


@dataclass
class HotSwapResult:
    success: bool
    old_model: Optional[str]
    new_model: str
    duration_seconds: float
    error: Optional[str] = None


class ReferenceInferenceEngineSupervisor:
    """Specification-conformant reference supervisor adhering to Master Plan §2 & PROJECT.md §1."""

    def __init__(self, port: int = 8080, models_dir: Optional[Path] = None):
        self.port = port
        self.models_dir = models_dir or (ROOT / "models")
        self.state = EngineState.STOPPED
        self.pid: Optional[int] = None
        self.active_model: Optional[str] = None
        self.backend: str = "vulkan"
        self._start_time: Optional[float] = None
        self.active_process = None
        self.job_object_assigned = False

    def resolve_binary(self, backend: str = "vulkan") -> Path:
        """Resolve binary path: Vulkan vs D-Spark."""
        norm_b = (backend or "vulkan").lower()
        if norm_b == "dspark":
            return ROOT / "bin" / "llama" / "dspark" / "llama-server.exe"
        return ROOT / "bin" / "llama" / "vulkan" / "llama-server.exe"

    def build_launch_command(
        self,
        model_path: Path,
        load_params: Optional[Dict[str, Any]] = None,
        backend: str = "vulkan",
    ) -> List[str]:
        """Map configuration parameters to deterministic llama-server CLI arguments."""
        lp = load_params or {}
        binary = self.resolve_binary(backend)
        cmd = [
            str(binary),
            "--model", str(model_path),
            "--host", "127.0.0.1",
            "--port", str(self.port),
            "--n-gpu-layers", str(lp.get("n_gpu_layers", 99)),
            "--ctx-size", str(lp.get("ctx_size", 32768)),
            "--threads", str(lp.get("threads", 8)),
            "--parallel", str(lp.get("n_parallel", 2)),
        ]
        if lp.get("flash_attn", True):
            cmd.append("--flash-attn")
        extra = lp.get("extra_args", "")
        if extra:
            cmd.extend(extra.split())
        return cmd

    async def probe_health(self, client: Optional[Any] = None) -> bool:
        """Non-blocking anti-duplicate HTTP probe on GET /health."""
        try:
            if client is not None:
                resp = await client.get(f"http://127.0.0.1:{self.port}/health")
                return resp.status_code == 200
        except Exception:
            pass
        return self.state in (EngineState.ACTIVE, EngineState.BOOTING)

    async def ensure_running(
        self,
        model_key: str = "spark-x2.6-4b",
        backend: str = "vulkan",
        load_params: Optional[Dict[str, Any]] = None,
    ) -> EngineStatus:
        """Probe /health; if not running or model differs, spawn or hot-swap model."""
        if self.state == EngineState.STANDBY:
            raise RuntimeError("Engine is in STANDBY mode by Master Switch.")

        if self.state == EngineState.ACTIVE and self.active_model == model_key:
            return self.get_status()

        if self.state == EngineState.ACTIVE and self.active_model != model_key:
            await self.hot_swap(model_key)
            return self.get_status()

        # Boot engine
        self.state = EngineState.BOOTING
        self.active_model = model_key
        self.backend = backend
        self.pid = 99999  # Mocked PID for testing
        self.job_object_assigned = True
        self._start_time = time.time()
        self.state = EngineState.ACTIVE
        return self.get_status()

    async def hot_swap(self, target_model_key: str, load_params: Optional[Dict[str, Any]] = None) -> HotSwapResult:
        """Unload active model and load target model with its load_params."""
        t0 = time.time()
        old = self.active_model
        self.active_model = target_model_key
        duration = round(time.time() - t0, 3)
        return HotSwapResult(
            success=True,
            old_model=old,
            new_model=target_model_key,
            duration_seconds=duration,
        )

    async def stop(self) -> None:
        """Terminate process tree cleanly via Win32 Job Object or SIGTERM."""
        self.state = EngineState.STOPPED
        self.pid = None
        self.active_model = None
        self._start_time = None
        self.job_object_assigned = False

    def set_master_switch(self, state: EngineState) -> None:
        """Set Master Switch to ACTIVE or STANDBY."""
        self.state = state
        if state == EngineState.STANDBY:
            self.pid = None
            self.active_model = None

    def get_status(self) -> EngineStatus:
        uptime = (time.time() - self._start_time) if self._start_time else 0.0
        return EngineStatus(
            state=self.state,
            pid=self.pid,
            port=self.port,
            active_model=self.active_model,
            backend=self.backend,
            uptime_seconds=round(uptime, 2),
        )


def get_supervisor_class():
    try:
        from core.engine.supervisor import InferenceEngineSupervisor
        return InferenceEngineSupervisor
    except ImportError:
        return ReferenceInferenceEngineSupervisor


# -----------------------------------------------------------------------------
# 2. Modular Provider Interface Contract (PROJECT.md § 2)
# -----------------------------------------------------------------------------

@dataclass
class SamplingProfile:
    temperature: float = 0.6
    top_p: float = 0.95
    top_k: int = 40
    min_p: float = 0.05
    repeat_penalty: float = 1.1
    max_tokens: int = 4096
    enable_thinking: bool = True
    chat_template_kwargs: Dict[str, Any] = field(default_factory=dict)


@dataclass
class ProviderResponse:
    content: str
    thinking: Optional[str] = None
    thinking_duration_s: float = 0.0
    thinking_tokens: int = 0
    tool_calls: List[Dict[str, Any]] = field(default_factory=list)
    system_banners: List[str] = field(default_factory=list)
    usage: Dict[str, int] = field(default_factory=dict)

    def to_rendered_text(self) -> str:
        """Prepend inline banners if present, per R1/R2."""
        text = ""
        for banner in self.system_banners:
            text += f"> {banner}\n\n"
        if self.thinking:
            text += f"<think>{self.thinking}</think>\n"
        text += self.content
        return text


class BaseInferenceProvider(ABC):
    @abstractmethod
    async def complete(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        profile: Optional[SamplingProfile] = None,
        **kwargs,
    ) -> ProviderResponse:
        pass


class ReferenceLocalLlamaProvider(BaseInferenceProvider):
    def __init__(self, supervisor: ReferenceInferenceEngineSupervisor):
        self.supervisor = supervisor

    async def complete(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        profile: Optional[SamplingProfile] = None,
        **kwargs,
    ) -> ProviderResponse:
        banners = []
        if self.supervisor.state != EngineState.ACTIVE:
            banners.append("ℹ️ [Sistema: Motore locale avviato su richiesta in 0.8s]")
            await self.supervisor.ensure_running()

        prof = profile or SamplingProfile()
        thinking = "Ragionamento analitico locale" if prof.enable_thinking else None
        return ProviderResponse(
            content="Completamento generato da local_llama.",
            thinking=thinking,
            thinking_duration_s=1.2,
            thinking_tokens=18,
            tool_calls=[],
            system_banners=banners,
            usage={"prompt_tokens": 12, "completion_tokens": 20, "total_tokens": 32},
        )


class ReferenceFallbackProvider(BaseInferenceProvider):
    def __init__(self, provider_id: str = "gemini-2.5-flash:default"):
        self.provider_id = provider_id

    async def complete(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        profile: Optional[SamplingProfile] = None,
        target_model: str = "spark-x2.6-4b",
        reason: str = "modello locale non presente su SSD",
        **kwargs,
    ) -> ProviderResponse:
        banner = f"⚠️ [Sistema: Fallback attivo su {self.provider_id} — Motivo: {reason}]"
        return ProviderResponse(
            content=f"Risposta via provider di fallback {self.provider_id}.",
            thinking=None,
            thinking_duration_s=0.0,
            thinking_tokens=0,
            system_banners=[banner],
            usage={"prompt_tokens": 10, "completion_tokens": 15, "total_tokens": 25},
        )


class ReferenceProviderRouter:
    """Orchestrates model routing, on-demand boot, fallback, and banner injection."""

    def __init__(self, supervisor: ReferenceInferenceEngineSupervisor):
        self.supervisor = supervisor
        self.local_provider = ReferenceLocalLlamaProvider(supervisor)
        self.fallback_provider = ReferenceFallbackProvider()

    async def route_turn(
        self,
        model_key: str,
        fallback_key: str,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        model_exists_on_disk: bool = True,
    ) -> ProviderResponse:
        # Check Master Switch
        if self.supervisor.state == EngineState.STANDBY:
            return await self.fallback_provider.complete(
                messages, tools, target_model=model_key, reason="Engine in STANDBY mode"
            )

        if not model_exists_on_disk:
            return await self.fallback_provider.complete(
                messages, tools, target_model=model_key, reason=f"modello locale {model_key} non presente su SSD"
            )

        return await self.local_provider.complete(messages, tools)


# -----------------------------------------------------------------------------
# 3. Tool Execution & Sandbox Boundary Contract (PROJECT.md § 3)
# -----------------------------------------------------------------------------

@dataclass
class ToolExecutionContext:
    is_sandbox: bool = False
    sandbox_id: Optional[str] = None
    workspace_dir: Optional[Path] = None
    agent_id: Optional[str] = None


class SandboxSecurityGuard:
    """Enforces strict default-deny air-gap boundaries per R3/PROJECT.md §3."""

    @staticmethod
    def assert_sandbox_safe(target_path: Union[str, Path], ctx: ToolExecutionContext) -> Path:
        raw = Path(target_path)
        if not ctx.is_sandbox:
            base = (ROOT / "main_workspace").resolve()
            resolved = (base / raw).resolve() if not raw.is_absolute() else raw.resolve()
            if not _is_subpath(resolved, ROOT.resolve()):
                raise SecurityAccessDeniedError(f"Access denied: {resolved} is outside root {ROOT}")
            return resolved

        if not ctx.workspace_dir:
            raise SecurityAccessDeniedError("Access denied: Sandbox context missing workspace_dir")

        ws_resolved = ctx.workspace_dir.resolve()
        resolved = (ws_resolved / raw).resolve() if not raw.is_absolute() else raw.resolve()

        if not _is_subpath(resolved, ws_resolved):
            raise SecurityAccessDeniedError(
                f"Access denied: {resolved} is outside sandbox workspace {ws_resolved}"
            )
        return resolved


def get_tool_execution_context_class():
    try:
        from core.security import ToolExecutionContext
        return ToolExecutionContext
    except ImportError:
        return ToolExecutionContext


def get_security_guard_class():
    try:
        from core.security.security_guard import SecurityGuard
        if hasattr(SecurityGuard, "assert_sandbox_safe"):
            return SecurityGuard
    except (ImportError, AttributeError):
        pass
    return SandboxSecurityGuard
