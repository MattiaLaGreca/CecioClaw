"""Thin adapter for ScriviFile delegating sandboxed file writing to WorkspaceFileService."""

from __future__ import annotations

import shlex
from typing import Any, Dict, List, Optional, Union

from core.dispatcher.base_tool import BaseTool, ToolResult
from core.filesystem import WorkspaceFileService


class ScriviFileTool(BaseTool):
    """Interfaccia sottile per la scrittura, accodamento e sostituzione righe in sandbox."""

    name = "scrivi_file"
    user_command = True
    description = (
        "Crea o modifica un file all'interno della sandbox consentita per l'agente. "
        "Supporta sovrascrittura ('overwrite'), accodamento ('append') o sostituzione di righe ('replace_lines')."
    )
    reflex_criteria = "creare, scrivere, modificare o salvare file sul disco"
    reflex_parameter_questions = {
        "mode": {
            "type": "choice",
            "instructions": "In quale modalità deve essere scritto o modificato il file sul disco?",
            "criteria": {
                "overwrite": "creare un nuovo file o riscriverlo per intero",
                "append": "aggiungere nuove righe o log in fondo a un file esistente",
                "replace_lines": "sostituire un intervallo specifico di righe preservando il resto",
            },
        },
    }

    parameters: Dict[str, Any] = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "Percorso del file da creare o modificare."},
            "content": {"type": "string", "description": "Contenuto testuale da scrivere nel file."},
            "mode": {"type": "string", "enum": ["overwrite", "append", "replace_lines"], "default": "overwrite"},
            "start_line": {"type": "integer", "default": 1},
            "end_line": {"type": "integer"},
        },
        "required": ["path", "content"],
    }

    def parse_cli_args(self, raw_args: Union[str, list, dict]) -> Dict[str, Any]:
        if isinstance(raw_args, dict):
            return {
                "path": str(raw_args.get("path", "")).strip(),
                "content": str(raw_args.get("content", "")),
                "mode": str(raw_args.get("mode", "overwrite")).strip().lower(),
                "start_line": raw_args.get("start_line", 1),
                "end_line": raw_args.get("end_line"),
            }

        tokens = [str(x) for x in raw_args] if isinstance(raw_args, list) else (
            shlex.split(raw_args) if isinstance(raw_args, str) else [str(raw_args)]
        )
        mode, start_line, end_line = "overwrite", 1, None
        positional: List[str] = []
        i = 0
        while i < len(tokens):
            tok = tokens[i]
            if tok == "--append":
                mode = "append"
                i += 1
            elif tok == "--overwrite":
                mode = "overwrite"
                i += 1
            elif tok == "--replace-lines":
                mode = "replace_lines"
                i += 1
            elif tok in ("--mode", "-m") and i + 1 < len(tokens):
                mode = tokens[i + 1].strip().lower()
                i += 2
            elif tok.startswith("--mode="):
                mode = tok.split("=", 1)[1].strip().lower()
                i += 1
            elif tok == "--start-line" and i + 1 < len(tokens):
                try:
                    start_line = int(tokens[i + 1])
                except ValueError:
                    pass
                i += 2
            elif tok == "--end-line" and i + 1 < len(tokens):
                try:
                    end_line = int(tokens[i + 1])
                except ValueError:
                    pass
                i += 2
            else:
                positional.append(tok)
                i += 1

        path = positional[0].strip().strip('"').strip("'") if positional else ""
        content = " ".join(positional[1:]) if len(positional) > 1 else ""
        res: Dict[str, Any] = {"path": path, "content": content, "mode": mode, "start_line": start_line}
        if end_line is not None:
            res["end_line"] = end_line
        return res

    async def execute(
        self,
        args: Dict[str, Any],
        agent_name: str = "default",
        execution_context: Optional[Any] = None,
    ) -> Union[ToolResult, str]:
        ctx = WorkspaceFileService._resolve_context(args, execution_context)
        try:
            start_line = int(args.get("start_line", 1))
        except (ValueError, TypeError):
            start_line = 1
        raw_end = args.get("end_line")
        try:
            end_line = int(raw_end) if raw_end is not None else None
        except (ValueError, TypeError):
            end_line = None

        return await WorkspaceFileService.write_file(
            path=str(args.get("path", "")).strip(),
            content=args.get("content"),
            mode=str(args.get("mode", "overwrite")).strip().lower(),
            start_line=start_line,
            end_line=end_line,
            agent_name=agent_name,
            allow_escalation=bool(args.get("allow_escalation", False)),
            require_escalation=bool(args.get("require_escalation", False)),
            execution_context=ctx,
        )
