"""Thin adapter for CercaMemoria delegating search logic to core.memory."""

import shlex
from typing import Any, Dict, List, Union

from core.dispatcher.base_tool import BaseTool, ToolResult
from core.memory.memory_search import search_agent_memory


class CercaMemoriaTool(BaseTool):
    """Interfaccia sottile per la ricerca storica nella memoria e nelle sessioni dell'agente."""

    name = "cerca_memoria"
    alias = "recall"
    aliases = ["recall", "memory_search"]
    user_command = True
    description = (
        "Cerca informazioni, fatti, eventi passati, decisioni e comandi nell'archivio storico "
        "delle sessioni (*.summary.md, *.jsonl) e in memory.md dell'agente."
    )
    reflex_criteria = (
        "cercare nella memoria a lungo termine o conversazioni passate ricordi, fatti o eventi "
        "discussi in precedenza con l'utente (non per consultare transazioni contabili o finanze)"
    )
    parameters: Dict[str, Any] = {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "Termini o parole chiave da cercare nello storico delle sessioni."},
            "limit": {"type": "integer", "description": "Numero massimo di riscontri da restituire (default: 3, max: 10).", "default": 3},
        },
        "required": ["query"],
    }

    def parse_cli_args(self, raw_args: Union[str, list, dict]) -> Dict[str, Any]:
        if isinstance(raw_args, dict):
            try:
                limit = int(raw_args.get("limit", 3))
            except (ValueError, TypeError):
                limit = 3
            return {"query": str(raw_args.get("query", "")).strip(), "limit": limit}

        if isinstance(raw_args, list):
            tokens = [str(x) for x in raw_args]
        elif isinstance(raw_args, str):
            try:
                tokens = shlex.split(raw_args)
            except ValueError:
                tokens = raw_args.split()
        else:
            tokens = [str(raw_args)]

        limit = 3
        positional: List[str] = []
        i = 0
        while i < len(tokens):
            tok = tokens[i]
            if tok in ("--limit", "-l", "-n") and i + 1 < len(tokens):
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

        query_str = " ".join(positional).strip().strip('"').strip("'")
        return {"query": query_str, "limit": limit}

    async def execute(self, args: Dict[str, Any], agent_name: str = "default") -> Union[ToolResult, str]:
        return await search_agent_memory(
            query=str(args.get("query", "")).strip(),
            agent_name=agent_name,
            limit=args.get("limit", 3),
        )
