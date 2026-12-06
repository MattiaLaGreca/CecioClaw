"""Thin adapter for EsploraCartella delegating sandboxed directory listing to WorkspaceFileService."""

from __future__ import annotations

import shlex
from typing import Any, Dict, List, Optional, Union

from core.dispatcher.base_tool import BaseTool, ToolResult
from core.filesystem import WorkspaceFileService


class EsploraCartellaTool(BaseTool):
    """Interfaccia sottile per l'esplorazione sicura di cartelle nella sandbox."""

    name = "esplora_cartella"
    alias = "ls"
    aliases = ["ls", "dir"]
    user_command = True
    description = (
        "Elenca il contenuto di una cartella all'interno della sandbox dell'agente. "
        "Supporta la scansione ricorsiva controllata (recursive, max_depth), icone e dimensione dei file."
    )
    reflex_criteria = "elencare o esplorare file, cartelle e struttura delle directory nello spazio di lavoro"
    reflex_parameter_questions = {
        "recursive": {
            "type": "choice",
            "instructions": "L'elenco o esplorazione della directory deve includere ricorsivamente tutte le sottocartelle?",
            "criteria": {
                "true": "esplorare ricorsivamente anche tutte le sottocartelle",
                "false": "elencare solo i file e cartelle di primo livello",
            },
        },
    }

    parameters: Dict[str, Any] = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "Percorso della cartella da elencare (default: '.').", "default": "."},
            "recursive": {"type": "boolean", "description": "Se True, esegue scansione ricorsiva ad albero.", "default": False},
            "max_depth": {"type": "integer", "description": "Profondità massima ricorsione (default: 2, max: 5).", "default": 2},
        },
        "required": [],
    }

    def get_primary_parameter(self) -> str:
        return "path"

    def parse_cli_args(self, raw_args: Union[str, list, dict]) -> Dict[str, Any]:
        if isinstance(raw_args, dict):
            rec = raw_args.get("recursive", False)
            rec_bool = rec.strip().lower() in ("true", "1", "yes") if isinstance(rec, str) else bool(rec)
            try:
                max_depth = int(raw_args.get("max_depth", 2))
            except (ValueError, TypeError):
                max_depth = 2
            return {"path": str(raw_args.get("path", ".") or ".").strip(), "recursive": rec_bool, "max_depth": max_depth}

        tokens = [str(x) for x in raw_args] if isinstance(raw_args, list) else (
            shlex.split(raw_args) if isinstance(raw_args, str) else [str(raw_args)]
        )
        recursive, max_depth = False, 2
        positional: List[str] = []
        i = 0
        while i < len(tokens):
            tok = tokens[i]
            if tok in ("--recursive", "-r"):
                recursive = True
                i += 1
            elif tok in ("--max-depth", "-d") and i + 1 < len(tokens):
                try:
                    max_depth = int(tokens[i + 1])
                except ValueError:
                    pass
                i += 2
            elif tok.startswith("--max-depth="):
                try:
                    max_depth = int(tok.split("=", 1)[1])
                except ValueError:
                    pass
                i += 1
            else:
                positional.append(tok)
                i += 1

        path = (" ".join(positional).strip().strip('"').strip("'")) if positional else "."
        return {"path": path or ".", "recursive": recursive, "max_depth": max(1, min(5, max_depth))}

    async def execute(
        self,
        args: Dict[str, Any],
        agent_name: str = "default",
        execution_context: Optional[Any] = None,
    ) -> Union[ToolResult, str]:
        ctx = WorkspaceFileService._resolve_context(args, execution_context)
        raw_rec = args.get("recursive", False)
        recursive = raw_rec.strip().lower() in ("true", "1", "yes") if isinstance(raw_rec, str) else bool(raw_rec)
        try:
            max_depth = int(args.get("max_depth", 2))
        except (ValueError, TypeError):
            max_depth = 2

        return await WorkspaceFileService.list_directory(
            path=str(args.get("path") if args.get("path") is not None else "."),
            recursive=recursive,
            max_depth=max_depth,
            agent_name=agent_name,
            allow_escalation=bool(args.get("allow_escalation", False)),
            require_escalation=bool(args.get("require_escalation", False)),
            execution_context=ctx,
        )
