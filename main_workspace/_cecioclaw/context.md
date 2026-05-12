# Obiettivo

sto ingegnerizzando un meccanismo scalabile per scrivere il file config del mio progetto, ho pensato al dividere la validazione in due parti
questo nasce dalla necessità di avere un misto di campi obligatori segnati da <> e campi opzionali con valori di default che se non presenti nel file config vengono segnati in automatico
altra necessità è quella di avere sempre il file di config commentato come nel template in modo da avere una guida chiara su cosa si può configurare, il lavoro di inserimento dei commenti va fatto a ogni modifica del config
quello che avevo in mente nello specifico è un template e un default che fanno da verità assoluta nella verifica del config
per farti capire, voglio che quando venga verificato il file di config si controlli la presenza dei campi obbligatori nel seguente modo: individuo un tipo placeholder? verifico se è presente, individuo un sottotipo placeholder? verifico se è presente, così fino all'ultimo livello: individuo un tipo non placeholder? controllo se ha dei sottotipi placeholder, ha un sottotipo placeholder? verifico nel config se è stato dichiarato il tipo non placeholder e mi assicuro che abbia almeno un sottotipo placeholder con valore valido
quindi alcuni placeholder sono più obbligatori di altri
tutti i tipi non obbligatori con valori di default sono dichiarati in defaults.yaml e bisogna verificare di ogni campo non placeholder che sia presente tra i campi defaults, altrimenti viene segnalato che non è riconosciuto, valida comunque il yaml se è valido secondo il criterio dei placeholder
per ora il defaults.yaml è meno annidato del template e non lo rispecchia 1:1, ad esempio i campi default di providers.models sono inseriti semplicemente in models, il manager quando gli verrà chiesta una config da un'altra parte del codice di fornire un config cercherà in config, se non trova cerca nel defaults del tipo: engine chiede quale temperature do a lmstudio/qwen 27b? -> manager della configurazione cerca nel config.yaml che è stato validato, non trova nulla per providers.lmstudio.models.qwen 27b.temperature -> cerca in default models.temperature; qualunque models ha la stessa temperature di default, come tutti gli altri campi default sono uguali per tutti
tieni presente che i placeholder (gli obbligatori quindi) non hanno mai defaults
ogni errore o warning di validazione va segnalato in output console
ultima attenzione che va presa è che i campi placeholder spesso possono supportare più istanze, ad esempio models ne accetta infiniti

proponi modifiche ai file di defaults e template, questo è come li ho pensati ma tu puoi proporre altri modi più sensati anceh di validare o gestire i placeholder, hai libertà di scegliere cosa sarebbe più facile fare

defaults.yaml

```yaml
defaults:


providers:
  api_key: ""

models:
  temperature: 0.7
  max_tokens: 4096
  max_context_tokens: 100000
  top_p: 1.0
  top_k: 0
  min_p: 0.0
  presence_penalty: 0.0
  repetition_penalty: 1.0
  enable_thinking: false

agents:
  model: "default_model"
  fallback_model: ""
  working_dir: "agents/agent_name"
  shared_dirs: []
  load_shared_context: true
  telegram_token: ""
  streaming: true
  new_session_on_startup: false
  summarize_sessions_on_startup: false

tools:
  gate_before_use: false
  gate_after_use: false
  keep_to_context: true
  show_output: false
  no_agent_response: false
```

template.yaml

