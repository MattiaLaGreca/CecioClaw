# Architettura del Sistema Tool

## Struttura del Progetto

### Directory Tree
```
CecioClaw/
├── tools/
│   ├── __init__.py                    # Esporta ToolDispatcher, ToolConfig
│   ├── dispatcher.py                  # Core: registro, validazione, esecuzione
│   ├── README.md                      # Documentazione rapida
│   │
│   ├── web_search/                    # Tool: ricerca web
│   │   ├── __init__.py               # Esporta WebSearchTool
│   │   └── tool.py                   # Implementazione WebSearchTool
│   │
│   └── summarize_session/             # Tool: riassunto sessione
│       ├── __init__.py               # Esporta SummarizeSessionTool
│       └── tool.py                   # Implementazione SummarizeSessionTool
│
├── docs/
│   ├── TOOLS_OVERVIEW.md             # Panoramica generale
│   ├── TOOLS_ARCHITECTURE.md         # Questa guida
│   ├── TOOLS_DISPATCHER.md           # Dettagli del dispatcher
│   ├── TOOLS_CREATION.md             # Come creare tool
│   └── TOOLS_EXAMPLES.md             # Esempi di implementazione
│
└── core/
    ├── exceptions.py                  # ToolExecutionError, ValidationError
    └── logger.py                      # Logger configurato
```

## Componenti Principali

### 1. ToolDispatcher (tools/dispatcher.py)

**Responsabilità**:
- Registry centralizzato dei tool
- Caricamento dinamico dai moduli
- Validazione di configurazioni
- Esecuzione sincronizzata
- Gestione alias
- Error handling e logging

**Metodi Chiave**:
```python
async def load_tools()                    # Carica tool da moduli
async def register_tool(...)              # Registra un singolo tool
async def execute_tool(tool_call, agent)  # Esegue tool call (AI-generated)
async def execute_direct(cmd, agent)      # Esegue comando diretto (/cmd)
def get_tools_schema()                    # Schema OpenAI-compatible
```

**Attributi**:
```python
tools_registry: Dict[str, ToolConfig]     # {nome → ToolConfig}
command_aliases: Dict[str, str]           # {alias → nome_tool}
engine                                     # Riferimento al CecioEngine
```

### 2. ToolConfig (dataclass)

**Struttura**:
```python
@dataclass
class ToolConfig:
    name: str                              # Nome univoco
    func: Callable                         # Funzione async
    gate_pause: bool = False               # Richiede conferma?
    description: str = ""                  # Descrizione leggibile
    parameters: Optional[Dict] = None      # Schema parametri
```

**Utilizzo**:
Ogni tool registrato ha una ToolConfig che mantiene tutte le informazioni necessarie per eseguirlo.

### 3. Base Tool Interface

**Protocollo Standard**:
```python
class ToolProtocol:
    def __init__(self):
        """Inizializzazione del tool"""
        pass
    
    async def execute(self, args: List[str], agent: str) -> str:
        """
        Esegui il tool
        
        Args:
            args: Lista di argomenti (stringhe)
            agent: Nome dell'agente che esegue
            
        Returns:
            Risultato come stringa
        """
        pass
```

**Requisiti**:
- Metodo `execute` deve essere `async`
- Accetta `args` (List[str]) e `agent` (str)
- Ritorna una stringa
- Gestisce i propri errori
- Implementa logging

### 4. Module Loading Pattern

**Schema di caricamento dinamico**:

```python
# In ToolDispatcher.load_tools()
tool_configs = [
    (module_name, class_name, tool_name, gate_pause, description),
]

for module_name, class_name, tool_name, gate_pause, description in tool_configs:
    # 1. Import dinamico
    module = import_module(f"tools.{module_name}")
    
    # 2. Ottenimento della classe
    tool_class = getattr(module, class_name)
    
    # 3. Istanziamento
    tool_instance = tool_class()
    
    # 4. Wrapper asincrono
    async def tool_wrapper(args, agent, instance=tool_instance):
        return await instance.execute(args, agent)
    
    # 5. Registrazione
    await self.register_tool(name=tool_name, func=tool_wrapper, ...)
```

**Vantaggi**:
- Nessuna hardcoding di import
- Tool caricati al runtime
- Nuovi tool aggiunti automaticamente
- Errori di caricamento gestiti gracefully

## Flusso di Esecuzione Dettagliato

### Esecuzione da Tool Call (AI-generated)

```
┌─────────────────────────────────────────┐
│ AI Model genera tool call                │
│ {                                        │
│   "name": "web_search",                  │
│   "arguments": {"query": "..."}         │
│ }                                        │
└──────────────────┬──────────────────────┘
                   │
                   ▼
      ┌────────────────────────────┐
      │ engine.execute_tool()       │
      │ Inoltra a dispatcher        │
      └────────────┬────────────────┘
                   │
                   ▼
      ┌────────────────────────────────────┐
      │ dispatcher.execute_tool()           │
      │ - Valida structure (dict con name) │
      │ - Estrae nome e argomenti          │
      └────────────┬──────────────────────┘
                   │
                   ▼
      ┌────────────────────────────────────┐
      │ Lookup nel registry                 │
      │ if name not in registry → ERROR    │
      └────────────┬──────────────────────┘
                   │
                   ▼
      ┌────────────────────────────────────┐
      │ Ottieni ToolConfig                  │
      │ Converti args → List[str]          │
      └────────────┬──────────────────────┘
                   │
                   ▼
      ┌────────────────────────────────────┐
      │ Esegui: await tool_config.func()   │
      │ Passa: [args], agent_name          │
      └────────────┬──────────────────────┘
                   │
                   ▼
      ┌────────────────────────────────────┐
      │ Tool.execute() runs                 │
      │ - Elabora argomenti                │
      │ - Logga operazione                 │
      │ - Esegue logica                    │
      │ - Ritorna stringa risultato        │
      └────────────┬──────────────────────┘
                   │
                   ▼
      ┌────────────────────────────────────┐
      │ Dispatcher logga esecuzione         │
      │ Ritorna risultato come stringa     │
      └────────────────────────────────────┘
```

