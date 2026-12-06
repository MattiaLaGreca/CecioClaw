"""SecurityGuard module for CecioClaw.

Provides SecurityGuard, PathGuard, SecurityEscalationRequired,
DEFAULT_FORBIDDEN_PATTERNS, and security utilities for sandboxed path
resolution, relative path enforcement, and access validation.
"""
from __future__ import annotations

import fnmatch
import logging
import re
import shutil
from pathlib import Path
from typing import Any, Optional, Union

from core.common.exceptions import (
    SecurityAccessDeniedError,
    SecurityEscalationRequired,
)
from core.common.paths import ROOT, Paths
from core.security.context import ToolExecutionContext

logger = logging.getLogger("cecioclaw.security.security_guard")

# ------------------------------------------------------------------
# Pattern vietati predefiniti (DEFAULT_FORBIDDEN_PATTERNS)
# ------------------------------------------------------------------
DEFAULT_FORBIDDEN_PATTERNS: list[str] = [
    ".git",
    ".env*",
    ".backups",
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
        return len(c_parts) >= len(p_parts) and c_parts[: len(p_parts)] == p_parts
    except Exception:
        return False


def _get_agent_allowed_dirs(agent_name: str) -> list[Path]:
    """Recupera la lista di directory consentite per un determinato agente (working_dir + shared_dirs + allowed_dirs)."""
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

            # shared_dirs / shared_directories
            s_dirs = agent_cfg.get("shared_dirs") or agent_cfg.get("shared_directories") or []
            if isinstance(s_dirs, list):
                for sd in s_dirs:
                    if sd and isinstance(sd, str):
                        p1 = (ROOT / sd).resolve()
                        p2 = (Paths.workspace / sd).resolve()
                        if p1 not in allowed:
                            allowed.append(p1)
                        if p2 not in allowed:
                            allowed.append(p2)
            elif isinstance(s_dirs, str):
                p1 = (ROOT / s_dirs).resolve()
                p2 = (Paths.workspace / s_dirs).resolve()
                if p1 not in allowed:
                    allowed.append(p1)
                if p2 not in allowed:
                    allowed.append(p2)

            # allowed_dirs / allowed_directories (R2)
            a_dirs = agent_cfg.get("allowed_dirs") or agent_cfg.get("allowed_directories") or []
            if isinstance(a_dirs, list):
                for ad in a_dirs:
                    if ad and isinstance(ad, str):
                        p1 = (ROOT / ad).resolve()
                        p2 = (Paths.workspace / ad).resolve()
                        if p1 not in allowed:
                            allowed.append(p1)
                        if p2 not in allowed:
                            allowed.append(p2)
            elif isinstance(a_dirs, str):
                p1 = (ROOT / a_dirs).resolve()
                p2 = (Paths.workspace / a_dirs).resolve()
                if p1 not in allowed:
                    allowed.append(p1)
                if p2 not in allowed:
                    allowed.append(p2)

            # system_access: true (R3)
            if bool(agent_cfg.get("system_access", False)):
                code_dirs = [
                    ROOT.resolve(),
                    (ROOT / "core").resolve(),
                    (ROOT / "tools").resolve(),
                    (ROOT / "test").resolve(),
                    Paths.templates.resolve(),
                    (ROOT / "docs").resolve(),
                    (ROOT / "core" / "deploy").resolve(),
                    (ROOT / "scripts").resolve(),
                ]
                for cd in code_dirs:
                    if cd not in allowed:
                        allowed.append(cd)
    except Exception:
        pass

    # Supporto per worker generici / subagenti effimeri
    if lookup_agent and str(lookup_agent).lower() in ("general_worker", "generico", "generic_worker"):
        mw = Paths.workspace.resolve()
        if mw not in allowed:
            allowed.append(mw)

    # Fallback default working directory se non definita o non caricata
    if not allowed:
        allowed.append((ROOT / "agents" / lookup_agent).resolve())

    return allowed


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
# SecurityGuard & PathGuard — Guardrail di sicurezza e privacy
# ------------------------------------------------------------------
class SecurityGuard:
    """Guardrail per la protezione da accessi fuori perimetro e path traversal."""

    DEFAULT_FORBIDDEN_PATTERNS = DEFAULT_FORBIDDEN_PATTERNS

    @classmethod
    def normalize_agent_path(
        cls,
        raw_path: Union[str, Path, None],
        base: Optional[Path] = None,
    ) -> Path:
        """Normalizza il percorso specificato dall'agente, imponendo percorsi relativi.

        - Rifiuta caratteri nulli (\\0) con SecurityAccessDeniedError
        - Normalizza percorsi assoluti interni al workspace/progetto a percorsi relativi
        - Rifiuta percorsi assoluti esterni al progetto sollevando SecurityAccessDeniedError
        - Rifiuta tentativi di directory traversal (../) che evadono dai confini consentiti
        - Rimuove slash o backslash iniziali ingannevoli (es. '/data/file.txt' -> 'data/file.txt')
        """
        if raw_path is None:
            raise SecurityAccessDeniedError("Percorso non specificato (None).")

        raw_str = str(raw_path).strip()
        if not raw_str:
            raise SecurityAccessDeniedError("Percorso non specificato (stringa vuota).")

        if "\0" in raw_str:
            raise SecurityAccessDeniedError("Accesso negato: carattere nullo nel percorso.")

        # Rimuove apici accidentali
        raw_str = raw_str.strip("\"'")

        if raw_str in (".", "./", ".\\"):
            return Path(".")

        root_resolved = ROOT.resolve()
        workspace_resolved = Paths.workspace.resolve()
        p = Path(raw_str)

        # 1. Fast-path percorsi UNC (rifiutati immediatamente per evitare stalli di rete SMB su Windows)
        if raw_str.startswith(("\\\\", "//")):
            raise SecurityAccessDeniedError(
                f"Accesso negato: il percorso assoluto '{raw_path}' è esterno alla root del progetto."
            )

        # 2. Gestione percorsi assoluti con drive Windows
        if p.is_absolute() or (p.drive and not p.is_absolute()):
            try:
                resolved = p.resolve()
            except Exception:
                raise SecurityAccessDeniedError(f"Accesso negato: percorso non valido '{raw_path}'.")

            if _is_subpath(resolved, workspace_resolved):
                try:
                    return resolved.relative_to(workspace_resolved)
                except ValueError:
                    return resolved.relative_to(root_resolved)
            elif _is_subpath(resolved, root_resolved):
                return resolved.relative_to(root_resolved)
            else:
                raise SecurityAccessDeniedError(
                    f"Accesso negato: il percorso assoluto '{raw_path}' è esterno alla root del progetto."
                )

        # 2. Gestione anchor / leading slashes ingannevoli (es. "/data/file.txt" o "\\data\\file.txt")
        if raw_str.startswith("/") or raw_str.startswith("\\"):
            cleaned = raw_str.lstrip("/\\")
            if not cleaned:
                return Path(".")
            # Rilevamento percorsi di sistema assoluti esterni (es. /etc/passwd, /var/log, etc.)
            posix_system_roots = {
                "etc", "var", "usr", "bin", "sbin", "home", "root", "dev",
                "proc", "sys", "opt", "windows", "system32", "program files",
            }
            cleaned_first = Path(cleaned).parts[0].lower() if Path(cleaned).parts else ""
            if cleaned_first in posix_system_roots and not (ROOT / cleaned_first).exists():
                raise SecurityAccessDeniedError(
                    f"Accesso negato: il percorso assoluto '{raw_path}' è esterno alla root del progetto."
                )
            raw_str = cleaned

        # 3. Directory traversal check
        if ".." in p.parts or ".." in Path(raw_str).parts:
            target_base = (base or workspace_resolved).resolve()
            candidate = (target_base / raw_str).resolve()
            if not _is_subpath(candidate, workspace_resolved) and not _is_subpath(candidate, root_resolved):
                raise SecurityAccessDeniedError(
                    f"Accesso negato: il percorso '{raw_path}' è esterno alla root del progetto."
                )
            if not _is_subpath(candidate, workspace_resolved):
                raise SecurityAccessDeniedError(
                    f"Accesso negato: il percorso '{raw_path}' è esterno alla root del progetto."
                )
            if base is not None and not _is_subpath(candidate, base.resolve()):
                raise SecurityAccessDeniedError(
                    f"Accesso negato: il percorso '{raw_path}' tenta di evadere dal perimetro consentito."
                )

        return Path(raw_str)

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

        path_str = str(path)
        if path_str.startswith(("\\\\", "//")):
            return (
                False,
                None,
                f"Percorso '{path}' esterno alla root del progetto.",
            )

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
        all_patterns = list(cls.DEFAULT_FORBIDDEN_PATTERNS)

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
                    if (
                        (rel_to_root and re.search(pat, rel_to_root, re.IGNORECASE))
                        or re.search(pat, resolved.as_posix(), re.IGNORECASE)
                        or re.search(pat, str(resolved), re.IGNORECASE)
                    ):
                        return (
                            False,
                            resolved,
                            f"Accesso negato: il percorso '{path}' è riservato e protetto da policy di sicurezza ({pattern}).",
                        )
                    continue
                except re.error:
                    pass

            # Se contiene separatori di percorso, verifica con fnmatch e come percorso relativo alla root
            if "/" in pat or "\\" in pat:
                pat_norm = pat.replace("\\", "/").strip("/")
                rel_to_root = ""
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
        """Verifica se il percorso è lecito, all'interno dei confini e non riservato."""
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
        """Risolve il percorso canonico se sicuro, altrimenti solleva SecurityAccessDeniedError."""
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
        """Enforce strict default-deny boundary for sandboxed or production execution."""
        if ctx is None or not getattr(ctx, "is_sandbox", False):
            if target_path is None:
                raise SecurityAccessDeniedError("Percorso non specificato (None).")
            base = Paths.workspace.resolve()
            target_str = str(target_path).strip() if target_path is not None else ""
            if not target_str or target_str in (".", "./", ".\\"):
                return base
            if target_str.startswith(("\\\\", "//")):
                raise SecurityAccessDeniedError(f"Access denied: UNC paths not allowed: {target_str}")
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

        orig_str = str(target_path).strip()
        if orig_str.startswith(("\\\\", "//")):
            raise SecurityAccessDeniedError(
                f"Access denied: UNC paths not allowed in sandbox (outside sandbox workspace): {orig_str}"
            )

        target_str = orig_str.replace("\\", "/").strip("\"'")
        if target_str.startswith("/"):
            target_str = target_str.lstrip("/")
        if target_str.lower().startswith("main_workspace/"):
            target_str = target_str[len("main_workspace/") :]

        if target_str.startswith("_context/") or target_str == "_context" or target_str.endswith("blackboard.md"):
            raise SecurityAccessDeniedError(
                f"Access denied: Sandbox operations cannot touch production blackboard or _context: {target_path}"
            )

        raw = Path(target_str)
        prod_workspace = Paths.workspace.resolve()
        if raw.is_absolute() or raw.drive:
            if _is_subpath(raw.resolve(), prod_workspace):
                rel = raw.resolve().relative_to(prod_workspace)
                if rel.parts and (rel.parts[0] == "_context" or "blackboard.md" in rel.parts):
                    raise SecurityAccessDeniedError(
                        f"Access denied: Sandbox operations cannot touch production blackboard or _context: {target_path}"
                    )
                resolved = (ws_resolved / rel).resolve()
            elif _is_subpath(raw.resolve(), ws_resolved):
                resolved = raw.resolve()
            else:
                resolved = raw.resolve()
        else:
            resolved = (ws_resolved / raw).resolve()

        if not _is_subpath(resolved, ws_resolved):
            raise SecurityAccessDeniedError(
                f"Access denied: {resolved} is outside sandbox workspace {ws_resolved}"
            )

        # COPY-ON-DEMAND (R4):
        # On first read or write access to an existing production file in main_workspace/,
        # clone the file on-the-fly into the sandbox via shutil.copy2.
        # Production files remain 100% untouched.
        if not resolved.exists():
            try:
                rel_within_ws = resolved.relative_to(ws_resolved)
                prod_file = (prod_workspace / rel_within_ws).resolve()
                if prod_file.exists() and prod_file.is_file():
                    resolved.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(prod_file, resolved)
                    logger.info("Sandbox copy-on-demand: cloned '%s' -> '%s'", prod_file, resolved)
            except Exception as e:
                logger.warning("Error during sandbox copy-on-demand check: %s", e)

        return resolved


class PathGuard(SecurityGuard):
    """PathGuard: guardrail per la sicurezza dei percorsi con relative path enforcement,
    RBAC perimetrale, gate 120s e Copy-on-Demand.
    """

    pass


__all__ = [
    "ROOT",
    "DEFAULT_FORBIDDEN_PATTERNS",
    "SecurityGuard",
    "PathGuard",
    "SecurityEscalationRequired",
    "ToolExecutionContext",
    "_is_subpath",
    "_get_agent_allowed_dirs",
    "_get_agent_scoped_files",
]
