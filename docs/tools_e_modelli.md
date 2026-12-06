# Tool, Sicurezza/Sandbox e Modelli

> Specifica del sistema di plugin (`ToolDispatcher`), confini di sicurezza (`SecurityService`, `SandboxManager`) e orchestrazione provider esterni (`ProviderRouter`, `OpenAICompatibleProvider`).

---

## 1. Tool System (`ToolDispatcher` + `BaseTool`)
- `ToolDispatcher` (`core/dispatcher/dispatcher.py`) e `tool_loader.py` scoprono automaticamente tutte le sottoclassi di `BaseTool` cercando `tool.py` in due radici (con precedenza alla prima):
  1. **`core/system_tools/`** — Gli 8 thin-adapter nativi sopra i servizi core di CecioClaw: `automazione`, `battito`, `cerca_memoria`, `delega`, `esplora_cartella`, `leggi_file`, `promemoria`, `scrivi_file` (senza logica di dominio interna, che risiede in `core/memory/`, `core/filesystem/`, `core/scheduler/`, `core/subagents/`).
  2. **`tools/`** — Plugin utente estendibili disaccoppiati in repository git standalone (`chiedi_oracolo`, `fetch_web_page`, `finanza`, `web_search`): importano esclusivamente l'SDK pubblico esposto da `core.dispatcher` (`core/dispatcher/sdk.py`: `BaseTool`, `ToolResult`, `ToolExecutionContext`, `PluginSecurityError`, `assert_sandbox_safe`, `get_agent_allowed_dirs`, `normalize_tool_arguments`) senza accedere a moduli interni di `core.*` o a `config.yaml`. `chiedi_oracolo` e `finanza` usano configurazioni autonome dedicate (`tools/chiedi_oracolo/config.yaml` multi-protocollo `gemini_native`/`openai_compatible`/`anthropic`, `tools/finanza/config.yaml`).
- Il dispatcher genera gli schemi OpenAI Function Calling per agente (`get_tools_schema(agent_name, depth)`), gestendo alias, flag `ephemeral`/`keep_to_context`/`no_agent_response` e anti-ricorsione dichiarativa (`allow_in_subagents: false`, `subagents.max_depth: 1`, `core/subagents/runner.py`).

---

## 2. Sicurezza (`PathGuard` / `SecurityService`) e Sandbox
- **Percorsi relativi & Perimetro (`core/common/paths.py`, `core/security/security_guard.py`, `core/security/security_service.py`)**:
  - `PathGuard` / `SecurityGuard` impongono percorsi relativi, bloccano path traversal e proteggono i file di sistema immutabili (`instructions.md`, `agent.md`, `identity.md`, `subagent_directive.md`) e i `forbidden_paths` di `config.yaml`.
  - L'accesso fuori dal perimetro consentito dell'agente (`working_dir`, `shared_dirs`, `allowed_dirs`, o `system_access: true`) richiede approvazione tramite **Gate Interattivo** (`gate_timeout_seconds: 120`, con `SecurityEscalationRequired`) e genera backup pre-edit automatici in `.backups/pre_edit/`.
- **Sandbox Copy-on-Demand (`core/sandbox/manager.py`, `runner.py`)**:
  - `SandboxManager` gestisce sandbox isolate (`sandboxes/sb_<id>/`) per test e Web Station. La sandbox **non è un canale**: è un ambiente di test che esegue il motore core condiviso (`EngineExecutor`) su un `ToolExecutionContext` isolato (`is_sandbox=True`), senza acquisire `AgentConcurrencyQueue` di produzione né emettere notifiche o snapshot di produzione.
  - Il workspace sandbox parte vuoto e clona file di produzione al volo solo on-demand (`copy_on_demand`), senza mai alterare i file reali.

---

## 3. Provider Esterni (`core/providers/`)
- **`ProviderRouter` (`core/providers/router.py`)** + **`OpenAICompatibleProvider` (`core/providers/openai.py`)**:
  - Sincronizzati da `config.yaml` (`sync_from_config`) per instradare le richieste verso endpoint HTTP OpenAI-compatible esterni (LM Studio, Google Gemini OpenAI endpoint, OpenAI, o il futuro servizio dedicato `ceciollm`) in base a `model_key` (`provider/modello`) e `SamplingProfile`.
  - Se il provider primario fallisce ed è configurato un `fallback_model`, esegue **fallback automatico** con iniezione di un banner informativo idempotente.

---

## 4. Diagramma Tool, Sicurezza e Modelli

```mermaid
flowchart LR
    ENG["EngineExecutor"] -->|"tool_call"| DISP["ToolDispatcher"]
    DISP -->|"core/system_tools/ + tools/"| SEC["SecurityService / PathGuard"]
    SEC -->|"Dentro perimetro"| RUN_T["Esecuzione Tool (ToolResult)"]
    SEC -->|"Fuori perimetro"| GATE["Gate Approvazione (120s) / Sandbox Copy-on-Demand"]

    ENG -->|"completion"| PR["ProviderRouter"]
    PR -->|"Primario"| LOCAL["OpenAICompatibleProvider (LM Studio / CecioLLM)"]
    PR -->|"Fallback"| CLOUD["OpenAICompatibleProvider (Cloud / Alternativo)"]
```

---

## 5. Riferimenti nel Codice
- Dispatcher, SDK Plugin & Loader: `core/dispatcher/__init__.py`, `core/dispatcher/sdk.py`, `core/dispatcher/dispatcher.py`, `core/dispatcher/tool_loader.py`, `core/dispatcher/tool_arguments.py`, `core/dispatcher/base_tool.py`
- Sicurezza & Sandbox: `core/security/security_service.py`, `core/security/security_guard.py`, `core/security/context.py`, `core/common/paths.py`, `core/sandbox/manager.py`, `core/sandbox/runner.py`
- Subagenti: `core/subagents/runner.py`
- Reflex Layer: `core/engine/reflex_layer.py`
- Provider: `core/providers/` (`base.py`, `router.py`, `openai.py`)
- Specifica deleghe e Reflex: `docs/deleghe_e_reflex.md`
