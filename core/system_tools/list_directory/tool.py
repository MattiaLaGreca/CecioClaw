"""List Directory Tool for CecioClaw.

Sandboxed inspection of directory contents within authorized agent workspaces,
featuring optional recursive tree traversal (max_depth), icons (📁/📄), size formatting,
and strict SecurityGuard enforcement of forbidden or hidden system paths.
"""

from __future__ import annotations

import fnmatch
import logging
import shlex
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple, Union

from core.common import Paths
from core.common.exceptions import SecurityAccessDeniedError
from core.common.path_resolver import _is_subpath
from core.dispatcher.base_tool import BaseTool, ToolResult
from core.security import SecurityGuard, SecurityService, SecurityEscalationRequired

logger = logging.getLogger("cecioclaw.tools.list_directory")

SYSTEM_IGNORED_NAMES: Set[str] = {
    "__pycache__",
    ".pytest_cache",
    ".git",
    ".backups",
}


def _format_size(size_bytes: int) -> str:
    """Formatta la dimensione del file in formato umano leggibile."""
    if size_bytes < 1024:
        return f"{size_bytes} B"
    elif size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} KB"
    else:
        return f"{size_bytes / (1024 * 1024):.1f} MB"


def _is_forbidden_or_hidden(entry: Path, agent_name: str, execution_context: Optional[Any] = None) -> bool:
    """Controlla se un elemento figlio è nascosto, di sistema o vietato tramite SecurityGuard."""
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
                entry_res = entry.resolve()
                return not _is_subpath(entry_res, ws_res)
            except Exception:
                return True
        return False

    # Verifica di sicurezza dinamica tramite Paths.is_safe / SecurityGuard (Zero-Hardcoding)
    if not Paths.is_safe(entry, agent_name=agent_name):
        return True

    return False