```yaml
# ───────────────────────
# CecioClaw Configuration
# ───────────────────────
# This file is automatically documented.
# To add/modify valid fields, edit ONLY template file — no code change needed!
# THE SOURCE OF TRUTH for validation is the template file.
# Template location: core/config/config_template.yaml.

# General rules:
#   • Fields marked with (required) must be present in the final config.
#   • All lists must contain at least one item if declared; no duplicates allowed in them.
#   • Paths are always relative to the root directory and will be created if they don't exist.
#
# Validation behaviour:
#   • A valid config is backuped after any validated edit.
#   • An invalid config restores the last backup.
#   • If no backup exists, a file is generated from the template.
#   • Invalid files are saved with an error log in the root directory.

global:
  # ── Global ──────────────────────────────────────────────────────────
  # Fields:
  #   default_agent     — (required) Default agent when starting CecioClaw.
  #   default_model     — (required) Default model used by agents that do not specify one. The <model_name> has to be declared within <provider_name>'s models.
  default_agent: "<agent_name>"
  default_model: "<provider_name>/<model_name>"

providers:
  # ── Providers ────────────────────────────────────────────────────────────────
  # Each provider defines an API endpoint, authentication credentials and the models it exposes.
  # The key under 'providers:' is an arbitrary label (used by agents to reference this provider).
  #
  # Provider fields:
  #   type               — (required) Provider kind — e.g. "openai_compatible", "custom_api". Determines request format.
  #   base_url           — (required) Base URL of the provider's API endpoint.
  #   api_key            — Default: empty string — API key for authentication; required for cloud providers.
  #   models             — Map of available model names → their full configuration below.
  <provider_name>:
    type: "<provider_type>"
    base_url: "<provider_api_endpoint>"
    # ── Models ──────────────────────────────────────────────────────
    # Every model declares its identity and may override any global default shown here:
    #   id                     — (required) Canonical model identifier sent to the API. Must be unique in the provider.
    #   temperature            — Default: 0.7 — Generation randomness (0 = deterministic, 1 = highly random).
    #   max_tokens             — Default: 4096 — Maximum tokens in a single response.
    #   max_context_tokens     — Default: 100000 — Context window size in tokens; used for memory management.
    #   top_p                  — Default: 1.0 — Nucleus sampling threshold (0 to 1).
    #   top_k                  — Default: 0 — Top-k sampling (0 = disabled).
    #   min_p                  — Default: 0.0 — Min-p sampling threshold (0 to 1).
    #   presence_penalty       — Default: 0.0 — Penalises new tokens based on whether they appear in the text so far (-2 to +2).
    #   repetition_penalty     — Default: 1.0 — Penalises repeated tokens (>1 = less repetition).
    #   enable_thinking        — Default: false — When true, the model includes internal reasoning markers in responses.
    models:
      <model_name>:
        id: "<model_id>"


agents:
  # ── Agents ───────────────────────────────────────────────────────────────────
  # Each agent is an independent persona with its own model, directories and tools.
  # The key under 'agents:' is the agent identifier (used globally).
  # Agent fields:
  #   model                          — Default: default_model — Reference to a model defined in the providers section. The model_name has to be declared within provider_name's models.
  #   fallback_model                 — Default: empty string — Alternative model used when the primary model fails. The model_name has to be declared within provider_name's models.
  #   working_dir                    — Default: agents/agent_name — Path to this agent's working directory, the base for all operations.
  #   shared_dirs                    — Default: empty list — List of directories shared between agents for file collaboration.
  #   load_shared_context            — Default: true — Load full shared context at startup. (Minimal is always loaded)
  #   telegram_token                 — Default: empty string — Telegram bot token; leave empty if not using Telegram.
  #   streaming                      — Default: true — Use streaming output when writing messages.
  #   new_session_on_startup         — Default: false — Automatically restore previous sessions at boot.
  #   summarize_sessions_on_startup  — Default: false — Write non-summarized sessions key points into memory on load.
  <agent_name>:
    # ── Tools ──────────────────────────────────────────────────────────────
    # Only tools listed here are available to the agent.
    # Each tool entry supports these flags (all default to false):
    #   tool_name          — (required) Tool identifier — must match a registered tool in the system.
    #   gate_before_use    — Default: false — When true, requires user approval before the agent can use this tool.
    #   gate_after_use     — Default: false — When true, requires user approval before the agent proceeds after using this tool.
    #   keep_to_context    — Default: true — When true, the tool's usage is added to the agent's session context.
    #   show_output        — Default: false — When true, the output from this tool is sent to the user interface.
    #   no_agent_response  — Default: false — When true, the agent does not generate a response after using this tool.
    tools:
      <tool_name>:
        gate_before_use: false
        gate_after_use: false
        keep_to_context: true
        show_output: false
        no_agent_response: false
```

config.yaml

