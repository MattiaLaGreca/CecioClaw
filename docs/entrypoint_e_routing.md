# Entrypoint Interno, Routing e Log a 3 Livelli

> Specifica di come i messaggi e i comandi attraversano `EventRouter`, `CommandRouter` e il sistema di osservabilità.

---

## 1. Ricezione e Routing degli Eventi (`EventRouter`)
- `EventRouter` (`core/channels/event_router.py`) mantiene una mappa thread-safe `_engines: Dict[str, CecioEngine]` indicizzata per `agent_name` ed espone gli helper di sola lettura `list_agents()` e `get_agent_summary(agent_name)`.
- `EventRouter` e `CommandRouter` sono **agnostici rispetto ai canali**: ogni canale decide autonomamente verso quale agente instradare l'input e gestisce i propri comandi locali prima di invocare `dispatch_input(agent_name, text, channel, reply_callback, gate_callback)`.
- In questo modo **CLI, Telegram e Web condividono la stessa sessione attiva dell'agente**, con turni serializzati per singolo agente tramite `_turn_lock` e `AgentConcurrencyQueue`, mentre agenti distinti operano in parallelo.

---

## 2. Comandi di Sistema vs Messaggi (`CommandRouter`)
Prima del loop ReAct, `CommandRouter` (`core/engine/commands.py`) intercetta i comandi di runtime/sessione prefissati con `/` validi su tutti i canali (mai esposti agli agenti):
- **Gestione sessione, modello e contesto**: `/modello [provider/modello]`, `/nuova_sessione`, `/compatta`, `/riassumi`, `/consolida`, `/ragionamento [on|off|auto]`, `/strumenti [on|off]`, `/stato [debug|contesto|memoria]`, `/aiuto`.
- **Controllo esecuzione e sistema**: `/ferma`, `/riprova`, `/riavvia`, `/ricarica`. *(I comandi propri del terminale `/agente`, `/disconnetti` e `/chiudi` vivono in `CLIChannel` e non nel core.)*
- **Comandi out-of-band durante il ReAct**: i comandi sicuri marcati `allow_during_turn=True` in `CommandRouter` (`/ferma`, `/riavvia`, `/stato`, `/aiuto`, `/ragionamento`, `/strumenti`) bypassano `AgentConcurrencyQueue` e `_turn_lock` in `CecioEngine.process_input()`, così rispondono subito su tutti i canali anche mentre un turno ReAct è in corso. I comandi che mutano contesto/sessione/modello (`/nuova_sessione`, `/compatta`, `/riassumi`, `/consolida`, `/modello`, `/riprova`, `/ricarica`) e i tool diretti restano serializzati sul lock del turno.
- **Invocazione diretta tool**: i tool abilitati per l'agente in `config.yaml` con `user_command=True` (inclusi `/promemoria`, `/automazione`, `/battito`, `/cerca_memoria`, `/leggi_file`, `/scrivi_file`, `/esplora_cartella`, `/delega`) possono essere richiamati direttamente da slash command e restituire azioni interattive agnostiche al canale (`InteractiveAction`).
- Se l'input non inizia con `/` (o non è un comando riconosciuto), passa a `EngineExecutor.process_input(...)`.

---

## 3. Architettura dei Log a 3 Livelli
CecioClaw separa rigorosamente i flussi informativi (`core/common/logger.py` e `core/common/debug_channel.py`):
1. **Livello 1 — Console Server & File (`logs/`)**: log tecnico completo (`DEBUG`/`INFO`), stacktrace, dettagli di configurazione.
2. **Livello 2 — `DebugChannel` (`debug_channel` in `config.yaml`)**: notifiche semaforo sintetiche su `terminal`, `telegram` o `file`:
   - `🟡` avvio turno, `🟢` fine turno (durata, TTFT, tok/s, token), `⚠️` alert critici, `🛡️` gate autorizzazione.
3. **Livello 3 — Canale Utente**: solo risposte conversazionali pulite ed esiti espliciti dei comandi (nessun log tecnico mescolato al testo).

---

## 4. Diagramma del Flusso di Routing

```mermaid
flowchart TD
    IN["Messaggio da Canale (CLI / Telegram / Web)"] --> ER["EventRouter.dispatch_input()"]
    ER --> ENG["CecioEngine condiviso (per agent_name)"]
    ENG --> CMD{"Inizia con / ?"}
    CMD -->|"Comando sistema / tool diretto"| CR["CommandRouter.route()"]
    CMD -->|"Prompt conversazionale"| EX["EngineExecutor._react_loop()"]
    EX -.-> DBG["Livello 2: DebugChannel (🟡 / 🟢 / ⚠️ / 🛡️)"]
    EX --> OUT["Livello 3: Risposta pulita al Canale"]
```

---

## 5. Riferimenti nel Codice
- Router eventi: `core/channels/event_router.py` (`EventRouter`)
- Router comandi: `core/engine/commands.py` (`CommandRouter`)
- Coda concorrenza per agente: `core/engine/concurrency.py` (`AgentConcurrencyQueue`)
- Canale di debug & logging: `core/common/debug_channel.py`, `core/common/logger.py`
