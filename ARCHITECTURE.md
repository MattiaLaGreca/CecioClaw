# Architettura e Gateway Documentale — CecioClaw

> **Hub Centrale di Architettura**  
> Questo file è l'indice unico dell'architettura barebone di CecioClaw.  
> Ogni documento collegato descrive un singolo sottosistema in modo essenziale, basato sul codice reale.

---

## 1. Visione e Invarianti di Sistema
- **Scopo**: Harness leggero per agenti AI locali (modelli compatti) e cloud di fallback, orientato a task rapide, automazioni e workflow quotidiani.
- **Cuore Unico (Headless Daemon)**: Un singolo processo centrale (`core/main.py`) governa canali, router eventi, engine e scheduler.
- **Sessione Unica Continua**: Ogni agente mantiene una sessione continua cross-canale (CLI, Telegram, Web), salvata in `.jsonl`.
- **Sicurezza & Sandboxing**: `PathGuard` / `SecurityService` impongono percorsi relativi, gate interattivo (`gate_timeout_seconds: 120`), prompt di sistema immutabili e sandbox copy-on-demand.
- **Zero-Token & Efficienza Contesto**: Direttiva `<no_output>` filtrata fuori da `<think>`, system prompt congelato per la KV-cache e compattazione automatica a 2 fasi.

---

## 2. Gateway ai Moduli Documentati

| Modulo / Argomento | Documento | Stato | Contenuto Principale |
| :--- | :--- | :--- | :--- |
| **Processo Base** | [docs/processo_base.md](docs/processo_base.md) | Completo | Bootstrap (`core/main.py`), ciclo di vita del demone, config hot-reload e shutdown. |
| **Canali (I/O)** | [docs/canali.md](docs/canali.md) | Completo | `BaseChannel`, `ChannelManager`, CLI/IPC TCP (`/agente`, `/disconnetti`, `/chiudi`), Telegram Multi-Bot e Web Station (`WebChannel`). |
| **Entrypoint & Routing** | [docs/entrypoint_e_routing.md](docs/entrypoint_e_routing.md) | Completo | `EventRouter`, `CommandRouter` (`/stato`, `/ferma`, `/nuova_sessione`, `/compatta`, ecc.), sessione continua e `DebugChannel`. |
| **Engine & Memoria** | [docs/engine_e_memoria.md](docs/engine_e_memoria.md) | Completo | `CecioEngine`, loop ReAct (`EngineExecutor`), `ContextBuilder`, compaction a 2 fasi, `SessionWriter`, `MemoryManager` + `SessionSummarizer`. |
| **Tool, Sandbox & Modelli** | [docs/tools_e_modelli.md](docs/tools_e_modelli.md) | Completo | `ToolDispatcher`, `core/system_tools/` (8 thin adapter) vs `tools/`, `WorkspaceFileService`, `SecurityService`/`SandboxManager`, `ProviderRouter`. |
| **Delega & Reflex** | [docs/deleghe_e_reflex.md](docs/deleghe_e_reflex.md) | Completo | `SubagentRunner`, isolamento dei worker, guardrail di delega e classificatore rapido System 1 basato su Laya. |
| **Scheduler & Automazioni** | [docs/scheduler.md](docs/scheduler.md) | Completo | `BackgroundScheduler`: timer deterministici (`state/timers.json`), routine (`routines.yaml`) e heartbeat (`heartbeat.yaml`). |
| **Roadmap & Backlog** | [docs/roadmap.md](docs/roadmap.md) | Riferimento | Evoluzioni future pianificate (SQLite FTS5, worker effimeri, diagnostica, micro-webhook). |

---

## 3. Vista d'Insieme End-to-End

```mermaid
flowchart LR
    CFG["config.yaml + templates/"] -.-> DAEMON["Processo Base (core/main.py)"]

    subgraph I/O ["Canali & Impulsi"]
        CLI["CLI / IPC (--cli)"]
        TG["Telegram Multi-Bot"]
        WEB["Web Station (FastAPI :8055)"]
        SCH["BackgroundScheduler"]
    end

    subgraph CORE ["Cuore & Routing"]
        ER["EventRouter + CommandRouter"]
        ENG["CecioEngine + EngineExecutor"]
        CTX["ContextBuilder + MemoryManager"]
    end

    subgraph EXEC ["Esecuzione & Inferenza"]
        DISP["ToolDispatcher + SecurityService"]
        PROV["ProviderRouter + OpenAICompatibleProvider (LM Studio / Cloud / CecioLLM)"]
        SBX["SandboxManager (sandboxes/)"]
    end

    CLI & TG & WEB --> ER
    SCH --> ER
    ER --> ENG
    ENG <--> CTX
    ENG --> DISP
    ENG --> PROV
    DISP --> SBX
```

---

## 4. Mappa Essenziale del Repository
- **`core/`**: Motore e servizi core (`main.py`, `channels/`, `deploy/`, `engine/`, `providers/`, `dispatcher/`, `system_tools/`, `filesystem/`, `security/`, `sandbox/`, `scheduler/`, `memory/`, `subagents/`, `config/`, `common/`).
- **`tools/`**: Tool utente estendibili disaccoppiati in repository git standalone (`chiedi_oracolo`, `fetch_web_page`, `finanza`, `web_search`).
- **`templates/`**: Template canonici (`config.template.yaml`, `routines.template.yaml`, `heartbeat.template.yaml`).
- **`docs/`**: Documentazione modulare + server interattivo (`docs/server.py`).
- **`test/`**: Test suite deterministica (`test/unit/`, `test/integration/`, `test/benchmarks/`).
- **Directory runtime locali (escluse da git)**: `agents/`, `main_workspace/`, `sandboxes/`, `sessions/`, `state/`, `logs/`, `.backups/`.
