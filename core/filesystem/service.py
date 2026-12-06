"""Core sandboxed workspace filesystem service for CecioClaw.

Centralizes authorized file reading, writing, directory inspection, and
SecurityService/SecurityEscalationRequired enforcement so system tools act
exclusively as thin user/agent interfaces.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from core.common import Paths
from core.common.file_io import atomic_write_text, safe_read_text
from core.dispatcher.base_tool import ToolResult
from core.security import SecurityEscalationRequired, SecurityService
from core.security.security_guard import _is_subpath

logger = logging.getLogger("cecioclaw.filesystem")

MAX_FILE_SIZE: int = 10 * 1024 * 1024  # 10 MB guardrail

SYSTEM_IGNORED_NAMES: Set[str] = {
    "__pycache__",
    ".pytest_cache",
    ".git",
    ".backups",
}


def format_size(size_bytes: int) -> str:
    """Format a byte count into a human-readable string."""
    if size_bytes < 1024:
        return f"{size_bytes} B"
    if size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} KB"
    return f"{size_bytes / (1024 * 1024):.1f} MB"


def is_forbidden_or_hidden(
    entry: Path,
    agent_name: str,
    execution_context: Optional[Any] = None,
) -> bool:
    """Return True if a directory entry is hidden, ignored, or outside allowed boundaries."""
    name = entry.name
    if name in SYSTEM_IGNORED_NAMES:
        return True
    if name.startswith(".env") or name.startswith(".git"):
        return True

    if execution_context and getattr(execution_context, "is_sandbox", False):
        ws = getattr(execution_context, "workspace_dir", None)
        if ws:
            ws_res = Path(ws).resolve()
            try:
                return not _is_subpath(entry.resolve(), ws_res)
            except Exception:
                return True
        return False

    return not Paths.is_safe(entry, agent_name=agent_name)


class WorkspaceFileService:
    """Core service providing sandbox-guarded read, write, and directory listing operations."""

    @staticmethod
    def _resolve_context(
        args: Optional[Dict[str, Any]] = None,
        execution_context: Optional[Any] = None,
    ) -> Optional[Any]:
        if execution_context is not None:
            return execution_context
        if isinstance(args, dict):
            return args.get("_execution_context") or args.get("execution_context")
        return None

    @staticmethod
    def authorize(
        path: str,
        agent_name: str,
        operation: str,
        allow_escalation: bool = False,
        require_escalation: bool = False,
        execution_context: Optional[Any] = None,
    ) -> Tuple[Optional[Path], Optional[ToolResult]]:
        """Authorize a filesystem path via SecurityService and handle escalation uniformly."""
        auth_res = SecurityService.resolve_and_authorize(
            path=path,
            agent_name=agent_name,
            operation=operation,
            allow_escalation=allow_escalation,
            execution_context=execution_context,
        )
        if auth_res.is_authorized:
            return auth_res.resolved_path, None

        if auth_res.error_type == "ImmutableSystemPrompt":
            return None, ToolResult(
                success=False,
                output=f"❌ {auth_res.error_message}",
                error="SystemPromptImmutable",
            )

        if auth_res.escalation_eligible:
            if require_escalation:
                raise SecurityEscalationRequired(
                    path=auth_res.resolved_path or path,
                    operation=operation,
                    reason=auth_res.error_message or "",
                )
            return None, ToolResult(
                success=False,
                output=f"❌ {auth_res.error_message}",
                error=auth_res.error_message,
                data={
                    "escalation_required": True,
                    "path": str(auth_res.resolved_path),
                    "operation": operation,
                    "reason": auth_res.error_message,
                },
            )

        return None, ToolResult(
            success=False,
            output=f"❌ {auth_res.error_message}",
            error=auth_res.error_message or "AccessDenied",
        )

    @classmethod
    async def read_file(
        cls,
        path: str,
        agent_name: str = "default",
        offset: int = 1,
        limit: int = 200,
        allow_escalation: bool = False,
        require_escalation: bool = False,
        execution_context: Optional[Any] = None,
    ) -> ToolResult:
        """Read a sandboxed text file with line numbering and offset/limit pagination."""
        clean_path = str(path or "").strip()
        if not clean_path:
            return ToolResult(
                success=False,
                output="❌ Specificare il percorso del file da leggere ('path').",
                error="Missing path",
            )

        eff_offset = max(1, int(offset))
        eff_limit = max(1, min(1000, int(limit)))

        target_path, err_res = cls.authorize(
            path=clean_path,
            agent_name=agent_name,
            operation="read",
            allow_escalation=allow_escalation,
            require_escalation=require_escalation,
            execution_context=execution_context,
        )
        if err_res is not None:
            return err_res

        if target_path is None or not target_path.exists():
            return ToolResult(success=False, output=f"❌ File non trovato: '{clean_path}'.", error="File not found")

        if target_path.is_dir():
            err = f"Il percorso '{clean_path}' è una cartella, non un file. Usa 'esplora_cartella' per esplorarla."
            return ToolResult(success=False, output=f"❌ {err}", error=err)

        try:
            if target_path.stat().st_size > MAX_FILE_SIZE:
                return ToolResult(
                    success=False,
                    output="❌ File troppo grande (>10 MB). Usa offset e limit o strumenti specifici.",
                    error="FileTooLarge",
                )
        except OSError:
            pass

        try:
            content = await safe_read_text(target_path, encoding="utf-8")
        except UnicodeDecodeError:
            err = f"Impossibile leggere '{clean_path}' come testo (possibile file binario)."
            return ToolResult(success=False, output=f"❌ {err}", error=err)
        except Exception as exc:
            err = f"Errore durante la lettura di '{clean_path}': {exc}"
            return ToolResult(success=False, output=f"❌ {err}", error=str(exc))

        lines = content.splitlines()
        total_lines = len(lines)
        if total_lines == 0:
            return ToolResult(success=True, output=f"ℹ️ Il file '{clean_path}' è vuoto (0 righe).")

        if eff_offset > total_lines:
            return ToolResult(
                success=True,
                output=f"⚠️ Offset {eff_offset} oltre la fine del file '{clean_path}' (totale righe: {total_lines}).",
            )

        start_idx = eff_offset - 1
        end_idx = min(total_lines, start_idx + eff_limit)
        formatted_lines = [f"L{idx + 1}: {lines[idx]}" for idx in range(start_idx, end_idx)]
        output = [
            f"📄 File: '{clean_path}' (righe {eff_offset}-{end_idx} di {total_lines}):\n",
            "\n".join(formatted_lines),
        ]
        if end_idx < total_lines:
            output.append(
                f"\n[... Altre {total_lines - end_idx} righe disponibili. Usa offset={end_idx + 1} per continuare ...]"
            )
        return ToolResult(success=True, output="".join(output))

    @classmethod
    async def write_file(
        cls,
        path: str,
        content: Any,
        mode: str = "overwrite",
        start_line: int = 1,
        end_line: Optional[int] = None,
        agent_name: str = "default",
        allow_escalation: bool = False,
        require_escalation: bool = False,
        execution_context: Optional[Any] = None,
    ) -> ToolResult:
        """Write, append, or surgically replace lines in a sandboxed file."""
        clean_path = str(path or "").strip()
        if not clean_path:
            return ToolResult(
                success=False,
                output="❌ Specificare il percorso del file ('path').",
                error="Missing path",
            )
        if content is None:
            return ToolResult(
                success=False,
                output="❌ Specificare il contenuto testuale da scrivere ('content').",
                error="Missing content",
            )

        content_str = str(content)
        raw_mode = str(mode or "overwrite").strip().lower()

        target_path, err_res = cls.authorize(
            path=clean_path,
            agent_name=agent_name,
            operation="write",
            allow_escalation=allow_escalation,
            require_escalation=require_escalation,
            execution_context=execution_context,
        )
        if err_res is not None:
            return err_res

        if target_path is None:
            return ToolResult(
                success=False,
                output=f"❌ Impossibile risolvere il percorso '{clean_path}'.",
                error="InvalidPath",
            )

        if target_path.exists() and target_path.is_dir():
            err = f"Il percorso '{clean_path}' è una cartella esistente, non un file."
            return ToolResult(success=False, output=f"❌ {err}", error=err)

        try:
            target_path.parent.mkdir(parents=True, exist_ok=True)
        except Exception as exc:
            err = f"Impossibile creare la cartella genitrice per '{clean_path}': {exc}"
            return ToolResult(success=False, output=f"❌ {err}", error=str(exc))

        try:
            if raw_mode == "overwrite":
                await atomic_write_text(target_path, content_str, encoding="utf-8")
                line_count = len(content_str.splitlines()) if content_str else 0
                byte_count = len(content_str.encode("utf-8"))
                return ToolResult(
                    success=True,
                    output=f"✅ File '{clean_path}' scritto con successo in modalità overwrite ({line_count} righe, {byte_count} byte).",
                )

            if raw_mode == "append":
                if target_path.exists():
                    existing = await safe_read_text(target_path, encoding="utf-8")
                    sep = "\n" if existing and not existing.endswith("\n") else ""
                    new_text = existing + sep + content_str
                else:
                    new_text = content_str

                await atomic_write_text(target_path, new_text, encoding="utf-8")
                total_lines = len(new_text.splitlines()) if new_text else 0
                total_bytes = len(new_text.encode("utf-8"))
                return ToolResult(
                    success=True,
                    output=f"✅ Contenuto accodato con successo a '{clean_path}' (totale {total_lines} righe, {total_bytes} byte).",
                )

            if raw_mode == "replace_lines":
                eff_start = max(1, int(start_line))
                eff_end = int(end_line) if end_line is not None else eff_start
                if eff_end < eff_start:
                    eff_end = eff_start

                if not target_path.exists():
                    await atomic_write_text(target_path, content_str, encoding="utf-8")
                    total_lines = len(content_str.splitlines()) if content_str else 0
                    return ToolResult(
                        success=True,
                        output=f"✅ File '{clean_path}' non esisteva, creato con successo (totale {total_lines} righe).",
                    )

                existing_text = await safe_read_text(target_path, encoding="utf-8")
                existing_lines = existing_text.splitlines()
                before = existing_lines[: eff_start - 1]
                if len(before) < eff_start - 1:
                    before.extend([""] * ((eff_start - 1) - len(before)))
                replacement_lines = content_str.splitlines()
                after = existing_lines[eff_end:] if eff_end < len(existing_lines) else []
                merged_lines = before + replacement_lines + after
                merged_text = "\n".join(merged_lines) + ("\n" if merged_lines else "")

                await atomic_write_text(target_path, merged_text, encoding="utf-8")
                return ToolResult(
                    success=True,
                    output=f"✅ Righe {eff_start}-{eff_end} sostituite con successo in '{clean_path}' (totale righe: {len(merged_lines)}).",
                )

            return ToolResult(
                success=False,
                output=f"❌ Modalità di scrittura non valida: '{raw_mode}'.",
                error="InvalidMode",
            )
        except Exception as exc:
            err = f"Errore durante la scrittura di '{clean_path}': {exc}"
            return ToolResult(success=False, output=f"❌ {err}", error=str(exc))

    @classmethod
    async def list_directory(
        cls,
        path: str = ".",
        recursive: bool = False,
        max_depth: int = 2,
        agent_name: str = "default",
        allow_escalation: bool = False,
        require_escalation: bool = False,
        execution_context: Optional[Any] = None,
    ) -> ToolResult:
        """List directory contents (flat or recursive tree) within authorized sandbox boundaries."""
        path_str = str(path if path is not None else ".").strip() or "."
        eff_depth = max(1, min(5, int(max_depth)))

        target_path, err_res = cls.authorize(
            path=path_str,
            agent_name=agent_name,
            operation="list",
            allow_escalation=allow_escalation,
            require_escalation=require_escalation,
            execution_context=execution_context,
        )
        if err_res is not None:
            return err_res

        if target_path is None or not target_path.exists():
            return ToolResult(success=False, output=f"❌ Cartella non trovata: '{path_str}'.", error="Directory not found")

        if not target_path.is_dir():
            err = f"Il percorso '{path_str}' è un file, non una cartella. Usa 'leggi_file' per leggerne il contenuto."
            return ToolResult(success=False, output=f"❌ {err}", error=err)

        try:
            if not recursive:
                dirs: List[Tuple[str, int]] = []
                files: List[Tuple[str, int]] = []

                for item in sorted(target_path.iterdir(), key=lambda p: p.name.lower()):
                    if is_forbidden_or_hidden(item, agent_name, execution_context=execution_context):
                        continue
                    if item.is_dir():
                        try:
                            sub_count = sum(
                                1
                                for sub in item.iterdir()
                                if not is_forbidden_or_hidden(sub, agent_name, execution_context=execution_context)
                            )
                        except Exception:
                            sub_count = 0
                        dirs.append((item.name, sub_count))
                    elif item.is_file():
                        try:
                            size = item.stat().st_size
                        except OSError:
                            size = 0
                        files.append((item.name, size))

                if not dirs and not files:
                    return ToolResult(success=True, output=f"ℹ️ La cartella '{path_str}' è vuota.")

                lines = [f"📂 Contenuto di '{path_str}' ({len(dirs)} cartelle, {len(files)} file):\n"]
                for dname, scount in dirs:
                    lines.append(f"  📁 {dname}/ ({scount} elementi)")
                for fname, fsize in files:
                    lines.append(f"  📄 {fname} ({format_size(fsize)})")
                return ToolResult(success=True, output="\n".join(lines))

            lines = [f"📂 Albero cartelle per '{path_str}' (profondità max: {eff_depth}):\n"]
            total_dirs = 0
            total_files = 0

            def _walk(current: Path, current_depth: int, prefix: str) -> None:
                nonlocal total_dirs, total_files
                if current_depth > eff_depth:
                    return
                try:
                    items = sorted(
                        [
                            it
                            for it in current.iterdir()
                            if not is_forbidden_or_hidden(it, agent_name, execution_context=execution_context)
                        ],
                        key=lambda x: (not x.is_dir(), x.name.lower()),
                    )
                except Exception:
                    return

                for idx, it in enumerate(items):
                    is_last = idx == len(items) - 1
                    connector = "└── " if is_last else "├── "
                    next_prefix = prefix + ("    " if is_last else "│   ")
                    if it.is_dir():
                        total_dirs += 1
                        lines.append(f"{prefix}{connector}📁 {it.name}/")
                        _walk(it, current_depth + 1, next_prefix)
                    elif it.is_file():
                        total_files += 1
                        try:
                            size = it.stat().st_size
                        except OSError:
                            size = 0
                        lines.append(f"{prefix}{connector}📄 {it.name} ({format_size(size)})")

            _walk(target_path, 1, "  ")
            if total_dirs == 0 and total_files == 0:
                return ToolResult(success=True, output=f"ℹ️ La cartella '{path_str}' è vuota.")

            lines.append(f"\nTotale: {total_dirs} cartelle, {total_files} file.")
            return ToolResult(success=True, output="\n".join(lines))

        except Exception as exc:
            err = f"Errore durante l'ispezione della cartella '{path_str}': {exc}"
            return ToolResult(success=False, output=f"❌ {err}", error=str(exc))