```yaml
# ── Global Settings ──


# ── Default Provider / Model (used when agent has none) ──
global:
  default_agent: "BradiBot"
  default_model: "LMStudio/Qwen3.6-35b-general"

# ── Providers ──
# List of providers identifiers.
# Fields:
#   - type: the type of the provider, used to determine how to make requests to it.
#   - base_url: the base url for the provider's API, used to make requests to it.
#   - api_key (only when needed): the api key for the provider, used to authenticate requests to it
#   - models: the list of models available for this provider, each with its own configuration (see below).

# ── Model Configurations (each has full defaults) ──
# Fields:
#   - provider: which provider to use for this model (must be defined in the providers section)
#   - id: the model id to use when making requests to the provider
#   - temperature: (optional) overrides the default temperature for this model
#   - max_tokens: (optional) overrides the default max_tokens for this model
#   - context_tokens: (optional) the context window size of the model, used for memory management
#   - top_p: (optional) overrides the default top_p for this model
#   - top_k: (optional) overrides the default top_k for this model
#   - min_p: (optional) overrides the default min_p for this model
#   - presence_penalty: (optional) overrides the default presence_penalty for this model
#   - repetition_penalty: (optional) overrides the default repetition_penalty for this model
#   - enable_thinking: (optional) if true, the model will use thinking flags in the responses to indicate its internal thought process

providers:
  LMStudio:
    type: "openai_compatible"
    base_url: "http://127.0.0.1:1234/v1/chat/completions"
    models:
      Qwen3.6-35b-general:
        id: "qwen3.6-35b-a3b"
        temperature: 0.7
        max_tokens: 4096
        max_context_tokens: 250000
        top_p: 0.8
        top_k: 20
        min_p: 0.0
        presence_penalty: 1.5
        repetition_penalty: 1.0
        enable_thinking: false
      Qwen3.6-35b-reasoning:
        id: "qwen3.6-35b-a3b"
        temperature: 1
        max_tokens: 4096
        max_context_tokens: 250000
        top_p: 1.0
        top_k: 40
        min_p: 0.0
        presence_penalty: 2.0
        repetition_penalty: 1.0
        enable_thinking: false
      Qwen3.6-35b-reasoning-thinking:
        id: "qwen3.6-35b-a3b"
        temperature: 0.6
        max_tokens: 4096
        max_context_tokens: 250000
        top_p: 0.95
        top_k: 20
        min_p: 0.0
        presence_penalty: 0.0
        repetition_penalty: 1.0
        enable_thinking: true
      Qwen3.6-27b-general:
        id: "qwen3.6-27b"
        temperature: 0.7
        max_tokens: 4096
        max_context_tokens: 120000
        top_p: 0.8
        top_k: 20
        min_p: 0.0
        presence_penalty: 1.5
        repetition_penalty: 1.0
        enable_thinking: false
      Qwen3.6-27b-reasoning-thinking:
        id: "qwen3.6-27b"
        temperature: 0.6
        max_tokens: 4096
        max_context_tokens: 120000
        top_p: 0.95
        top_k: 20
        min_p: 0.0
        presence_penalty: 0.0
        repetition_penalty: 1.0
        enable_thinking: true
  Google:
    type: "openai_compatible"
    base_url: "https://generativelanguage.googleapis.com/v1beta"
    api_key: "AIzaSyCNqd11V1BCL10WlWhQ-R85vZQDu3YdJOc"
    models:
      Gemini:
        id: "gemini-3.1-flash-lite-preview"

# ── Agents config ──
# Fields:
#   - working_directory: this is the directory where the agent will save its own files and has the base context. It should be unique for each agent to avoid conflicts. The path is relative to the root of the project.
#   - shared_directories: (optional) if specified any, those would be the directories shared between multiple agents. This is useful for collaboration between agents. The paths are relative to the root of the project.
#   - telegram_token: (optional) if specified, the agent will send and receive messages from that telegram bot.
#     Notes:
#       - It allows the user to message the agent without the command line interface.
#       - Make sure to keep the token secure and do not share it with anyone.
#       - User callable tools will be automatically dispatched to be executed without llm calls.
#   - streaming: (optional) if set to true, the agent will use streaming when writing messages.
#   - summarize_sessions_on_startup: (optional) if set to true, the agent will write to memory last session key information of the conversation in the "Sessioni chiuse (non promosse)" section.
#   - load_shared_context: (optional) if set to true, the agent will load context from the shared context directory. This is useful for global knowledge.
#   - load_previous_sessions_on_startup: (optional) if set to true, the agent will load previous sessions when starting up.

# ── Agents models ──
# Fields:
#   - model: specifies which model from the above list the agent uses
#   - fallback_model: (optional) if specified, this model will be used if the main model fails for any reason (e.g. API error, rate limit, etc.)

# ── Agents tools ──
# Here we can specify which tools each agent has access to
# Only tools specified here will be available to the agents
# Allowed flags (all flags are set false by default):
#   - gate_after_use: This means that after web_search tool is used, the agent will be gated and require user approval before it procedes with any further actions. This is a safety measure

agents:
  BradiBot:
    model: "LMStudio/Qwen3.6-35b-general"
    fallback_model: "Google/Gemini"
    working_dir: "agents/BradiBot"
    shared_dirs: 
      - "shared/ResearchResults"
    telegram_token: "8633952940:AAH_lwAS5CcXjBM8HlC5r7BPVU6tiVtfi60"
    streaming: true
    summarize_sessions_on_startup: true
    load_shared_context: true
    tools:
        search_web:
          gate_after_use: true
        search_file:
        search_session:
        read_file:
        write_file:
  ResearchBot:
    model: "Google/Gemini"
    working_dir: "agents/ResearchBot"
    shared_dirs: 
      - "shared/ResearchResults"
    load_shared_context: true
    tools:
        search_web:
          gate_after_use: false
```
