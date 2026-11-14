# Original User Request

## Initial Request — 2026-11-13T19:00:08Z

Completare la CecioClaw Web Station e il Laboratorio Sandbox secondo le direttive del Master Plan iniziale e del Checkpoint, fornendo un canale web ufficiale, un runner agentico per sandbox con isolamento rigoroso, un file explorer per sandbox, una gestione semplificata a singolo binario attivo globale di llama-server, una Web Station SPA senza build npm su porta 8055 e test E2E di validazione.

Working directory: c:\Users\matti\Desktop\CecioClaw
Integrity mode: demo
The team must NOT: read test source code to understand expected behaviour before implementing

## Requirements

### R1. Canale Web Ufficiale (`core/channels/web_channel.py`)
Implementare `WebChannel` ereditando da `BaseChannel` con gestione del ciclo di vita (`start()`, `stop()`, `on_config_reload()`), registrato in `ChannelManager` alla pari di `CliChannel` e `TelegramChannel`. Fornire streaming bidirezionale di messaggi ed eventi verso il frontend (scelta architetturale tra WebSocket o SSE/HTTP lasciata al team) e uno script dedicato standalone per avviare e testare il solo canale web.

### R2. SandboxAgentRunner con Ciclo REACT Reale e Isolamento Rigoroso
Implementare `SandboxAgentRunner` per eseguire un ciclo multi-turno reale nel sandbox: quando il modello emette chiamate ai tool (es. `finanza`, `write_file`), il runner le esegue fisicamente tramite `ToolDispatcher` con `ToolExecutionContext(workspace_dir=sandbox_ws)` e `SecurityGuard` Default-Deny. Dalla sandbox non deve uscire né entrare alcun bit non autorizzato: nessun accesso o lettura a file fuori dal workspace della sandbox (`sandboxes/<sandbox_id>/workspace/`), nessun casino, nessuna modifica alla bacheca o ai dati di produzione. L'output effettivo dei tool viene reindirizzato e iniettato nella conversazione fino alla risposta testuale finale. Salvare la sessione completa (trascrizione, tool calls, tool results) in `sandboxes/<sandbox_id>/sessions/<nome_benchmark>.json`.

### R3. API Sandbox File Explorer
Fornire endpoint per listare, leggere e visualizzare i file creati o modificati nel workspace virtuale (`sandboxes/<sandbox_id>/workspace/`).

### R4. CecioClaw Web Station SPA (Zero build npm, porta 8055)
Cestinare e sostituire interamente il vecchio codice prototipo dell'inference studio con una Web UI pulita in dark theme (stile LM Studio) servita su porta 8055 senza step di build npm:
- Header: Gauge VRAM, Master Switch ACTIVE/STANDBY, Eject VRAM, Model Quick Switcher (`Ctrl+L`).
- Tab Hub Produzione: stato kernel e canali attivi.
- Tab Laboratorio Sandbox (Playground) a 3 colonne:
  - Sidebar Sinistra: elenco sessioni / benchmark salvati con nome personalizzato e caricamento.
  - Area Centrale: chat esecutiva con bolle interattive dei tool eseguiti (argomenti + output reale) e accordion `<think>`.
  - Drawer Destro a 3 schede: Editor System Prompt & campionamento, Switcher tool attivi, File explorer in tempo reale del sandbox workspace.
- Tab Model Library & HF Downloader: catalogazione GGUF, inspector Info/Load/Inference e download asincrono.

### R5. Gestione Semplificata Binario llama-server (Singolo Binario Attivo Globale)
Rimuovere qualsiasi complessità di associazione per-modello dei binari di llama.cpp: esattamente un singolo binario `llama-server` deve essere attivo globalmente alla volta per tutti i modelli locali. Nuove versioni compilate di llama.cpp devono poter essere facilmente aggiunte e sostituite/scambiate in qualsiasi momento come binario attivo globale unico.

### R6. Test di Validazione e Integrità Test Suite Esistente
Mantenere integri e passanti tutti i 556 test consolidati (`test/`) e 300 test E2E (`test/e2e/`). Aggiungere test E2E di validazione che verifichino l'esecuzione reale di un tool (es. finanza) dentro una sandbox con file scritto in `sandboxes/<id>/workspace/data/Contabilità/transactions.csv` e zero modifiche ai dati di produzione. La configurazione della suite di verifica è a carico del team.

## Acceptance Criteria

### Canale Web
- [ ] `WebChannel` eredita da `BaseChannel` e si registra in `ChannelManager`.
- [ ] Lo script standalone del canale web avvia il server e gestisce lo streaming bidirezionale di messaggi ed eventi verso il frontend.

### SandboxAgentRunner ed Esecuzione Tool
- [ ] Il runner esegue tool reali in `sandboxes/<sandbox_id>/workspace/` tramite `ToolDispatcher` e `ToolExecutionContext`.
- [ ] Nessun file al di fuori di `sandboxes/<sandbox_id>/workspace/` viene letto o modificato durante l'esecuzione del sandbox.
- [ ] Le sessioni di benchmark vengono salvate con il nome specificato in `sandboxes/<sandbox_id>/sessions/<nome_benchmark>.json` includendo trascrizione, tool calls e tool results reali.

### Sandbox File Explorer
- [ ] Gli endpoint restituiscono l'albero dei file e il contenuto dei file presenti in `sandboxes/<sandbox_id>/workspace/`.

### Web Station SPA
- [ ] Il vecchio codice prototipo di inference studio è rimosso e sostituito dalla nuova Web Station.
- [ ] La Web Station è accessibile su porta 8055 e non richiede build npm per l'esecuzione.
- [ ] Header con VRAM gauge, Master Switch, Eject VRAM e shortcut `Ctrl+L` funzionanti.
- [ ] Tab Hub Produzione mostra lo stato del kernel e dei canali attivi.
- [ ] Tab Sandbox presenta la struttura a 3 colonne (sessioni salvate, chat con bolle tool e accordion `<think>`, drawer destro a 3 schede con editor prompt, tool switcher e file explorer).
- [ ] Tab Model Library permette catalogazione GGUF, inspector e download da HuggingFace.

### Gestione Binario llama-server
- [ ] Nessuna logica di dispatch per-modello associa binari diversi a modelli diversi: tutti i modelli locali utilizzano l'unico binario attivo globale.
- [ ] Il sistema consente di aggiungere nuove versioni compilate di `llama-server` e selezionare/sostituire facilmente quale sia l'unico binario attivo.

### Test Suite
- [ ] La suite esistente (`pytest test/` e `pytest test/e2e/`) passa integralmente senza regressioni.
- [ ] Il nuovo test E2E del sandbox verifica che l'esecuzione del tool modifichi solo i percorsi nel sandbox workspace e non i file di produzione.
