"""Timer and Reminder Tool for CecioClaw agents."""

from datetime import datetime
import logging
import re
from typing import Any, Dict, List, Optional, Union

from core.dispatcher.base_tool import BaseTool, ToolResult
from core.scheduler import BackgroundScheduler

logger = logging.getLogger("cecioclaw.tools.timer")


class TimerTool(BaseTool):
    """Tool per la registrazione di promemoria e timer deterministici a zero token."""

    name = "timer"
    aliases: List[str] = ["promemoria", "sveglia"]
    description = (
        "Imposta un promemoria o una sveglia per un orario futuro o dopo un certo lasso di tempo. "
        "Il messaggio verrà recapitato direttamente al canale configurato all'orario indicato."
    )

    parameters: Dict[str, Any] = {
        "type": "object",
        "properties": {
            "quando": {
                "type": "string",
                "description": (
                    "Quando far scattare il promemoria. Supporta durate relative "
                    "(es. 'in 5m', 'in 10s', 'in 2h', 'in 15 minuti') oppure orari assoluti "
                    "(es. '19:00', 'domani 08:30', '2026-09-12 15:30')."
                )
            },
            "messaggio": {
                "type": "string",
                "description": "Testo descrittivo del promemoria da recapitare (es. 'Togliere la pizza dal forno')."
            },
            "canale": {
                "type": "string",
                "description": "Canale di consegna opzionale ('auto', 'telegram', 'cli'). Default: 'auto'.",
                "enum": ["auto", "telegram", "cli"],
                "default": "auto"
            }
        },
        "required": ["quando", "messaggio"]
    }

    def parse_cli_args(self, raw_args: Union[str, list, dict]) -> Dict[str, Any]:
        """Parse raw CLI arguments into structured dictionary."""
        if isinstance(raw_args, dict):
            return raw_args

        if isinstance(raw_args, list):
            text = " ".join(str(x) for x in raw_args).strip()
        else:
            text = str(raw_args).strip()

        if not text:
            return {}

        # 1. "in <duration> <message>"
        in_match = re.match(
            r'^(in\s+(?:(?:\d+\s*(?:d|gg|giorn[oi]|h|ore|ora|m|min|minut[oi]|s|sec|second[oi])\s*)+))\s+(.*)$',
            text,
            flags=re.IGNORECASE,
        )
        if in_match:
            return {
                "quando": in_match.group(1).strip(),
                "messaggio": in_match.group(2).strip(),
                "canale": "auto",
            }

        # 2. "domani [alle] HH:MM <message>" or "HH:MM <message>"
        abs_match = re.match(
            r'^(domani(?:\s+alle)?\s+\d{1,2}[:.]\d{2}(?:[:.]\d{2})?|\d{1,2}[:.]\d{2}(?:[:.]\d{2})?)\s+(.*)$',
            text,
            flags=re.IGNORECASE,
        )
        if abs_match:
            return {
                "quando": abs_match.group(1).strip(),
                "messaggio": abs_match.group(2).strip(),
                "canale": "auto",
            }

        tokens = text.split(None, 1)
        if len(tokens) == 2:
            return {"quando": tokens[0], "messaggio": tokens[1], "canale": "auto"}

        return {"quando": text, "messaggio": "Promemoria", "canale": "auto"}

    async def execute(self, args: Dict[str, Any], agent_name: str = "default") -> Union[ToolResult, str]:
        """Schedule a new deterministic timer via BackgroundScheduler.

        Args:
            args: Dictionary containing 'quando', 'messaggio', and optional 'canale'.
            agent_name: Name of the agent creating the timer. Defaults to "default".

        Returns:
            ToolResult containing confirmation or error message.
        """
        quando = str(args.get("quando", "")).strip()
        messaggio = str(args.get("messaggio", "")).strip()
        canale = str(args.get("canale", "auto")).strip().lower()

        if not quando:
            return ToolResult(
                success=False,
                output="❌ Parametro 'quando' mancante. Specificare quando far scattare il promemoria (es. 'in 10m', '19:00').",
                error="Missing 'quando'"
            )
        if not messaggio:
            return ToolResult(
                success=False,
                output="❌ Parametro 'messaggio' mancante. Specificare il testo del promemoria.",
                error="Missing 'messaggio'"
            )

        scheduler = BackgroundScheduler.get_instance()
        if not scheduler:
            return ToolResult(
                success=False,
                output="❌ Scheduler di sistema non attivo o non disponibile.",
                error="Scheduler unavailable"
            )

        try:
            entry = scheduler.schedule_timer(
                quando=quando,
                messaggio=messaggio,
                agente=agent_name,
                canale=canale,
            )
            due_dt = datetime.fromisoformat(entry.due_at)
            now = datetime.now().astimezone()
            if due_dt.date() == now.date():
                time_fmt = due_dt.strftime("%H:%M:%S")
            else:
                time_fmt = due_dt.strftime("%d/%m/%Y alle %H:%M")

            output_text = (
                f"✅ Promemoria impostato con successo!\n"
                f"• 🆔 ID: {entry.id}\n"
                f"• ⏰ Scadenza: {time_fmt}\n"
                f"• 📝 Messaggio: \"{entry.messaggio}\"\n"
                f"• 📡 Canale: {entry.canale}"
            )
            return ToolResult(success=True, output=output_text, data={"id": entry.id})
        except Exception as e:
            logger.error("Errore durante la registrazione del timer: %s", e)
            return ToolResult(
                success=False,
                output=f"❌ Errore durante l'impostazione del promemoria: {e}",
                error=str(e)
            )
