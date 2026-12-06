"""Thin adapter for Automazione (Routines) delegating all logic to BackgroundScheduler."""

from datetime import datetime
from typing import Any, Dict, List, Union

from core.common.actions import InteractiveAction
from core.config import get_store
from core.dispatcher.base_tool import BaseTool, ToolResult
from core.scheduler import BackgroundScheduler


class AutomazioneTool(BaseTool):
    """Interfaccia sottile per gestire, attivare ed eseguire automazioni/routine pianificate."""

    name = "automazione"
    aliases = ["pianifica"]
    user_command = True
    description = "Gestisce automazioni/routine pianificate: list, get, set, add, delete, toggle, run, skip."
    reflex_criteria = "gestire, pianificare, creare, eseguire, attivare o consultare automazioni, routine pianificate, cron job e attività ricorrenti"
    parameters = {
        "type": "object",
        "properties": {
            "action": {"type": "string", "enum": ["set", "add", "list", "get", "delete", "toggle", "run", "skip"], "default": "list"},
            "id": {"type": "string"},
            "routine_id": {"type": "string"},
            "data": {"type": "object"},
            "routine": {"type": "object"},
        },
    }

    def get_primary_parameter(self) -> str:
        return "id"

    def parse_cli_args(self, raw: Union[str, list, dict]) -> Dict[str, Any]:
        if isinstance(raw, dict):
            return raw
        txt = " ".join(str(x) for x in raw).strip() if isinstance(raw, list) else str(raw).strip()
        if not txt:
            return {"action": "list"}
        parts = txt.split(None, 2)
        head = parts[0].lower()
        if head in ("list", "ls"):
            return {"action": "list"}
        if head in ("delete", "rm", "elimina") and len(parts) > 1:
            return {"action": "delete", "routine_id": parts[1]}
        if head == "toggle" and len(parts) > 1:
            return {"action": "toggle", "routine_id": parts[1]}
        if head == "run" and len(parts) > 1:
            return {"action": "run", "routine_id": parts[1]}
        if head == "skip" and len(parts) > 1:
            return {"action": "skip", "routine_id": parts[1]}
        if head == "get" and len(parts) > 1:
            return {"action": "get", "routine_id": parts[1]}
        return {"id": parts[0], "nome": parts[1] if len(parts) > 1 else parts[0], "quando": parts[2] if len(parts) > 2 else "ogni 1h"}

    async def execute(self, args: Dict[str, Any], agent_name: str = "default") -> ToolResult:
        sched = BackgroundScheduler.get_instance()
        if not sched:
            return ToolResult(success=False, output="❌ Scheduler non disponibile.", error="unavailable")

        action = str(args.get("action") or ("delete" if "delete" in args else ("get" if "get" in args else ("list" if not any(k in args for k in ("id", "routine", "data")) else "set")))).lower().strip()
        r_id = str(args.get("routine_id") or args.get("id") or "").strip()

        if action == "list":
            routines = sched.get_routines()
            if not routines:
                return ToolResult(success=True, output="ℹ️ Nessuna automazione configurata in `routines.yaml`.", data={"routines": []})
            lines = ["📅 **AUTOMAZIONI PIANIFICATE:**\n"]
            actions: List[Dict[str, Any]] = []
            for idx, r in enumerate(routines):
                icon = "🟢 Attiva" if r.enabled else "⏸️ Disattivata"
                next_str = "N/D"
                if r.next_run:
                    try:
                        next_str = datetime.fromisoformat(r.next_run).strftime("%d/%m %H:%M:%S")
                    except Exception:
                        next_str = str(r.next_run)
                lines.append(f"- `[{r.id}]` **{r.nome}** ({icon}) — `{r.quando}` | ⏭️ {next_str} | ⚙️ `{r.tipo}` | 👤 `{r.agente}`")
                t_lbl = "⏸️ Disattiva" if r.enabled else "▶️ Attiva"
                actions.append(InteractiveAction(id=f"auto_run_{r.id}", label=f"▶️ Esegui {r.id}", command=f"/automazione run {r.id}", callback_data=f"routine_run_{r.id}", row=idx).to_dict())
                actions.append(InteractiveAction(id=f"auto_tog_{r.id}", label=f"{t_lbl} {r.id}", command=f"/automazione toggle {r.id}", callback_data=f"routine_toggle_{r.id}", row=idx).to_dict())
            return ToolResult(success=True, output="\n".join(lines), data={"routines": [r.to_dict() for r in routines], "actions": actions})

        if action in ("delete", "remove"):
            ok = sched.delete_routine(r_id)
            return ToolResult(success=ok, output=f"{'✅' if ok else '❌'} Automazione `{r_id}` {'eliminata' if ok else 'non trovata'}.")

        if action == "get":
            r = sched.get_routine(r_id)
            return ToolResult(success=bool(r), output=str(r) if r else "❌ Automazione non trovata.", data={"routine": r.to_dict(), "id": r.id} if r else None)

        if action == "toggle":
            try:
                new_state = sched.toggle_routine(r_id)
                return ToolResult(success=True, output=f"✅ Automazione `{r_id}` {'🟢 abilitata' if new_state else '⏸️ disabilitata'}.", data={"id": r_id, "enabled": new_state})
            except Exception as exc:
                return ToolResult(success=False, output=f"❌ {exc}", error=str(exc))

        if action == "run":
            if not sched.get_routine(r_id):
                return ToolResult(success=False, output=f"❌ Automazione `{r_id}` non trovata.", error="not_found")
            try:
                res = await sched.execute_routine(r_id, manual_force=True)
                return ToolResult(success=True, output=f"✅ Automazione `{r_id}` completata:\n\n{res}", data={"id": r_id})
            except Exception as exc:
                return ToolResult(success=False, output=f"❌ Errore esecuzione `{r_id}`: {exc}", error=str(exc))

        if action == "skip":
            ok = sched.skip_routine(r_id)
            return ToolResult(success=ok, output=f"{'🚫' if ok else '❌'} Automazione `{r_id}` {'saltata' if ok else 'non trovata'}.")

        data = dict(args.get("routine") or args.get("data") or args)
        data.pop("action", None)
        if not data.get("agente"):
            s = get_store()
            data["agente"] = agent_name if agent_name and agent_name != "default" else ((s.get_default("global.default_agent", "default") if s else "default") or "default")
        entry = sched.add_or_update_routine(data)
        return ToolResult(success=True, output=f"✅ Automazione '{entry.nome}' configurata! (id: `{entry.id}`)", data={"id": entry.id})
