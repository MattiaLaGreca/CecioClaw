# ToolDispatcher - Funzionamento Dettagliato

## Panoramica

Il `ToolDispatcher` è il cuore del sistema di gestione tool. È responsabile di:
1. Caricare dinamicamente i tool dai moduli
2. Mantenere il registry dei tool disponibili
3. Validare richieste di esecuzione
4. Eseguire i tool e catturare risultati/errori
5. Gestire alias di comando

## Inizializzazione

### Creazione e Configurazione

```python
from tools import ToolDispatcher
from core.engine import CecioEngine

engine = CecioEngine()
dispatcher = ToolDispatcher(engine)

# Carica tool disponibili
await dispatcher.load_tools()
```

### Cosa Succede in `__init__`

```python
def __init__(self, engine):
    self.engine = engine                          # Riferimento engine
    self.tools_registry: Dict[str, ToolConfig] = {} # Registry vuoto
    self.command_aliases: Dict[str, str] = {}    # Alias vuoti
    logger.info("Tool dispatcher initialized")
```

**Output iniziale**: Logger info, nessun tool caricato ancora.

## Caricamento Tool (load_tools)

### Flusso di Caricamento

```python
async def load_tools(self) -> None:
    """Load and register tools from dedicated tool modules."""
```

**Step 1: Definizione Tool Configuration**

```python
tool_configs = [
    ("web_search", "WebSearchTool", "web_search", True, 
     "Search the web for information"),
    ("summarize_session", "SummarizeSessionTool", "_summarize_session", False, 
     "Summarize current session context"),
]
```

Formato: `(module_name, class_name, tool_name, gate_pause, description)`

**Step 2: Iterazione e Caricamento Dinamico**

```python
for module_name, class_name, tool_name, gate_pause, description in tool_configs:
    try:
        # 1. Import dinamico
        module = import_module(f"tools.{module_name}")
        # Equivalente a: from tools.web_search import ...
        
        # 2. Ottenimento classe dal modulo
        tool_class = getattr(module, class_name)
        # Ottiene: class WebSearchTool
        
        # 3. Istanziamento
        tool_instance = tool_class()
        # Crea: tool_instance = WebSearchTool()
        
        # 4. Creazione wrapper asincrono
        async def tool_wrapper(args, agent, instance=tool_instance):
            return await instance.execute(args, agent)
        # Cattura l'istanza nel default argument per binding
        
        # 5. Registrazione nel dispatcher
        await self.register_tool(
            name=tool_name,
            func=tool_wrapper,
            gate_pause=gate_pause,
            description=description
        )
        logger.info(f"Loaded tool: {tool_name}")
        
    except (ImportError, AttributeError) as e:
        logger.warning(f"Could not load tool {tool_name}: {e}")
        continue  # Continua con i tool successivi
```

**Step 3: Registrazione Alias**

```python
self.command_aliases = {
    "search": "web_search",
    "summarize": "_summarize_session",
}
```

Consente comandi abbreviati: `/search` → esecuzione di `web_search`

**Step 4: Log Finale**

```python
logger.info(f"Loaded {len(self.tools_registry)} tools")
```

### Gestione Errori di Caricamento

Se un tool fallisce il caricamento:
- ✓ Viene loggato un WARNING
- ✓ Il caricamento continua per i tool successivi
- ✓ L'applicazione non si ferma
- ✗ Il tool non è disponibile per l'esecuzione

## Registrazione Tool (register_tool)

### Firma Metodo

```python
async def register_tool(
    self,
    name: str,
    func: Callable,
    gate_pause: bool = False,
    description: str = "",
    parameters: Optional[Dict[str, Any]] = None
) -> None:
```

### Validazioni

**1. Validazione Nome**
```python
if not name or not isinstance(name, str):
    raise ValidationError("Tool name must be non-empty string")
```
- Nome deve essere stringa non vuota
- Solleva: `ValidationError`

**2. Validazione Funzione**
```python
if not asyncio.iscoroutinefunction(func):
    raise ValidationError(f"Tool '{name}' function must be async")
```
- Funzione deve essere `async`
- Solleva: `ValidationError`

### Creazione ToolConfig

```python
config = ToolConfig(
    name=name,
    func=func,
    gate_pause=gate_pause,
    description=description,
    parameters=parameters
)
```

### Memorizzazione nel Registry

