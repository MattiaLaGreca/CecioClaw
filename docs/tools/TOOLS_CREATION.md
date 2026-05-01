# Guida Creazione Nuovi Tool

## Panoramica

Questa guida spiega step-by-step come creare un nuovo tool per il sistema CecioClaw.

## Prerequisiti

- Comprensione di Python async/await
- Familiarità con il progetto CecioClaw
- Conoscenza della struttura tool (vedi [TOOLS_ARCHITECTURE.md](TOOLS_ARCHITECTURE.md))

## Step-by-Step: Creazione di un Nuovo Tool

### Step 1: Pianificazione

Prima di cominciare, definisci:

**Domande da Porsi**:
- [ ] Qual è il nome del tool? (es: "database_query")
- [ ] Cosa fa il tool? (es: "Esegue query SQL")
- [ ] Quali argomenti accetta? (es: ["query_string"])
- [ ] Ritorna sempre una stringa? (Sì, obbligatorio)
- [ ] Richiede conferma prima dell'esecuzione (gate_pause)?
- [ ] Dipende da risorse esterne? (API, database, file?)
- [ ] Come gestisce gli errori?

**Esempio - Tool di Ricerca File**:
```
Nome: find_files
Descrizione: Ricerca file nel filesystem
Argomenti: [directory_path, file_pattern]
Gate Pause: No
Dipendenze: pathlib, glob
```

### Step 2: Creare la Directory

```bash
cd c:\Users\matti\Desktop\CecioClaw\tools
mkdir my_tool
cd my_tool
```

Struttura risultante:
```
tools/my_tool/
├── __init__.py
└── tool.py
```

### Step 3: Implementare la Classe Tool

Crea `tool.py` con la classe tool:

```python
"""My custom tool implementation."""

from typing import List
from logging import getLogger

logger = getLogger("cecioclaw.tools.my_tool")


class MyTool:
    """Description of what this tool does."""
    
    def __init__(self):
        """Initialize the tool."""
        logger.debug("MyTool initialized")
    
    async def execute(self, args: List[str], agent: str) -> str:
        """
        Execute the tool.
        
        Args:
            args: List of arguments passed to the tool
            agent: Name of the agent executing this tool
            
        Returns:
            Result as a string
            
        Raises:
            Exception: Any execution errors (will be caught by dispatcher)
        """
        try:
            # Extract arguments
            if not args:
                return "Error: No arguments provided"
            
            # Tool logic here
            result = self._do_something(args)
            
            # Log execution
            logger.info(f"MyTool executed by {agent} with args: {args}")
            
            # Return result as string
            return str(result)
            
        except Exception as e:
            error_msg = f"MyTool error: {e}"
            logger.error(error_msg)
            return error_msg
    
    def _do_something(self, args: List[str]) -> str:
        """Internal method for tool logic."""
        # Implementation here
        return f"Processed: {args[0]}"
```

**Template Minimalista**:
```python
from typing import List
from logging import getLogger

logger = getLogger("cecioclaw.tools.my_tool")

class MyTool:
    async def execute(self, args: List[str], agent: str) -> str:
        try:
            result = f"Tool executed with: {args}"
            logger.info(f"Executed by {agent}")
            return result
        except Exception as e:
            logger.error(f"Error: {e}")
            return str(e)
```

### Step 4: Esportare nel __init__.py

Crea `__init__.py`:

```python
"""My tool module."""

from .tool import MyTool

__all__ = ["MyTool"]
```

### Step 5: Registrare nel Dispatcher

Modifica `tools/dispatcher.py`:

```python
async def load_tools(self) -> None:
    """Load and register tools from dedicated tool modules."""
    try:
        tools_dir = Path(__file__).parent
        
        # Define tool mappings
        tool_configs = [
            ("web_search", "WebSearchTool", "web_search", True, 
             "Search the web for information"),
            ("summarize_session", "SummarizeSessionTool", "_summarize_session", False, 
             "Summarize current session context"),
            # AGGIUNGI QUI IL TUO TOOL:
            ("my_tool", "MyTool", "my_tool", False, 
             "Description of what my tool does"),
        ]
        # ... resto del codice
```

**Parametri**:
1. `"my_tool"` - Nome della cartella (module)
2. `"MyTool"` - Nome della classe da importare
3. `"my_tool"` - Nome del tool nel registry
4. `False` - gate_pause (richiede conferma?)
5. `"..."` - Descrizione per LM

### Step 6: (Opzionale) Aggiungere Alias

Nel `load_tools()`, modifica gli alias:

```python
self.command_aliases = {
    "search": "web_search",
    "summarize": "_summarize_session",
    "my": "my_tool",  # AGGIUNGI QUI
}
```

Permette: `/my arg1 arg2` invece di nomi lunghi.

