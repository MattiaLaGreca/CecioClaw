# 🐾 CecioClaw — Registro di Audit Architetturale & Backlog di Remediation

Questo documento rappresenta il **Living Document** ufficiale per l'audit architetturale e la rifinitura pezzo per pezzo di CecioClaw.
Registra la scomposizione tridimensionale dell'intero sistema, lo stato di avanzamento per ciascun micro-blocco, le decisioni prese insieme a Mattia, il debito tecnico identificato e il backlog di fix da implementare in modalità batch post-audit.

> [!IMPORTANT]
> **Promemoria Operativo per la Configurazione**:
> Ogni singolo cambiamento, nuovo parametro o modifica applicata a `config.yaml` **deve essere tassativamente commentato e riportato anche in `config_template.yaml`** (all'interno dei relativi blocchi semantici `<DOC:...>`), garantendo la perfetta sincronizzazione tra il template di sistema e il file di runtime.

---

## 1. La Matrice Tridimensionale dell'Audit

L'audit analizza il sistema attraverso 3 lenti interconnesse:
1. **La Base (Micro-Blocchi Funzionali Atomici)**: 24 micro-blocchi distribuiti su 7 strati fondazionali ordinati in logica **Bottom-Up**.
2. **I File e i Moduli (Struttura Fisica del Codice)**: Come i singoli file (`core/`, `tools/`, `agents/`, `config/`) convivono e cooperano in modo pulito e disaccoppiato.
3. **I Flussi Operativi (La Linfa Vitale)**: Le traiettorie end-to-end con cui il controllo e i dati attraversano il sistema:
   - **`[F1]` Flusso Reattivo Utente**: Canale (Telegram/CLI) $\to$ Reflex Layer $\to$ ContextBuilder $\to$ LLMClient $\to$ REACT Executor $\to$ Tool Loop $\to$ SessionWriter $\to$ Risposta Utente.
   - **`[F2]` Flusso Proattivo Temporale**: BackgroundScheduler $\to$ Timers (`timers.json`) / Routines (`routines.yaml`) / Heartbeat (`heartbeat.yaml`) $\to$ Esecuzione Agentica / Notifica Utente.
   - **`[F3]` Flusso Sotto-Task & Delega**: Parent REACT Loop $\to$ `delega_task` / `chiedi_oracolo` $\to$ Sandbox/Child Runner isolato $\to$ Sintesi Risultato $\to$ Parent Loop.
   - **`[F4]` Flusso Manutenzione & Chiusura**: Distillazione Sessione $\to$ Rolling Buffer Consolidation $\to$ Graceful Shutdown (`TaskTracker`).

---

## 2. Checklist Master di Avanzamento (24 Micro-Blocchi)

### Strato 1: Fondamenta I/O, OS & Sicurezza
- [x] **MB 1.1** — [I/O Asincrono Atomico & Gestione JSON](#mb-11--io-asincrono-atomico--gestione-json) (`core/common/async_io.py`, `core/common/json_repair.py`)
- [x] **MB 1.2** — [Normalizzazione OS & Percorsi Cross-Platform](#mb-12--normalizzazione-os--percorsi-cross-platform) (`core/common/path_resolver.py`, `core/common/os_helper.py`, `deploy/cecioclaw.service`)
- [x] **MB 1.3** — [SecurityGuard & Privilege Escalation](#mb-13--securityguard--privilege-escalation) (`core/security/security_guard.py`, `.backups/pre_edit/`)
- [x] **MB 1.4** — [Configuration & Template Engine](#mb-14--configuration--template-engine) (`core/config/read_config.py`, `core/config/validate_config.py`, `core/config/template_transfer.py`, `core/config/config_backup.py`, `config.yaml`)
- [x] **MB 1.5** — [TaskTracker & Graceful Shutdown](#mb-15--tasktracker--graceful-shutdown) (`core/common/task_tracker.py`, `core/common/logger.py`)

### Strato 2: Dispatcher & Strumenti Atomici
- [x] **MB 2.1** — [Dispatcher Core & BaseTool/ToolResult](#mb-21--dispatcher-core--basetooltoolresult) (`core/dispatcher/base_tool.py`, `core/dispatcher/dispatcher.py`, `core/dispatcher/tool_loader.py`, `core/dispatcher/tool_config.py`)
- [x] **MB 2.2** — [File Navigation Tools](#mb-22--file-navigation-tools) (`tools/read_file/`, `tools/write_file/`, `tools/list_directory/`)
- [x] **MB 2.3** — [Web Intelligence Tools](#mb-23--web-intelligence-tools) (`tools/web_search/`, `tools/fetch_web_page/`)
- [x] **MB 2.4** — [Delega Multi-Agente](#mb-24--delega-multi-agente) (`tools/delega/tool.py`, `core/subagents/runner.py`)
- [x] **MB 2.5** — [Oracolo Veloce (Fast Cloud Tool)](#mb-25--oracolo-veloce-fast-cloud-tool) (`tools/chiedi_oracolo/tool.py`)
- [x] **MB 2.6** — [Contabilità Personale (`finanza`)](#mb-26--contabilita-personale-finanza) (`tools/finanza/tool.py`, `tools/finanza/finance_tracker.py`, `main_workspace/data/Contabilità/`)
- [x] **MB 2.7** — [Tool di Interfaccia Temporale](#mb-27--tool-di-interfaccia-temporale) (`tools/timer/`, `tools/routine/`, `tools/heartbeat/`)

### Strato 3: Kernel Esecutivo, LLM Engine & Persistenza
- [x] **MB 3.1** — [ContextBuilder & KV Cache Stability](#mb-31--contextbuilder--kv-cache-stability) (`core/engine/context_builder.py`, `main_workspace/_context/`)
- [x] **MB 3.2** — [LLMClient, Mutex & Fallback Model](#mb-32--llmclient-mutex--fallback-model) (`core/engine/llm_client.py`)
- [x] **MB 3.3** — [Executor REACT Loop & Tool Execution](#mb-33--executor-react-loop--tool-execution) (`core/engine/executor.py`, `core/engine/engine_manager.py`)
- [x] **MB 3.4** — [Thinking Management (`<think>` Pruning)](#mb-34--thinking-management-think-pruning) (`core/engine/executor.py`, `core/engine/session_writer.py`)
- [ ] **MB 3.5** — [SessionWriter & Persistenza Unificata](#mb-35--sessionwriter--persistenza-unificata) (`core/engine/session_writer.py`, `sessions/{agent}/{session_id}.jsonl`)
- [ ] **MB 3.6** — [Telemetria, Token Estimator & Inspector](#mb-36--telemetria-token-estimator--inspector) (`core/engine/telemetry.py`, `core/engine/token_estimator.py`, `core/engine/context_inspector.py`)

### Strato 4: Reflex Layer (System 1)
- [ ] **MB 4.1** — [ModernBERT Classifier Engine](#mb-41--modernbert-classifier-engine) (`core/engine/reflex_layer.py`, `demo_laya.py`, `run_laya.bat`, `run_laya.sh`)
- [ ] **MB 4.2** — [Reflex Steering & Prompt Banner](#mb-42--reflex-steering--prompt-banner) (`core/engine/reflex_layer.py`, `core/engine/executor.py`)

### Strato 5: Memoria & Distillazione
- [ ] **MB 5.1** — [Distillazione delle Sessioni](#mb-51--distillazione-delle-sessioni) (`tools/summarize_session/tool.py`, `sessions/{agent}/{session_id}.summary.md`)
- [ ] **MB 5.2** — [Memory Consolidation & Ricerca Retrospettiva](#mb-52--memory-consolidation--ricerca-retrospettiva) (`core/memory/memory_manager.py`, `tools/cerca_memoria/tool.py`, `agents/{agent}/memory.md`)

### Strato 6: Proattività Temporale
- [ ] **MB 6.1** — [BackgroundScheduler, Timer & Routine](#mb-61--backgroundscheduler-timer--routine) (`core/scheduler/scheduler.py`, `timers.json`, `routines.yaml`)
- [ ] **MB 6.2** — [Heartbeat Multi-Agente](#mb-62--heartbeat-multi-agente) (`core/scheduler/scheduler.py`, `heartbeat.yaml`)

### Strato 7: Canali & Identità Agenti
- [ ] **MB 7.1** — [Canale CLI & Streaming Console](#mb-71--canale-cli--streaming-console) (`core/channels/cli_channel.py`, `core/channels/base_channel.py`, `core/channels/channel_manager.py`)
- [ ] **MB 7.2** — [Canale Telegram Multi-Bot & RBAC](#mb-72--canale-telegram-multi-bot--rbac) (`core/channels/telegram_channel.py`)
- [ ] **MB 7.3** — [Profili Agente & Specializzazione](#mb-73--profili-agente--specializzazione) (`agents/BradiBot/`, `agents/RiccBot/`, `agents/TalpaBot/`)

---

## 3. Schede di Audit Dettagliate

### MB 1.1 — I/O Asincrono Atomico & Gestione JSON
- **Moduli Coinvolti**: `core/common/async_io.py`, `core/common/json_repair.py`
- **Flussi**: `[F1]`, `[F2]`, `[F3]`, `[F4]`
- **Stato**: `COMPLETATO (Auditato)`
- **Punti di Ispezione**:
  1. Utilizzo di file `.tmp` e ridenominazione atomica con `os.replace` o `replace` asincrono.
  2. Invocazione forzata di `fsync` per garantire la scrittura su disco fisico (prevenzione corruzione in caso di crash/power loss).
  3. Gestione encoding UTF-8 con fallback trasparente (es. file Windows CP1252 o UTF-8-BOM).
  4. Robustezza di `json_repair` su output malformati dall'LLM locale.
- **Decisioni di Mattia**:
  - Adottare UUID univoci per il file temporaneo (`.tmp.{uuid}`) anziché PID per eliminare race condition concorrenti.
  - Eseguire `flush()` e `os.fsync()` prima di `os.replace()` per garantire durabilità fisica anti-blackout.
  - Implementare fallback trasparente di decodifica in `safe_read_text`: prima `utf-8-sig` (auto-strip del BOM), poi `cp1252`/`latin-1` in caso di errore.
  - Non alterare le chiavi di default in `_infer_default_key` (affidarsi agli schemi dei singoli tool).
- **Debito Tecnico & Bug Rilevati**:
  - `_sync_atomic_write_text`: uso di `os.getpid()` collidente in scenari multi-tasking nello stesso processo Python.
  - `_sync_atomic_write_text`: assenza di chiamata `os.fsync`, con rischio file vuoti a 0 byte in caso di power loss.
  - `_sync_read_text`: potenziale crash con `UnicodeDecodeError` su file salvati con BOM o codifica Windows ANSI.
- **Specifiche Task di Rimedio**:
  - Task **FIX-01**: Rafforzamento `atomic_write_text` con UUID e `fsync`.
  - Task **FIX-02**: Decodifica multi-encoding resiliente in `safe_read_text`.

---

### MB 1.2 — Normalizzazione OS & Percorsi Cross-Platform
- **Moduli Coinvolti**: `core/common/path_resolver.py`, `core/common/os_helper.py`, `deploy/cecioclaw.service`
- **Flussi**: `[F1]`, `[F2]`, `[F4]`
- **Stato**: `COMPLETATO (Auditato)`
- **Punti di Ispezione**:
  1. Gestione separatori di percorso `\` vs `/` e percorsi assoluti/relativi tra Windows e Linux.
  2. Gestione condizionale dei segnali POSIX (`SIGTERM`, `SIGHUP`) assenti nativamente su Windows.
  3. Correttezza del file unit systemd per deployment 24/7 su server Linux headless.
  4. Resilienza a file lock temporanei dell'antivirus/indicizzatore su Windows (`os.replace`).
- **Decisioni di Mattia**:
  - Implementare retry resiliente per `os.replace` (3 tentativi a 50ms) per neutralizzare i falsi lock di Windows Defender / Windows Search Indexer.
  - Applicare il principio **Zero-Hardcoding**: rimuovere i percorsi specifici di business (es. `main_workspace/Contabilità`) da `DEFAULT_FORBIDDEN_PATTERNS` in `path_resolver.py` e delegarli interamente a `config.yaml` (`global.forbidden_paths`).
  - Riconoscere l'autonomia del tool `finanza`: il tool è una scatola nera che gestisce i propri file interni (`transactions.csv`), senza che il Core o `path_resolver` debbano conoscere o bloccare cablaggi statici.
- **Debito Tecnico & Bug Rilevati**:
  - `atomic_write_text`: `os.replace` vulnerabile a fallimento istantaneo `PermissionError` su Windows in caso di file scanning concorrente.
  - `path_resolver.py`: percorsi di business cablati in `DEFAULT_FORBIDDEN_PATTERNS`.
- **Specifiche Task di Rimedio**:
  - Task **FIX-03**: Retry resiliente per `os.replace` su Windows in `core/common/async_io.py`.
  - Task **FIX-04**: Decoupling e pulizia dei percorsi di business in `core/common/path_resolver.py`.

---

### MB 1.3 — SecurityGuard & Privilege Escalation
- **Moduli Coinvolti**: `core/security/security_guard.py`, `core/common/path_resolver.py`, `tools/write_file/tool.py`, `tools/read_file/tool.py`, `tools/list_directory/tool.py`, `core/engine/executor.py`, `.backups/pre_edit/`
- **Flussi**: `[F1]`, `[F3]`
- **Stato**: `COMPLETATO (Auditato)`
- **Punti di Ispezione**:
  1. Protezione da path traversal (`..` e symlink resolution) e isolamento sandbox degli agenti.
  2. Meccanismo di privilege escalation: richiesta approvazione utente e backup automatico preventivo in `.backups/pre_edit/`.
  3. Controllo modifiche ai file di istruzioni (`instructions.md`, `agent.md`, `identity.md`).
  4. Ambiti di applicazione dell'escalation (`write_file` vs `read_file`/`list_directory`).
  5. Policy di rotazione e naming dei file di backup pre-edit.
- **Decisioni di Mattia**:
  - Estendere il meccanismo di privilege escalation interattiva anche alle operazioni di lettura ed esplorazione (`read_file`, `list_directory`), permettendo all'agente di richiedere approvazione utente per consultare file di progetto fuori sandbox anziché fallire a monte.
  - Rafforzare il naming dei backup pre-edit includendo lo slug del percorso relativo (es. `timestamp_path_slug_filename`) per prevenire collisioni tra file omonimi in cartelle diverse.
  - Implementare una retention policy automatica su `.backups/pre_edit/` (mantenimento massimo ultimi 100 backup con pulizia FIFO dei più vecchi).
  - Confermare l'assoluta immutabilità dei prompt di sistema (`instructions.md`, `agent.md`, `identity.md`, `subagent_directive.md`).
- **Debito Tecnico & Bug Rilevati**:
  - `read_file` e `list_directory`: assenza di supporto a `SecurityEscalationRequired`, bloccando letture legittime fuori sandbox anche se autorizzabili.
  - `executor.py` auto-backup pre-edit: naming basato solo su timestamp e nome file (`f"{timestamp}_{name}"`), con rischio ambiguità tra file con stesso nome in cartelle diverse.
  - `.backups/pre_edit/`: assenza di limite numerico o temporale di conservazione (crescita indefinita su demone 24/7).
- **Specifiche Task di Rimedio**:
  - Task **FIX-11**: Estensione della Privilege Escalation a `read_file` e `list_directory`.
  - Task **FIX-12**: Naming con path-slug e retention policy FIFO (max 100 backup) per `.backups/pre_edit/`.

---

### MB 1.4 — Configuration & Template Engine
- **Moduli Coinvolti**: `core/config/read_config.py`, `core/config/validate_config.py`, `core/config/template_transfer.py`, `core/config/config_backup.py`, `config.yaml`, `config_template.yaml`
- **Flussi**: `[Boot]`, `[F1]`, `[F2]`
- **Stato**: `COMPLETATO (Auditato)`
- **Punti di Ispezione**:
  1. Risoluzione dinamica variabili d'ambiente `${ENV_VAR:-default}` e caricamento `.env`.
  2. Validazione deterministica schemi e preservazione dei commenti semantici `<DOC:...>`.
  3. Gestione reload a caldo (`on_config_reload`, `start_watching`) e salvataggio copie diagnostiche in `.backups/config/invalid/`.
  4. Strategia di caching delle chiavi navigate (`ConfigStore.get`).
  5. Concorrenza thread-watcher vs event loop `asyncio`.
  6. Immutabilità dei dizionari ritornati da `get_dict()`.
- **Decisioni di Mattia**:
  - Sostituire la cache mono-chiave con un dizionario multi-chiave memorizzato e invalidato solo in occasione del reload (`reload()`).
  - Rendere thread-safe il dispatch del callback di reload verso l'event loop `asyncio`, verificando se esiste un loop attivo ed evitando blocchi/race condition.
  - Implementare la copia difensiva (`deepcopy`) nei metodi `get_dict()` e `get_list()` per proteggere lo stato globale in RAM da mutazioni accidentali in-place da parte dei tool o dei subagenti.
- **Debito Tecnico & Bug Rilevati**:
  - `ConfigStore`: cache interna limitata a 1 singolo elemento (`_cache_path`, `_cache_value`), con tasso di cache-hit pari a zero in accessi alternati.
  - `_watch_loop`: invocazione di `_reload_callback` direttamente dal thread in background senza garanzia di thread-safety verso l'event loop asyncio.
  - `get_dict` / `get_list`: restituzione di riferimenti mutabili alla struttura interna `_raw`.
- **Specifiche Task di Rimedio**:
  - Task **FIX-13**: Cache a dizionario per `ConfigStore` con invalidazione al reload.
  - Task **FIX-14**: Dispatcher thread-safe del callback di configurazione verso asyncio.
  - Task **FIX-15**: Copia difensiva (`deepcopy`) in `get_dict` e `get_list` per isolamento memoria.

---

### MB 1.5 — TaskTracker & Graceful Shutdown
- **Moduli Coinvolti**: `core/common/task_tracker.py`, `core/common/logger.py`, `main.py`
- **Flussi**: `[F2]`, `[F4]`
- **Stato**: `COMPLETATO (Auditato)`
- **Punti di Ispezione**:
  1. Registrazione e ciclo di vita dei background task (`asyncio.create_task`).
  2. Cattura e logging delle eccezioni non gestite nei task asincroni.
  3. Sequenza di arresto pulito (timeout, cancellazione controllata e attesa completamento).
  4. Ambito di tracciamento dei task (isolato nello scheduler vs centralizzato a livello app).
  5. Policy di conservazione delle cartelle di log storiche (`logs/run_*`).
- **Decisioni di Mattia**:
  - Estendere il registro `TaskTracker` a livello applicativo globale (accessibile a canali, executor, scheduler e subagenti) per garantire che allo shutdown nessun task asincrono rimanga orfano o troncato a metà.
  - Incrementare il timeout di attesa cancellazione in `cancel_all` da 2.0s a 5.0s per permettere il completamento ordinato delle operazioni I/O.
  - Mantenere lo storico delle run di log illimitato di default (nessuna cancellazione automatica arbitraria), ma introdurre il parametro opzionale `global.max_log_runs: 0` (0 = illimitato) in `config.yaml` per consentire all'utente di definire un eventuale tetto massimo se desiderato.
- **Debito Tecnico & Bug Rilevati**:
  - `TaskTracker`: istanziato solo all'interno del `BackgroundScheduler`; i task asincroni avviati dai canali o da altri sottosistemi sfuggono alla chiusura controllata.
  - `TaskTracker.cancel_all`: timeout fisso a 2.0s potenzialmente insufficiente su carichi pesanti o dischi lenti.
  - `LoggerManager`: assenza di parametro di configurazione per limitare opzionalmente l'accumulo delle directory `run_*`.
- **Specifiche Task di Rimedio**:
  - Task **FIX-16**: Registry `TaskTracker` centralizzato a livello applicativo integrato nel ciclo di shutdown di `main.py`.
  - Task **FIX-17**: Incremento timeout di graceful cancellation a 5.0s in `TaskTracker.cancel_all`.
  - Task **FIX-18**: Introduzione del parametro opzionale `global.max_log_runs` in `config.yaml` (default `0` = illimitato) con pruning opzionale in `LoggerManager`.

---

### MB 2.1 — Dispatcher Core & BaseTool/ToolResult
- **Moduli Coinvolti**: `core/dispatcher/base_tool.py`, `core/dispatcher/dispatcher.py`, `core/dispatcher/tool_loader.py`, `core/dispatcher/tool_config.py`
- **Flussi**: `[F1]`, `[F3]`
- **Stato**: `COMPLETATO (Auditato)`
- **Punti di Ispezione**:
  1. Standardizzazione dell'interfaccia con `BaseTool` e dataclass `ToolResult`.
  2. Filtraggio schemi OpenAI function calling in base all'agente e anti-recursion (`depth >= 1`).
  3. Validazione a monte dei parametri obbligatori (`required`) prima di invocare il tool.
  4. Rimozione dei fallback a stringhe legacy (`_evaluate_legacy_tool_success`).
  5. Esposizione contrattuale del parametro primario (`get_primary_parameter()`) su `BaseTool`.
- **Decisioni di Mattia**:
  - Implementare validazione preliminare dei parametri obbligatori a livello di Dispatcher, restituendo un `ToolResult` di errore chiaro all'LLM in caso di campi mancanti anziché far crashare il codice interno del tool.
  - Rendere obbligatorio il ritorno di `ToolResult` per tutti i tool ed eliminare definitivamente il fallback euristico a stringhe (`_evaluate_legacy_tool_success`) nell'Executor.
  - Aggiungere il metodo contrattuale `get_primary_parameter()` a `BaseTool` (che estrae il parametro primario o il primo `required`) per alimentare in modo pulito e non-hardcoded `normalize_tool_arguments`.
- **Debito Tecnico & Bug Rilevati**:
  - `dispatcher.py`: assenza di pre-validazione dei campi obbligatori prima dell'invocazione di `execute()`, lasciando ai tool la gestione disomogenea dei parametri mancanti.
  - `executor.py`: presenza del metodo legacy `_evaluate_legacy_tool_success` per gestire tool non conformi a `ToolResult`.
  - `base_tool.py`: assenza di un metodo standard per esporre programmaticamente il parametro predefinito verso l'esterno.
- **Specifiche Task di Rimedio**:
  - Task **FIX-19**: Validatore preliminare di schema (campi `required`) a monte nel Dispatcher prima dell'invocazione.
  - Task **FIX-20**: Rimozione di `_evaluate_legacy_tool_success` ed enforcement universale di `ToolResult`.
  - Task **FIX-21**: Metodo contrattuale `get_primary_parameter() -> Optional[str]` su `BaseTool`.

---

### MB 2.2 — File Navigation Tools
- **Moduli Coinvolti**: `tools/read_file/tool.py`, `tools/write_file/tool.py`, `tools/list_directory/tool.py`, `core/security/security_guard.py`
- **Flussi**: `[F1]`, `[F3]`
- **Stato**: `COMPLETATO (Auditato)`
- **Punti di Ispezione**:
  1. Operazioni di lettura, scrittura, append e rimpiazzo righe all'interno della sandbox.
  2. Paginazione, offset/limit e formattazione con numeri di riga (`L<N>: ...`).
  3. Prevenzione sovrascritture accidentali e backup atomici.
  4. Architettura dei plugin: disaccoppiamento della sicurezza e delle azioni utente.
  5. Ottimizzazione dell'output per comprensione e consumo da parte di modelli LLM.
- **Decisioni di Mattia**:
  - Centralizzare la validazione dei percorsi e la privilege escalation come **servizio del Core** (`SecurityService.resolve_and_authorize`): i tool non contengono logica di sicurezza duplicata; se hanno bisogno di accedere al filesystem, chiedono al servizio che convalida e gestisce l'eventuale escalation trasparente.
  - Riconoscere che tool interni come `finanza` non chiedono validazione percorsi esterni perché operano solo sui propri dati privati incapsulati.
  - Rimuovere il controllo hardcoded `"contabilità"` da `list_directory`, delegando la visibilità esclusivamente a `Paths.is_safe` e a `config.yaml`.
  - Ottimizzare gli output di `read_file`, `write_file` e `list_directory` per essere **LLM-friendly**: compatti, token-efficienti, privi di decorazioni superflue per terminale e direttamente riutilizzabili dal modello come argomenti.
  - Disaccoppiare le richieste di interazione utente (pulsanti Telegram, prompt CLI `y/n`, o future interfacce) tramite un'**API interna centralizzata** (`UserActionService`): il tool richiede un'azione neutra, e l'adattatore del canale attivo decide come renderizzarla.
  - Introdurre guardrail di sicurezza per file di dimensioni eccessive (>10 MB) in `read_file`.
- **Debito Tecnico & Bug Rilevati**:
  - `read_file`, `write_file`, `list_directory`: duplicazione di decine di righe di boilerplate per `_resolve_safe_path` e gestione manuale dei parametri di escalation.
  - `list_directory/tool.py` (riga 83): hardcoding di stringa `"contabilità"` dentro il filtro `_is_forbidden_or_hidden`.
  - Output dei tool file: formattazione orientata parzialmente a CLI/console anziché ottimizzata per token LLM.
- **Specifiche Task di Rimedio**:
  - Task **FIX-22**: Creazione di `SecurityService.resolve_and_authorize` nel Core e snellimento dei tool file a plugin puri a riga singola.
  - Task **FIX-23**: Rimozione del controllo hardcoded `"contabilità"` in `list_directory`.
  - Task **FIX-24**: Guardrail di sicurezza preventiva per file >10 MB in `read_file`.
  - Task **FIX-25**: Riformattazione e compattazione degli output di `read_file`, `write_file` e `list_directory` in modalità rigorosamente LLM-friendly.
  - Task **FIX-26**: Creazione dell'API interna `UserActionService` per richieste di interazione utente (pulsanti/prompt) agnostiche rispetto al canale.

---

### MB 2.3 — Web Intelligence Tools
- **Moduli Coinvolti**: `tools/web_search/tool.py`, `tools/fetch_web_page/tool.py`, `tools/fetch_web_page/fetcher.py`
- **Flussi**: `[F1]`, `[F3]`
- **Stato**: `COMPLETATO (Auditato)`
- **Punti di Ispezione**:
  1. Ricerca web con fallback multilivello (DuckDuckGo, SearXNG).
  2. Scraping e pulizia HTML in Markdown pulito (Trafilatura, BeautifulSoup).
  3. Gestione timeout di rete, rate limit e potatura token nei risultati.
  4. Dimensione massima di download per pagine web pesanti o file multimediali/PDF.
  5. Configurabilità dell'endpoint di ricerca e fallback trasparente zero-config.
  6. Output density e formattazione LLM-friendly dei risultati di ricerca.
- **Decisioni di Mattia**:
  - Innalzare il limite massimo di download in `WebFetcher` da 2 MB a 10 MB (rendendolo configurabile con default a 10 MB) per supportare documentazione tecnica estesa e manuali.
  - Implementare un motore di ricerca di fallback automatico out-of-the-box (zero-config, funzionante senza setup server), affiancando la possibilità opzionale in `config.yaml` / `config_template.yaml` di configurare un endpoint personalizzato (es. istanza locale o self-hosted SearXNG).
  - Ottimizzare la formattazione dei risultati di `web_search` in modalità densa LLM-friendly (`[Title](URL) — Snippet`), eliminando numerazioni e separatori prolissi per massimizzare il risparmio token nel contesto.
- **Debito Tecnico & Bug Rilevati**:
  - `fetcher.py`: limite fisso rigido di 2 MB (`MAX_CONTENT_LENGTH = 2 * 1024 * 1024`), insufficiente per molte pagine di documentazione estese.
  - `web_search/tool.py`: dipendenza da fallback DuckDuckGo non sempre robusto senza configurazione esplicita; assenza di documentazione commentata per endpoint SearXNG personalizzati in `config_template.yaml`.
  - Formato di output dei risultati di ricerca: ridondante di caratteri vuoti e separatori decorativi per console.
- **Specifiche Task di Rimedio**:
  - Task **FIX-27**: Innalzamento del limite di download a 10 MB (configurabile) in `tools/fetch_web_page/fetcher.py`.
  - Task **FIX-28**: Motore di ricerca fallback automatico out-of-the-box e documentazione endpoint SearXNG opzionale in `config.yaml` e `config_template.yaml`.
  - Task **FIX-29**: Formattazione Markdown densa e LLM-friendly (`[Title](URL) — Snippet`) per i risultati di `web_search`.

### MB 2.4 — Delega Multi-Agente
- **Moduli Coinvolti**: `tools/delega/tool.py`, `core/subagents/runner.py`, `core/engine/engine_manager.py`, `core/engine/context_builder.py`, `core/engine/executor.py`, `config.yaml`, `config_template.yaml`
- **Flussi**: `[F3] Subtask/Delega`
- **Stato**: `COMPLETATO (Auditato)`
- **Punti di Ispezione**:
  1. Isolamento del contesto dei subagenti e prevenzione inquinamento token orchestratore.
  2. Guardrail anti-ricorsione (`depth >= 1`) e rimozione programmatica del tool `delega` per i subagenti.
  3. Eliminazione del dizionario hardcoded `general_worker` nel runner e migrazione su `config.yaml`.
  4. Concetto di agente `ephemeral: true` nel Core: tabula rasa a ogni run, nessun inquinamento di memoria a lungo termine né summarization automatica.
  5. Tracciabilità immutabile di audit: ogni run delegata genera un log `.jsonl` con metadati del chiamante (`parent_agent`, `parent_session_id`, `parent_client_id`).
  6. Scoped Context Permissions: passaggio di `file_contesto` come autorizzazione di percorsi senza riversamento di decine di migliaia di caratteri grezzi nel prompt (consultazione on-demand via `read_file`).
  7. Perimetro Filesystem Esplicito e Dichiarativo nel System Prompt di `ContextBuilder` per TUTTI gli agenti (`working_dir`, `shared_dirs`, `scoped_files`).
  8. Gestione della concorrenza multi-chiamata: coda FIFO per agente (`AgentConcurrencyQueue`) in `EngineManager` per gestire richieste simultanee con contesti indipendenti.
  9. Slot/canale di inferenza dedicato per le deleghe (`subagents.delegation_slot_id: 1` in `config.yaml`) per non invalidare la KV Cache della chat principale dell'utente, valido sia per `general_worker` che per specialisti chiamati in modalità delega.
  10. Configurabilità del timeout di delega (`subagents.default_timeout: 180`) in `config.yaml`.
- **Decisioni di Mattia**:
  - Modalità `ephemeral: true` come proprietà universale dell'agente nel Core (stateless, zero `memory.md`, zero summarization, sempre pulito come nuovo).
  - Tracciamento indipendente di audit: ogni esecuzione di delega genera comunque il log `.jsonl` per consentire consultazioni a posteriori o verifiche con `cerca_memoria`.
  - Coda per agente: richieste concorrenti allo stesso bot vengono serializzate con contesti isolati.
  - Canale/Slot dedicato alle deleghe: `delegation_slot_id` nel config per convogliare tutti i task di delega sullo slot del worker generico, salvaguardando la KV Cache dell'orchestratore.
  - Scoped Context anziché iniezione grezza nel prompt: i file di contesto vengono autorizzati e segnalati nel perimetro filesystem per consultazione mirata via `read_file`.
  - Blocco perimetro filesystem standardizzato nel prompt di sistema per tutti gli agenti.
- **Debito Tecnico & Bug Rilevati**:
  - `runner.py`: dizionario hardcoded `general_worker` (violazione Pure Plugin Architecture).
  - `executor.py`: controllo cablato `if tool_name == "delega":` (violazione Zero-Hardcoding).
  - `runner.py`: lettura sincrona con `file_p.read_text()` di `file_contesto` e riversamento fino a 50.000 caratteri nel prompt iniziale.
  - `runner.py`: timeout hardcoded a 180s non configurabile in `config.yaml`.
  - Assenza di coda logica per agente in `EngineManager` in caso di invocazioni concorrenti su bot identici.
- **Specifiche Task di Rimedio**:
  - Task **FIX-30 (COMPLETATO)**: Proprietà universale `ephemeral: true` nel Core (reset a ogni run, zero `memory.md`, nessuna summarization di sessione).
  - Task **FIX-31 (COMPLETATO)**: Configurazione dichiarativa di `general_worker` in `config.yaml` / `config_template.yaml` ed eliminazione dizionario cablato in `runner.py`.
  - Task **FIX-32 (COMPLETATO)**: `Scoped Context Permissions` per `file_contesto` (autorizzazione mirata + consultazione on-demand via `read_file`, nessun dump nel prompt).
  - Task **FIX-33 (COMPLETATO)**: Perimetro Filesystem Esplicito e Dichiarativo nel System Prompt di `ContextBuilder` per TUTTI gli agenti (`working_dir`, `shared_dirs`, `scoped_files`).
  - Task **FIX-34 (COMPLETATO)**: Coda di concorrenza per agente (`AgentConcurrencyQueue` in `EngineManager`) per gestire chiamate concorrenti mantenendo contesti isolati.
  - Task **FIX-35 (COMPLETATO)**: Canale inferenziale dedicato alle deleghe (`subagents.delegation_slot_id`) e timeout configurabile (`subagents.default_timeout`) in `config.yaml` e `config_template.yaml`.

### MB 2.5 — Oracolo Veloce (Fast Cloud Tool)
- **Moduli Coinvolti**: `tools/chiedi_oracolo/tool.py`, `tools/chiedi_oracolo/system_prompt.md`, `config.yaml`, `config_template.yaml`
- **Flussi**: `[F1] User Task`, `[F3] Subtask/Delega`
- **Stato**: `COMPLETATO (Auditato)`
- **Punti di Ispezione**:
  1. Interrogazione bot-to-bot rapida verso endpoint OpenAI-compatibile con timeout rigido (default 12s).
  2. Isolamento del prompt di sistema in file Markdown naturale `system_prompt.md` dentro la cartella del tool anziché cablato in codice Python.
  3. Disaccoppiamento del provider: supporto a qualsiasi provider (Google Gemini, Groq, Mistral, o endpoint locale fast su porta dedicata) senza hardcoding della stringa `"Google"`.
  4. Principio di Convenzione sopra Configurazione (Zero-Config Safe Fallback): il tool funziona pienamente con fallback sani interni se la sezione manca in `config.yaml`, ma accetta override opzionali dall'utente.
  5. Risoluzione automatica di URL endpoint, token limit e fallback trasparente in caso di errore di rete ("Procedi con le tue risorse locali").
- **Decisioni di Mattia**:
  - Spostare il prompt dell'oracolo nel file dedicato `tools/chiedi_oracolo/system_prompt.md`, rendendolo trasparente, modificabile ed eliminando ogni testo hardcoded in Python.
  - Rendere il tool pienamente autonomo a zero-config (safe default interni se non configurato in `config.yaml`), ma consentire personalizzazione in `config.yaml` / `config_template.yaml`.
  - Estendere il principio di purezza e zero-config con fallback sano anche a `delega` e a tutti i tool, evitando scorciatoie o assunzioni fragili sul config.
- **Debito Tecnico & Bug Rilevati**:
  - `tools/chiedi_oracolo/tool.py`: costante fissa `ORACLE_SYSTEM_PROMPT` cablata nel codice Python (righe 15-23).
  - `model_id = "gemini-3.1-flash-lite-preview"` cablato a riga 142.
  - Ricerca hardcoded del solo provider `"Google"` a riga 89.
  - `timeout_seconds = 12.0` cablato nel costruttore Python e nella descrizione dello schema JSON.
- **Specifiche Task di Rimedio**:
  - Task **FIX-36**: Isolamento del system prompt dell'oracolo in `tools/chiedi_oracolo/system_prompt.md` con caricamento asincrono sicuro.
  - Task **FIX-37**: Provider e Model agnostici in `ChiediOracoloTool` per supportare qualsiasi endpoint OpenAI-compatibile con auto-discovery.
  - Task **FIX-38**: Supporto zero-config e safe fallback per le impostazioni opzionali (`provider`, `model`, `timeout_seconds`) da `config.yaml` / `config_template.yaml`.

### MB 2.6 — Contabilità Personale (`finanza`)
- **Moduli Coinvolti**: `tools/finanza/tool.py`, `tools/finanza/finance_tracker.py`, `tools/finanza/lib.py`, `tools/finanza/config.yaml`, `main_workspace/data/Contabilità/`
- **Flussi**: `[F1] User Task`, `[F3] Subtask/Delega`
- **Stato**: `COMPLETATO (Auditato)`
- **Punti di Ispezione**:
  1. Operazioni contabili di `FinanceTracker` (`balance`, `report`, `last`, `add`, `edit`, `remove`, `confirm`, `categories`, `add-category`, `update-portfolio`).
  2. Protezione e integrità del database contabile `transactions.csv` con backup preventivi `.bak` a rotazione FIFO (`max_backups`).
  3. Resilienza I/O atomica: unificazione su `atomic_write_text` (fsync, retry Windows) ed eliminazione della replace vulnerabile in `lib.py`.
  4. Lettura resiliente `safe_read_text` in `load_csv` (supporto UTF-8 con BOM e codifiche Windows ANSI/cp1252 per file modificati da Excel).
  5. Configurazione autonoma e incapsulata in `tools/finanza/config.yaml` (`data_dir`, `max_backups`) con fallback sicuro zero-config a `main_workspace/data/Contabilità`.
  6. Output unificato testuale chiaro e compatto per utente ed LLM (con annotazione di debito tecnico per futuri miglioramenti visivi).
- **Decisioni di Mattia**:
  - Salvare e gestire le impostazioni del tool direttamente nel file dedicato `tools/finanza/config.yaml` anziché nel config principale alla radice.
  - Implementare rotazione automatica dei backup storici di `transactions.csv` con limite variabile configurabile (`max_backups: 5`).
  - Adottare lettura resiliente `safe_read_text` per il CSV contro errori di codifica su file aperti o modificati con Excel su Windows.
  - Mantenere l'output Markdown unificato attuale (senza duplicazione o sdoppiamento di canali), segnando come debito tecnico il futuro perfezionamento visivo ed evolutivo.
- **Debito Tecnico & Bug Rilevati**:
  - `tools/finanza/lib.py` (riga 80): percorso `main_workspace/data/Contabilità` cablato nel codice Python.
  - `tools/finanza/lib.py` (righe 604-607): `write_transactions_csv` esegue `tmp_path.replace(csv_path)` senza fsync, senza retry Windows e senza creazione preventiva di `transactions.csv.bak`.
  - `tools/finanza/lib.py` (riga 147): `load_csv` esegue `read_text(encoding='utf-8')` sincrono senza fallback per file salvati da Excel in ANSI.
- **Specifiche Task di Rimedio**:
  - Task **FIX-39**: Rotazione automatica dei backup storici di `transactions.csv` (limite `max_backups` configurabile) e salvataggio atomico tramite primitive del Core (`atomic_write_text` con fsync e retry su Windows).
  - Task **FIX-40**: Lettura resiliente di `transactions.csv` con `safe_read_text` (fallback trasparente a `cp1252`/ANSI e gestione BOM).
  - Task **FIX-41**: Cartella contabile centralizzata e configurabile nel file autonomo `tools/finanza/config.yaml` (`data_dir`) con fallback sicuro a zero-config (`main_workspace/data/Contabilità`).
  - Task **FIX-42**: Perfezionamento ed evoluzione della formattazione grafica/tabellare dell'output di `finanza` (registrato a debito tecnico).

### MB 2.7 — Tool di Interfaccia Temporale
- **Moduli Coinvolti**: `tools/timer/tool.py`, `tools/routine/tool.py`, `tools/heartbeat/tool.py`, `tools/timer/config.yaml`, `tools/routine/config.yaml`, `tools/heartbeat/config.yaml`, `tools/timer/timers_template.json`, `tools/routine/routines_template.yaml`, `tools/heartbeat/heartbeat_template.yaml`, `core/scheduler/scheduler.py`
- **Flussi**: `[F2] Proactive Temporale`, `[F1] User Task`
- **Stato**: `COMPLETATO (Auditato)`
- **Punti di Ispezione**:
  1. Registrazione deterministica promemoria/timer a zero token con snooze su Telegram (`timers.json`).
  2. Programmazione e aggiornamento routine cron/one-shot (`routines.yaml`).
  3. Controllo e trigger del ciclo di risveglio autonomo Heartbeat multi-agente (`heartbeat.yaml`).
  4. Configurazione autonoma e incapsulata nei file locali dei tool (`tools/{tool}/config.yaml`) con dichiarazione esplicita di `file_path`, `storage_path` e `template_path`.
  5. Estrazione degli header documentativi chilometrici (`ROUTINES_YAML_HEADER`, `HEARTBEAT_YAML_HEADER`) da `scheduler.py` verso i file template dedicati (`routines_template.yaml`, `heartbeat_template.yaml`, `timers_template.json`).
  6. Salvataggio atomico resiliente con `atomic_write_json` e `atomic_write_text` (fsync, retry Windows) per tutti i file di stato temporale.
  7. Risoluzione dinamica dell'agente assegnatario di default in `RoutineTool` via `config.get("global.default_agent")` anziché cablare `"BradiBot"`.
- **Decisioni di Mattia**:
  - Adottare il pattern "Convention over Configuration": ogni tool temporale possiede il suo `config.yaml` locale dove dichiara la posizione del proprio file di riferimento (`file_path` o `storage_path`), lasciando all'utente la libertà di posizionarlo dove desidera senza hardcoding nel Core.
  - Creare il file template anche per i timer (`tools/timer/timers_template.json`).
  - Spostare gli header documentativi di `routines.yaml` e `heartbeat.yaml` fuori dal codice Python di `scheduler.py`, collocandoli nei rispettivi file template dentro le cartelle dei tool.
  - Unificare la persistenza temporale sulle primitive atomiche asincrone del Core.
- **Debito Tecnico & Bug Rilevati**:
  - `core/scheduler/scheduler.py`: stringhe costanti chilometriche cablate in Python per gli header di routines e heartbeat (righe 21-76).
  - Percorsi cablati in `scheduler.py` e `path_resolver.py` per `timers.json`, `routines.yaml` e `heartbeat.yaml`.
  - Assenza di file di configurazione locale nei tre tool temporali.
  - `RoutineTool` (riga 72): hardcoding del default `agente: "BradiBot"`.
- **Specifiche Task di Rimedio**:
  - Task **FIX-43**: Configurazione dichiarativa dei percorsi (`file_path`, `storage_path`, `template_path`) nei file locali `tools/routine/config.yaml`, `tools/heartbeat/config.yaml`, `tools/timer/config.yaml`.
  - Task **FIX-44**: Estrazione degli header documentativi da `scheduler.py` nei rispettivi file template dedicati dentro le cartelle dei tool (`routines_template.yaml`, `heartbeat_template.yaml`, `timers_template.json`).
  - Task **FIX-45**: Salvataggio atomico resiliente con `atomic_write_json` e `atomic_write_text` (fsync e retry Windows) per `timers.json`, `routines.yaml` e `heartbeat.yaml`.
  - Task **FIX-46**: Risoluzione dinamica dell'agente assegnatario di default in `RoutineTool` via `config.get("global.default_agent")`.

### MB 3.1 — ContextBuilder & KV Cache Stability
- **Moduli Coinvolti**: `core/engine/context_builder.py`, `core/engine/executor.py`, `main_workspace/_context/`, `agents/{agent}/`
- **Flussi**: `[Boot]`, `[F1] User Task`, `[F2] Proactive Temporale`, `[F3] Subtask/Delega`
- **Stato**: `COMPLETATO (Auditato)`
- **Punti di Ispezione**:
  1. Ordine sequenziale e deterministico del System Prompt (`Current Date` $\to$ `identity/agent` $\to$ `user.md` $\to$ `instructions.md` $\to$ `minimal/optional context` $\to$ `perimetro filesystem` $\to$ `memory.md`).
  2. Politica di Frozen System Prompt: invarianza del prefisso a inizio sessione per garantire 100% KV Cache hit su GPU locale (LM Studio / llama.cpp) e zero TTFT.
  3. Gestione delle mutazioni dinamiche a runtime (cambio data oltre mezzanotte o note in `blackboard.md`) tramite messaggi append-only nella conversazione anziché alterare il System Prompt.
  4. Integrazione del perimetro filesystem dichiarativo ed esplicito per TUTTI gli agenti (`working_dir`, `shared_dirs`, `scoped_files`).
  5. Esclusione totale del caricamento di `memory.md` per agenti marcati `ephemeral: true`.
  6. Guardrail difensivo sui token del System Prompt: warning esplicito nei log e troncamento difensivo a 20.000 token (~80.000 caratteri).
- **Decisioni di Mattia**:
  - Implementare la politica di Frozen System Prompt per eliminare il cache thrashing su modelli locali.
  - Integrare il blocco dichiarativo del perimetro filesystem in `ContextBuilder` valido per tutti gli agenti.
  - Escludere la memoria a lungo termine per gli agenti effimeri.
  - Applicare warning esplicito e troncamento difensivo a 20.000 token sul System Prompt complessivo.
- **Debito Tecnico & Bug Rilevati**:
  - `executor.py` (riga 224): rigenerazione continua di `build_system_prompt` a ogni singola iterazione REACT, rischiando di invalidare la cache locale se i file su disco cambiano durante il turno.
  - `context_builder.py`: assenza di limiti di sicurezza e token budget sui file di contesto (rischio overflow della finestra di contesto del modello).
  - Assenza del blocco dichiarativo del perimetro filesystem per i subagenti e gli agenti standard.
- **Specifiche Task di Rimedio**:
  - Task **FIX-47**: Frozen System Prompt in `ContextBuilder` (caching a inizio sessione con aggiornamenti dinamici iniettati in chat via append-only per preservare la KV Cache locale al 100%).
  - Task **FIX-48**: Esclusione automatica di `memory.md` in `ContextBuilder` per agenti con flag `ephemeral: true`.
  - Task **FIX-49**: Guardrail di sicurezza sul System Prompt: warning nei log e troncamento difensivo a 20.000 token (~80.000 caratteri).

### MB 3.2 — LLMClient, Mutex & Fallback Model
- **Moduli Coinvolti**: `core/engine/llm_client.py`, `core/engine/executor.py`, `config.yaml`, `config_template.yaml`
- **Flussi**: `[F1] User Task`, `[F2] Proactive Temporale`, `[F3] Subtask/Delega`
- **Stato**: `COMPLETATO (Auditato)`
- **Punti di Ispezione**:
  1. Concorrenza inferenziale GPU locale: semaforo `_local_semaphore` (1 alla volta), priorità assoluta ai turni interattivi utente rispetto a task di background, e slot isolati (`inference_slot_id`).
  2. Protocollo OpenAI-compatible pulito: rimozione definitiva di parametri proprietari (`lmstudio`, `chat_template_kwargs`) per piena conformità universale a qualsiasi endpoint OpenAI-compatible (locale o cloud).
  3. Timeout di connessione differenziato (`connect: 10s`, `read: 1800s`) con biforcazione di failover:
     - Task di background (routine, heartbeat, subagenti): failover automatico immediato al modello secondario.
     - Turni utente diretti (chat Telegram/CLI): messa in pausa e richiesta interattiva tramite `UserActionService` (`Riprova locale` / `Passa a Fallback ({fallback_model})` / `Annulla`).
  4. Nessun hardcoding del nome di fornitori specifici (es. "Gemini"): risoluzione dinamica dell'identificativo e dell'etichetta del modello configurato in `fallback_model`.
  5. Tipo provider dichiarativo (`type: local | cloud`) in `config.yaml` / `config_template.yaml` per attivazione precisa del semaforo di protezione VRAM.
  6. Nota architetturale per Laya (Reflex Layer): estensione facoltativa a 2° step per suggerimento dei parametri specifici del tool più probabile se dichiarati nel manifesto/config del tool.
- **Decisioni di Mattia**:
  - Rimuovere completamente le chiavi proprietarie `lmstudio` e `chat_template_kwargs` dal payload OpenAI universale.
  - Implementare richiesta interattiva per l'utente in caso di timeout/offline del modello locale, con fallback automatico solo per compiti di background.
  - Zero-hardcoding dei fornitori: i messaggi e i bottoni fanno riferimento dinamico a `{fallback_model}` configurato, senza mai scrivere rigidamente "Gemini".
  - Dichiarare `type: local | cloud` in `config.yaml` / `config_template.yaml`.
  - Registrare la nota tecnica per il futuro su Laya (2° step per parametri).
- **Debito Tecnico & Bug Rilevati**:
  - `core/engine/llm_client.py` (righe 313-316): chiavi `lmstudio` e `chat_template_kwargs` iniettate indiscriminatamente nel payload (rischio HTTP 400 Bad Request su provider cloud rigorosi).
  - Timeout di connessione non differenziato (può congelare fino a timeout prolungati se il socket è appeso).
  - Notifiche e fallback con stringhe cablate.
- **Specifiche Task di Rimedio**:
  - Task **FIX-50**: Pulizia universale del payload OpenAI in `LLMClient`: eliminazione definitiva di `lmstudio` e `chat_template_kwargs`.
  - Task **FIX-51**: Timeout di connessione differenziato (`connect=10.0s`) con gestione differenziata: fallback automatico per task di background e scelta interattiva dinamica (`Riprova / Passa a Fallback ({fallback_model}) / Annulla`) per turni utente diretti, senza hardcoding di fornitori.
  - Task **FIX-52**: Parametro dichiarativo `type: local | cloud` nei provider in `config.yaml` e `config_template.yaml`.
  - Task **NOTE-LAYA-01**: Specifica tecnica nel backlog per Laya 2-step parameter hinting.

### MB 3.3 — Executor REACT Loop & Tool Execution
- **Moduli Coinvolti**: `core/engine/executor.py`, `core/engine/engine_manager.py`, `core/dispatcher/dispatcher.py`
- **Flussi**: `[F1] User Task`, `[F2] Proactive Temporale`, `[F3] Subtask/Delega`
- **Stato**: `COMPLETATO (Auditato)`
- **Punti di Ispezione**:
  1. Coordinamento del ciclo REACT (fino a `max_iterations`, default 25): alternanza tra ragionamento, chiamate a tool e produzione della risposta finale.
  2. Guardrail di saturazione token pre-flight: monitoraggio preventivo della dimensione del contesto prima di ogni iterazione (soglia 95%) con auto-roll automatico.
  3. Tutela della KV Cache locale: divieto assoluto di mutare il `system_prompt` mid-turn per iniettare direttive transitorie (`suppress_next_text` / tag `<DONE>`), che devono essere collocate solo nell'ultimo messaggio `tool`.
  4. Iniezione uniforme e disaccoppiata del contesto del chiamante (`ToolExecutionContext`) a tutti i tool, senza controlli cablati su nomi specifici (`if tool_name == "delega"`).
  5. Enforcement universale di `ToolResult` ed eliminazione definitiva del metodo euristico legacy a stringhe `_evaluate_legacy_tool_success`.
  6. Abort asincrono sicuro (`/stop` / `asyncio.CancelledError`) con preservazione del testo parziale emesso e rilascio immediato dei lock di inferenza.
- **Decisioni di Mattia**:
  - Spostare le direttive transitorie di soppressione testo (`suppress_next_text`) fuori dal `system_prompt`, iniettandole solo nell'ultimo messaggio `tool` per preservare la KV Cache.
  - Implementare l'oggetto standard `ToolExecutionContext` universale per tutti i tool (FIX-09).
  - Rimuovere il fallback legacy `_evaluate_legacy_tool_success` (FIX-20).
- **Debito Tecnico & Bug Rilevati**:
  - `executor.py` (riga 244): mutazione dinamica di `system_prompt` nel bel mezzo del loop REACT, invalidando la cache VRAM della GPU.
  - `executor.py` (righe 501-502): eccezione hardcoded specifica per il tool `"delega"`.
  - `executor.py` (righe 520-524): codice legacy `_evaluate_legacy_tool_success` non più necessario.
- **Specifiche Task di Rimedio**:
  - Task **FIX-53**: Iniezione KV-safe della direttiva `suppress_next_text` (tag `<DONE>`) esclusivamente nell'ultimo messaggio `tool` della cronologia, proteggendo l'invarianza del System Prompt.
  - *(Riferimento a FIX-09, FIX-19, FIX-20 già presenti nel backlog)*.

### MB 3.4 — Thinking Management (`<think>` Pruning)
- **Moduli Coinvolti**: `core/engine/executor.py`, `core/engine/llm_client.py`, `core/channels/telegram_channel.py`, `core/engine/session_writer.py`, `config.yaml`, `config_template.yaml`
- **Flussi**: `[F1] User Task`, `[F3] Subtask/Delega`
- **Stato**: `COMPLETATO (Auditato)`
- **Punti di Ispezione**:
  1. Estrazione del pensiero: separazione trasparente di `clean_content` e `reasoning_content` da stream SSE e tag testuali.
  2. Preservazione temporanea nel loop REACT: mantenimento del reasoning nei passaggi intermedi prima dei tool per non perdere il filo logico.
  3. Anti-leak pruning a fine turno: rimozione radicale di tutti i blocchi `<think>` dalla `context_window` in memoria RAM a turno concluso (prevenzione token bloat e allucinazioni).
  4. Tracciabilità immutabile: persistenza del ragionamento nel campo dedicato `"reasoning"` in `sessions/{agent}/{session_id}.jsonl`.
  5. Riconfigurazione da `enable_thinking` a `show_thinking`: il modello ragiona sempre con massima intelligenza, ma il testo del thinking viene inviato all'utente solo se `show_thinking: true`.
  6. Risoluzione del bug di chunking dei messaggi su Telegram (spezzamento cieco a 4000 caratteri).
- **Decisioni di Mattia**:
  - Mantenere `preserve_thinking_in_loop` esclusivamente come parametro dell'agente (`agents.<nome>.preserve_thinking_in_loop`) con valore predefinito a `true` (eliminando la cascata complessa verso il modello).
  - Ridenominare la direttiva in `show_thinking: true | false`: i modelli di deep reasoning continuano a pensare liberamente "dietro le quinte", ma la chat su Telegram/CLI rimane snella e pulita senza messaggi chilometrici di reasoning se disattivato.
  - Risolvere il bug di invio su Telegram implementando uno **Smart Chunking semantico** basato sui paragrafi (`\n\n`), che rispetta i tag HTML e richiude/riapre correttamente i blocchi citazione `> `.
  - Estendere il riconoscimento regex in `extract_thinking` a varianti diffuse (`<think>`, `<thought>`).
  - Registrare la nota UX per visualizzare sempre una notifica compatta dell'invocazione dei tool privi di visualizzazione diretta dell'output.
- **Debito Tecnico & Bug Rilevati**:
  - `telegram_channel.py` (riga 500): suddivisione a blocchi fissi di 4000 caratteri (`[i:i+4000]`) che trancia tag HTML e citazioni a metà, mandando in errore il parser di Telegram e producendo messaggi spezzati privi di formattazione.
  - `executor.py` / `llm_client.py`: iniezione di `[[DISABLE_THINKING]]` quando il thinking è disabilitato, compromettendo la qualità logica dei modelli locali.
  - Cascata ridondante agente/modello per `preserve_thinking_in_loop`.
- **Specifiche Task di Rimedio**:
  - Task **FIX-54**: Transizione da `enable_thinking` a `show_thinking: true|false` a livello agente/globale, regolando la visibilità in chat senza sopprimere il ragionamento del modello.
  - Task **FIX-55**: Risoluzione del bug di chunking su Telegram (`telegram_channel.py`): Smart Chunking semantico su newline con preservazione dell'integrità dei tag HTML e delle citazioni.
  - Task **FIX-56**: Supporto esteso delle varianti di tag di reasoning in `extract_thinking` (`<think>`, `<thought>`).
  - Task **FIX-57**: Definizione univoca di `preserve_thinking_in_loop` a livello di agente con default `true` in `config.yaml` e `config_template.yaml`.
  - Task **NOTE-UX-01**: Notifica sintetica preliminare delle invocazioni dei tool (`🔧 Invocazione: tool(...)`) per i tool senza output visibile diretto.

### MB 3.5 — SessionWriter & Persistenza Unificata
- **Moduli Coinvolti**: `core/engine/session_writer.py`, `core/engine/executor.py`, `core/engine/engine_manager.py`, `core/common/async_io.py`, `config.yaml`, `config_template.yaml`
- **Flussi**: `[F1] User Task`, `[F3] Subtask/Delega`, `[F5] Memory & Turn Persist`
- **Stato**: `COMPLETATO (Auditato)`
- **Punti di Ispezione**:
  1. Integrità storica dei turni: verifica che il formato append-only `.jsonl` salvi l'intera catena conversazionale senza omettere eventi.
  2. Persistenza dei `tool_calls`: tracciamento di ID chiamata, nome tool e argomenti serializzati nel record dell'assistente, preservando la corrispondenza con i record `role: "tool"`.
  3. Gestione output effimeri e nascosti: salvataggio compatto/troncato difensivo o placeholder su disco per garantire tracciabilità e audit senza saturazione di memoria e storage.
  4. Timestamping standardizzato ISO 8601: collocazione del timestamp a livello di campo strutturato JSONL anziché inquinare la stringa di testo dell'utente con prefissi orari grezzi.
  5. Session Metadata & Lineage: record iniziale canonico (`_type: "metadata"`) con indicazione di agente, session_id, timestamp di creazione e lineage gerarchico (`parent_agent`, `parent_session_id`) per deleghe/subtask secondo il principio di puro plugin.
  6. Concorrenza I/O e resilienza crash: protezione delle scritture con `asyncio.Lock`, invocazione di `flush()` e `fsync()` su disco, e retry difensivo per gestire lock concorrenti dell'antivirus/indexer su Windows.
- **Decisioni di Mattia**:
  1. **Persistenza Completa dei Tool Calls**: salvare sempre il record dell'assistente con i suoi `tool_calls` completi nel `.jsonl`, garantendo che alla ripresa della sessione (`_init_session_state`) la cronologia ricostruita sia perfettamente valida per le API OpenAI senza provocare errori 400 Bad Request.
  2. **Preservazione dei Troncamenti Difensivi per Tool Effimeri**: mantenere il salvataggio compatto/troncato a max 300 caratteri per i tool effimeri e il messaggio sintetico per i tool silenti, tutelando sia l'auditabilità sia la leggerezza del log su disco.
  3. **Timestamp Strutturato ISO 8601**: spostare la gestione temporale sul campo dedicato `"timestamp"` nel `.jsonl`, ripulendo il prompt utente dal prefisso locale `[HH:MM]`.
  4. **Metadati di Sessione e Lineage Subtask (Puro Plugin)**: il lineage non ha alcuna nozione cablata del tool `delega` nel Core; l'engine accetta metadati generici (`parent_agent`, `parent_session_id`) passati dal chiamante tramite `ToolExecutionContext`.
  5. **I/O Hardening e Concorrenza**: rendere `SessionWriter` concorrenzialmente sicuro tramite lock asincrono ed eseguire `fsync` per blindare l'integrità del log anche in caso di arresto forzato del processo.
- **Debito Tecnico & Bug Rilevati**:
  - `executor.py` (riga 386): condizione `if ai_response or reasoning_content:` che omette del tutto il messaggio assistente quando l'AI emette solo chiamate a tool.
  - `executor.py` (riga 387): `session_entry` non salva i `tool_calls`, producendo messaggi `tool` orfani su disco e rompendo la conformità OpenAI al restore.
  - `executor.py` (riga 140): prefisso orario grezzo `[HH:MM]` cablato dentro la stringa utente senza data né timezone.
  - `session_writer.py` (righe 28-40): scrittura senza lock asincrono, senza `flush()` e senza `fsync()`, vulnerabile a corruzioni e conflitti concorrenti su Windows.
- **Specifiche Task di Rimedio**:
  - Task **FIX-58**: Persistenza completa dei `tool_calls` e `tool_call_id` in `SessionWriter` e ripristino bidirezionale conforme allo standard OpenAI in `_init_session_state`.
  - Task **FIX-59**: Standardizzazione del timestamp ISO 8601 a livello di record JSONL in `SessionWriter` e rimozione del prefisso grezzo `[HH:MM]` dal prompt dell'utente.
  - Task **FIX-60**: Record di metadati canonico (`_type: "metadata"`) ad apertura sessione con tracciamento generico di lineage (`parent_agent`, `parent_session_id`) basato su architettura a plugin puro.
  - Task **FIX-61**: Resilienza I/O in `SessionWriter`: serializzazione scritture tramite `asyncio.Lock`, invocazione di `flush()` + `fsync()` e retry per lock concorrenti su Windows.

### MB 3.6 — Telemetria, Token Estimator & Context Inspector
- **Moduli Coinvolti**: `core/engine/telemetry.py`, `core/engine/token_estimator.py`, `core/engine/context_inspector.py`, `core/engine/executor.py`, `core/engine/commands.py`, `core/channels/telegram_channel.py`, `config.yaml`, `config_template.yaml`
- **Flussi**: `[F1] User Task`, `[F4] Status & Inspection`, `[F5] Memory & Turn Persist`
- **Stato**: `COMPLETATO (Auditato)`
- **Punti di Ispezione**:
  1. Precisione del calcolo metriche: verifica dell'estrazione di `server_usage` reale dai chunk SSE OpenAI/LMStudio e attivazione di `TokenEstimator` come fallback di protezione pre-flight.
  2. Unificazione delle formule di stima: eliminazione della divisione euristica grezza `// 4` in `ContextInspector` a favore del motore centralizzato `TokenEstimator`.
  3. I/O asincrono per l'Inspector: rimozione delle scritture sincrone bloccanti su disco durante le iterazioni del loop REACT.
  4. Configurazione dichiarativa per canale: strutturazione delle opzioni di visualizzazione telemetrica sotto `channels.cli` e `channels.telegram`.
  5. Osservabilità cumulativa dei consumi: introduzione di un contatore aggregato di token consumati nell'intera sessione per il comando `/status`.
  6. Pruning del testo fantasma nei tool silenti: bonifica della `context_window` dal testo generato dall'LLM prima del tag `<DONE>` quando un'azione non deve mostrare output.
- **Decisioni di Mattia**:
  1. **Stime Unificate e Priorità a Token Reali**: preferire sempre l'oggetto `usage` restituito dall'API tramite `include_usage: true`; demandare a `TokenEstimator` solo i controlli di sicurezza pre-flight e allineare `ContextInspector` ad usare lo stesso componente unificato.
  2. **Interruttore Dichiarativo per Inspector**: introdurre `global.context_inspector.enabled: true` in `config.yaml` e template (con tag `<DOC:...>`) per permettere l'attivazione/disattivazione controllata degli snapshot Markdown.
  3. **Sezioni Dedicate per Canale nel Config**: strutturare `channels.cli.show_telemetry: true` e `channels.telegram.show_telemetry: false`, connettendo il metodo `format_telegram()` al canale Telegram.
  4. **Contatore Cumulativo di Sessione**: tracciare in `EngineManager` la somma progressiva dei token di prompt e completamento scambiati nella sessione ed esporla in `/status`.
  5. **Pruning Testo Fantasma prima di `<DONE>`**: a fine turno di un'azione silente (`suppress_next_text`), ripulire il messaggio assistente dalla memoria RAM lasciando solo il marcatore canonico `<DONE>` per non sprecare token nei turni successivi.
- **Debito Tecnico & Bug Rilevati**:
  - `context_inspector.py` (righe 60, 119): stima arbitraria `char_count // 4` invece di usare `TokenEstimator`.
  - `context_inspector.py` (righe 216, 273): scritture sincrone `write_text` e `open("a")` nel ciclo asincrono di `executor.py`.
  - `executor.py` (riga 297): chiamata incondizionata a `ContextInspector` priva di flag di configurazione.
  - `telemetry.py` (riga 92): metodo `format_telegram()` orfano e mai richiamato da nessun canale.
  - `executor.py` (righe 370-385): accumulo del testo superfluo dell'assistente nella `context_window` anche per completamenti silenti con `<DONE>`.
- **Specifiche Task di Rimedio**:
  - Task **FIX-62**: Allineamento di `ContextInspector` a `TokenEstimator` ed esecuzione asincrona delle scritture snapshot su disco (`asyncio.to_thread`).
  - Task **FIX-63**: Parametro dichiarativo `global.context_inspector.enabled: true` in `config.yaml` e `config_template.yaml` (con tag `<DOC:...>`).
  - Task **FIX-64**: Riorganizzazione del config con sezione `channels:` (`channels.cli.show_telemetry: true`, `channels.telegram.show_telemetry: false`) e integrazione di `format_telegram()` in `telegram_channel.py`.
  - Task **FIX-65**: Contatore cumulativo di token per sessione in `EngineManager` (`session_prompt_tokens`, `session_completion_tokens`) con esposizione nel comando `/status`.
  - Task **FIX-66**: Pruning post-turno del testo superfluo prima del marcatore `<DONE>` per risposte a tool silenti, preservando la KV Cache e azzerando l'inquinamento della `context_window`.

### MB 4.1 — Laya Classifier & Model Allocation
- **Moduli Coinvolti**: `core/engine/reflex_layer.py`, `core/dispatcher/base_tool.py`, `config.yaml`, `config_template.yaml`
- **Flussi**: `[F1] User Task`, `[F3] Subtask/Delega`
- **Stato**: `COMPLETATO (Auditato)`
- **Punti di Ispezione**:
  1. Caricamento modello e allocazione hardware: verifica della compatibilità multi-piattaforma, supporto esplicito all'esecuzione su CPU e prevenzione di crash su ambienti privi di acceleratori dedicati.
  2. Eliminazione totale degli hardcoding di ruoli agente: rimozione di controlli per nome (`ricc`, `talpa`, `bradi`) in `_get_agent_profile` e prevenzione di overhead derivante dal parsing integrale di `identity.md` o `instructions.md`.
  3. Integrazione contrattuale in `BaseTool`: definizione dei punti d'aggancio generici `get_reflex_criteria()` e `get_reflex_parameters()` per abilitare qualsiasi tool a dialogare con Laya senza codice cablato nel Core.
  4. Disaccoppiamento dizionari statici: rimozione dei dizionari `STANDARD_TOOL_CRITERIA` e `TOOL_PARAMETER_QUESTIONS` da `reflex_layer.py`.
  5. Architettura di inferenza a due fasi: separazione netta tra selezione del tool candidato (Step 1) e stima opzionale dei parametri (Step 2 condizionale).
- **Decisioni di Mattia**:
  1. **Device CPU come Default Universale**: impostare `reflex.device: "cpu"` come valore predefinito universale per tutti gli ambienti hardware (~30-50ms di latenza tipica), con supporto opzionale a `"gpu"` e `"off"` e fallback automatico trasparente su CPU in caso di indisponibilità hardware.
  2. **Profilo Agente Snello (Zero Hardcoding)**: eliminare qualsiasi matching cablato sui nomi dei bot; non caricare file lunghi come `identity.md` o `instructions.md` che saturerebbero il limite di caratteri di Laya; utilizzare unicamente il campo dichiarativo opzionale `description` in `config.yaml` o il solo nome dell'agente.
  3. **Contratti Generici su `BaseTool`**: introdurre in `BaseTool` i metodi `get_reflex_criteria()` (con riutilizzo predefinito della descrizione dal manifest/schema) e `get_reflex_parameters()`, garantendo la piena aderenza all'architettura a plugin puro.
  4. **Inferenza a 2 Step Condizionale**: eseguire lo Step 1 interrogando Laya solo sui tool candidati; attivare lo Step 2 unicamente se il tool più probabile (#1) supera la soglia di confidenza ed espone parametri via `get_reflex_parameters()`.
- **Debito Tecnico & Bug Rilevati**:
  - `reflex_layer.py` (righe 233-239): controlli hardcoded sui nomi dei bot (`ricc`, `talpa`, `bradi`) in `_get_agent_profile`.
  - `reflex_layer.py` (righe 16-32, 65-123): dizionari cablati `STANDARD_TOOL_CRITERIA` e `TOOL_PARAMETER_QUESTIONS`.
  - `reflex_layer.py` (riga 215): invocazione di `laya.load(...)` priva del parametro `device`, con rischio di tentativi errati di allocazione GPU su macchine CPU-only.
  - `reflex_layer.py` (righe 371-385): iniezione indiscriminata nello stesso prompt di tutte le sotto-domande sui parametri per tutti i tool disponibili.
- **Specifiche Task di Rimedio**:
  - Task **FIX-67**: Eliminazione dei controlli cablati sui nomi dei bot in `_get_agent_profile`: uso esclusivo del campo breve opzionale `agents.<nome>.description` o solo identificativo agente.
  - Task **FIX-68**: Aggiunta dei metodi contrattuali `get_reflex_criteria()` (default `self.description`) e `get_reflex_parameters()` su `BaseTool`, completando l'eliminazione dei dizionari statici da `reflex_layer.py`.
  - Task **FIX-69**: Parametro dichiarativo `reflex.device: "cpu"` (con opzioni `"cpu"`, `"gpu"`, `"off"`) in `config.yaml` e `config_template.yaml` (con tag `<DOC:...>`), e fallback automatico su CPU in `reflex_layer.py`.
  - Task **FIX-70**: Riorganizzazione dell'inferenza Laya in 2 fasi: Step 1 (classificazione tool candidati); Step 2 (condizionale, eseguito solo per i parametri del tool vincente tramite `get_reflex_parameters()`).

---

*(Le restanti schede MB 4.2 - MB 7.3 verranno compilate progressivamente durante le sessioni interattive di audit)*

---

## 4. Backlog Consolidato per la Fase di Remediation (Post-Audit)

Tutti i fix e i refactoring concordati durante l'audit vengono raggruppati qui per l'esecuzione batch post-audit:

| ID Fix | Micro-Blocco | Descrizione Intervento | File Coinvolti | Priorità | Test di Riferimento |
|---|---|---|---|---|---|
| **FIX-01** | MB 1.1 | Sostituzione PID con `uuid.uuid4().hex` in `_sync_atomic_write_text` e aggiunta di `f.flush()` + `os.fsync(f.fileno())` prima di `os.replace`. | `core/common/async_io.py` | ALTA | `test/test_lotto_1_fondamenta.py` (COMPLETATO) |
| **FIX-02** | MB 1.1 | Resilienza di lettura in `safe_read_text`: decodifica con `utf-8-sig` e fallback trasparente a `cp1252`/`latin-1` su `UnicodeDecodeError`. | `core/common/async_io.py` | MEDIA | `test/test_lotto_1_fondamenta.py` (COMPLETATO) |
| **FIX-03** | MB 1.2 | Retry resiliente (3 tentativi a 50ms) per `os.replace` in `core/common/async_io.py` per gestire lock concorrenti dell'antivirus su Windows. | `core/common/async_io.py` | MEDIA | `test/test_lotto_1_fondamenta.py` (COMPLETATO) |
| **FIX-04** | MB 1.2 | Rimozione percorsi di business cablati (`Contabilità`) da `DEFAULT_FORBIDDEN_PATTERNS` in `path_resolver.py`, delegando tutto a `config.yaml`. | `core/common/path_resolver.py`, `config.yaml` | ALTA | `test/test_lotto_1_fondamenta.py` (COMPLETATO) |
| **FIX-05** | Zero-Hardcoding | Rimozione `_infer_default_key`: il Dispatcher deduce il parametro primario dallo schema JSON del tool (`primary_parameter` o primo `required`) e lo passa a `normalize_tool_arguments`; fallback neutro `input`. | `core/common/json_repair.py`, `core/dispatcher/dispatcher.py` | ALTA | `test/test_base_tool.py` (COMPLETATO) |
| **FIX-06** | Zero-Hardcoding | Eliminazione dizionario alias cablato in `tool_loader.py` (righe 129-141); ogni tool dichiara i propri alias direttamente nel proprio codice di classe. | `core/dispatcher/tool_loader.py` | MEDIA | `test/test_base_tool.py` (COMPLETATO) |
| **FIX-07** | Zero-Hardcoding | Configurazione dichiarativa di `general_worker` in `config.yaml` / template; passaggio dinamico di `parent_agent` dall'agente chiamante senza dizionari cablati nel runner. | `core/subagents/runner.py`, `config.yaml` | ALTA | `test/test_delega_tool.py` |
| **FIX-08** | Zero-Hardcoding | Risoluzione dinamica dell'agente di fallback per routine e timer tramite `config.get("global.default_agent")` anziché cablare `"BradiBot"`. | `core/scheduler/scheduler.py`, `tools/routine/tool.py` | MEDIA | `test/test_scheduler_routines.py` |
| **FIX-09** | Zero-Hardcoding | Iniezione generica del contesto del chiamante (`ToolExecutionContext`) nell'Executor, eliminando il controllo hardcoded `if tool_name == "delega":`. | `core/engine/executor.py` | MEDIA | `test/test_delega_tool.py` |
| **FIX-10** | Zero-Hardcoding | Disaccoppiamento criteri semantici e domande del Reflex Layer: caricamento dal manifesto/config di ciascun tool o fallback sulla description dello schema, eliminando i dizionari hardcoded in `reflex_layer.py`. | `core/engine/reflex_layer.py` | ALTA | `test/test_reflex_layer.py` |
| **FIX-11** | MB 1.3 | Estensione del supporto a `SecurityEscalationRequired` anche per i tool `read_file` e `list_directory` per consentire letture/esplorazioni autorizzate fuori sandbox. | `tools/read_file/tool.py`, `tools/list_directory/tool.py`, `core/engine/executor.py` | ALTA | `test/test_lotto5_security_and_file_tools.py` (COMPLETATO) |
| **FIX-12** | MB 1.3 | Naming con path-slug (es. `{timestamp}_{slug}_{filename}`) e retention policy automatica FIFO (max 100 backup) per la cartella `.backups/pre_edit/`. | `core/engine/executor.py` | MEDIA | `test/test_lotto5_security_and_file_tools.py` (COMPLETATO) |
| **FIX-13** | MB 1.4 | Implementazione cache multi-chiave (dizionario invalidato su reload) in `ConfigStore` per eliminare l'inutilizzabile cache mono-elemento. | `core/config/read_config.py` | MEDIA | `test/test_lotto_1_fondamenta.py` (COMPLETATO) |
| **FIX-14** | MB 1.4 | Dispatcher thread-safe del callback `on_config_reload` verso l'event loop `asyncio` per prevenire race conditions. | `core/config/read_config.py` | ALTA | `test/test_lotto_1_fondamenta.py` (COMPLETATO) |
| **FIX-15** | MB 1.4 | Copia difensiva (`deepcopy`) in `get_dict` e `get_list` per impedire mutazioni in-place della configurazione in memoria RAM. | `core/config/read_config.py` | MEDIA | `test/test_lotto_1_fondamenta.py` (COMPLETATO) |
| **FIX-16** | MB 1.5 | Registry `TaskTracker` condiviso a livello applicativo integrato nel ciclo di shutdown di `main.py` per tracciare tutti i task asincroni. | `core/common/task_tracker.py`, `main.py` | ALTA | `test/test_stabilization_m5_6.py` |
| **FIX-17** | MB 1.5 | Incremento del timeout di graceful cancellation da 2.0s a 5.0s in `TaskTracker.cancel_all`. | `core/common/task_tracker.py` | MEDIA | `test/test_lotto_1_fondamenta.py` (COMPLETATO) |
| **FIX-18** | MB 1.5 | Aggiunta opzionale del parametro `global.max_log_runs: 0` in `config.yaml` (0 = illimitato) con supporto a potatura opzionale in `LoggerManager`. | `core/common/logger.py`, `config.yaml` | BASSA | `test/test_logger.py` |
| **FIX-19** | MB 2.1 | Pre-validazione dei parametri obbligatori (`required`) a monte nel Dispatcher prima dell'invocazione dei tool. | `core/dispatcher/dispatcher.py` | ALTA | `test/test_base_tool.py` |
| **FIX-20** | MB 2.1 | Eliminazione del fallback a stringhe `_evaluate_legacy_tool_success` ed enforcement universale di `ToolResult`. | `core/engine/executor.py` | MEDIA | `test/test_base_tool.py` (COMPLETATO) |
| **FIX-21** | MB 2.1 | Implementazione del metodo contrattuale `get_primary_parameter() -> Optional[str]` su `BaseTool`. | `core/dispatcher/base_tool.py` | MEDIA | `test/test_base_tool.py` (COMPLETATO) |
| **FIX-22** | MB 2.2 | Creazione del servizio `SecurityService.resolve_and_authorize` nel Core per centralizzare path validation ed escalation, liberando i tool da codice duplicato. | `core/security/security_guard.py`, `tools/read_file/tool.py`, `tools/write_file/tool.py`, `tools/list_directory/tool.py` | ALTA | `test/test_lotto5_security_and_file_tools.py` (COMPLETATO) |
| **FIX-23** | MB 2.2 | Rimozione del controllo residuo hardcoded `"contabilità"` in `tools/list_directory/tool.py` (delega completa al Core e a `config.yaml`). | `tools/list_directory/tool.py` | ALTA | `test/test_lotto5_security_and_file_tools.py` (COMPLETATO) |
| **FIX-24** | MB 2.2 | Guardrail di dimensione massima (>10 MB) in `read_file` per prevenire sovraccarico di memoria RAM su file giganti. | `tools/read_file/tool.py` | MEDIA | `test/test_lotto5_security_and_file_tools.py` (COMPLETATO) |
| **FIX-25** | MB 2.2 | Ottimizzazione degli output di `read_file`, `write_file` e `list_directory` per essere rigorosamente LLM-friendly e token-efficienti. | `tools/read_file/tool.py`, `tools/write_file/tool.py`, `tools/list_directory/tool.py` | MEDIA | `test/test_lotto5_security_and_file_tools.py` (COMPLETATO) |
| **FIX-26** | MB 2.2 | Creazione dell'API interna `UserActionService` / Interaction Bus per richieste di azioni utente (pulsanti/prompt) agnostiche dal canale. | `core/channels/base_channel.py`, `core/engine/executor.py` | ALTA | `test/test_telegram_interactive_buttons.py` |
| **FIX-27** | MB 2.3 | Innalzamento del limite di download a 10 MB (configurabile) in `WebFetcher` per non troncare documentazione estesa. | `tools/fetch_web_page/fetcher.py`, `config.yaml` | MEDIA | `test/test_web_tools.py` |
| **FIX-28** | MB 2.3 | Fallback search engine automatico zero-config e documentazione endpoint SearXNG opzionale in `config.yaml` / `config_template.yaml`. | `tools/web_search/tool.py`, `config.yaml`, `config_template.yaml` | MEDIA | `test/test_web_tools.py` |
| **FIX-29** | MB 2.3 | Formattazione Markdown densa e LLM-friendly (`[Title](URL) — Snippet`) per i risultati restituiti da `web_search`. | `tools/web_search/tool.py` | BASSA | `test/test_web_tools.py` |
| **FIX-30 (COMPLETATO)** | MB 2.4 | Supporto al flag `ephemeral: true` nel Core per agenti stateless: reset a ogni run, zero `memory.md`, nessuna summarization automatica. | `core/engine/engine_manager.py`, `core/engine/context_builder.py` | ALTA | `test/test_lotto6_delega_and_ephemeral.py` |
| **FIX-31 (COMPLETATO)** | MB 2.4 | Migrazione dichiarativa di `general_worker` in `config.yaml` / `config_template.yaml` (con tag `<DOC:...>`) ed eliminazione dizionario hardcoded in `runner.py`. | `core/subagents/runner.py`, `config.yaml`, `config_template.yaml` | ALTA | `test/test_lotto6_delega_and_ephemeral.py` |
| **FIX-32 (COMPLETATO)** | MB 2.4 | `Scoped Context Permissions` per `file_contesto`: autorizzazione dei percorsi nel perimetro di lettura con consultazione on-demand via `read_file`, eliminando il dump grezzo di testo nel prompt. | `core/subagents/runner.py`, `core/security/security_service.py` | ALTA | `test/test_lotto6_delega_and_ephemeral.py` |
| **FIX-33 (COMPLETATO)** | MB 2.4 | Blocco dichiarativo del perimetro filesystem nel System Prompt generato da `ContextBuilder` per TUTTI gli agenti (`working_dir`, `shared_dirs`, `scoped_files`). | `core/engine/context_builder.py` | MEDIA | `test/test_lotto6_delega_and_ephemeral.py` |
| **FIX-34 (COMPLETATO)** | MB 2.4 | Gestione della concorrenza multi-chiamata: coda FIFO per agente (`AgentConcurrencyQueue` in `concurrency.py`) con isolamento rigoroso dei contesti. | `core/engine/concurrency.py` | ALTA | `test/test_lotto6_delega_and_ephemeral.py` |
| **FIX-35 (COMPLETATO)** | MB 2.4 | Sezione `subagents` in `config.yaml` / `config_template.yaml` con `delegation_slot_id: 1` (canale dedicato per tutte le deleghe) e `default_timeout: 180`. | `core/subagents/runner.py`, `config.yaml`, `config_template.yaml` | MEDIA | `test/test_lotto6_delega_and_ephemeral.py` |
| **FIX-36** | MB 2.5 | Isolamento del system prompt dell'oracolo nel file dedicato `tools/chiedi_oracolo/system_prompt.md` con caricamento asincrono sicuro. | `tools/chiedi_oracolo/tool.py`, `tools/chiedi_oracolo/system_prompt.md` | MEDIA | `test/test_milestone_7.py` |
| **FIX-37** | MB 2.5 | Supporto provider agnostico in `ChiediOracoloTool` per qualsiasi endpoint OpenAI-compatibile (cloud o locale fast) con auto-discovery dinamico. | `tools/chiedi_oracolo/tool.py` | MEDIA | `test/test_milestone_7.py` |
| **FIX-38** | MB 2.5 | Supporto zero-config resiliente con safe defaults interni e opzioni dichiarate in `config.yaml` / `config_template.yaml` (`provider`, `model`, `timeout_seconds`). | `tools/chiedi_oracolo/tool.py`, `config.yaml`, `config_template.yaml` | BASSA | `test/test_milestone_7.py` |
| **FIX-39 (COMPLETATO)** | MB 2.6 | Rotazione automatica backup storici di `transactions.csv` (`max_backups`) e salvataggio con `atomic_write_text` (fsync, retry Windows). | `tools/finanza/lib.py`, `tools/finanza/finance_tracker.py` | ALTA | `test/test_lotto4_finanza.py` |
| **FIX-40 (COMPLETATO)** | MB 2.6 | Lettura resiliente `safe_read_text` in `load_csv` con supporto a BOM UTF-8 e codifiche Windows ANSI (`cp1252`/`latin-1`). | `tools/finanza/lib.py` | MEDIA | `test/test_lotto4_finanza.py` |
| **FIX-41 (COMPLETATO)** | MB 2.6 | Incapsulamento cartella contabile (`data_dir`) e `max_backups` nel file dedicato `tools/finanza/config.yaml` con fallback zero-config. | `tools/finanza/config.yaml`, `tools/finanza/lib.py` | ALTA | `test/test_lotto4_finanza.py` |
| **FIX-42** | MB 2.6 | Evoluzione della formattazione grafica/tabellare dell'output Markdown di `finanza` (registrato per futura milestone). | `tools/finanza/finance_tracker.py` | BASSA | `test/test_finanza_tracker.py` |
| **FIX-43** | MB 2.7 | Configurazione dichiarativa dei percorsi (`file_path`, `storage_path`, `template_path`) nei file locali dei tool (`tools/routine/config.yaml`, `tools/heartbeat/config.yaml`, `tools/timer/config.yaml`). | `tools/routine/config.yaml`, `tools/heartbeat/config.yaml`, `tools/timer/config.yaml`, `core/scheduler/scheduler.py` | ALTA | `test/test_scheduler_routines.py` |
| **FIX-44** | MB 2.7 | Creazione di `timers_template.json` ed estrazione degli header documentativi di `routines.yaml` e `heartbeat.yaml` da `scheduler.py` nei rispettivi template dedicati. | `tools/timer/timers_template.json`, `tools/routine/routines_template.yaml`, `tools/heartbeat/heartbeat_template.yaml`, `core/scheduler/scheduler.py` | MEDIA | `test/test_scheduler_routines.py` |
| **FIX-45** | MB 2.7 | Salvataggio atomico resiliente (`atomic_write_json`, `atomic_write_text` con fsync e retry Windows) per `timers.json`, `routines.yaml` e `heartbeat.yaml`. | `core/scheduler/scheduler.py` | ALTA | `test/test_scheduler_routines.py` |
| **FIX-46** | MB 2.7 | Risoluzione dinamica dell'agente assegnatario di default in `RoutineTool` via `config.get("global.default_agent")` anziché cablare `"BradiBot"`. | `tools/routine/tool.py` | MEDIA | `test/test_scheduler_routines.py` |
| **FIX-47** | MB 3.1 | Implementazione Frozen System Prompt in `ContextBuilder` per azzerare il TTFT e proteggere la KV Cache della GPU locale, gestendo aggiornamenti dinamici via messaggi append-only. | `core/engine/context_builder.py`, `core/engine/executor.py` | ALTA | `test/test_lotto3.py` (COMPLETATO) |
| **FIX-48** | MB 3.1 | Esclusione automatica di `memory.md` in `ContextBuilder` per agenti marcati con il flag universale `ephemeral: true`. | `core/engine/context_builder.py` | MEDIA | `test/test_lotto3.py` (COMPLETATO) |
| **FIX-49** | MB 3.1 | Guardrail difensivo sui token del System Prompt: warning esplicito nei log e troncamento di sicurezza a 20.000 token (~80.000 caratteri). | `core/engine/context_builder.py` | MEDIA | `test/test_lotto3.py` (COMPLETATO) |
| **FIX-50** | MB 3.2 | Pulizia universale del payload OpenAI in `LLMClient`: eliminazione definitiva dei parametri proprietari `lmstudio` e `chat_template_kwargs`. | `core/engine/llm_client.py` | ALTA | `test/test_lotto3.py` (COMPLETATO) |
| **FIX-51** | MB 3.2 | Timeout di connessione differenziato (`connect=10.0s`) con biforcazione: fallback automatico per background task e richiesta interattiva utente (`Riprova / Fallback ({fallback_model}) / Annulla`) per chat diretta, senza hardcoding di fornitori. | `core/engine/llm_client.py`, `core/channels/base_channel.py` | ALTA | `test/test_llm_client.py` |
| **FIX-52** | MB 3.2 | Supporto al parametro dichiarativo `type: local | cloud` nei provider in `config.yaml` / `config_template.yaml` per la corretta attivazione del semaforo di protezione GPU. | `core/engine/llm_client.py`, `config.yaml`, `config_template.yaml` | MEDIA | `test/test_llm_client.py` |
| **NOTE-LAYA-01** | MB 4.1 | Specifica architetturale: estensione facoltativa a 2° step per Laya per suggerire all'LLM i parametri caratteristici del tool più probabile (se dichiarati nel manifesto/config del tool). | `core/engine/reflex_layer.py`, `tools/` | MEDIA | `test/test_reflex_layer.py` |
| **FIX-53** | MB 3.3 | Iniezione KV-safe della direttiva `suppress_next_text` (`<DONE>`) esclusivamente nell'ultimo messaggio `tool` della cronologia anziché alterare il `system_prompt`. | `core/engine/executor.py` | ALTA | `test/test_lotto3.py` (COMPLETATO) |
| **FIX-54** | MB 3.4 | Transizione da `enable_thinking` a `show_thinking: true|false` a livello agente/globale: controllo della visibilità in chat senza sopprimere l'inferenza di reasoning e salvataggio immutabile su `.jsonl`. | `core/engine/executor.py`, `core/engine/llm_client.py` | ALTA | `test/test_lotto3.py` (COMPLETATO) |
| **FIX-55** | MB 3.4 | Risoluzione del bug di chunking su Telegram: sostituzione dello split cieco a 4000 caratteri con Smart Chunking semantico su newline con preservazione dei tag HTML e delle quote `> `. | `core/channels/telegram_channel.py` | ALTA | `test/test_lotto3.py` (COMPLETATO) |
| **FIX-56** | MB 3.4 | Supporto esteso delle varianti di tag di reasoning in `extract_thinking` (`<think>`, `<thought>`, ecc.). | `core/engine/executor.py`, `core/engine/llm_client.py` | BASSA | `test/test_lotto3.py` (COMPLETATO) |
| **FIX-57** | MB 3.4 | Definizione univoca di `preserve_thinking_in_loop` a livello di agente con default `true` in `config.yaml` e `config_template.yaml` (con tag `<DOC:...>`). | `config.yaml`, `config_template.yaml`, `core/engine/executor.py` | MEDIA | `test/test_lotto3.py` (COMPLETATO) |
| **NOTE-UX-01** | MB 3.4 | Notifica sintetica preliminare delle invocazioni dei tool (`🔧 Invocazione: tool(...)`) per i tool che non espongono direttamente il proprio output all'utente. | `core/engine/executor.py`, `core/channels/telegram_channel.py` | BASSA | `test/test_executor.py` |
| **FIX-58** | MB 3.5 | Persistenza completa dei `tool_calls` e `tool_call_id` in `SessionWriter` e ripristino bidirezionale conforme allo standard OpenAI in `_init_session_state`. | `core/engine/executor.py`, `core/engine/engine_manager.py` | ALTA | `test/test_lotto3.py` (COMPLETATO) |
| **FIX-59** | MB 3.5 | Standardizzazione del timestamp ISO 8601 a livello di record JSONL in `SessionWriter` e rimozione del prefisso grezzo `[HH:MM]` dal prompt dell'utente. | `core/engine/session_writer.py`, `core/engine/executor.py` | MEDIA | `test/test_lotto3.py` (COMPLETATO) |
| **FIX-60** | MB 3.5 | Record di metadati canonico (`_type: "metadata"`) ad apertura sessione con tracciamento generico di lineage (`parent_agent`, `parent_session_id`) basato su architettura a plugin puro. | `core/engine/session_writer.py`, `core/subagents/runner.py` | MEDIA | `test/test_lotto3.py` (COMPLETATO) |
| **FIX-61** | MB 3.5 | Resilienza I/O in `SessionWriter`: serializzazione scritture tramite `asyncio.Lock`, invocazione di `flush()` + `fsync()` e retry per lock concorrenti su Windows. | `core/engine/session_writer.py` | ALTA | `test/test_lotto3.py` (COMPLETATO) |
| **NOTE-LAYA-02** | MB 4.1 | Switch di allocazione per il modello Laya (`device: gpu | cpu | off`) in `config.yaml` e `config_template.yaml` (con tag `<DOC:...>`). | `core/engine/reflex_layer.py`, `config.yaml`, `config_template.yaml` | MEDIA | `test/test_reflex_layer.py` |
| **FIX-62** | MB 3.6 | Allineamento stime token di `ContextInspector` tramite `TokenEstimator` ed esecuzione asincrona non bloccante delle scritture snapshot su disco (`asyncio.to_thread`). | `core/engine/context_inspector.py` | MEDIA | `test/test_context_inspector.py` |
| **FIX-63** | MB 3.6 | Introduzione del parametro dichiarativo `global.context_inspector.enabled: true` in `config.yaml` e `config_template.yaml` (con tag `<DOC:...>`) per disattivare opzionalmente gli snapshot Markdown. | `config.yaml`, `config_template.yaml`, `core/engine/executor.py` | BASSA | `test/test_context_inspector.py` |
| **FIX-64** | MB 3.6 | Riorganizzazione della configurazione con sezione dedicata `channels:` (`channels.cli.show_telemetry: true`, `channels.telegram.show_telemetry: false`) e cablaggio di `format_telegram()` in `telegram_channel.py`. | `config.yaml`, `config_template.yaml`, `core/channels/telegram_channel.py` | MEDIA | `test/test_lotto3.py` (COMPLETATO) |
| **FIX-65** | MB 3.6 | Contatore cumulativo di token per sessione in `EngineManager` (`session_prompt_tokens`, `session_completion_tokens`) con esposizione nel comando `/status`. | `core/engine/engine_manager.py`, `core/engine/commands.py` | BASSA | `test/test_engine_manager.py` |
| **FIX-66** | MB 3.6 | Pruning post-turno del testo superfluo prima del marcatore `<DONE>` per risposte a tool silenti (`suppress_next_text`), azzerando l'inquinamento della `context_window` nei turni successivi. | `core/engine/executor.py` | ALTA | `test/test_lotto3.py` (COMPLETATO) |
| **FIX-67** | MB 4.1 | Eliminazione controlli hardcoded sui nomi dei bot in `_get_agent_profile`: risoluzione tramite campo breve opzionale `agents.<nome>.description` o solo identificativo agente. | `core/engine/reflex_layer.py` | ALTA | `test/test_reflex_layer.py` |
| **FIX-68** | MB 4.1 | Metodo contrattuale `get_reflex_criteria()` (default `self.description`) su `BaseTool` per la registrazione dinamica dei criteri di Laya. | `core/dispatcher/base_tool.py`, `core/engine/reflex_layer.py` | ALTA | `test/test_base_tool.py` (COMPLETATO) |
| **FIX-69** | MB 4.1 | Parametro dichiarativo `reflex.device: "cpu"` (opzioni `"cpu"`, `"gpu"`, `"off"`) in `config.yaml` e template (con tag `<DOC:...>`) con fallback trasparente su CPU. | `core/engine/reflex_layer.py`, `config.yaml`, `config_template.yaml` | MEDIA | `test/test_reflex_layer.py` |
| **FIX-70** | MB 4.1 | Inferenza Laya in 2 fasi: Step 1 (classificazione tool candidati); Step 2 (condizionale, per i soli parametri del tool vincente esposti da `get_reflex_parameters()`). | `core/engine/reflex_layer.py` | MEDIA | `test/test_reflex_layer.py` |