```python
self.tools_registry[name] = config
logger.debug(f"Registered tool: {name}")
```

Esempio di registry dopo caricamento:
```python
{
    "web_search": ToolConfig(...),
    "_summarize_session": ToolConfig(...),
}
```

## Esecuzione Tool da Tool Call

### Firma Metodo

```python
async def execute_tool(self, tool_call: Dict[str, Any], agent_name: str) -> str:
```

**Input**: 
- `tool_call`: Dizionario con `name` e `arguments`
- `agent_name`: Nome dell'agente che esegue

**Output**:
- Stringa con il risultato dell'esecuzione

### Flusso di Esecuzione

**Step 1: Validazione Struttura**
```python
if not isinstance(tool_call, dict) or "name" not in tool_call:
    raise ValidationError("Invalid tool_call format: must have 'name' key")
```

**Step 2: Estrazione Dati**
```python
name = tool_call["name"]
args = tool_call.get("arguments", {})
```

**Step 3: Lookup nel Registry**
```python
if name not in self.tools_registry:
    raise ToolExecutionError(f"Tool '{name}' not registered")

tool_config = self.tools_registry[name]
```

**Step 4: Normalizzazione Argomenti**
```python
args_list = args if isinstance(args, list) else [str(args)] if args else []
```

Converte:
- Lista → mantiene come è
- Oggetto → converte a stringa e wrappa in lista
- Niente → lista vuota

**Step 5: Esecuzione**
```python
result = await tool_config.func(args_list, agent_name)
```

Chiama la funzione asincrona memorizzata in ToolConfig.

**Step 6: Logging e Ritorno**
```python
logger.info(f"Tool executed: {name} by {agent_name}")
return str(result)
```

### Gestione Errori

```python
try:
    # Esecuzione...
except (ValidationError, ToolExecutionError):
    raise  # Re-raise eccezioni specifiche
except Exception as e:
    error_msg = f"Tool execution failed: {e}"
    logger.error(error_msg)
    raise ToolExecutionError(error_msg)
```

**Strategie**:
- Eccezioni note vengono re-lanciate
- Eccezioni sconosciute vengono wrappate in ToolExecutionError
- Tutto è loggato

## Esecuzione Tool Diretto

### Firma Metodo

```python
async def execute_direct(self, raw_text: str, agent_name: str) -> str:
```

**Input**: 
- `raw_text`: Comando come "/search query"
- `agent_name`: Nome dell'agente

**Output**:
- Stringa con risultato o messaggio di errore

### Flusso di Esecuzione

**Step 1: Validazione Comando**
```python
if not raw_text.startswith("/"):
    raise ValidationError("Direct execution requires command starting with /")
```

**Step 2: Parsing**
```python
parts = raw_text.split(None, 1)
cmd = parts[0][1:]          # Rimuovi "/" iniziale: "/search" → "search"
args = parts[1] if len(parts) > 1 else ""  # Rest della stringa
```

Esempio:
- Input: `/search my query`
- cmd: `search`
- args: `my query`

**Step 3: Risoluzione Alias**
```python
actual_cmd = self.command_aliases.get(cmd, cmd)
```

Esempio:
- `search` → `web_search` (se alias esiste)
- `custom_cmd` → `custom_cmd` (se non è alias)

**Step 4: Lookup Registry**
```python
if actual_cmd not in self.tools_registry:
    available = ", ".join(self.tools_registry.keys())
    return f"⚠️ Tool '{cmd}' not found. Available: {available}"

tool_config = self.tools_registry[actual_cmd]
```

Se tool non trovato, ritorna messaggio (non solleva eccezione).

**Step 5: Esecuzione**
```python
result = await tool_config.func([args] if args else [], agent_name)
```

Nota: Argomenti sempre passati come lista (anche se vuota).

**Step 6: Logging e Ritorno**
```python
logger.info(f"Tool executed: {actual_cmd} by {agent_name}")
return str(result)
```

### Gestione Errori

```python
try:
    # Parsing, lookup, esecuzione...
except ValidationError:
    raise  # Re-raise
except Exception as e:
    error_msg = f"Error executing '{cmd}': {e}"
    logger.error(error_msg)
    raise ToolExecutionError(error_msg)
```

## Schema Tool (OpenAI Compatible)

### Firma Metodo

