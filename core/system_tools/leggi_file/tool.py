"""Thin adapter for LeggiFile delegating sandboxed file reading to WorkspaceFileService."""

from __future__ import annotations

import shlex
from typing import Any, Dict, List, Optional, Union

from core.dispatcher.base_tool import BaseTool, ToolResult
from core.filesystem import WorkspaceFileService


class LeggiFileTool(BaseTool):
    """Interfaccia sottile per la lettura protetta e paginata di file di testo."""

    name = "leggi_file"
    user_command = True
    description = (
        "Legge il contenuto testuale di un file all'interno della sandbox consentita per l'agente. "
        "Supporta la paginazione delle righe (offset e limit) con numerazione progressiva (L<N>: ...)."
    )
    reflex_criteria = "leggere o consultare file di testo o documenti salvati sul disco"

    parameters: Dict[str, Any] = {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "Percorso del file da leggere (es. 'notes.md', 'main_workspace/data/report.txt')."},
            "offset": {"type": "integer", "description": "Numero della prima riga da leggere (1-based, default: 1).", "default": 1},
            "limit": {"type": "integer", "description": "Numero massimo di righe da leggere (default: 200, max: 1000).", "default": 200},
        },
        "required": ["path"],
    }

    def parse_cli_args(self, raw_args: Union[str, list, dict]) -> Dict[str, Any]:
        if isinstance(raw_args, dict):
            try:
                offset = int(raw_args.get("offset", 1))
            except (ValueError, TypeError):
                offset = 1
            try:
                limit = int(raw_args.get("limit", 200))
            except (ValueError, TypeError):
                limit = 200
            return {"path": str(raw_args.get("path", "")).strip(), "offset": offset, "limit": limit}

        tokens = [str(x) for x in raw_args] if isinstance(raw_args, list) else (
            shlex.split(raw_args) if isinstance(raw_args, str) else [str(raw_args)]
        )
        offset, limit = 1, 200
        positional: List[str] = []
        i = 0
        while i < len(tokens):
            tok = tokens[i]
            if tok in ("--offset", "-o") and i + 1 < len(tokens):
                try:
                    offset = int(tokens[i + 1])
                    i += 2
                    continue
                except ValueError:
                    pass
            elif tok.startswith("--offset="):
                try:
                    offset = int(tok.split("=", 1)[1])
                    i += 1
                    continue
                except ValueError:
                    pass
            elif tok in ("--limit", "-l", "-n") and i + 1 < len(tokens):
                try:
                    limit = int(tokens[i + 1])
                    i += 2
                    continue
                except ValueError:
                    pass
            elif tok.startswith("--limit="):
                try:
                    limit = int(tok.split("=", 1)[1])
                    i += 1
                    continue
                except ValueError:
                    pass
            positional.append(tok)
            i += 1

        path_str = " ".join(positional).strip().strip('"').strip("'")
        return {"path": path_str, "offset": offset, "limit": limit}

    async def execute(
        self,
        args: Dict[str, Any],
        agent_name: str = "default",
        execution_context: Optional[Any] = None,
    ) -> Union[ToolResult, str]:
        ctx = WorkspaceFileService._resolve_context(args, execution_context)
        try:
            offset = int(args.get("offset", 1))
        except (ValueError, TypeError):
            offset = 1
        try:
            limit = int(args.get("limit", 200))
        except (ValueError, TypeError):
            limit = 200

        return await WorkspaceFileService.read_file(
            path=str(args.get("path", "")).strip(),
            agent_name=agent_name,
            offset=offset,
            limit=limit,
            allow_escalation=bool(args.get("allow_escalation", False)),
            require_escalation=bool(args.get("require_escalation", False)),
            execution_context=ctx,
        )