### Step 7: Testare il Tool

```python
import asyncio
from tools.dispatcher import ToolDispatcher

class MockEngine:
    pass

async def test():
    engine = MockEngine()
    dispatcher = ToolDispatcher(engine)
    await dispatcher.load_tools()
    
    # Test caricamento
    print(f"Tools: {list(dispatcher.tools_registry.keys())}")
    assert "my_tool" in dispatcher.tools_registry
    
    # Test esecuzione diretta
    result = await dispatcher.execute_direct("/my arg1 arg2", "TestAgent")
    print(f"Direct execution: {result}")
    
    # Test tool call
    tool_call = {
        "name": "my_tool",
        "arguments": ["arg1", "arg2"]
    }
    result = await dispatcher.execute_tool(tool_call, "TestAgent")
    print(f"Tool call execution: {result}")

asyncio.run(test())
```

**Output Atteso**:
```
Tools: ['web_search', '_summarize_session', 'my_tool']
Direct execution: ...
Tool call execution: ...
```

## Esempi di Tool

### Esempio 1: Database Query Tool

```python
"""Database query tool."""

from typing import List
from logging import getLogger

logger = getLogger("cecioclaw.tools.db_query")


class DbQueryTool:
    """Execute SQL queries on the database."""
    
    def __init__(self):
        """Initialize with database connection."""
        # TODO: Implement DB connection
        logger.debug("DbQueryTool initialized")
    
    async def execute(self, args: List[str], agent: str) -> str:
        """
        Execute a SQL query.
        
        Args:
            args: ["SELECT * FROM users WHERE id = ?", "param1"]
            agent: Agent name
            
        Returns:
            Query results as JSON string
        """
        try:
            if not args:
                return "Error: Query string required"
            
            query = args[0]
            params = args[1:] if len(args) > 1 else []
            
            # Execute query (mock)
            results = f"[{{'id': 1, 'name': 'User1'}}]"
            
            logger.info(f"Query executed by {agent}: {query}")
            return results
            
        except Exception as e:
            logger.error(f"Query error: {e}")
            return f"Error: {e}"
```

### Esempio 2: File System Search Tool

```python
"""File system search tool."""

from typing import List
from pathlib import Path
from logging import getLogger

logger = getLogger("cecioclaw.tools.file_search")


class FileSearchTool:
    """Search for files matching a pattern."""
    
    def __init__(self, base_path: str = "."):
        """Initialize with base search path."""
        self.base_path = Path(base_path)
        logger.debug(f"FileSearchTool initialized with base: {self.base_path}")
    
    async def execute(self, args: List[str], agent: str) -> str:
        """
        Search for files.
        
        Args:
            args: ["*.py", "src/"]
            agent: Agent name
            
        Returns:
            List of matching file paths
        """
        try:
            if not args:
                return "Error: Pattern required"
            
            pattern = args[0]
            search_dir = args[1] if len(args) > 1 else "."
            
            # Search
            search_path = self.base_path / search_dir
            files = list(search_path.glob(f"**/{pattern}"))
            
            result = "\n".join(str(f) for f in files)
            logger.info(f"Search by {agent}: pattern={pattern}, found={len(files)}")
            
            return result or "No files found"
            
        except Exception as e:
            logger.error(f"Search error: {e}")
            return f"Error: {e}"
```

### Esempio 3: API Call Tool

```python
"""External API call tool."""

from typing import List
from logging import getLogger
import asyncio

logger = getLogger("cecioclaw.tools.api_call")


class ApiCallTool:
    """Make HTTP requests to external APIs."""
    
    def __init__(self):
        """Initialize HTTP client."""
        # TODO: Initialize aiohttp.ClientSession
        logger.debug("ApiCallTool initialized")
    
    async def execute(self, args: List[str], agent: str) -> str:
        """
        Make an API call.
        
        Args:
            args: ["https://api.example.com/data", "GET"]
            agent: Agent name
            
        Returns:
            Response body as string
        """
        try:
            if not args:
                return "Error: URL required"
            
            url = args[0]
            method = args[1] if len(args) > 1 else "GET"
            
            # Simulate HTTP call
            response = f"Response from {url}"
            
            logger.info(f"API call by {agent}: {method} {url}")
            return response
            
        except Exception as e:
            logger.error(f"API error: {e}")
            return f"Error: {e}"
```

### Esempio 4: Text Processing Tool

