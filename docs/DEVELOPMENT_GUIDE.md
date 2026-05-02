# Guida Sviluppo CecioClaw - Post Refactoring

## Struttura Presente

```txt
CecioClaw/
├── core/                          # Core system
│   ├── exceptions.py             # Custom exception hierarchy ✅
│   ├── logger.py                 # Centralized logging ✅
│   ├── config.py                 # Configuration management ✅
│   └── engine.py                 # Main processing engine ✅
├── tools/
│   ├── dispatcher.py             # Tool registry & execution ✅
│   └── __init__.py              # Explicit exports ✅
├── memory/
│   ├── manager.py               # Agent memory persistence ✅
│   └── __init__.py              # Explicit exports ✅
├── agents/
│   └── BradiBot/
│       ├── agent.md             # (read-only)
│       ├── identity.md          # (read-only)
│       ├── instructions.md      # (read-only)
│       └── memory.md            # (managed by MemoryManager)
├── sessions/                     # Session logs (auto-generated)
└── logs/                        # Execution logs (auto-generated)
```

## Punti di Estensione

### 1. Aggiungere Nuovi Tool

```python
# In main.py, dopo dispatcher.load_tools()
async def my_new_tool(args: List[str], agent: str) -> str:
    """Tool implementation."""
    # args contiene parametri da shell
    # agent è il nome dell'agente che esegue
    return f"Risultato: {args}"

# Registrare il tool
await dispatcher.register_tool(
    name="my_tool",
    func=my_new_tool,
    gate_pause=False,
    description="My tool description"
)
```

### 2. Aggiungere Nuovi Agenti

1. Creare cartella `agents/NuovoAgente/`
2. Creare file obbligatori:
   - `agent.md` - Descrizione agente
   - `identity.md` - Identità/personalità
   - `instructions.md` - Istruzioni sistema
   - `memory.md` - (auto-creato da MemoryManager)

3. Usare con comando `/agent NuovoAgente`

### 3. Implementare Tool Reali

#### web_search (attualmente mock)

```python
async def _web_search(self, args: List[str], agent: str) -> str:
    """Implementare ricerca web reale."""
    query = args[0] if args else ""
    # Integrare SerpAPI, DuckDuckGo, etc.
    # Ritornare risultati formattati
    return "Ricerca eseguita..."
```

#### _summarize_session (attualmente mock)

```python
async def _summarize_session(self, args: List[str], agent: str) -> str:
    """Implementare riassunto reale con LM Studio."""
    # Usare self.engine.context_window
    # Creare prompt di riassunto
    # Chiamare LM Studio
    # Ritornare summary
    return "Sessione riassunta..."
```

### 4. Aggiungere Integrazione Telegram

```python
# Nuovo file: integrations/telegram.py
from python_telegram_bot import Application

async def telegram_start():
    app = Application.builder().token(TELEGRAM_TOKEN).build()
    # Setup handler che chiama engine.process_input()
    # Usare memory_mgr.read_user_profile(user_id)
    await app.run_polling()

# In main.py
# asyncio.create_task(telegram_start())
# per eseguire in parallelo
```

## API Interne

### CecioEngine

```python
# Setup
config = Config(Path("config.yaml"))
engine = CecioEngine(config)

# Proprietà
engine.current_agent  # Nome agente corrente
engine.session_id     # ID sessione corrente
engine.context_window # Lista messaggi (read-only)

# Metodi
await engine.process_input(raw_text, dispatcher, memory_mgr)
await engine._auto_roll_session(dispatcher, memory_mgr)
```

### ToolDispatcher

```python
dispatcher = ToolDispatcher(engine)
await dispatcher.load_tools()

# Registrare tool
await dispatcher.register_tool(
    name="tool_name",
    func=async_callable,
    gate_pause=False,
    description="...",
    parameters={...}  # OpenAI JSON schema
)

# Eseguire
result = await dispatcher.execute_direct("/tool_name args", agent)
result = await dispatcher.execute_tool({"name": "...", "arguments": {}}, agent)

# Schema per LM Studio
tools_schema = dispatcher.get_tools_schema()
```

### MemoryManager

```python
memory_mgr = MemoryManager(Path("agents"))

# Append atomico
await memory_mgr.append_to_memory(
    agent_name="BradiBot",
    content="Content da salvare",
    section="Generale"  # o "Sessioni Chiuse"
)

# Edit con backup
success, msg = memory_mgr.safe_edit_system_file(
    agent_name="BradiBot",
    filename="agent.md",  # deve essere in ALLOWED_SYSTEM_FILES
    new_content="..."
)

# Read
content = memory_mgr.read_agent_file("BradiBot", "memory.md")
profile = memory_mgr.read_user_profile(user_id)
```

### LoggerManager

```python
from core.logger import LoggerManager

# Uno-time setup
logger = LoggerManager.setup(Path("logs"), level=logging.INFO)

# In ogni modulo
from logging import getLogger
logger = getLogger("cecioclaw.module_name")
logger.info("...")
logger.error("...")
```

### Config

```python
config = Config(Path("config.yaml"))

# Type-safe getters
max_chars = config.get_int("max_context_chars")
url = config.get_str("lm_studio_url")
auto_install = config.get_bool("auto_install_deps")

# Validation
config.validate()  # Lancia ConfigError se invalido
```

## Pattern Comuni

### Async Tool Implementation

```python
async def my_tool(args: List[str], agent: str) -> str:
    try:
        # Validare args
        if not args:
            raise ValidationError("Tool requires arguments")
        
        # Eseguire logica
        result = await some_async_operation(args[0])
        
        # Loggare
        logger.info(f"Tool executed successfully")
        
        return str(result)
    
    except ValidationError as e:
        logger.warning(f"Validation error: {e}")
        raise
    except Exception as e:
        logger.error(f"Tool execution failed: {e}")
        raise ToolExecutionError(str(e))
```

### Error Handling

```python
from core.exceptions import *

try:
    # Operazione
    pass
except ConfigError:
    # Gestione config
    pass
except ValidationError:
    # Gestione validazione
    pass
except EngineError:
    # Gestione engine
    pass
except CecioException as e:
    # Fallback
    logger.error(f"System error: {e}")
```

## Testing

### Syntax Check

```bash
cd CecioClaw
python -m py_compile core/*.py tools/*.py memory/*.py main.py
```

### Import Check

```bash
python -c "from main import *; print('Imports OK')"
```

### Basic Run

```bash
python main.py
# Testare comandi: /status, /agent BradiBot, /search test
```

## Performance Considerations

1. **Context Window**: Rollover automatico a 85% per evitare OOM
2. **Token Estimation**: 1 token ≈ 4 caratteri (conservative)
3. **Async I/O**: Tutte le operazioni I/O sono async
4. **Session Files**: Dual JSONL+Markdown per redundancy
5. **Memory Files**: Atomic writes per evitare corruption

## Security Checklist

- [ ] API keys in environment variables (non in config.yaml)
- [ ] Rate limiting sui tool
- [ ] Input validation su tutti i parametri
- [ ] File access restricted (no path traversal)
- [ ] Logging di security events
- [ ] Backup automatici importanti

## Debugging

```python
# Attivare debug logging
logger = LoggerManager.setup(log_dir, level=logging.DEBUG)

# Controllare logs
tail -f logs/execution.log

# Ispezionare session
cat sessions/BradiBot/<timestamp>.jsonl | jq .

# Controllare memoria agente
cat agents/BradiBot/memory.md
```

---

### Pronto per feature development! 🚀
