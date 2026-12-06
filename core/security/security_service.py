"""SecurityService module for CecioClaw.

Centralizes sandboxed path authorization, sandbox containment checks,
privilege escalation evaluations, immutable system prompt protection,
and pre-edit atomic backup lifecycle management.
"""

from __future__ import annotations

import threading

import fnmatch
import logging
import re
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Union, List, Set, Tuple

from core.common import Paths
from core.common.exceptions import SecurityAccessDeniedError
from core.common.file_io import sync_read_text, sync_atomic_write_text
from core.security.security_guard import (
    ROOT,
    DEFAULT_FORBIDDEN_PATTERNS,
    SecurityGuard,
    PathGuard,
    SecurityEscalationRequired,
    _is_subpath,
    _get_agent_allowed_dirs,
)

logger = logging.getLogger("cecioclaw.security.security_service")

# Top-level directories within repository root
TOP_LEVEL_DIRS: Set[str] = {
    "agents",
    "core",
    "docs",
    "logs",
    "main_workspace",
    "sessions",
    "test",
    "tools",
}

# Immutable system prompt and agent identity files
IMMUTABLE_SYSTEM_FILES: Set[str] = {
    "instructions.md",
    "agent.md",
    "identity.md",
    "subagent_directive.md",
}


@dataclass
class PathAuthResult:
    """Represents the authorization outcome for a path operation."""

    is_authorized: bool
    resolved_path: Optional[Path] = None
    escalation_eligible: bool = False
    error_message: Optional[str] = None
    error_type: Optional[str] = None


