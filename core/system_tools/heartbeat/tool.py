"""Heartbeat Tool for CecioClaw agents.

Enables agents to query heartbeat status or trigger an immediate
autonomous heartbeat cycle across configured agents.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from typing import Any, Dict, List, Optional, Union

from core.dispatcher.base_tool import BaseTool, ToolResult
from core.scheduler import BackgroundScheduler

logger = logging.getLogger("cecioclaw.tools.heartbeat")


class HeartbeatTool(BaseTool):
    """Tool per interrogare lo stato o forzare l'esecuzione dell'heartbeat autonomo."""

    name = "heartbeat"
    aliases: List[str] = ["hb"]
    description = (
        "Interroga lo stato o forza l'esecuzione manuale del battito cardiaco autonomo "
        "(Heartbeat Multi-Agente)."
    )

    parameters: Dict[str, Any] = {
        "type": "object",
        "properties": {
            "azione": {
                "type": "string",
                "description": "Azione da compiere: 'status' per verificare lo stato o 'trigger' per forzare un ciclo immediato.",
                "enum": ["status", "trigger"],
                "default": "status",
            }
        },
        "required": [],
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
            return {"azione": "status"}

        if text.startswith("{") and text.endswith("}"):
            try:
                return json.loads(text)
            except Exception:
                pass

        first_token = text.split()[0].lower()
        if first_token in ("trigger", "run"):
            return {"azione": "trigger"}
        return {"azione": "status"}

    async def execute(self, args: Dict[str, Any], agent_name: str = "default") -> ToolResult:
        """Execute heartbeat tool action (status or trigger).

        Args:
            args: Dictionary containing 'azione' ('status' or 'trigger').
            agent_name: Name of the invoking agent. Defaults to "default".

        Returns:
            ToolResult containing formatted heartbeat status report or trigger outcome string.
        """
        scheduler = BackgroundScheduler.get_instance()
        if not scheduler:
            return ToolResult(
                success=False,
                output="❌ Scheduler di sistema non attivo o non disponibile.",
                error="Scheduler non attivo"
            )

        if not isinstance(args, dict):
            args = {"azione": "status"}

        azione = str(args.get("azione", "status")).lower().strip()

        if azione in ("trigger", "run"):
            try:
                res = await scheduler.trigger_heartbeat(manual_force=True)
                agents_res = res.get("agents", {})
                if not agents_res:
                    return ToolResult(
                        success=True,
                        output="ℹ️ Battito cardiaco completato: nessun agente abilitato da eseguire."
                    )

                lines = ["💓 **Battito cardiaco completato:**"]
                for ag_name, ag_info in agents_res.items():
                    st = ag_info.get("status", "UNKNOWN")
                    if st == "SILENT_OK":
                        lines.append(f"- **{ag_name}**: 🤫 Nessuna anomalia (`SILENT_OK`)")
                    elif st == "NOTIFIED":
                        lines.append(f"- **{ag_name}**: 📢 Notifica inviata")
                    else:
                        lines.append(f"- **{ag_name}**: `{st}`")
                return ToolResult(success=True, output="\n".join(lines))
            except Exception as e:
                logger.error("Errore esecuzione heartbeat tool trigger: %s", e)
                return ToolResult(
                    success=False,
                    output=f"❌ Errore durante l'avvio del battito cardiaco: {e}",
                    error=str(e)
                )

        # Status action (default)
        hb_stat = scheduler.get_heartbeat_status()
        is_enabled = hb_stat.get("enabled", False)
        state_desc = "🟢 Abilitato" if is_enabled else "⏸️ Disabilitato"
        interval = hb_stat.get("interval_minutes", 30)
        active_hours = hb_stat.get("active_hours", "08:00-22:00")
        next_hb = hb_stat.get("next_heartbeat", "N/D")

        if next_hb and next_hb != "N/D":
            try:
                next_dt = datetime.fromisoformat(next_hb)
                next_hb = next_dt.strftime("%d/%m %H:%M:%S")
            except Exception:
                pass

        agents_list = hb_stat.get("agents", [])
        lines = [
            "💓 **Stato Heartbeat Autonomo:**",
            f"• Stato: {state_desc}",
            f"• Intervallo: ogni {interval}m",
            f"• Finestra attiva: {active_hours}",
            f"• Prossimo battito: {next_hb}",
            f"• Agenti configurati ({len(agents_list)}):",
        ]
        for a in agents_list:
            a_name = a.get("agente", "sconosciuto")
            a_en = "🟢" if a.get("enabled", True) else "⏸️"
            lines.append(f"  {a_en} {a_name}")

        return ToolResult(success=True, output="\n".join(lines))