### Esecuzione Diretta (Command-based)

```
┌──────────────────────────────────────┐
│ Agente esegue comando diretto         │
│ "/search my query"                   │
└─────────────────┬────────────────────┘
                  │
                  ▼
     ┌────────────────────────────────┐
     │ dispatcher.execute_direct()     │
     │ - Valida starts with "/"        │
     │ - Split comando e argomenti     │
     │ - cmd = "search"                │
     │ - args = "my query"             │
     └────────────┬────────────────────┘
                  │
                  ▼
     ┌────────────────────────────────┐
     │ Risolvi alias                   │
     │ cmd_aliases.get(cmd, cmd)       │
     │ "search" → "web_search"         │
     └────────────┬────────────────────┘
                  │
                  ▼
     ┌────────────────────────────────┐
     │ Lookup nel registry             │
     │ if actual_cmd not in registry   │
     │   → Ritorna lista tool disponi. │
     └────────────┬────────────────────┘
                  │
                  ▼
     ┌────────────────────────────────┐
     │ Esegui tool                     │
     │ await func([args], agent)       │
     └────────────┬────────────────────┘
                  │
                  ▼
     ┌────────────────────────────────┐
     │ Ritorna risultato               │
     │ Logga esecuzione                │
     └────────────────────────────────┘
```

## Validazione e Error Handling

### Validazione Input

#### Nel Dispatcher
```python
# Durante execute_tool()
if not isinstance(tool_call, dict) or "name" not in tool_call:
    raise ValidationError("Invalid tool_call format")

if name not in self.tools_registry:
    raise ToolExecutionError(f"Tool '{name}' not registered")

# Conversione argomenti
args_list = args if isinstance(args, list) else [str(args)] if args else []
```

#### Durante Registrazione
```python
if not name or not isinstance(name, str):
    raise ValidationError("Tool name must be non-empty string")

if not asyncio.iscoroutinefunction(func):
    raise ValidationError(f"Tool '{name}' function must be async")
```

### Strategie di Error Handling

**Livello 1: Validazione Precoce**
- Verifica struttura di tool_call
- Controlla existence del tool
- Valida configurazione

**Livello 2: Try-Catch**
```python
try:
    result = await tool_config.func(args_list, agent_name)
except (ValidationError, ToolExecutionError):
    raise  # Re-raise eccezioni specifiche
except Exception as e:
    logger.error(...)
    raise ToolExecutionError(...)
```

**Livello 3: Logging**
```python
logger.info(f"Tool executed: {name} by {agent_name}")
logger.error(f"Error executing: {e}")
logger.warning(f"Could not load tool: {e}")
```

## Schema dei Tool (OpenAI-compatible)

Il metodo `get_tools_schema()` genera schema compatibile con LM Studio:

```json
{
  "type": "function",
  "function": {
    "name": "web_search",
    "description": "Search the web for information",
    "parameters": {
      "type": "object",
      "properties": {
        "query": {"type": "string"}
      },
      "required": []
    }
  }
}
```

**Utilizzo**: Fornito al modello AI in modo che possa generare corretti tool calls.

## Lifecycle di un Tool

```
┌────────────────────────────────────────────┐
│ 1. DEFINITION                              │
│    Classe creata con execute() async       │
└────────────────────────────────────────────┘
                    ↓
┌────────────────────────────────────────────┐
│ 2. MODULE SETUP                            │
│    Esportato in __init__.py                │
│    Aggiunto a tool_configs in dispatcher  │
└────────────────────────────────────────────┘
                    ↓
┌────────────────────────────────────────────┐
│ 3. LOADING                                 │
│    import_module(), getattr()              │
│    Istanziato: tool_instance = Class()     │
│    Creato wrapper asincrono                │
└────────────────────────────────────────────┘
                    ↓
┌────────────────────────────────────────────┐
│ 4. REGISTRATION                            │
│    Aggiunto a tools_registry               │
│    ToolConfig memorizzata                  │
│    Alias registrati                        │
└────────────────────────────────────────────┘
                    ↓
┌────────────────────────────────────────────┐
│ 5. EXECUTION                               │
│    Tool call ricevuto                      │
│    Validazione                             │
│    execute() invocato                      │
│    Risultato ritornato                     │
└────────────────────────────────────────────┘
```

## Best Practices

### Progettazione
- [ ] Una classe per tool
- [ ] Metodo `execute` sempre `async`
- [ ] Nome tool univoco e significativo
- [ ] Descrizione chiara per LM

### Implementazione
- [ ] Gestione errori robusta
- [ ] Logging dettagliato
- [ ] Type hints completi
- [ ] Docstring per metodi pubblici

### Testing
- [ ] Test caricamento del modulo
- [ ] Test esecuzione del tool
- [ ] Test gestione errori
- [ ] Test validazione argomenti

### Documentazione
- [ ] Descrizione nel dispatcher
- [ ] Commenti nel codice
- [ ] Docstring per classi e metodi
- [ ] Esempi di utilizzo