class SecurityService:
    """Centralized security service for authorization, sandboxing, and backup lifecycle."""

    _scoped_files_registry: Dict[str, List[Path]] = {}
    _registry_lock = threading.Lock()

    @classmethod
    def register_scoped_files(cls, agent_name: str, files: List[Union[str, Path]]) -> None:
        """Register authorized scoped context files for an agent."""
        if not agent_name:
            return
        resolved: List[Path] = []
        for f in files:
            p = Path(f)
            if not p.is_absolute():
                p = (Paths.root / p).resolve()
            else:
                p = p.resolve()
            if p not in resolved:
                resolved.append(p)
        with cls._registry_lock:
            cls._scoped_files_registry[agent_name] = resolved

    @classmethod
    def unregister_scoped_files(cls, agent_name: str) -> None:
        """Unregister authorized scoped context files for an agent."""
        if not agent_name:
            return
        with cls._registry_lock:
            cls._scoped_files_registry.pop(agent_name, None)

    @classmethod
    def get_scoped_files(cls, agent_name: str) -> List[Path]:
        """Get all authorized scoped context files for an agent."""
        if not agent_name:
            return []
        with cls._registry_lock:
            scoped = list(cls._scoped_files_registry.get(agent_name, []))

        # Check lookup without sub_ prefix
        lookup_agent = agent_name
        if str(agent_name).startswith("sub_"):
            parts = str(agent_name).split("_")
            if len(parts) >= 3:
                lookup_agent = "_".join(parts[1:-1])
            elif len(parts) == 2:
                lookup_agent = parts[1]
            if lookup_agent != agent_name:
                with cls._registry_lock:
                    for sf in cls._scoped_files_registry.get(lookup_agent, []):
                        if sf not in scoped:
                            scoped.append(sf)

        try:
            from core.config import get_store
            store = get_store()
            cfg_scoped = store.get_default(f"agents.{lookup_agent}.scoped_files", default=[])
            if isinstance(cfg_scoped, list):
                for item in cfg_scoped:
                    p = Path(item)
                    if not p.is_absolute():
                        p = (Paths.root / p).resolve()
                    else:
                        p = p.resolve()
                    if p not in scoped:
                        scoped.append(p)
        except Exception:
            pass
        return scoped

    @classmethod
    def resolve_and_authorize(
        cls,
        path: Union[str, Path, None],
        agent_name: str,
        operation: str = "read",
        allow_escalation: bool = False,
        execution_context: Optional[Any] = None,
    ) -> PathAuthResult:
        """Resolve and authorize a target filesystem path for a given agent and operation.

        Args:
            path: Target path (relative, absolute, or None).
            agent_name: Requesting agent identifier.
            operation: Operation type ("read", "write", "edit", "append", "delete", "list").
            allow_escalation: Whether privilege escalation has already been granted.
            execution_context: Optional ToolExecutionContext carrying sandbox boundary.

        Returns:
            PathAuthResult indicating authorization status, resolved path, and error details.
        """
        if path is None:
            return PathAuthResult(
                is_authorized=False,
                resolved_path=None,
                escalation_eligible=False,
                error_type="MissingPath",
                error_message="Percorso non specificato (None).",
            )

        if "\0" in str(path):
            return PathAuthResult(
                is_authorized=False,
                resolved_path=None,
                escalation_eligible=False,
                error_type="SandboxEscapeDenied",
                error_message="Accesso negato: carattere nullo nel percorso.",
            )

        op = (operation or "read").strip().lower()

        # Strict Default-Deny Sandbox Confinement
        if execution_context and getattr(execution_context, "is_sandbox", False):
            try:
                safe_path = SecurityGuard.assert_sandbox_safe(path, execution_context)
                if safe_path.name.lower() in IMMUTABLE_SYSTEM_FILES and op in ("write", "edit", "append", "delete"):
                    return PathAuthResult(
                        is_authorized=False,
                        resolved_path=safe_path,
                        escalation_eligible=False,
                        error_type="ImmutableSystemPrompt",
                        error_message="Accesso negato: i file di identità e prompt di sistema sono immutabili per ragioni di sicurezza.",
                    )
                return PathAuthResult(
                    is_authorized=True,
                    resolved_path=safe_path,
                    escalation_eligible=False,
                )
            except (SecurityAccessDeniedError, ValueError) as e:
                return PathAuthResult(
                    is_authorized=False,
                    resolved_path=None,
                    escalation_eligible=False,
                    error_type="SandboxEscapeDenied",
                    error_message=f"Accesso negato: {e}",
                )

        raw_str = str(path).strip()
        if raw_str.startswith(("\\\\", "//")):
            return PathAuthResult(
                is_authorized=False,
                resolved_path=None,
                escalation_eligible=False,
                error_type="OutsideRoot",
                error_message=f"Accesso negato: percorsi UNC non consentiti: '{path}'.",
            )

        # Determina lookup_agent e flag system_access (R3)
        lookup_agent = agent_name
        if agent_name and str(agent_name).startswith("sub_"):
            parts = str(agent_name).split("_")
            if len(parts) >= 3:
                lookup_agent = "_".join(parts[1:-1])
            elif len(parts) == 2:
                lookup_agent = parts[1]

        system_access = False
        try:
            from core.config import get_store
            store = get_store()
            agent_cfg = store.get_default(f"agents.{lookup_agent}", default=None)
            if isinstance(agent_cfg, dict):
                system_access = bool(agent_cfg.get("system_access", False))
        except Exception:
            pass

        # 1. Se path è vuoto o . / ./, risolve nella prima directory consentita per l'agente
        if not raw_str or raw_str in (".", "./", ".\\"):
            allowed = _get_agent_allowed_dirs(agent_name) if agent_name else []
            base_dir = allowed[0] if allowed else Paths.root
            resolved = base_dir.resolve()
        else:
            raw_path = Path(raw_str)
            if raw_path.is_absolute():
                resolved = raw_path.resolve()
            else:
                try:
                    norm_path = PathGuard.normalize_agent_path(raw_str)
                except SecurityAccessDeniedError as e:
                    return PathAuthResult(
                        is_authorized=False,
                        resolved_path=None,
                        escalation_eligible=False,
                        error_type="OutsideRoot",
                        error_message=str(e),
                    )

                parts = norm_path.parts
                starts_with_top_level = bool(parts and parts[0].lower() in TOP_LEVEL_DIRS)
                if starts_with_top_level:
                    resolved = (Paths.root / norm_path).resolve()
                else:
                    allowed = _get_agent_allowed_dirs(agent_name) if agent_name else []
                    agent_working_dir = allowed[0] if allowed else Paths.root
                    ws_candidate = (Paths.workspace / norm_path).resolve()
                    awd_candidate = (agent_working_dir / norm_path).resolve()

                    if any(_is_subpath(ws_candidate, d) for d in allowed):
                        resolved = ws_candidate
                    elif awd_candidate.exists():
                        resolved = awd_candidate
                    elif ws_candidate.exists():
                        resolved = ws_candidate
                    elif len(norm_path.parts) > 1 and (Paths.workspace / norm_path.parts[0]).is_dir():
                        resolved = ws_candidate
                    elif any(_is_subpath(awd_candidate, d) for d in allowed):
                        resolved = awd_candidate
                    elif agent_working_dir != Paths.root and not (agent_working_dir == Paths.workspace):
                        resolved = awd_candidate
                    else:
                        resolved = ws_candidate

        root_resolved = Paths.root.resolve()

        # 2. Protezione file immutabili di sistema (instructions.md, agent.md, identity.md, subagent_directive.md)
        is_immutable = (
            resolved.name.lower() in IMMUTABLE_SYSTEM_FILES
            or Path(raw_str).name.lower() in IMMUTABLE_SYSTEM_FILES
        )

        if is_immutable:
            if op in ("write", "edit", "append", "delete"):
                err_msg = "Accesso negato: i file di identità e prompt di sistema sono immutabili per ragioni di sicurezza."
                target_fname = (resolved.name or Path(raw_str).name).lower()
                if target_fname == "subagent_directive.md" and (
                    not agent_name or str(agent_name).startswith("sub_") or str(agent_name).lower() in ("general_worker", "generico", "generic_worker")
                ):
                    err_msg += " ('subagent_directive.md' è in sola lettura per i subagenti)."

                return PathAuthResult(
                    is_authorized=False,
                    resolved_path=resolved,
                    escalation_eligible=False,
                    error_type="ImmutableSystemPrompt",
                    error_message=err_msg,
                )
            # Se operation in ("read", "list"): consentito proseguire!

        # Se SecurityGuard.check_safety è stato mockato / autorizza esplicitamente
        guard_safe, guard_resolved, guard_err = SecurityGuard.check_safety(
            raw_str,
            agent_name=agent_name if not allow_escalation else None,
            operation=op,
        )
        if guard_safe and guard_resolved:
            return PathAuthResult(
                is_authorized=True,
                resolved_path=guard_resolved,
                escalation_eligible=False,
                error_message=None,
                error_type=None,
            )

        # Controllo contenimento nella root del progetto
        if not _is_subpath(resolved, root_resolved):
            return PathAuthResult(
                is_authorized=False,
                resolved_path=resolved,
                escalation_eligible=False,
                error_type="OutsideRoot",
                error_message=f"Accesso negato: il percorso '{path}' è esterno alla root del progetto.",
            )

        # Controllo pattern vietati (escludendo il pattern immutabili se l'operazione è read o list)
        is_forbidden, pattern_matched = cls._matches_forbidden_pattern(
            resolved, root_resolved, is_read_op=(op in ("read", "list"))
        )
        if is_forbidden:
            # R3: Se l'agente ha system_access: true, l'accesso a segreti (.env*)
            # richiede Gate / conferma esplicita, invece di essere respinto a priori.
            is_env_secret = (
                resolved.name.startswith(".env")
                or (pattern_matched and ".env" in str(pattern_matched))
            )
            if system_access and is_env_secret:
                if allow_escalation:
                    return PathAuthResult(
                        is_authorized=True,
                        resolved_path=resolved,
                        escalation_eligible=False,
                        error_message=None,
                        error_type=None,
                    )
                else:
                    return PathAuthResult(
                        is_authorized=False,
                        resolved_path=resolved,
                        escalation_eligible=True,
                        error_type="GateRequired",
                        error_message=f"Accesso al file segreto '{path}' riservato a system_access: richiede approvazione Gate esplicita.",
                    )

            return PathAuthResult(
                is_authorized=False,
                resolved_path=resolved,
                escalation_eligible=False,
                error_type="ForbiddenPath",
                error_message=f"Accesso negato: il percorso '{path}' è riservato e protetto da policy di sicurezza ({pattern_matched}).",
            )

        # 3. Se allow_escalation=True: autorizza poiché risiede dentro Paths.root e non viola pattern vietati
        if allow_escalation:
            return PathAuthResult(
                is_authorized=True,
                resolved_path=resolved,
                escalation_eligible=False,
                error_message=None,
                error_type=None,
            )

        # R3: Se l'agente ha system_access: true, può accedere direttamente ai file di codice del repository
        if system_access and _is_subpath(resolved, root_resolved):
            return PathAuthResult(
                is_authorized=True,
                resolved_path=resolved,
                escalation_eligible=False,
                error_message=None,
                error_type=None,
            )

        # 4. Se allow_escalation=False: verifica se risiede nel perimetro dell'agente (_get_agent_allowed_dirs(agent_name))
        allowed_dirs = _get_agent_allowed_dirs(agent_name) if agent_name else []
        in_sandbox = any(_is_subpath(resolved, d) for d in allowed_dirs)

        if in_sandbox:
            return PathAuthResult(
                is_authorized=True,
                resolved_path=resolved,
                escalation_eligible=False,
                error_message=None,
                error_type=None,
            )

        # Check scoped context files (read-only authorization for specific files outside regular sandbox)
        if op in ("read", "list"):
            scoped_files = cls.get_scoped_files(agent_name)
            root_candidate = (Paths.root / (PathGuard.normalize_agent_path(raw_str) if raw_str else "")).resolve() if raw_str else None
            if any(resolved == sf or resolved.resolve() == sf.resolve() for sf in scoped_files):
                return PathAuthResult(
                    is_authorized=True,
                    resolved_path=resolved,
                    escalation_eligible=False,
                    error_message=None,
                    error_type=None,
                )
            if root_candidate and any(root_candidate == sf or root_candidate.resolve() == sf.resolve() for sf in scoped_files):
                return PathAuthResult(
                    is_authorized=True,
                    resolved_path=root_candidate,
                    escalation_eligible=False,
                    error_message=None,
                    error_type=None,
                )

        # Fuori perimetro ma dentro Paths.root e non viola pattern vietati -> escalation eligible!
        return PathAuthResult(
            is_authorized=False,
            resolved_path=resolved,
            escalation_eligible=True,
            error_type="EscalationEligible",
            error_message=f"Accesso negato: il percorso '{path}' è esterno alla sandbox consentita per l'agente '{agent_name}'.",
        )

    @classmethod
    def _matches_forbidden_pattern(
        cls,
        resolved: Path,
        root_resolved: Path,
        is_read_op: bool = False,
    ) -> Tuple[bool, Optional[str]]:
        """Verifica se il percorso viola uno dei pattern vietati."""
        all_patterns = list(DEFAULT_FORBIDDEN_PATTERNS)

        for pattern in all_patterns:
            pat = pattern.strip()
            if not pat:
                continue

            # In sola lettura/elenco, i file di prompt di sistema sono consentiti
            if is_read_op and "instructions" in pat:
                continue

            # Pattern regex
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
                        return True, pattern
                    continue
                except re.error:
                    pass

            # Pattern con separatori di percorso
            if "/" in pat or "\\" in pat:
                pat_norm = pat.replace("\\", "/").strip("/")
                rel_to_root = ""
                try:
                    rel_to_root = resolved.relative_to(root_resolved).as_posix()
                except Exception:
                    pass
                if rel_to_root and fnmatch.fnmatchcase(rel_to_root.casefold(), pat_norm.casefold()):
                    return True, pattern
                pat_resolved = (root_resolved / pat).resolve()
                if _is_subpath(resolved, pat_resolved):
                    return True, pattern
            else:
                # Pattern su singolo nome file o directory (anche con wildcard come .env*)
                pat_lower = pat.casefold()
                for part in resolved.parts:
                    if fnmatch.fnmatchcase(part.casefold(), pat_lower):
                        return True, pattern

        return False, None

    @classmethod
    def create_pre_edit_backup(
        cls,
        target_path: Path,
        max_backups: int = 100,
    ) -> Optional[Path]:
        """Creates a timestamped pre-edit backup of the target file with FIFO retention.

        Args:
            target_path: Path of the file to backup.
            max_backups: Maximum number of backups to retain in .backups/pre_edit.

        Returns:
            The created backup Path, or None if the target does not exist or is not a file.
        """
        try:
            target = Path(target_path).resolve()
            if not target.exists() or not target.is_file():
                return None

            backup_dir = (Paths.root / ".backups" / "pre_edit").resolve()
            backup_dir.mkdir(parents=True, exist_ok=True)

            try:
                rel_path = target.relative_to(Paths.root.resolve())
                slug_parts = [p.replace(" ", "_") for p in rel_path.parent.parts]
                slug = "_".join(slug_parts) if slug_parts else "root"
            except ValueError:
                slug = "external"

            timestamp = int(time.time())
            filename = f"{timestamp}_{slug}_{target.name}"
            backup_file = backup_dir / filename

            # Evita collisioni se creato nello stesso secondo
            if backup_file.exists():
                backup_file = backup_dir / f"{timestamp}_{uuid.uuid4().hex[:6]}_{slug}_{target.name}"

            # Copia atomica del contenuto esistente
            content = sync_read_text(target)
            sync_atomic_write_text(backup_file, content)

            # Politica di retention FIFO
            cls._apply_fifo_retention(backup_dir, max_backups)

            return backup_file
        except Exception as e:
            logger.error(f"Errore durante la creazione del backup pre-edit per '{target_path}': {e}")
            return None

    @classmethod
    def _apply_fifo_retention(cls, backup_dir: Path, max_backups: int) -> None:
        """Applies FIFO retention policy by safely removing oldest files exceeding max_backups."""
        try:
            if not backup_dir.exists() or max_backups <= 0:
                return

            files = [p for p in backup_dir.iterdir() if p.is_file()]
            if len(files) <= max_backups:
                return

            # Ordina per data modifica crescente (i più vecchi prima), con nome come tiebreaker
            files.sort(key=lambda p: (p.stat().st_mtime, p.name))
            excess = len(files) - max_backups
            for old_file in files[:excess]:
                try:
                    old_file.unlink()
                except OSError as err:
                    logger.warning(f"Could not remove expired backup {old_file}: {err}")
        except Exception as e:
            logger.warning(f"Error during backup FIFO retention check: {e}")
