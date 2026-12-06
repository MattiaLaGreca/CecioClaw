"""paths.py
Namespace unificato per i percorsi del progetto (Paths).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Optional, Union

# ------------------------------------------------------------------
# 1. Rilevamento automatico della root del progetto
# ------------------------------------------------------------------
ROOT = Path(__file__).resolve().parent.parent.parent


# ------------------------------------------------------------------
# 2. Struttura unificata Paths con accesso via dot-notation
# ------------------------------------------------------------------
class Paths:
    """Namespace centralizzato per i percorsi del progetto."""

    root = ROOT
    scripts = ROOT / "core"
    docs = ROOT / "docs"
    logs = ROOT / "logs"
    workspace = ROOT / "main_workspace"
    sandboxes = ROOT / "sandboxes"
    sessions = ROOT / "sessions"
    state = ROOT / "state"
    tools = ROOT / "tools"
    templates = ROOT / "templates"
    config_template = ROOT / "templates" / "config.template.yaml"
    config = ROOT / "config.yaml"
    routines = ROOT / "routines.yaml"
    routines_template = ROOT / "templates" / "routines.template.yaml"
    heartbeat = ROOT / "heartbeat.yaml"
    heartbeat_template = ROOT / "templates" / "heartbeat.template.yaml"
    timers = state / "timers.json"
    daemon_port = state / ".daemon.port"
    daemon_lock = state / ".daemon.lock"
    heartbeat_state = state / "heartbeat" / "last_state.json"
    routines_sessions = state / "routines"
    requirements = ROOT / "requirements.txt"

    @staticmethod
    def ensure(*dirs: Path) -> None:
        """Crea le directory se non esistono (thread-safe)."""
        for d in dirs:
            d.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def resolve(relative: str | Path, *, base: Optional[Path] = None) -> Path:
        """Risolve un percorso relativo alla base specificata (default: root)."""
        base = base or Paths.root
        return (base / relative).resolve()

    @staticmethod
    def normalize_agent_path(raw_path: Union[str, Path, None], base: Optional[Path] = None) -> Path:
        """Delega a PathGuard.normalize_agent_path (compatibilità)."""
        from core.security.security_guard import PathGuard

        return PathGuard.normalize_agent_path(raw_path, base=base)

    @staticmethod
    def is_safe(path: str | Path, *, base: Optional[Path] = None, agent_name: Optional[str] = None) -> bool:
        """Delega a SecurityGuard.is_safe (compatibilità)."""
        from core.security.security_guard import SecurityGuard

        return SecurityGuard.is_safe(path, base=base, agent_name=agent_name)

    @staticmethod
    def assert_safe(path: str | Path, *, base: Optional[Path] = None, agent_name: Optional[str] = None) -> Path:
        """Delega a SecurityGuard.assert_safe (compatibilità)."""
        from core.security.security_guard import SecurityGuard

        return SecurityGuard.assert_safe(path, base=base, agent_name=agent_name)

    @staticmethod
    def assert_sandbox_safe(target_path: Union[str, Path, None], ctx: Optional[Any] = None) -> Path:
        """Delega a SecurityGuard.assert_sandbox_safe (compatibilità)."""
        from core.security.security_guard import SecurityGuard

        return SecurityGuard.assert_sandbox_safe(target_path, ctx=ctx)

    @staticmethod
    def resolve_workspace(
        target_or_sandbox_id: Union[str, Path] = "",
        base_dir: Optional[Path] = None,
        ctx: Optional[Any] = None,
    ) -> Path:
        """Risolve il percorso workspace o inizializza lo spazio di lavoro sandbox."""
        if ctx is not None and getattr(ctx, "is_sandbox", False):
            from core.security.security_guard import SecurityGuard

            return SecurityGuard.assert_sandbox_safe(target_or_sandbox_id, ctx=ctx)

        if ctx is not None:
            base = Paths.workspace.resolve()
            target_str = str(target_or_sandbox_id).strip() if target_or_sandbox_id is not None else ""
            if not target_str or target_str in (".", "./", ".\\"):
                return base
            raw = Path(target_or_sandbox_id)
            return raw.resolve() if (raw.is_absolute() or raw.anchor) else (base / raw).resolve()

        target_str = str(target_or_sandbox_id).strip() if target_or_sandbox_id is not None else ""
        if base_dir is not None or (
            target_str and "/" not in target_str and "\\" not in target_str and not (Paths.root / target_str).exists()
        ):
            sandboxes_root = Path(base_dir).resolve() if base_dir is not None else Paths.sandboxes.resolve()
            ws = (sandboxes_root / target_str / "workspace").resolve() if target_str else sandboxes_root
            ws.mkdir(parents=True, exist_ok=True)
            return ws

        if not target_str or target_str in (".", "./", ".\\"):
            return Paths.workspace.resolve()

        raw = Path(target_or_sandbox_id)
        return raw.resolve() if (raw.is_absolute() or raw.anchor) else (Paths.workspace / raw).resolve()