class ListDirectoryTool(BaseTool):
    """Tool per l'esplorazione sicura di cartelle all'interno della sandbox consentita."""

    name = "list_directory"
    alias = "ls"
    aliases = ["ls", "dir"]
    description = (
        "Elenca il contenuto di una cartella all'interno della sandbox dell'agente. "
        "Supporta la scansione ricorsiva controllata (recursive, max_depth), icone (📁 cartelle, 📄 file) "
        "e dimensione dei file."
    )

    parameters: Dict[str, Any] = {
        "type": "object",
        "properties": {
            "path": {
                "type": "string",
                "description": "Percorso della cartella da elencare all'interno della sandbox (default: '.' cartella di lavoro dell'agente).",
                "default": "."
            },
            "recursive": {
                "type": "boolean",
                "description": "Se True, esegue una scansione ricorsiva ad albero delle sottocartelle (default: False).",
                "default": False
            },
            "max_depth": {
                "type": "integer",
                "description": "Profondità massima per la scansione ricorsiva (default: 2, max: 5).",
                "default": 2
            }
        },
        "required": []
    }

    def get_primary_parameter(self) -> str:
        return "path"

    def parse_cli_args(self, raw_args: Union[str, list, dict]) -> Dict[str, Any]:
        """Converte comandi CLI o testuali nel dizionario dei parametri del tool.

        Supporta:
          /list_directory
          /list_directory docs
          /ls main_workspace/data --recursive
          /dir -r -d 3
          /ls notes --max-depth 2
        """
        if isinstance(raw_args, dict):
            path = str(raw_args.get("path", ".") or ".").strip()
            rec = raw_args.get("recursive", False)
            if isinstance(rec, str):
                rec = rec.strip().lower() in ("true", "1", "yes")
            else:
                rec = bool(rec)

            max_depth = raw_args.get("max_depth", 2)
            try:
                max_depth = int(max_depth)
            except (ValueError, TypeError):
                max_depth = 2

            return {"path": path, "recursive": rec, "max_depth": max_depth}

        if isinstance(raw_args, list):
            tokens = [str(x) for x in raw_args]
        elif isinstance(raw_args, str):
            try:
                tokens = shlex.split(raw_args)
            except ValueError:
                tokens = raw_args.split()
        else:
            tokens = [str(raw_args)]

        recursive = False
        max_depth = 2
        positional: List[str] = []
        i = 0

        while i < len(tokens):
            tok = tokens[i]
            if tok in ("--recursive", "-r"):
                recursive = True
                i += 1
                continue
            elif tok in ("--max-depth", "-d") and i + 1 < len(tokens):
                try:
                    max_depth = int(tokens[i + 1])
                except ValueError:
                    pass
                i += 2
                continue
            elif tok.startswith("--max-depth="):
                try:
                    max_depth = int(tok.split("=", 1)[1])
                except ValueError:
                    pass
                i += 1
                continue
            positional.append(tok)
            i += 1

        path = " ".join(positional).strip() if positional else "."
        if (path.startswith('"') and path.endswith('"')) or (
            path.startswith("'") and path.endswith("'")
        ):
            path = path[1:-1].strip()

        return {
            "path": path if path else ".",
            "recursive": recursive,
            "max_depth": max(1, min(5, max_depth))
        }

    async def execute(
        self,
        args: Dict[str, Any],
        agent_name: str = "default",
        execution_context: Optional[Any] = None,
    ) -> Union[ToolResult, str]:
        """Esegue l'ispezione della cartella con esclusione elementi protetti.

        Args:
            args: Argomenti strutturati contenenti 'path', 'recursive', e 'max_depth'.
            agent_name: Nome dell'agente chiamante. Defaults to "default".
            execution_context: Optional ToolExecutionContext carrying sandbox boundary.

        Returns:
            ToolResult con la rappresentazione testuale dell'albero o elenco dei file e cartelle.
        """
        raw_path = args.get("path", ".")
        path_str = str(raw_path if raw_path is not None else ".").strip()
        if not path_str:
            path_str = "."

        raw_rec = args.get("recursive", False)
        if isinstance(raw_rec, str):
            recursive = raw_rec.strip().lower() in ("true", "1", "yes")
        else:
            recursive = bool(raw_rec)

        raw_depth = args.get("max_depth", 2)
        try:
            max_depth = max(1, min(5, int(raw_depth)))
        except (ValueError, TypeError):
            max_depth = 2

        # Validazione di sicurezza Sandbox tramite SecurityService
        allow_escalation = bool(args.get("allow_escalation", False))
        ctx = execution_context or (args.get("_execution_context") if isinstance(args, dict) else None) or (args.get("execution_context") if isinstance(args, dict) else None)
        auth_res = SecurityService.resolve_and_authorize(
            path=path_str,
            agent_name=agent_name,
            operation="list",
            allow_escalation=allow_escalation,
            execution_context=ctx,
        )

        if not auth_res.is_authorized:
            if auth_res.escalation_eligible:
                if args.get("require_escalation"):
                    raise SecurityEscalationRequired(
                        path=auth_res.resolved_path or path_str,
                        operation="list",
                        reason=auth_res.error_message or "",
                    )
                return ToolResult(
                    success=False,
                    output=f"❌ {auth_res.error_message}",
                    error=auth_res.error_message,
                    data={
                        "escalation_required": True,
                        "path": str(auth_res.resolved_path),
                        "operation": "list",
                        "reason": auth_res.error_message,
                    },
                )
            return ToolResult(
                success=False,
                output=f"❌ {auth_res.error_message}",
                error=auth_res.error_message or "AccessDenied",
            )

        target_path = auth_res.resolved_path
        if target_path is None or not target_path.exists():
            return ToolResult(success=False, output=f"❌ Cartella non trovata: '{path_str}'.", error="Directory not found")

        if not target_path.is_dir():
            err = f"Il percorso '{path_str}' è un file, non una cartella. Usa 'read_file' per leggerne il contenuto."
            return ToolResult(success=False, output=f"❌ {err}", error=err)

        # Scansione
        try:
            if not recursive:
                dirs: List[Tuple[str, int]] = []
                files: List[Tuple[str, int]] = []

                for item in sorted(target_path.iterdir(), key=lambda p: p.name.lower()):
                    if _is_forbidden_or_hidden(item, agent_name, execution_context=ctx):
                        continue
                    if item.is_dir():
                        # Conta elementi interni visibili
                        try:
                            sub_count = sum(1 for sub in item.iterdir() if not _is_forbidden_or_hidden(sub, agent_name, execution_context=ctx))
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
                    lines.append(f"  📄 {fname} ({_format_size(fsize)})")

                return ToolResult(success=True, output="\n".join(lines))

            else:
                # Scansione ricorsiva ad albero
                lines = [f"📂 Albero cartelle per '{path_str}' (profondità max: {max_depth}):\n"]
                total_dirs = 0
                total_files = 0

                def _walk(current: Path, current_depth: int, prefix: str):
                    nonlocal total_dirs, total_files
                    if current_depth > max_depth:
                        return

                    try:
                        items = sorted(
                            [it for it in current.iterdir() if not _is_forbidden_or_hidden(it, agent_name, execution_context=ctx)],
                            key=lambda x: (not x.is_dir(), x.name.lower())
                        )
                    except Exception:
                        return

                    for idx, it in enumerate(items):
                        is_last = (idx == len(items) - 1)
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
                            lines.append(f"{prefix}{connector}📄 {it.name} ({_format_size(size)})")

                _walk(target_path, 1, "  ")

                if total_dirs == 0 and total_files == 0:
                    return ToolResult(success=True, output=f"ℹ️ La cartella '{path_str}' è vuota.")

                lines.append(f"\nTotale: {total_dirs} cartelle, {total_files} file.")
                return ToolResult(success=True, output="\n".join(lines))

        except Exception as e:
            err = f"Errore durante l'ispezione della cartella '{path_str}': {e}"
            return ToolResult(success=False, output=f"❌ {err}", error=str(e))
