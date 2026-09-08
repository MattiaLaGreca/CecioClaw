"""
Finance Tracker tool for CecioClaw dispatcher.
Wraps FinanceTracker as a tool that can be called by agents.
"""

from typing import List, Dict, Any, Union, Optional
from logging import getLogger
import shlex
import sys
from pathlib import Path
import inspect

# Add the finance_tracker directory to path for internal imports
_tracker_dir = Path(__file__).parent
if str(_tracker_dir) not in sys.path:
    sys.path.insert(0, str(_tracker_dir))

from finance_tracker import FinanceTracker
from core.dispatcher.base_tool import BaseTool

logger = getLogger("cecioclaw.tools.finance_tracker")


class FinanceTrackerTool(BaseTool):
    """
    Strumento per la gestione di finanze e investimenti.

    AZIONI SUPPORTATE E PARAMETRI JSON:
    
    Storico:
      - balance: Dashboard rapida.
      - report: Analisi completa del portafoglio.
      - last: Mostra le ultime transazioni. Parametri opzionali: 'limit', 'type'.
    
    Transazioni:
      - add: Aggiunge una transazione. Parametri obbligatori: 'date', 'type', 'category', 'amount'. Parametro opzionale: 'description'.
      - edit: Modifica una transazione per ID. Parametro obbligatorio: 'id'. Parametri opzionali: 'date', 'category', 'amount', 'description'.
      - confirm: Converte un movimento 'expected' in effettivo. Parametro obbligatorio: 'id'. Parametri opzionali: 'date', 'amount', 'description'.
      - remove: Elimina una transazione per ID. Parametro obbligatorio: 'id'.
      
    Categorie & Portafoglio:
      - categories: Elenca le categorie.
      - add-category: Crea una nuova categoria. Parametri obbligatori: 'type' ('income', 'expense', o 'invested'), 'category'.
      - update-portfolio: Aggiorna il market value di una piattaforma. Parametri obbligatori: 'platform', 'value'. Parametro opzionale: 'description'.
      
    REGOLE IMPORTANTI:
    - L'importo (amount) deve SEMPRE essere un numero positivo.
    - Specifica SEMPRE tutti i parametri obbligatori per l'azione scelta.

    ARCHITETTURA DEI DATI E FORMATI:
    - transactions.csv: L'unica fonte di verità. Colonne: [id, data, tipo, categoria, importo, descrizione].
      * id: Intero incrementale generato automaticamente.
      * data: YYYY-MM-DD.
      * tipo: 'income', 'expense', 'expected' o 'invested'.
      * importo: Decimale o intero (sempre memorizzato e fornito come valore assoluto/positivo).
      * descrizione: Stringa (opzionale).
    - state.json: Memorizza dati esterni. Schema:
      * offset.base: Cassa iniziale prima del tracciamento.
      * offset.moneyfarm: Capitale investito inizialmente prima del tracciamento.
      * resoconti.saldo_<piattaforma>_attuale: Array di {date, value} per i valori di mercato (usato per il P&L).
    - categories.json: Dizionario con chiavi 'income', 'expense', 'invested', contenenti array di stringhe di categorie valide.
    """
    
    name = "finance_tracker"
    description = "Strumento per la gestione di finanze e investimenti personali."
    parameters = {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["balance", "report", "last", "add", "edit", "remove", "confirm", "categories", "add-category", "update-portfolio", "help"],
                "description": "L'azione da eseguire."
            },
            "id": {"type": "integer", "description": "ID univoco incrementale della transazione"},
            "date": {"type": "string", "description": "Data transazione nel formato YYYY-MM-DD"},
            "type": {"type": "string", "enum": ["income", "expense", "invested", "expected"], "description": "Tipo (income, expense, expected, invested)"},
            "category": {"type": "string", "description": "Categoria della transazione"},
            "amount": {"type": "number", "description": "Importo in modulo (mai mettere +/-)"},
            "description": {"type": "string", "description": "Descrizione della transazione"},
            "limit": {"type": "integer", "description": "Numero di transazioni da mostrare (per last)"},
            "platform": {"type": "string", "description": "Nome piattaforma di investimento (es. bitpanda, moneyfarm)"},
            "value": {"type": "number", "description": "Valore di mercato della piattaforma (per update-portfolio)"}
        },
        "required": ["action"]
    }
    
    def __init__(self):
        """Initialize Finance Tracker tool."""
        super().__init__()
        self.tracker = FinanceTracker()
        logger.debug("FinanceTrackerTool initialized")
    
    def parse_cli_args(self, raw_args: Union[str, list, dict]) -> Dict[str, Any]:
        """Convert positional CLI commands into structured JSON dictionary matching parameters."""
        if isinstance(raw_args, dict):
            return raw_args

        if isinstance(raw_args, list):
            tokens = [str(x) for x in raw_args]
        elif isinstance(raw_args, str):
            try:
                tokens = shlex.split(raw_args) if raw_args.strip() else []
            except ValueError:
                tokens = raw_args.strip().split()
        else:
            tokens = str(raw_args).strip().split()

        if not tokens:
            return {"action": "help"}

        action_token = tokens[0].lower().replace("-", "_")

        if action_token in ("balance", "report", "categories", "help"):
            return {"action": action_token}

        if action_token == "add":
            d: Dict[str, Any] = {"action": "add"}
            if len(tokens) > 1:
                d["date"] = tokens[1]
            if len(tokens) > 2:
                d["type"] = tokens[2]
            if len(tokens) > 3:
                d["category"] = tokens[3]
            if len(tokens) > 4:
                try:
                    d["amount"] = float(tokens[4])
                except ValueError:
                    d["amount"] = tokens[4]
            if len(tokens) > 5:
                d["description"] = " ".join(tokens[5:])
            return d

        if action_token == "edit":
            d = {"action": "edit"}
            if len(tokens) > 1:
                try:
                    d["id"] = int(tokens[1])
                except ValueError:
                    d["id"] = tokens[1]
            if len(tokens) > 2 and tokens[2] != "-":
                d["date"] = tokens[2]
            if len(tokens) > 3 and tokens[3] != "-":
                d["category"] = tokens[3]
            if len(tokens) > 4 and tokens[4] != "-":
                try:
                    d["amount"] = float(tokens[4])
                except ValueError:
                    d["amount"] = tokens[4]
            if len(tokens) > 5:
                d["description"] = " ".join(tokens[5:])
            return d

        if action_token == "confirm":
            d = {"action": "confirm"}
            if len(tokens) > 1:
                try:
                    d["id"] = int(tokens[1])
                except ValueError:
                    d["id"] = tokens[1]
            if len(tokens) > 2 and tokens[2] != "-":
                d["date"] = tokens[2]
            if len(tokens) > 3 and tokens[3] != "-":
                try:
                    d["amount"] = float(tokens[3])
                except ValueError:
                    d["amount"] = tokens[3]
            if len(tokens) > 4:
                d["description"] = " ".join(tokens[4:])
            return d

        if action_token == "remove":
            d = {"action": "remove"}
            if len(tokens) > 1:
                try:
                    d["id"] = int(tokens[1])
                except ValueError:
                    d["id"] = tokens[1]
            return d

        if action_token == "last":
            d = {"action": "last"}
            if len(tokens) > 1:
                try:
                    d["limit"] = int(tokens[1])
                except ValueError:
                    d["limit"] = tokens[1]
            if len(tokens) > 2:
                d["type"] = tokens[2]
            return d

        if action_token in ("add_category", "addcategory"):
            d = {"action": "add-category"}
            if len(tokens) > 1:
                d["type"] = tokens[1]
            if len(tokens) > 2:
                d["category"] = tokens[2]
            return d

        if action_token in ("update_portfolio", "updateportfolio"):
            d = {"action": "update-portfolio"}
            if len(tokens) > 1:
                d["platform"] = tokens[1]
            if len(tokens) > 2:
                try:
                    d["value"] = float(tokens[2])
                except ValueError:
                    d["value"] = tokens[2]
            if len(tokens) > 3:
                d["description"] = " ".join(tokens[3:])
            return d

        # Custom or unknown command (e.g. 'main')
        return {"action": tokens[0], "args": tokens[1:]}

    async def execute(self, args: Dict[str, Any], agent_name: str) -> str:
        """Execute a finance tracker command received as structured JSON dictionary."""
        if not isinstance(args, dict):
            args = self.parse_cli_args(args)
            
        if not args:
            if hasattr(self.tracker, "cmd_help"):
                res = self.tracker.cmd_help([])
                return await res if inspect.isawaitable(res) else res
            return "Nessuna azione specificata."

        action = str(args.get("action", "")).lower().replace('-', '_')
        if not action or action == "help":
            if hasattr(self.tracker, "cmd_help"):
                res = self.tracker.cmd_help([])
                return await res if inspect.isawaitable(res) else res
            return "Nessuna azione specificata."

        command_args: List[str] = []
        
        # --- Adapter Logic ---
        # Map structured dictionary fields to positional arguments expected by FinanceTracker
        try:
            if action in ("balance", "report", "categories"):
                command_args = []
                
            elif action == "add":
                if "date" not in args or "type" not in args or "category" not in args or "amount" not in args:
                    return "Error: action 'add' richiede 'date', 'type', 'category' e 'amount'."
                command_args = [
                    str(args["date"]),
                    str(args["type"]),
                    str(args["category"]),
                    str(args["amount"])
                ]
                if "description" in args:
                    command_args.append(str(args["description"]))
                    
            elif action == "edit":
                if "id" not in args:
                    return "Error: action 'edit' richiede 'id'."
                command_args = [
                    str(args["id"]),
                    str(args.get("date", "-")),
                    str(args.get("category", "-")),
                    str(args.get("amount", "-"))
                ]
                if "description" in args:
                    command_args.append(str(args["description"]))
                    
            elif action == "confirm":
                if "id" not in args:
                    return "Error: action 'confirm' richiede 'id'."
                command_args = [
                    str(args["id"]),
                    str(args.get("date", "-")),
                    str(args.get("amount", "-"))
                ]
                if "description" in args:
                    command_args.append(str(args["description"]))
                    
            elif action == "remove":
                if "id" not in args:
                    return "Error: action 'remove' richiede 'id'."
                command_args = [str(args["id"])]
                
            elif action == "last":
                command_args = [str(args.get("limit", 10))]
                if "type" in args:
                    command_args.append(str(args["type"]))
                    
            elif action == "add_category":
                if "type" not in args or "category" not in args:
                    return "Error: action 'add-category' richiede 'type' e 'category'."
                command_args = [str(args["type"]), str(args["category"])]
                
            elif action == "update_portfolio":
                if "platform" not in args or "value" not in args:
                    return "Error: action 'update-portfolio' richiede 'platform' e 'value'."
                command_args = [str(args["platform"]), str(args["value"])]
                if "description" in args:
                    command_args.append(str(args["description"]))
            else:
                command_args = [str(x) for x in args.get("args", [])]
                
        except Exception as e:
            return f"Error adapting arguments: {e}"
        
        # Dispatch to internal tracker method
        method_name = f'cmd_{action}'
        method = getattr(self.tracker, method_name, None)
        
        if not method:
            return f"Error: Azione '{action}' non trovata nel tracker interno."
        
        try:
            result = method(command_args)
            if inspect.isawaitable(result):
                result = await result
            return result
        except Exception as e:
            raise RuntimeError(f"Errore in '{action}': {str(e)}")
