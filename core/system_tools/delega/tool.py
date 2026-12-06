"""Delega Tool for CecioClaw — thin interface over SubagentRunner."""

from __future__ import annotations

import shlex
from typing import Any, Dict, List, Optional, Union

from core.dispatcher.base_tool import BaseTool, ToolResult
from core.subagents.runner import SubagentRunner


class DelegaTool(BaseTool):
    """Tool per delegare compiti specifici a subagenti specialisti o worker generici isolati."""

    name = "delega"
    alias = "delega_task"
    user_command = True
    allow_in_subagents = False
    description = (
        "Delega l'esecuzione di un compito specifico a un subagente specialista "
        "o a un worker generico isolato, allegando eventuali file di contesto esistenti."
    )
    reflex_criteria = "delegare o assegnare un compito specifico a un subagente o worker specializzato (specialist_agent, generic_worker)"

    parameters: Dict[str, Any] = {
        "type": "object",
        "properties": {
            "agente": {
                "type": "string",
                "description": "Nome dell'agente destinatario oppure 'generico' / 'general_worker' per un esecutore usa-e-getta.",
            },
            "compito": {"type": "string", "description": "Descrizione chiara e dettagliata dell'obiettivo assegnato al subagente."},
            "file_contesto": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Lista di percorsi di file già esistenti da allegare al subagente come contesto documentale.",
            },
            "dettagli": {"type": "string", "description": "Eventuali istruzioni brevi addizionali (opzionale)."},
        },
        "required": ["agente", "compito"],
    }

    def parse_cli_args(self, raw_args: Union[str, list, dict]) -> Dict[str, Any]:
        if isinstance(raw_args, dict):
            file_contesto = raw_args.get("file_contesto") or []
            if isinstance(file_contesto, str):
                file_contesto = [f.strip() for f in file_contesto.split(",") if f.strip()]
            return {
                "agente": str(raw_args.get("agente") or "").strip(),
                "compito": str(raw_args.get("compito") or "").strip(),
                "file_contesto": file_contesto,
                "dettagli": str(raw_args.get("dettagli") or "").strip(),
            }

        if isinstance(raw_args, list):
            tokens = [str(x) for x in raw_args]
        elif isinstance(raw_args, str):
            try:
                tokens = shlex.split(raw_args)
            except ValueError:
                tokens = raw_args.split()
        else:
            tokens = [str(raw_args)]

        if not tokens:
            return {}

        agente = tokens[0].strip()
        file_contesto: List[str] = []
        dettagli = ""
        compito_tokens: List[str] = []
        i = 1
        while i < len(tokens):
            tok = tokens[i]
            if tok in ("--context", "-c", "--file_contesto") and i + 1 < len(tokens):
                file_contesto.append(tokens[i + 1])
                i += 2
                continue
            if tok in ("--details", "-d", "--dettagli") and i + 1 < len(tokens):
                dettagli = tokens[i + 1]
                i += 2
                continue
            compito_tokens.append(tok)
            i += 1

        return {
            "agente": agente,
            "compito": " ".join(compito_tokens).strip(),
            "file_contesto": file_contesto,
            "dettagli": dettagli,
        }

    async def execute(
        self,
        args: Dict[str, Any],
        agent_name: str = "default",
        execution_context: Optional[Any] = None,
    ) -> Union[ToolResult, str]:
        agente = str(args.get("agente") or "").strip()
        compito = str(args.get("compito") or "").strip()
        file_contesto = args.get("file_contesto") or []
        if isinstance(file_contesto, str):
            file_contesto = [f.strip() for f in file_contesto.split(",") if f.strip()]
        dettagli = str(args.get("dettagli") or "").strip()

        if not agente or not compito:
            output_msg = (
                "**Esito:** Fallito\n"
                "**Sintesi Esecutiva:** Errore nei parametri di delega: 'agente' e 'compito' sono obbligatori.\n"
                "**Dati / Dettagli Chiave:** Parametri ricevuti: " + str(args) + "\n"
                "**File Generati / Modificati:** Nessuno."
            )
            return ToolResult(success=False, output=output_msg, error="Missing required parameters 'agente' or 'compito'")

        runner_kwargs: Dict[str, Any] = {
            "agente": agente,
            "compito": compito,
            "file_contesto": file_contesto,
            "dettagli": dettagli,
            "depth": 1,
            "parent_agent": agent_name,
        }
        ctx_client_id = getattr(execution_context, "client_id", None) if execution_context else None
        if ctx_client_id:
            runner_kwargs["parent_client_id"] = str(ctx_client_id)
        elif "_caller_client_id" in args:
            runner_kwargs["parent_client_id"] = str(args["_caller_client_id"])

        report = await SubagentRunner(**runner_kwargs).run()
        is_success = "**Esito:** Fallito" not in report
        return ToolResult(success=is_success, output=report, error=None if is_success else "Delegated task reported failure")
