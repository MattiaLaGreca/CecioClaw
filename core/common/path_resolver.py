"""project_paths.py
Namespace unificato per i percorsi del progetto e guardrail di sicurezza.
Importa `Paths` o `SecurityGuard` e accedi a percorsi e controlli di sicurezza.
"""
from __future__ import annotations

import fnmatch
import re
from pathlib import Path
from typing import List, Optional, Union, Any, Dict

from core.common.exceptions import SecurityAccessDeniedError

# ------------------------------------------------------------------
# 1. Rilevamento automatico della root del progetto
# ------------------------------------------------------------------
ROOT = Path(__file__).resolve().parent.parent.parent

# ------------------------------------------------------------------
# 2. Pattern vietati predefiniti (DEFAULT_FORBIDDEN_PATTERNS)
# ------------------------------------------------------------------
DEFAULT_FORBIDDEN_PATTERNS: list[str] = [
    ".git",
    ".env*",
    ".backups",
    "config.yaml",
    r"(^|[\\/])(instructions|agent|identity|subagent_directive)\.md$",
]


def _is_subpath(child: Path, parent: Path) -> bool:
    """Verifica se `child` si trova all'interno di `parent` (o coincide con esso).
    
    Gestisce il confronto case-insensitive per sistemi Windows.
    """
    try:
        child_res = child.resolve()
        parent_res = parent.resolve()
        try:
            child_res.relative_to(parent_res)
            return True
        except ValueError:
            pass
        
        # Fallback con normalizzazione casefold per compatibilità Windows
        c_parts = [p.casefold() for p in child_res.parts]
        p_parts = [p.casefold() for p in parent_res.parts]
        return len(c_parts) >= len(p_parts) and c_parts[:len(p_parts)] == p_parts
    except Exception:
        return False


def _get_configured_forbidden_paths() -> list[str]:
    """Recupera percorsi vietati opzionali definiti in config.yaml (global.forbidden_paths).
    
    Usa import pigro per evitare import circolari con core.config.
    """
    try:
        from core.config import get_store
        store = get_store()
        custom = store.get_default("global.forbidden_paths", default=[])
        if isinstance(custom, list):
            return [str(p) for p in custom if p]
    except Exception:
        pass
    return []


def _get_agent_allowed_dirs(agent_name: str) -> list[Path]:
    """Recupera la lista di directory consentite per un determinato agente (working_dir + shared_dirs)."""
    allowed: list[Path] = []
    lookup_agent = agent_name
    if agent_name and str(agent_name).startswith("sub_"):
        parts = str(agent_name).split("_")
        if len(parts) >= 3:
            lookup_agent = "_".join(parts[1:-1])
        elif len(parts) == 2:
            lookup_agent = parts[1]

    try:
        from core.config import get_store
        store = get_store()
        agent_cfg = store.get_default(f"agents.{lookup_agent}", default=None)
        if isinstance(agent_cfg, dict):
            w_dir = agent_cfg.get("working_dir") or agent_cfg.get("working_directory") or f"agents/{lookup_agent}"
            if w_dir and isinstance(w_dir, str):
                allowed.append((ROOT / w_dir).resolve())
            s_dirs = agent_cfg.get("shared_dirs") or agent_cfg.get("shared_directories") or []
            if isinstance(s_dirs, list):
                for sd in s_dirs:
                    if sd and isinstance(sd, str):
                        allowed.append((ROOT / sd).resolve())
            elif isinstance(s_dirs, str):
                allowed.append((ROOT / s_dirs).resolve())
    except Exception:
        pass

    # Supporto per worker generici / subagenti effimeri
    if lookup_agent and str(lookup_agent).lower() in ("general_worker", "generico", "generic_worker"):
        mw = (ROOT / "main_workspace").resolve()
        if mw not in allowed:
            allowed.append(mw)

    # Fallback default working directory se non definita o non caricata
    if not allowed:
        allowed.append((ROOT / "agents" / lookup_agent).resolve())

    return allowed


# ------------------------------------------------------------------
# 2b. Privilege Escalation Exception
# ------------------------------------------------------------------
class SecurityEscalationRequired(Exception):
    """Sollevata quando un'operazione su file richiede privilegi speciali o esce dalla sandbox."""

    def __init__(self, path: Union[str, Path], operation: str = "write", reason: str = ""):
        self.path = Path(path)
        self.operation = operation
        self.reason = reason or f"Richiesta di privilege escalation per operazione '{operation}' su '{path}'"
        super().__init__(self.reason)


