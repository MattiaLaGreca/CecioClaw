# Contesto per Gemini - CecioClaw

## Come usare questo documento
Quando chiedi a Gemini di implementare codice, includi questo contesto in modo che sappia:
1. Quali classi/funzioni può usare
2. Come chiamare le funzioni che genera
3. La struttura del progetto

## Architettura del Progetto

### Struttura Principale
```
CecioClaw/
├── main.py                          # Entry point - asyncio loop, init components
├── config.yaml                      # Configurazione (providers, agents, models)
├── core/
│   ├── common/
│   │   ├── exceptions.py           # CecioException, EngineError, ToolExecutionError, etc.
│   │   └── logger.py               # LoggerManager (singleton)
│   ├── config/
│   │   ├── __init__.py             # exports: ConfigManager, TemplateParser, ConfigValidator
│   │   └── config_template.yaml    # Template sorgente verità per validazione
│   ├── engine/
│   │   ├── __init__.py             # exports: CecioEngine, CommandRouter, SessionWriter
│   │   ├── engine_manager.py       # CecioEngine (core: LM call, context, react loop)
│   │   ├── commands.py             # CommandRouter: /agent, /new-session, /status, /help
│   │   └── session_writer.py       # SessionWriter: JSONL + MD session persistence
│   ├── handler/
│   │   ├── __init__.py             # exports: ToolDispatcher, ToolConfig
│   │   ├── dispatcher.py           # ToolDispatcher: registry, validation, execution
│   │   └── tool_config.py          # ToolConfig dataclass
│   └── memory/
│       ├── __init__.py             # exports: MemoryManager
│       └── memory_manager.py       # MemoryManager: append_to_memory, safe_edit_system_file
├── agents/
│   ├── BradiBot/
│   │   ├── agent.md                # Competenze/agente (read-only)
│   │   ├── identity.md             # Identità/personalità (read-only)
│   │   ├── instructions.md         # Istruzioni sistema (read-only)
│   │   └── memory.md               # Memoria persistente (gestita da MemoryManager)
│   └── ResearchBot/
│       └── ...
├── tools/
│   ├── web_search/
│   │   ├── __init__.py
│   │   └── tool.py                 # WebSearchTool class con execute()
│   └── native/summarize_session/
│       ├── __init__.py
│       └── tool.py                 # SummarizeSessionTool class con execute()
├── shared/                          # Contesto condiviso (caricato nel system prompt)
├── sessions/                        # Sessioni per agente (auto-generate)
└── logs/                            # Log esecuzione (auto-generate)
```

### Componenti Chiave

#### 1. CecioEngine (core/engine/engine_manager.py)
Classe principale che gestisce:
- `self.config`: ConfigManager instance
- `self.current_agent`: nome agente attivo (str)
- `self.context_window`: List[Dict] - messaggi sessione corrente
- `self.session_id`: str - ID sessione
- `self.model_config`: dict - config modello (temperature, max_tokens, etc.)
- `self.provider_config`: dict - config provider (name, type, base_url, api_key)
- `self.tools_config`: list - tool abilitati per l'agente
- `self.agent_config`: dict - config agente (working_directory, streaming, etc.)
- `self.context_max_tokens`: int - limite contesto

**Metodi pubblici:**
- `process_input(raw_text, dispatcher, memory_mgr)` - entry point per input utente
- `resolve_agent_config(agent_name)` -> dict - risolve config per agente
- `_call_lmstudio(messages, dispatcher)` -> (response_str, tool_call_dict) - chiama LM
- `_build_system_prompt(memory_mgr)` -> str - costruisce system prompt
- `_auto_roll_session(dispatcher, memory_mgr)` - chiude sessione corrente
- `_append_session(entry)` - scrive su JSONL+MD
- `_get_context_size_info()` -> dict - stats contesto (chars, tokens, messages)
- `_apply_agent_config(agent_name)` - applica config per agente
- `_update_session_writer(agent, session_id)` - aggiorna session writer

**Attributi da usare in tool:**
- `engine.current_agent` - nome agente
- `engine.context_window` - lista messaggi (appendere con {"role": "user/assistant/tool", "content": "..."})
- `engine.session_id` - ID sessione
- `engine.model_config` - config modello
- `engine.provider_config` - config provider
- `engine.agent_config` - config agente
- `engine._estimate_tokens(text)` - stima token
- `engine._get_context_size_info()` - stats contesto

#### 2. ToolDispatcher (core/handler/dispatcher.py)
Gestisce registrazione e esecuzione tool.

**Metodi pubblici:**
- `register_tool(name, func, gate_pause=False, description="", parameters=None)` - registra nuovo tool
- `execute_tool(tool_call, agent_name)` -> str - esegue tool da AI call (tool_call = {"name": "...", "arguments": [...]})
- `execute_direct(raw_text, agent_name)` -> str - esegue tool da comando /search
- `parse_no_ctx_flag(raw_text)` - controlla flag no context
- `load_tools()` - carica tool da directory

