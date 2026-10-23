"""Delega Tool for CecioClaw.

Native multi-agent delegation tool enabling orchestrators (BradiBot) to dispatch
delimited tasks to specialist bots (TalpaBot, RiccBot) or ephemeral general workers (general_worker).
"""

from __future__ import annotations

import logging
import shlex
from typing import Any, Dict, List, Optional, Union

from core.dispatcher.base_tool import BaseTool, ToolResult
from core.subagents.runner import SubagentRunner

logger = logging.getLogger("cecioclaw.tools.delega")


class DelegaTool(BaseTool):
    """Tool per delegare compiti specifici a subagenti specialisti o worker generici isolati."""

    name = "delega"
    alias = "delega_task"
    description = (
        "Delega l'esecuzione di un compito specifico a un subagente specialista (es. TalpaBot, RiccBot) "
        "o a un worker generico isolato, allegando eventuali file di contesto esistenti."
    )

    parameters: Dict[str, Any] = {
        "type": "object",
        "properties": {
            "agente": {
                "type": "string",
                "description": "Nome dell'agente destinatario ('TalpaBot', 'RiccBot') oppure 'generico' / 'general_worker' per un esecutore usa-e-getta."
            },
            "compito": {
                "type": "string",
                "description": "Descrizione chiara e dettagliata dell'obiettivo assegnato al subagente."
            },
            "file_contesto": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Lista di percorsi di file già esistenti da allegare al subagente come contesto documentale."
            },
            "dettagli": {
                "type": "string",
                "description": "Eventuali istruzioni brevi addizionali (opzionale)."
            }
        },
        "required": ["agente", "compito"]
    }

    def parse_cli_args(self, raw_args: Union[str, list, dict]) -> Dict[str, Any]:
        """Convert raw textual or tokenized CLI arguments into a parameters-compatible dict.
        
        Examples:
          /delega TalpaBot "Cerca informazioni su Qwen"
          /delega general_worker "Formatta dati" --context main_workspace/data/raw.txt
        """
        if isinstance(raw_args, dict):
            agente = str(raw_args.get("agente") or "").strip()
            compito = str(raw_args.get("compito") or "").strip()
            file_contesto = raw_args.get("file_contesto") or []
            if isinstance(file_contesto, str):
                file_contesto = [f.strip() for f in file_contesto.split(",") if f.strip()]
            dettagli = str(raw_args.get("dettagli") or "").strip()
            return {
                "agente": agente,
                "compito": compito,
                "file_contesto": file_contesto,
                "dettagli": dettagli,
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
        tokens = tokens[1:]

        file_contesto: List[str] = []
        dettagli = ""
        compito_tokens: List[str] = []

        i = 0
        while i < len(tokens):
            tok = tokens[i]
            if tok in ("--context", "-c", "--file_contesto"):
                if i + 1 < len(tokens):
                    file_contesto.append(tokens[i + 1])
                    i += 2
                    continue
            elif tok in ("--details", "-d", "--dettagli"):
                if i + 1 < len(tokens):
                    dettagli = tokens[i + 1]
                    i += 2
                    continue
            compito_tokens.append(tok)
            i += 1

        compito = " ".join(compito_tokens).strip()
        return {
            "agente": agente,
            "compito": compito,
            "file_contesto": file_contesto,
            "dettagli": dettagli,
        }

    async def execute(self, args: Dict[str, Any], agent_name: str = "default") -> Union[ToolResult, str]:
        """Execute delegated task by instantiating and running SubagentRunner.

        Args:
            args: Dictionary containing 'agente', 'compito', and optional 'file_contesto', 'dettagli'.
            agent_name: Name of the delegating agent. Defaults to "default".

        Returns:
            ToolResult containing formatted delegation report.
        """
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
            return ToolResult(
                success=False,
                output=output_msg,
                error="Missing required parameters 'agente' or 'compito'"
            )

        runner_kwargs: Dict[str, Any] = {
            "agente": agente,
            "compito": compito,
            "file_contesto": file_contesto,
            "dettagli": dettagli,
            "depth": 1,  # Subagent executes at depth 1 (anti-recursion)
            "parent_agent": agent_name,
        }
        if "_caller_client_id" in args:
            runner_kwargs["parent_client_id"] = str(args["_caller_client_id"])
        runner = SubagentRunner(**runner_kwargs)

        report = await runner.run()
        is_success = not ("**Esito:** Fallito" in report)
        return ToolResult(
            success=is_success,
            output=report,
            error=None if is_success else "Delegated task reported failure"
        )