def _get_agent_scoped_files(agent_name: str) -> list[Path]:
    """Recupera la lista di file di contesto autorizzati (scoped_files) per l'agente."""
    lookup_agent = agent_name
    if agent_name and str(agent_name).startswith("sub_"):
        parts = str(agent_name).split("_")
        if len(parts) >= 3:
            lookup_agent = "_".join(parts[1:-1])
        elif len(parts) == 2:
            lookup_agent = parts[1]

    results: list[Path] = []
    try:
        from core.security.security_service import SecurityService
        for sf in SecurityService.get_scoped_files(agent_name):
            if sf not in results:
                results.append(sf)
        if lookup_agent != agent_name:
            for sf in SecurityService.get_scoped_files(lookup_agent):
                if sf not in results:
                    results.append(sf)
    except Exception:
        pass

    try:
        from core.config import get_store
        store = get_store()
        cfg_files = store.get_default(f"agents.{lookup_agent}.scoped_files", default=[])
        if isinstance(cfg_files, list):
            for cf in cfg_files:
                p = (ROOT / cf).resolve() if not Path(cf).is_absolute() else Path(cf).resolve()
                if p not in results:
                    results.append(p)
    except Exception:
        pass

    return results


# ------------------------------------------------------------------
# 3. SecurityGuard — Guardrail di sicurezza e privacy
# ------------------------------------------------------------------
class SecurityGuard:
    """Guardrail per la protezione da accessi fuori perimetro e path traversal."""

    DEFAULT_FORBIDDEN_PATTERNS = DEFAULT_FORBIDDEN_PATTERNS

    @classmethod
    def check_safety(
        cls,
        path: str | Path | None,
        *,
        base: Optional[Path] = None,
        agent_name: Optional[str] = None,
        operation: str = "read",
    ) -> tuple[bool, Optional[Path], Optional[str]]:
        """Esegue i controlli di sicurezza su un percorso.

        Args:
            path: Percorso da verificare.
            base: Directory base per la risoluzione dei percorsi relativi (default: ROOT).
            agent_name: Nome opzionale dell'agente per l'isolamento sandbox.

        Returns:
            Tupla (is_safe, resolved_path, error_message).
        """
        if path is None:
            return False, None, "Percorso non specificato (None)."

        base_dir = (base or ROOT).resolve()
        raw_path = Path(path)

        if raw_path.is_absolute():
            resolved = raw_path.resolve()
        else:
            resolved = (base_dir / raw_path).resolve()

        root_resolved = ROOT.resolve()

        # 1. Controllo contenimento nella root del progetto
        if not _is_subpath(resolved, root_resolved):
            return (
                False,
                resolved,
                f"Accesso negato: il percorso '{path}' è esterno alla root del progetto.",
            )

        # 2. Controllo sandbox per agente (se specificato)
        if agent_name:
            allowed_dirs = _get_agent_allowed_dirs(agent_name)
            in_sandbox = any(_is_subpath(resolved, d) for d in allowed_dirs)
            in_scoped = False
            if (operation or "read").lower() in ("read", "list"):
                scoped_files = _get_agent_scoped_files(agent_name)
                in_scoped = any(resolved == sf or resolved.resolve() == sf.resolve() for sf in scoped_files)
            if not in_sandbox and not in_scoped:
                return (
                    False,
                    resolved,
                    f"Accesso negato: il percorso '{path}' è esterno alla sandbox consentita per l'agente '{agent_name}'.",
                )

        # 3. Controllo pattern e percorsi vietati
        all_patterns = list(cls.DEFAULT_FORBIDDEN_PATTERNS) + _get_configured_forbidden_paths()

        for pattern in all_patterns:
            pat = pattern.strip()
            if not pat:
                continue

            # Pattern regex (es. r"(^|[\\/])(instructions|agent|identity|subagent_directive)\.md$")
            if any(c in pat for c in ("^", "$", "(", ")", "|", "[")):
                try:
                    rel_to_root = ""
                    try:
                        rel_to_root = resolved.relative_to(root_resolved).as_posix()
                    except Exception:
                        pass
                    if (rel_to_root and re.search(pat, rel_to_root, re.IGNORECASE)) or \
                       re.search(pat, resolved.as_posix(), re.IGNORECASE) or \
                       re.search(pat, str(resolved), re.IGNORECASE):
                        return (
                            False,
                            resolved,
                            f"Accesso negato: il percorso '{path}' è riservato e protetto da policy di sicurezza ({pattern}).",
                        )
                    continue
                except re.error:
                    pass

            # Se contiene separatori di percorso, verifica con fnmatch e come percorso relativo alla root
            if '/' in pat or '\\' in pat:
                pat_norm = pat.replace('\\', '/').strip('/')
                rel_to_root = ''
                try:
                    rel_to_root = resolved.relative_to(root_resolved).as_posix()
                except Exception:
                    pass
                if rel_to_root and fnmatch.fnmatchcase(rel_to_root.casefold(), pat_norm.casefold()):
                    return (
                        False,
                        resolved,
                        f"Accesso negato: il percorso '{path}' è riservato e protetto da policy di sicurezza ({pattern}).",
                    )
                pat_resolved = (root_resolved / pat).resolve()
                if _is_subpath(resolved, pat_resolved):
                    return (
                        False,
                        resolved,
                        f"Accesso negato: il percorso '{path}' è riservato e protetto da policy di sicurezza ({pattern}).",
                    )
            else:
                # Pattern su singolo nome file o directory (anche con wildcard come .env*)
                pat_lower = pat.casefold()
                for part in resolved.parts:
                    if fnmatch.fnmatchcase(part.casefold(), pat_lower):
                        return (
                            False,
                            resolved,
                            f"Accesso negato: il percorso '{path}' è riservato e protetto da policy di sicurezza ({pattern}).",
                        )

        return True, resolved, None

    @classmethod
    def is_safe(
        cls,
        path: str | Path | None,
        *,
        base: Optional[Path] = None,
        agent_name: Optional[str] = None,
    ) -> bool:
        """Verifica se il percorso è lecito, all'interno dei confini e non riservato.

        Args:
            path: Percorso da verificare.
            base: Directory base per la risoluzione dei percorsi relativi.
            agent_name: Nome opzionale dell'agente per l'isolamento sandbox.

        Returns:
            True se il percorso è lecito, False altrimenti.
        """
        safe, _, _ = cls.check_safety(path, base=base, agent_name=agent_name)
        return safe

    @classmethod
    def assert_safe(
        cls,
        path: str | Path | None,
        *,
        base: Optional[Path] = None,
        agent_name: Optional[str] = None,
    ) -> Path:
        """Risolve il percorso canonico se sicuro, altrimenti solleva SecurityAccessDeniedError.

        Args:
            path: Percorso da validare.
            base: Directory base per la risoluzione dei percorsi relativi.
            agent_name: Nome opzionale dell'agente per l'isolamento sandbox.

        Returns:
            Path canonico risolto e verificato.

        Raises:
            SecurityAccessDeniedError: Se il percorso viola le policy di sicurezza.
        """
        safe, resolved, err_msg = cls.check_safety(path, base=base, agent_name=agent_name)
        if not safe or resolved is None:
            raise SecurityAccessDeniedError(err_msg or f"Accesso negato per il percorso '{path}'.")
        return resolved

    @classmethod
    def assert_sandbox_safe(
        cls,
        target_path: Union[str, Path, None],
        ctx: Optional[Any] = None,
    ) -> Path:
        """Enforce strict default-deny boundary for sandboxed or production execution.

        Args:
            target_path: Relative or absolute path to check and resolve.
            ctx: Optional ToolExecutionContext carrying sandbox boundary.

        Returns:
            Resolved Path strictly contained within sandbox workspace (or project root if non-sandbox).

        Raises:
            SecurityAccessDeniedError: If the target path escapes workspace or is external.
        """
        if ctx is None or not getattr(ctx, "is_sandbox", False):
            if target_path is None:
                raise SecurityAccessDeniedError("Percorso non specificato (None).")
            base = (ROOT / "main_workspace").resolve()
            target_str = str(target_path).strip() if target_path is not None else ""
            if not target_str or target_str in (".", "./", ".\\"):
                return base
            raw = Path(target_path)
            resolved = raw.resolve() if (raw.is_absolute() or raw.anchor) else (base / raw).resolve()
            if not _is_subpath(resolved, ROOT.resolve()):
                raise SecurityAccessDeniedError(f"Access denied: {resolved} is outside root {ROOT}")
            return resolved

        if not getattr(ctx, "workspace_dir", None):
            raise SecurityAccessDeniedError("Access denied: Sandbox context missing workspace_dir")

        ws_resolved = Path(ctx.workspace_dir).resolve()
        if target_path is None or str(target_path).strip() in ("", ".", "./", ".\\"):
            return ws_resolved

        raw = Path(target_path)
        resolved = raw.resolve() if (raw.is_absolute() or raw.anchor) else (ws_resolved / raw).resolve()

        if not _is_subpath(resolved, ws_resolved):
            raise SecurityAccessDeniedError(
                f"Access denied: {resolved} is outside sandbox workspace {ws_resolved}"
            )
        return resolved


