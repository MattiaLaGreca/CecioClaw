"""Thin adapter for Battito (Heartbeat) delegating all logic to BackgroundScheduler."""

from datetime import datetime
from typing import Any, Dict, Union

from core.common.actions import InteractiveAction
from core.dispatcher.base_tool import BaseTool, ToolResult
from core.scheduler import BackgroundScheduler


class BattitoTool(BaseTool):
    """Interfaccia sottile per controllare, attivare o forzare l'heartbeat autonomo."""

    name = "battito"
    aliases = ["hb"]
    user_command = True
    description = "Interroga lo stato, attiva/disattiva o forza l'esecuzione del battito autonomo multi-agente."
    reflex_criteria = "inviare, verificare lo stato, attivare, disattivare o forzare il battito periodico autonomo del bot (heartbeat)"
    parameters = {
        "type": "object",
        "properties": {
            "azione": {
                "type": "string",
                "description": "'status' per lo stato, 'trigger' per forzare un ciclo, 'toggle' per attivare/disattivare.",
                "enum": ["status", "trigger", "toggle"],
                "default": "status",
            }
        },
        "required": [],
    }

    def get_primary_parameter(self) -> str:
        return "azione"

    def parse_cli_args(self, raw: Union[str, list, dict]) -> Dict[str, Any]:
        if isinstance(raw, dict):
            return raw
        text = " ".join(str(x) for x in raw).strip() if isinstance(raw, list) else str(raw).strip()
        if not text:
            return {"azione": "status"}
        head = text.split()[0].lower()
        if head in ("trigger", "run", "forza"):
            return {"azione": "trigger"}
        if head in ("toggle", "attiva", "disattiva"):
            return {"azione": "toggle"}
        return {"azione": "status"}

    async def execute(self, args: Dict[str, Any], agent_name: str = "default") -> ToolResult:
        scheduler = BackgroundScheduler.get_instance()
        if not scheduler:
            return ToolResult(success=False, output="❌ Scheduler non attivo o non disponibile.", error="Scheduler non attivo")

        azione = str((args or {}).get("azione", "status")).lower().strip()

        if azione in ("trigger", "run"):
            res = await scheduler.trigger_heartbeat(manual_force=True)
            agents_res = res.get("agents", {})
            if not agents_res:
                return ToolResult(success=True, output="ℹ️ Battito completato: nessun agente abilitato da eseguire.")
            lines = ["💓 **Battito completato:**"]
            for ag_name, ag_info in agents_res.items():
                st = ag_info.get("status", "UNKNOWN")
                if st == "SILENT_OK":
                    lines.append(f"- **{ag_name}**: 🤫 Nessuna anomalia (`SILENT_OK`)")
                elif st == "NOTIFIED":
                    lines.append(f"- **{ag_name}**: 📢 Notifica inviata")
                else:
                    lines.append(f"- **{ag_name}**: `{st}`")
            return ToolResult(success=True, output="\n".join(lines))

        if azione == "toggle":
            new_state = scheduler.toggle_heartbeat()
            return ToolResult(success=True, output=f"✅ Battito autonomo {'🟢 abilitato' if new_state else '⏸️ disabilitato'}.", data={"enabled": new_state})

        hb_stat = scheduler.get_heartbeat_status()
        is_enabled = hb_stat.get("enabled", False)
        next_hb = hb_stat.get("next_heartbeat", "N/D")
        if next_hb and next_hb != "N/D":
            try:
                next_hb = datetime.fromisoformat(next_hb).strftime("%d/%m %H:%M:%S")
            except Exception:
                pass

        agents_list = hb_stat.get("agents", [])
        lines = [
            "💓 **Stato Battito Autonomo:**",
            f"• Stato: {'🟢 Abilitato' if is_enabled else '⏸️ Disabilitato'}",
            f"• Intervallo: ogni {hb_stat.get('interval_minutes', 30)}m",
            f"• Finestra attiva: {hb_stat.get('active_hours', '08:00-22:00')}",
            f"• Prossimo battito: {next_hb}",
            f"• Agenti configurati ({len(agents_list)}):",
        ]
        for a in agents_list:
            lines.append(f"  {'🟢' if a.get('enabled', True) else '⏸️'} {a.get('agente', 'sconosciuto')}")

        actions = [
            InteractiveAction(id="hb_trigger", label="💓 Forza Battito", command="/battito trigger", callback_data="hb_trigger", row=0).to_dict(),
            InteractiveAction(id="hb_toggle", label="⏸️ Disattiva" if is_enabled else "▶️ Attiva", command="/battito toggle", callback_data="hb_toggle", row=0).to_dict(),
        ]
        return ToolResult(success=True, output="\n".join(lines), data={"status": hb_stat, "actions": actions})
