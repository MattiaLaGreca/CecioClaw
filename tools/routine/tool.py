"""Routine Tool for CecioClaw agents.

Enables agents to register, update, or schedule unified routines (One-Shot & Periodic)
in main_workspace/routines.yaml.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Optional, Union

from core.dispatcher.base_tool import BaseTool, ToolResult
from core.scheduler import BackgroundScheduler

logger = logging.getLogger("cecioclaw.tools.routine")


class RoutineTool(BaseTool):
    """Tool per configurare e programmare routine periodiche o one-shot nel sistema."""

    name = "routine"
    aliases: List[str] = ["pianifica"]
    description = (
        "Crea, aggiorna o programma una routine pianificata (One-Shot o Periodica/Cron) "
        "nel file di configurazione 'main_workspace/routines.yaml'."
    )

    parameters: Dict[str, Any] = {
        "type": "object",
        "properties": {
            "id": {
                "type": "string",
                "description": "Identificativo breve e univoco della routine (es. 'controllo_bacheca', 'digest_finanza')."
            },
            "nome": {
                "type": "string",
                "description": "Nome descrittivo della routine visualizzato nei report e nelle notifiche."
            },
            "quando": {
                "type": "string",
                "description": (
                    "Espressione cron a 5 campi (es. '0 9 * * *', '*/30 * * * *') "
                    "oppure intervallo temporale (es. 'ogni 1h', 'ogni 30m', 'in 15m')."
                )
            },
            "ripeti": {
                "type": "boolean",
                "description": "true per routine periodica/ricorrente, false per azione one-shot.",
                "default": False
            },
            "tipo": {
                "type": "string",
                "description": "Modalità di esecuzione: 'tool' (deterministico), 'agentico' (prompt agente), o 'ibrido' (tool pre-fetch + sintesi).",
                "enum": ["tool", "agentico", "ibrido"],
                "default": "tool"
            },
            "tool": {
                "type": "string",
                "description": "Nome del tool da eseguire (richiesto se tipo è 'tool' o 'ibrido')."
            },
            "tool_args": {
                "description": "Argomenti da passare al tool (stringa, mappa di parametri o lista)."
            },
            "prompt": {
                "type": "string",
                "description": "Istruzione/prompt per l'agente (richiesto se tipo è 'agentico' o 'ibrido')."
            },
            "agente": {
                "type": "string",
                "description": "Nome dell'agente assegnato all'esecuzione (default: 'BradiBot').",
                "default": "BradiBot"
            },
            "canale": {
                "type": "string",
                "description": "Canale di notifica ('auto', 'telegram', 'cli'). Default: 'auto'.",
                "enum": ["auto", "telegram", "cli"],
                "default": "auto"
            },
            "ask_before_execute": {
                "type": "boolean",
                "description": "Se true, richiede approvazione interattiva su Telegram prima dell'avvio.",
                "default": False
            },
            "misfire_policy": {
                "type": "string",
                "description": "Comportamento per esecuzioni mancate offline ('run_once', 'skip', 'run_all'). Default: 'run_once'.",
                "enum": ["run_once", "skip", "run_all"],
                "default": "run_once"
            },
            "session_policy": {
                "type": "string",
                "description": "Gestione della sessione di lavoro: 'ephemeral' (eliminata al termine) o 'persist'. Default: 'ephemeral'.",
                "enum": ["ephemeral", "persist"],
                "default": "ephemeral"
            },
            "enabled": {
                "type": "boolean",
                "description": "true per attivare immediatamente la routine, false per mantenerla disabilitata.",
                "default": True
            }
        },
        "required": ["id", "nome", "quando"]
    }

    def parse_cli_args(self, raw_args: Union[str, list, dict]) -> Dict[str, Any]:
        """Parse raw CLI arguments into dictionary."""
        if isinstance(raw_args, dict):
            return raw_args

        if isinstance(raw_args, list):
            text = " ".join(str(x) for x in raw_args).strip()
        else:
            text = str(raw_args).strip()

        if not text:
            return {}

        # Try parsing JSON payload if present
        if text.startswith("{") and text.endswith("}"):
            try:
                return json.loads(text)
            except Exception:
                pass

        tokens = text.split(None, 2)
        if len(tokens) >= 3:
            return {
                "id": tokens[0],
                "nome": tokens[1],
                "quando": tokens[2],
            }
        elif len(tokens) == 2:
            return {
                "id": tokens[0],
                "nome": tokens[0],
                "quando": tokens[1],
            }
        elif len(tokens) == 1:
            return {
                "id": tokens[0],
                "nome": tokens[0],
                "quando": "in 1h",
            }
        return {}

    async def execute(self, args: Dict[str, Any], agent_name: str = "default") -> Union[ToolResult, str]:
        """Create or update a scheduled routine via BackgroundScheduler.

        Args:
            args: Dictionary containing routine parameters ('id', 'nome', 'quando', etc.).
            agent_name: Name of the agent owning or executing the routine. Defaults to "default".

        Returns:
            ToolResult containing confirmation or error message.
        """
        scheduler = BackgroundScheduler.get_instance()
        if not scheduler:
            return ToolResult(
                success=False,
                output="❌ Scheduler di sistema non attivo o non disponibile.",
                error="Scheduler unavailable"
            )

        if not isinstance(args, dict):
            return ToolResult(
                success=False,
                output="❌ Argomenti del tool routine non validi (atteso dizionario).",
                error="Invalid arguments"
            )

        routine_id = str(args.get("id", "")).strip()
        nome = str(args.get("nome", "")).strip()
        quando = str(args.get("quando", "")).strip()

        if not routine_id:
            return ToolResult(
                success=False,
                output="❌ Parametro 'id' mancante per la routine.",
                error="Missing routine id"
            )
        if not nome:
            args["nome"] = routine_id
        if not quando:
            return ToolResult(
                success=False,
                output="❌ Parametro 'quando' mancante (es. '0 9 * * *' o 'ogni 1h').",
                error="Missing 'quando'"
            )

        # Apply default agent if omitted
        if "agente" not in args or not args["agente"]:
            args["agente"] = agent_name if agent_name not in ("default", "") else "BradiBot"

        try:
            entry = scheduler.add_or_update_routine(args)
            rec_desc = "ricorrente" if entry.ripeti else "one-shot"
            gate_desc = "✅ Richiesta approvazione Telegram" if entry.ask_before_execute else "Diretta"
            state_desc = "🟢 Abilitata" if entry.enabled else "⏸️ Disabilitata"

            output_text = (
                f"✅ Routine '{entry.nome}' configurata con successo!\n"
                f"• 🆔 ID: {entry.id}\n"
                f"• ⏰ Pianificazione: {entry.quando} ({rec_desc})\n"
                f"• ⏭️ Prossima Esecuzione: {entry.next_run or 'N/D'}\n"
                f"• ⚙️ Tipo: {entry.tipo} (Agente: {entry.agente}, Canale: {entry.canale})\n"
                f"• 🛡️ Gate: {gate_desc}\n"
                f"• 📊 Stato: {state_desc}"
            )
            return ToolResult(success=True, output=output_text, data={"id": entry.id})
        except Exception as e:
            logger.error("Errore configurazione routine: %s", e)
            return ToolResult(
                success=False,
                output=f"❌ Errore durante la configurazione della routine: {e}",
                error=str(e)
            )