# ------------------------------------------------------------------
# 4. Struttura unificata Paths con accesso via dot-notation
# ------------------------------------------------------------------
class Paths:
    """Namespace centralizzato per i percorsi del progetto e guardrail di sicurezza."""
    root = ROOT
    scripts = ROOT / "core"
    docs = ROOT / "docs"
    logs = ROOT / "logs"
    workspace = ROOT / "main_workspace"
    sessions = ROOT / "sessions"
    tools = ROOT / "tools"
    templates = ROOT / "templates"
    config_template = ROOT / "templates" / "config.template.yaml"
    config = ROOT / "config.yaml"
    routines = ROOT / "routines.yaml"
    routines_template = ROOT / "templates" / "routines.template.yaml"
    heartbeat = ROOT / "heartbeat.yaml"
    heartbeat_template = ROOT / "templates" / "heartbeat.template.yaml"
    timers = ROOT / "timers.json"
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
    def is_safe(path: str | Path, *, base: Optional[Path] = None, agent_name: Optional[str] = None) -> bool:
        """Verifica se il percorso è sicuro tramite SecurityGuard."""
        return SecurityGuard.is_safe(path, base=base, agent_name=agent_name)

    @staticmethod
    def assert_safe(path: str | Path, *, base: Optional[Path] = None, agent_name: Optional[str] = None) -> Path:
        """Risolve il percorso canonico sicuro o solleva SecurityAccessDeniedError tramite SecurityGuard."""
        return SecurityGuard.assert_safe(path, base=base, agent_name=agent_name)

    @staticmethod
    def assert_sandbox_safe(target_path: Union[str, Path, None], ctx: Optional[Any] = None) -> Path:
        """Enforce strict default-deny boundary via SecurityGuard."""
        return SecurityGuard.assert_sandbox_safe(target_path, ctx=ctx)

    @staticmethod
    def resolve_workspace(
        target_or_sandbox_id: Union[str, Path] = "",
        base_dir: Optional[Path] = None,
        ctx: Optional[Any] = None,
    ) -> Path:
        """Risolve il percorso workspace o inizializza lo spazio di lavoro sandbox.

        Args:
            target_or_sandbox_id: Percorso relativo all'interno del workspace, o ID sandbox per il provisioning.
            base_dir: Cartella base alternativa per la root delle sandbox (default: Paths.root / 'sandboxes').
            ctx: ToolExecutionContext opzionale.

        Returns:
            Path canonico al workspace o al percorso richiesto.
        """
        if ctx is not None and getattr(ctx, "is_sandbox", False):
            return SecurityGuard.assert_sandbox_safe(target_or_sandbox_id, ctx=ctx)

        if ctx is not None:
            base = Paths.workspace.resolve()
            target_str = str(target_or_sandbox_id).strip() if target_or_sandbox_id is not None else ""
            if not target_str or target_str in (".", "./", ".\\"):
                return base
            raw = Path(target_or_sandbox_id)
            return raw.resolve() if (raw.is_absolute() or raw.anchor) else (base / raw).resolve()

        target_str = str(target_or_sandbox_id).strip() if target_or_sandbox_id is not None else ""
        if base_dir is not None or (target_str and "/" not in target_str and "\\" not in target_str and not (Paths.root / target_str).exists()):
            sandboxes_root = Path(base_dir).resolve() if base_dir is not None else (Paths.root / "sandboxes").resolve()
            ws = (sandboxes_root / target_str / "workspace").resolve() if target_str else sandboxes_root
            ws.mkdir(parents=True, exist_ok=True)
            return ws

        if not target_str or target_str in (".", "./", ".\\"):
            return Paths.workspace.resolve()

        raw = Path(target_or_sandbox_id)
        return raw.resolve() if (raw.is_absolute() or raw.anchor) else (Paths.workspace / raw).resolve()