```python
"""Text processing tool."""

from typing import List
from logging import getLogger

logger = getLogger("cecioclaw.tools.text_process")


class TextProcessTool:
    """Process and transform text."""
    
    def __init__(self):
        """Initialize."""
        logger.debug("TextProcessTool initialized")
    
    async def execute(self, args: List[str], agent: str) -> str:
        """
        Process text.
        
        Args:
            args: ["uppercase", "hello world"]
            agent: Agent name
            
        Returns:
            Processed text
        """
        try:
            if len(args) < 2:
                return "Error: operation and text required"
            
            operation = args[0]
            text = " ".join(args[1:])
            
            if operation == "uppercase":
                result = text.upper()
            elif operation == "lowercase":
                result = text.lower()
            elif operation == "reverse":
                result = text[::-1]
            elif operation == "length":
                result = f"Length: {len(text)}"
            else:
                result = f"Unknown operation: {operation}"
            
            logger.info(f"Text processing by {agent}: {operation}")
            return result
            
        except Exception as e:
            logger.error(f"Processing error: {e}")
            return f"Error: {e}"
```

## Best Practices

### Design
- [ ] **Naming**: Nomi chiari e descrittivi
- [ ] **Single Responsibility**: Un tool, una funzione
- [ ] **Async**: Sempre `async def execute()`
- [ ] **Arguments**: Accetta List[str], flessibile
- [ ] **Return Type**: Sempre stringa
- [ ] **Documentation**: Docstring completo

### Implementazione
- [ ] **Error Handling**: Try-catch robusto
- [ ] **Logging**: Log informativo/debug
- [ ] **Type Hints**: Type hints per tutti i parametri
- [ ] **External Deps**: Isolate in `__init__`
- [ ] **Resource Cleanup**: Close connections/files

### Testing
- [ ] **Module Import**: Test che il modulo si carica
- [ ] **Dispatcher Load**: Test caricamento dispatcher
- [ ] **Direct Execution**: Test `/cmd arg1 arg2`
- [ ] **Tool Call**: Test dict tool_call
- [ ] **Error Cases**: Test with invalid args
- [ ] **Empty Args**: Test con args vuoto

### Performance
- [ ] **Timeouts**: Implementa timeout se necessario
- [ ] **Resource Usage**: Non consumare memoria
- [ ] **Caching**: Cache risultati se appropriato

### Security
- [ ] **Input Validation**: Valida argomenti
- [ ] **Path Traversal**: Proteggere da /../../
- [ ] **Injection**: Escape args per external calls
- [ ] **Permissions**: Controllare accessi

## Troubleshooting

### Tool Non Caricato

**Problema**: Tool non appare in `dispatcher.tools_registry`

**Cause Comuni**:
1. ❌ Nome modulo errato in `tool_configs`
2. ❌ Nome classe errato
3. ❌ `__init__.py` non esporta la classe
4. ❌ Import error nel tool.py
5. ❌ Tool non registrato nel dispatcher

**Soluzione**:
```python
# Verificare
print(dispatcher.tools_registry.keys())
# Check logs per import errors
```

### Esecuzione Fallisce

**Problema**: Tool si carica ma fallisce l'esecuzione

**Cause Comuni**:
1. ❌ `execute()` non è `async`
2. ❌ Eccezione non catturata
3. ❌ Ritorna non-stringa
4. ❌ Args non parsati correttamente

**Soluzione**:
```python
# Test diretto
tool_instance = MyTool()
result = await tool_instance.execute(["arg1"], "TestAgent")
print(type(result))  # Deve essere str
```

### Errori di Import

**Problema**: "Cannot import MyTool"

**Cause Comuni**:
1. ❌ Dipendenza mancante
2. ❌ Sintassi errata in tool.py
3. ❌ Circular import

**Soluzione**:
```bash
python -c "from tools.my_tool import MyTool"
# Vedi error message esatto
```

## Checklist Finale

Prima di considerare il tool completato:

- [ ] Cartella creata: `tools/my_tool/`
- [ ] File creati: `__init__.py`, `tool.py`
- [ ] Classe implementata con `execute()`
- [ ] Classe esportata in `__init__.py`
- [ ] Registrato in `tool_configs` in dispatcher.py
- [ ] Alias aggiunto (opzionale)
- [ ] Testato caricamento: `python -c "from tools.my_tool import MyTool"`
- [ ] Testato nel dispatcher
- [ ] Test diretto: `/my arg1 arg2`
- [ ] Test tool call: `{"name": "my_tool", ...}`
- [ ] Logging implementato
- [ ] Docstring completo
- [ ] Error handling robusto
- [ ] README.md aggiornato se necessario

## Prossimi Step

1. Consulta [TOOLS_DISPATCHER.md](TOOLS_DISPATCHER.md) per dettagli su come il dispatcher usa il tool
2. Consulta [TOOLS_EXAMPLES.md](TOOLS_EXAMPLES.md) per più esempi
3. Consulta [TOOLS_ARCHITECTURE.md](TOOLS_ARCHITECTURE.md) per architettura completa
