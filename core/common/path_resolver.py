"""project_paths.py
Namespace unificato per i percorsi del progetto e guardrail di sicurezza.
Importa `Paths` o `SecurityGuard` e accedi a percorsi e controlli di sicurezza.
"""
from __future__ import annotations

import fnmatch
import re
from pathlib import Path
from typing import List, Optional

from core.common.exceptions import SecurityAccessDeniedError

# ------------------------------------------------------------------
# 1. Rilevamento automatico della root del progetto
# ------------------------------------------------------------------
ROOT = Path(__file__).parent.parent.parent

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
    config_template = ROOT / "config_template.yaml"
    config = ROOT / "config.yaml"
    routines = ROOT / "routines.yaml"
    routines_template = ROOT / "routines_template.yaml"
    heartbeat = ROOT / "heartbeat.yaml"
    heartbeat_template = ROOT / "heartbeat_template.yaml"
    timers = ROOT / "sessions" / "timers.json"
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