```python
def get_tools_schema(self) -> List[Dict[str, Any]]:
```

### Funzionamento

```python
tools = []
for config in self.tools_registry.values():
    tool_def = {
        "type": "function",
        "function": {
            "name": config.name,
            "description": config.description,
            "parameters": config.parameters or {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": []
            }
        }
    }
    tools.append(tool_def)
return tools
```

### Output Esempio

```json
[
  {
    "type": "function",
    "function": {
      "name": "web_search",
      "description": "Search the web for information",
      "parameters": {
        "type": "object",
        "properties": {"query": {"type": "string"}},
        "required": []
      }
    }
  },
  {
    "type": "function",
    "function": {
      "name": "_summarize_session",
      "description": "Summarize current session context",
      "parameters": {
        "type": "object",
        "properties": {"query": {"type": "string"}},
        "required": []
      }
    }
  }
]
```

**Utilizzo**: Fornito al modello AI in modo che sappia quali tool sono disponibili.

## Parsing Flag

### Metodo

```python
@staticmethod
def parse_no_ctx_flag(raw: str) -> bool:
    """Check if command has --no-ctx or -n flag."""
    return "--no-ctx" in raw or "-n" in raw.split()
```

### Utilizzo

Consente comandi come:
```
/search my query --no-ctx
/search my query -n
```

Per indicare che il tool non dovrebbe usare il contesto della sessione.

## Stati e Transizioni

### Registry States

```
EMPTY
  ↓
  load_tools()
  ↓
LOADING
  ├─→ ERROR (ImportError) → PARTIAL (alcuni tool caricati)
  └─→ SUCCESS (tutti caricati) → READY
  
READY
  ├─→ register_tool() → READY (aggiorna registry)
  └─→ execute_tool() → EXECUTING → READY
```

### Tool States Logistici

```
DEFINED (classe creata)
  ↓
  load_tools()
  ↓
INSTANTIATED (tool_instance = Class())
  ↓
  register_tool()
  ↓
REGISTERED (in tools_registry)
  ↓
  execute_direct() o execute_tool()
  ↓
EXECUTING
  ├─→ SUCCESS → EXECUTED
  ├─→ VALIDATION_ERROR → FAILED
  └─→ EXECUTION_ERROR → FAILED
```

## Logging Dettagliato

### Logger Nome
```python
logger = getLogger("cecioclaw.tools")
```

### Messaggi Loggati

| Evento | Livello | Messaggio |
|--------|---------|----------|
| Dispatcher init | INFO | Tool dispatcher initialized |
| Tool caricato | INFO | Loaded tool: {name} |
| Tool non caricabile | WARNING | Could not load tool {name}: {e} |
| Load completo | INFO | Loaded {n} tools |
| Tool registrato | DEBUG | Registered tool: {name} |
| Tool eseguito | INFO | Tool executed: {name} by {agent} |
| Errore di esecuzione | ERROR | Tool execution failed: {e} |
| Load fallito | ERROR | Failed to load tools: {e} |

## Debugging e Troubleshooting

### Verificare Tools Caricati

```python
print(dispatcher.tools_registry.keys())
# Output: dict_keys(['web_search', '_summarize_session'])
```

### Verificare Alias

```python
print(dispatcher.command_aliases)
# Output: {'search': 'web_search', 'summarize': '_summarize_session'}
```

### Ottenere Schema Tool

```python
schema = dispatcher.get_tools_schema()
import json
print(json.dumps(schema, indent=2))
```

### Testare Esecuzione Diretta

```python
result = await dispatcher.execute_direct("/search test", "BradiBot")
print(result)
```

### Testare Tool Call

```python
tool_call = {
    "name": "web_search",
    "arguments": ["test query"]
}
result = await dispatcher.execute_tool(tool_call, "BradiBot")
print(result)
```

## Performance Considerations

### Memory Usage
- Registry: O(n) dove n = numero di tool
- Tipicamente < 100 tool
- Cada tool config ≈ 200 bytes
- Memoria totale negibile

### Execution Time
- Lookup: O(1) (dict)
- Validation: O(1)
- Execution: Dipende dal tool specifico
- Overhead dispatcher: < 1ms

### Async Considerations
- Tutti i metodi critici sono `async`
- Non blocca l'event loop
- Permette esecuzione concorrente di tool
- Valida per long-running operations