**Attributi:**
- `tools_registry` - dict{name: ToolConfig}
- `command_aliases` - dict alias -> nome tool

#### 3. MemoryManager (core/memory/memory_manager.py)
Gestisce memoria persistente agenti.

**Metodi pubblici:**
- `append_to_memory(agent_name, content, section="Generale")` - aggiunge a memory.md
- `safe_edit_system_file(agent_name, filename, new_content)` -> (bool, str) - edita file sistema
- `read_agent_file(agent_name, filename)` -> str - legge file agente

#### 4. ConfigManager (core/config/__init__.py)
Gestisce configurazione.

**Attributi:**
- `config.data` - dict configurazione caricata
- `config.validate()` - valida config
- `config.start_watching(poll_interval)` - avvia file watching
- `config.stop_watching()` - ferma file watching
- `config.on_reload(callback)` - registra callback reload
- `config.get_int(key, default)` - legge valore intero

#### 5. LoggerManager (core/common/logger.py)
Logger singleton.

**Metodi:**
- `LoggerManager.setup(log_dir, level)` -> Logger - setup (chiamato una volta in main.py)
- `LoggerManager.get()` -> Logger - ottiene logger singleton

**Uso:**
```python
from core.common import LoggerManager
logger = LoggerManager.get()
logger.info("message")
logger.error("message")
logger.warning("message")
logger.debug("message")
```

### Pattern Tool

Ogni tool è una classe con metodo `execute(args, agent)`:

```python
# In tools/nome_tool/tool.py
from typing import List

class NomeTool:
    def __init__(self):
        pass
    
    async def execute(self, args: List[str], agent: str) -> str:
        """
        Args:
            args: lista parametri da shell (es. ["query", "extra"])
            agent: nome agente che esegue
        Returns:
            stringa risultato
        """
        query = args[0] if args else ""
        return f"Risultato: {query}"
```

**Registrazione tool** (in main.py dopo `dispatcher.load_tools()`):
```python
from tools.nome_tool import NomeTool

# Creare istanza e registrare
tool_instance = NomeTool()
async def tool_wrapper(args, agent):
    return await tool_instance.execute(args, agent)

await dispatcher.register_tool(
    name="nome_tool",
    func=tool_wrapper,
    gate_pause=False,   # True = pausa dopo esecuzione
    description="Descrizione tool"
)
```

### Eccezioni (core/common/exceptions.py)
- `CecioException` - base
- `EngineError` - errori engine
- `ToolExecutionError` - errori tool
- `ValidationError` - validazione config/input
- `MemoryError` - errori memoria
- `SessionError` - errori sessione
- `LMStudioError` - errori LM Studio API
- `ConfigError` - errori config

### SessionWriter (core/engine/session_writer.py)
```python
from core.engine import SessionWriter
# Scrittura automatica nel react loop
# entry = {"role": "user|assistant|tool|ai|system", "content": "..."}
```

### Comandi Globali
- `/agent <name>` - cambia agente
- `/new-session` - nuova sessione
- `/status` - stats contesto
- `/help` - help comandi
- `/tool_name args` - esecuzione diretta tool

### Comandi AI Tool Call
Formato JSON OpenAI-compatible:
```json
{
    "name": "web_search",
    "arguments": ["query da cercare"]
}
```

### Provider Config (config.yaml)
```yaml
providers:
  ProviderName:
    type: "openai_compatible"
    base_url: "https://api.endpoint"
    api_key: "key"
    models:
      ModelName:
        id: "model-id"
        temperature: 0.7
        max_tokens: 4096
        max_context_tokens: 100000
        top_p: 1.0
        top_k: 0
        min_p: 0.0
        presence_penalty: 0.0
        repetition_penalty: 1.0
        enable_thinking: false
```

### Agent Config (config.yaml)
```yaml
agents:
  AgentName:
    model: "ProviderName/ModelName"
    fallback_model: ""
    working_dir: "agents/AgentName"
    load_shared_context: true
    shared_dirs: ["shared/Contabilità"]
    telegram_token: ""
    streaming: true
    new_session_on_startup: false
    tools:
      tool_name:
        gate_before_use: false
        gate_after_use: false
        keep_to_context: true
        show_output: false
        no_agent_response: false
```

### Dipendenze (requirements.txt)
- httpx>=0.27.0
- pyyaml>=6.0
- python-telegram-bot>=21.0
- fastapi>=0.109.0
- uvicorn[standard]>=0.27.0
- pathvalidate>=3.0
- ruamel.yaml>=0.18.0
- pytest>=8.0
- pytest-asyncio>=0.23.0
