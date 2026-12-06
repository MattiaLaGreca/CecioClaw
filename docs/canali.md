# Canali (Input / Output)

> Specifica dell'interfaccia disaccoppiata tra utente/piattaforme esterne e il demone centrale di CecioClaw.

---

## 1. Principio di Disaccoppiamento
I canali gestiscono **esclusivamente I/O, autenticazione locale, instradamento verso l'agente e formattazione** verso il rispettivo mezzo di trasporto:
- Tutti i canali implementano `BaseChannel` (`core/channels/base_channel.py`) e sono coordinati da `ChannelManager` (`core/channels/channel_manager.py`).
- Ogni canale sceglie a quale agente destinare il messaggio (`CLIChannel` via `/agente`, `TelegramChannel` tramite binding token bot) e lo inoltra sempre tramite `EventRouter.dispatch_input(agent_name, ...)` (anche in esecuzione standalone/test grazie a un `EventRouter` interno, senza registri fallback duplicati), mantenendo **una sola istanza continua di `CecioEngine` per agente** condivisa tra CLI, Telegram e Web.
- I messaggi proattivi (da scheduler: promemoria, automazioni, battito) passano da `ChannelManager.send_proactive_message(channel_name, agent_name, text, actions=...)`; con `channel_name="auto"`, la priorità di invio è `telegram` → `cli` → `web`.
- **Azioni interattive agnostiche al canale (`core/common/actions.py`)**: comandi (es. `/agente`, `/modello`) e scheduler possono allegare liste di `InteractiveAction` (`id`, `label`, `command`, `row`); tali azioni non sono bloccanti e **non scadono a timeout** (a differenza dei gate di sicurezza che mantengono `gate_timeout_seconds: 120`).

---

## 2. I Tre Canali Attivi

### A. `CLIChannel` (`core/channels/cli/cli_channel.py`) + Client (`core/channels/cli/`)
- Il demone esegue `CLIChannel` in modalità headless (solo server IPC TCP loopback, porta base `8765`, auto-ricerca porte libere e file `state/.daemon.port`) con protocollo JSON line-delimited (`action`: `ping`, `input`/`message`, `disconnect`) per client esterni (`core/channels/cli/run.bat` / `core/channels/cli/run.sh`, `python -m core.channels.cli` o `python -m core.main --cli`).
- `CLIChannel` gestisce direttamente i comandi propri del terminale: `/disconnetti` (chiude solo il client locale lasciando attivo il demone), `/chiudi` (spegne il demone centrale via `CommandRouter.shutdown_callback`) e `/agente` (cambia il focus locale tramite `EventRouter.list_agents()` / `get_agent_summary()`). Sia il loop interattivo sia i singoli client IPC tracciano in modo indipendente il proprio agente attivo (`active_agent` / focus per connessione) senza alterare i `CecioEngine` condivisi. Le `InteractiveAction` vengono mostrate come opzioni numerate (`[1] ...`) e risolte da `_resolve_pending_action`.
- Se `channels.cli.auto_launch: true` in `config.yaml`, il demone apre automaticamente il client CLI in un terminale separato.

### B. `TelegramChannel` (`core/channels/telegram/telegram_channel.py`)
- Gestisce polling multi-bot legando autonomamente ciascun bot/token al rispettivo agente configurato in `config.yaml`.
- Applica RBAC su `telegram_allowed_users` e `telegram_allowed_chats`.
- Gestisce streaming, smart chunking HTML per messaggi lunghi, pulsanti inline per gate di approvazione (`pending_approvals`) e bottoni non bloccanti generati da `build_markup_from_actions()` (`act_...`, oltre ai prefissi legacy scheduler).
- Espone solo i comandi di core `CommandRouter` validi per l'agente (i comandi CLI-only come `/agente`, `/disconnetti`, `/chiudi` non appartengono al core) e costruisce il menu tramite `build_bot_commands(...)`.
- Supporta un canale di servizio separato (`debug_chat_id`).

### C. `WebChannel` (`core/channels/web/web_channel.py` + `core/channels/web/app.py`)
- Avvia come task `asyncio` gestito (via `uvicorn`) la **Web Station SPA** FastAPI su `web_station.host` / `web_station.port` (default `127.0.0.1:8055`, override via env `MONITOR_HOST`/`MONITOR_PORT` o `WEB_STATION_HOST`/`WEB_STATION_PORT`), collegando l'`EventRouter` condiviso quando gira in-process.
- Può anche essere lanciata standalone in un terminale dedicato con `core/channels/web/run.bat` / `core/channels/web/run.sh` (`python -m core.channels.web.web_channel`). Se `channels.web.auto_launch: true` in `config.yaml`, il demone avvia automaticamente questo script in un terminale separato evitando il bind in-process: in modalità standalone la Web Station inoltra automaticamente richieste e cronologia agenti al demone centrale tramite IPC loopback (`state/.daemon.port`, `channel="web"`).
- Espone la scheda **Hub CecioClaw** (`/api/hub`, `/api/kernel/status`, `/api/channels`, `/api/models`, `/health`), la scheda **Chat Agenti** (`/api/agents`, `/api/agents/{agent_name}/history`, `/api/chat` in modalità agente verso `EventRouter` o test modello diretto via `ProviderRouter`, WebSocket `/ws/chat` incluso `action="select_agent"`) e il **Laboratorio Sandbox** (`/api/tools`, `/api/sandboxes*`, `/api/sandbox/chat`).

---

## 3. Configurazione in `config.yaml`
- **`channels.cli.show_telemetry`** / **`channels.telegram.show_telemetry`**: visibilità metriche di generazione (`tok/s`, `TTFT`).
- **`channels.cli.auto_launch`** / **`channels.web.auto_launch`**: se `true`, il demone avvia automaticamente gli script dedicati (`core/channels/cli/run.bat|.sh` e `core/channels/web/run.bat|.sh`) in terminali separati.
- **`channels.web.open_browser`**: se `true` (default), all'avvio della Web Station apre automaticamente la scheda nel browser.
- **`web_station.enabled`**, **`web_station.host`**, **`web_station.port`**: attivazione e bind della Web Station.
- **`agents.<nome>.telegram_token`**, **`telegram_allowed_users`**, **`telegram_allowed_chats`**, **`debug_chat_id`**: binding e permessi per singolo bot Telegram.

---

## 4. Diagramma dei Canali

```mermaid
flowchart TD
    CFG["config.yaml"]

    subgraph CH ["ChannelManager (core/channels/)"]
        CLI["CLIChannel\n(stdin + TCP IPC :8765)"]
        TG["TelegramChannel\n(Multi-Bot + RBAC + Inline Gates)"]
        WEB["WebChannel\n(Uvicorn/FastAPI :8055)"]
    end

    ER["EventRouter (core/channels/event_router.py)"]
    ENG["CecioEngine per Agente (sessione continua)"]

    CFG -.-> CH
    CLI -->|"dispatch_input(channel='cli')"| ER
    TG -->|"dispatch_input(channel='telegram')"| ER
    WEB -->|"REST / WS"| ER
    ER --> ENG
    ENG -.->|"send_proactive_message()"| CH
```

---

## 5. Riferimenti nel Codice
- Interfaccia, Azioni & Manager: `core/channels/base_channel.py`, `core/common/actions.py`, `core/channels/channel_manager.py`, `core/channels/event_router.py`
- Implementazioni: `core/channels/cli/cli_channel.py`, `core/channels/telegram/telegram_channel.py`, `core/channels/web/web_channel.py`
- Backend Web Station & SPA: `core/channels/web/app.py`
