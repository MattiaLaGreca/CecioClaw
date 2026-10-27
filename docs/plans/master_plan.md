# CecioClaw — Master Plan di Sviluppo

Documento di riferimento per l'evoluzione architetturale e funzionale di CecioClaw.
Ogni feature viene sviluppata secondo il protocollo **Design First**: specifica formale e contratti di interfaccia definiti prima di modificare il codice.

---

## 🧭 Metodologia di Sviluppo ("Feature-by-Feature")

Per garantire massima pulizia e zero regressioni:

1. **Scheda Tecnica della Feature (RFC)**:
   - Obiettivo e perimetro (cosa fa e cosa NON fa).
   - Impatto sui file esistenti.
   - Firme di funzioni, contratti I/O, schemi dati.
   - Gestione errori ed edge cases.
2. **Review & Approvazione**:
   - Conferma del design prima di toccare qualsiasi riga di codice.
3. **Implementazione Chirurgica**:
   - Modifica isolata dei soli file interessati.
4. **Verifica & Smoke Test**:
   - Esecuzione dei test mirati e validazione del comportamento.
5. **Chiusura & Tag**:
   - Consolidamento della feature e passaggio alla successiva.

---

## 🗺️ Roadmap a 5 Milestone

### Milestone 1: Fondamenta & Resilienza del Core (Kernel Hardening)
*Obiettivo: Rendere il core affidabile, sicuro e protetto da crash o corruzioni.*

- [x] **M1.1 — Ristrutturazione Config & Template**
  - Validazione hardcoded per campi obbligatori di sistema.
  - Fallback trasparente su `config_template.yaml` per valori opzionali.
  - Tagging esplicito dei blocchi di commenti per preservarli con `ruamel.yaml`.
- [x] **M1.2 — Security & Privacy Guard (Forbidden Paths)**
  - Guardrail invalicabile a livello `Paths` per bloccare accessi a percorsi sensibili (`Contabilità`, `.git`, `.env`).
- [x] **M1.3 — Heuristic Token Estimator**
  - Calcolo preventivo dell'occupazione del contesto prima della chiamata API per evitare errori 400 da LM Studio.
- [x] **M1.4 — Fallback Model & Gestione Thinking**
  - Gestione del modello alternativo in caso di disconnessione o errore del primario.
  - Estrazione e visualizzazione del flusso `<think>` in streaming (CLI/Telegram).
  - Potatura automatica del thinking dai turni passati per evitare context leak.
  - Opzione facoltativa `preserve_thinking_in_loop`: mantiene il reasoning tra i passaggi intermedi di un tool call all'interno dello stesso turno per poi potarlo alla risposta finale.
- [x] **M1.5 — JSON Repair & Concurrency Lock**
  - Sanitizzazione automatica dei payload dei tool call malformati generati da modelli locali.
  - `asyncio.Lock` sul processamento dell'input per evitare race conditions durante l'hot-reload.

---

### Milestone 2: Standardizzazione I/O & Tooling Base
*Obiettivo: Formalizzare l'interfaccia dei tool e implementare gli strumenti operativi mancanti.*

- [x] **M2.1 — Classe Astratta `BaseTool`**
  - Definizione formale del contratto di ogni tool (interfaccia tipizzata con input schema e metadata).
- [x] **M2.2 — Rinomina Definitiva `finance_tracker` in `finanza`**
  - Sostituzione globale dei riferimenti verso il nome ufficiale `finanza`, prompt aggiornati, firme interne modernizzate e alias retrocompatibile nel Dispatcher.
- [x] **M2.3 — Ciclo di Memoria: `summarize_session` & Promozione (`consolidate_memory`)**
  - Tool di sintesi sessione (cache-aware con modalità auto/structural/model), archiviazione su disco, rolling buffer delle sessioni chiuse e comando/meccanismo di promozione e distillazione dei fatti stabili in `memory.md`.
- [x] **M2.4 — Tool `cerca_memoria` (Historical Recall / Memory Search)**
  - Ricerca rapida (keyword/BM25 o semantica leggera) attraverso tutte le sessioni storiche dell'agente (`.jsonl`, file non promossi e archivi) per consentire al bot e all'utente di richiamare informazioni ed estratti da interazioni passate.
- [x] **M2.5 — Tool Sandboxed per Operazioni su File**
  - Tool per leggere, scrivere e modificare file in `main_workspace` nel rispetto delle regole di sandbox.
- [x] **M2.6 — Potenziamento `web_search`**
  - Aggiunta della lettura/estrazione del contenuto testuale delle pagine trovate per dare contesto reale all'agente.

---

### Milestone 3: Canali Disaccoppiati & Controllo Utente
*Obiettivo: Disaccoppiare la CLI e Telegram dal motore e migliorare la reattività.*

- [x] **M3.1 — Sfoltimento di `main.py` (Channel Architecture)**
  - Estrazione degli handler Telegram in `core/channels/telegram_channel.py`.
  - Estrazione del loop CLI in `core/channels/cli_channel.py`.
  - Riduzione di `main.py` a puro entrypoint orchestratore (< 100 righe).
- [x] **M3.2 — Comando `/stop` (Abort Asincrono)**
  - Segnale di cancellazione pulita dell'inferenza in volo senza crash o riavvii di sistema.
- [x] **M3.3 — Telemetria Locale & Speed Metrics**
  - Stampa discreta delle metriche prestazionali (tok/s, TTFT, token prompt/completamento).
- [x] **M3.4 — Bottoni Interattivi Telegram**
  - Gating interattivo dei tool con pulsanti inline di approvazione e opzioni di follow-up.

---

### Milestone 4: Multi-Agente & Automazione
*Obiettivo: Coordinare agenti specializzati e azioni pianificate.*

- [x] **M4.1 — Profilo Agente "TalpaBot" 🦡**
  - Definizione dell'identità, prompt di sistema, workspace e tool dedicati alla ricerca profonda (in sostituzione di ResearchBot).
- [x] **M4.2 — Subagent Delegation Engine (`delega`) & Lavagna Condivisa**
  - Tool nativo `delega` (alias `delega_task`) per invocare subagenti specialisti (`TalpaBot`, `RiccBot`) o generici (`general_worker`) in contesti isolati.
  - Passaggio di contesto efficiente tramite `file_contesto: list[str]` (zero overhead di token per l'orchestratore).
  - Iniezione direttive esecutive in sola lettura (`subagent_directive.md`).
  - Lavagna comune per coordinamento trasversale (`main_workspace/_context/minimal/blackboard.md`).
- [ ] **M4.3 — Background Scheduler, Routine & Heartbeat**
  - [x] **M4.3a — Core Scheduler, Timer Deterministici & Comando `/timer`**
    - Motore asincrono scheduler in background (`core/scheduler/`).
    - Timer one-shot deterministici (senza LLM a runtime per zero latenza) salvati in `sessions/timers.json`.
    - Comando `/timer` (list, cancel, impostazione veloce) e tool `timer` per gli agenti.
    - Notifiche push con pulsanti Telegram Snooze matematici `[💤 +5m]` `[💤 +15m]` `[💤 +1h]` `[✅ Fatto]` (zero token).
    - Catch-up al boot per timer scaduti a PC spento.
  - [x] **M4.3b — Engine Unificato `routine` & Comando `/pianifica` (Azioni One-Shot & Periodiche)**
    - Configurazione unica con template commentato (`main_workspace/routines.yaml` e `routines_template.yaml`).
    - Supporto ad azioni sia One-Shot che Periodiche/Cron, sia Deterministiche (`tipo: "tool"`) che Agentiche (`tipo: "agentico"`).
    - Flag `ask_before_execute` (conferma interattiva), `misfire_policy` (max 1 run al boot per catch-up) e selezione canale.
    - Comando `/pianifica` (alias `/schedule`) e tool `routine` per gli agenti.
  - [x] **M4.3c — Risveglio Periodico Autonomo (Heartbeat Multi-Agente)**
    - Battito cardiaco sincronizzato agli orari esatti `:00` e `:30` (default ogni 30m, 24/7 o finestra oraria configurabile).
    - Regola anti-sovrapposizione (*Skip on overlap*): se il lavoro delle :00 dura oltre 30m, il battito delle :30 viene saltato.
    - Supporto multi-agente (BradiBot per bacheca, RiccBot per finanze, TalpaBot per ricerche).
    - Checklist esplicita e tool forzati di ispezione.
    - Regola del silenzio (*Quiet by default*): token `HEARTBEAT_OK` per notificare l'utente solo al compimento di un lavoro reale o urgenze.
- [-] **M4.4 — Flotta Agenti Specialistici** *(Posticipato al Backlog Futuro)*
  - Configurazione progressiva di ulteriori agenti specializzati (Architetto, Archivista, Coding, Tracker) rimandata ad evoluzioni successive per consolidare prima l'infrastruttura esistente.

---

### Milestone 5: Consolidamento, Rifinitura & Clean-up Generale
*Obiettivo: Bonificare il debito tecnico accumulato, rimuovere codice obsoleto e consolidare test e documentazione.*

- [x] **M5.1 — Audit di Coerenza & Rimozione Codice Dead/Legacy**
  - Identificazione ed eliminazione sistematica di fallback temporanei e shims (unificazione canonica `shared_dirs` vs `shared_directories`).
  - Bonifica di `sys.path.insert(0, str(_finanza_dir))` in `tools/finanza/tool.py` con import relativi e resilience package.
  - Protezione sessioni di produzione da test (`test_async_abort.py` su `tmp_path`, `SessionWriter(base_dir=...)` e sanitizzazione `startup_tasks`).
  - Avvio immediato Telegram (< 1s) con polling non bloccante e `startup_tasks` in background asincrono per non perdere mai messaggi.
  - Canale/Chat di debug Telegram (`debug_chat_id`) con notifiche automatiche di sistema (avvio 🚀, avanzamento ⏳, completamento ✅).
  - Raffinamento RBAC per bottoni Telegram (vincolo allo `user_id` del richiedente) e gestione sicura con alert di pulsanti orfani post-riavvio.
- [x] **M5.2 — Standardizzazione Stile, Type Hinting & Docstring**
  - Uniformazione delle firme, type hints (mypy/pyright compliant) e docstring su tutti i moduli di `core/`, `tools/` (firma canonica `execute(args, agent_name)` per i 12 tool) e script di supporto.
- [x] **M5.3 — End-to-End Test Suite & Hardening della CI/Test Runner**
  - Consolidamento della suite di test completa (`pytest`), configurazione deterministica `pytest.ini`, bonifica radicale di `requirements.txt` (via pacchetti inutilizzati, solo dipendenze reali e snelle) e test runner scripts (`run_tests.bat`, `run_tests.sh`).
- [x] **M5.4 — Allineamento Documentazione, Config & Setup Finale**
  - Correzione endpoint failover Google Gemini (`/v1beta/openai`), bonifica tool fantasma in `config.yaml`, allineamento 12 tool nativi e `debug_chat_id` in `config_template.yaml`, script bootstrap Linux `run.sh` e documentazione ufficiale `README.md`.
- [x] **M5.5 — Deep Refactoring, Concorrenza & Kernel Hardening**
  - Tipizzazione `ToolResult` ed eliminazione del bug euristico dei "due punti" in `executor.py` per affidabilità di context injection.
  - I/O asincrono atomico (`core/common/async_io.py`) e rimozione definitiva della generazione del `.md` di sessione (mantenuto solo `.jsonl` canonico).
  - Cache `st_mtime` in `ContextBuilder` per azzeramento letture ridondanti su disco nel loop REACT.
  - Salvaguardia contabile in `FinanceTracker` con ripristino da `.bak`, dump diagnostico `.corrupted` e blocco sovrascritture distruttive su errori JSON.
  - Fix crash `AttributeError` su Telegram in `scheduler.py` con filtraggio rigoroso per agente.
  - Task lifecycle management con `TaskTracker` per prevenire GC anticipata e garantire shutdown ordinato.
  - Semaforo locale e serializzazione inferenza LLM per prioritizzare le richieste interattive utente rispetto ai task di background.
  - Lock per-agente in `MemoryManager` e rimozione definitiva degli stub obsoleti (`core/session/session_writer.py`, `core/engine/router.py`).
- [x] **M5.6 — Stabilization, Kernel Hardening Hotfix & Tool Standardization**
  - Fix semaphore leak in `inference_lock` (`llm_client.py`) con flag `has_lock` per impedire la rottura del mutex GPU in caso di cancellazione asincrona.
  - Scritture atomiche non bloccanti in `write_file` con `atomic_write_text` per azzerare rischi di data loss su stop o crash improvvisi.
  - Unificazione simmetrica delle chiavi di configurazione `working_dir` e `working_directory` in context builder, memory manager e path resolver.
  - Standardizzazione ed adozione della dataclass `ToolResult` su tutti i 12 tool nativi con eliminazione dei falsi negativi/positivi nell'euristica di `executor.py`.
  - Logging stack trace delle eccezioni non gestite nei background task di `TaskTracker`.
  - Bonifica I/O sincrono su logging `api_debug`, scansione memorie su thread dedicato e lock asincroni thread-safe in `MemoryManager`.

---

### Milestone 6: Efficienza Contesto, Dual OS (Windows/Linux), Sicurezza & Usabilità Scheduler
*Obiettivo: Disaccoppiare le cartelle di lavoro dal contesto reale, garantire la piena portabilità 24/7 su Linux e Windows, abilitare le variabili d'ambiente nel config, blindare i prompt di sistema e rendere trasparenti e auto-documentati Timer, Routine e Heartbeat.*

- [x] **M6.1 — Disaccoppiamento `shared_dirs` (Workspace) vs `shared_context` (Contesto)**
  - Correzione in `context_builder.py`: cessazione del dump massivo del contenuto dei file da `shared_dirs`.
  - Le `shared_dirs` tornano al loro scopo originario (cartelle di lavoro condivise per filesystem e autorizzazioni sandbox); nel system prompt viene solo segnalata all'agente la disponibilità delle cartelle con i percorsi utilizzabili via `list_directory`, `read_file` e `write_file`.
  - Mantenimento del vero contesto condiviso intenzionale tramite `main_workspace/_context/minimal/`, `load_optional_context` e supporto per file di contesto espliciti.
- [x] **M6.2 — Dual OS Cross-Platform (Windows & Linux Native)**
  - Gestione condizionale dei segnali POSIX (`SIGTERM`, `SIGINT`) su Linux per graceful shutdown asincrono (salvataggio sessioni e stop task scheduler) e `KeyboardInterrupt` su Windows.
  - Verifica case-sensitivity dei percorsi di directory e file per evitare `FileNotFoundError` su filesystem Linux ext4.
  - Creazione del systemd service unit file `deploy/cecioclaw.service` con timeout di arresto controllato (`TimeoutStopSec=25`) per esecuzione continua 24/7.
- [x] **M6.3 — Supporto Dinamico `${ENV_VAR:-default}` nel Config**
  - Risoluzione ricorsiva post-load in `read_config.py` delle variabili d'ambiente con sintassi `${VAR}` e fallback `${VAR:-default}` sui soli campi stringa.
  - Zero rischio di corruzione della struttura YAML e possibilità di non committare API key o token Telegram in chiaro nel repository.
- [x] **M6.4 — Protezione Immutabile dei Prompt di Sistema**
  - Inserimento di `instructions.md`, `agent.md`, `identity.md` e `subagent_directive.md` in `DEFAULT_FORBIDDEN_PATTERNS` di `SecurityGuard`.
  - Blocco assoluto a livello di `write_file` ed `edit_file`: le direttive fondative non possono essere alterate o cancellate dagli agenti.
- [x] **M6.5 — Documentazione Inline & Usabilità dello Scheduler (Timer, Routine, Heartbeat)**
  - Aggiunta in `config.yaml` / `config_template.yaml` della sezione documentata `# <DOC:scheduler>` che mappa chiaramente dove risiedono e come si configurano i tre pilastri temporali (`main_workspace/routines.yaml`, `main_workspace/heartbeat.yaml`, `sessions/timers.json`).
  - Arricchimento dei file di configurazione `routines.yaml` e `heartbeat.yaml` con commenti esaustivi, sintassi degli esempi, spiegazione di `misfire_policy`, canali, e token `silence_token`.
  - Protezione della documentazione e dei commenti YAML nei meccanismi di salvataggio dello scheduler affinché non vengano rimossi al cambio di stato runtime.

---

### Milestone 7: Motore di Inferenza Avanzato, Cloud Oracle & Privilege Escalation
*Obiettivo: Azzerare la latenza TTFT nei modelli locali, fornire una valvola di sfogo cloud ultra-rapida e consentire modifiche controllate con snapshot.*

- [x] **M7.1 — Config-Driven Slot Pinning & KV Cache Reuse**
  - Configurazione dichiarativa in `config.yaml` (`inference_slot_id` per ciascun agente, es. BradiBot, RiccBot, e per i subagenti).
  - Instradamento dei messaggi verso il motore di inferenza locale (LM Studio / llama.cpp) tramite identificativi di corsia fissi decisi dall'utente.
  - Conservazione e riutilizzo della KV cache dei system prompt e dei tool, azzerando il TTFT (Time To First Token) ed evitando il cache thrashing tra agenti concorrenti.
- [x] **M7.2 — Fast Cloud Oracle (`chiedi_oracolo`)**
  - Tool bot-to-bot verso provider cloud veloce (Google Gemini Flash Lite) con system prompt sintetico deterministico (zero convenevoli, solo output tecnico/JSON).
  - Timeout rigido HTTP a 12-15s con ritorno strutturato `ToolResult(success=False)` per non congelare il bot in attesa e consentire all'agente di ripiegare autonomamente.
- [x] **M7.3 — Privilege Escalation Tipizzata con Auto-Backup Pre-Edit**
  - Eccezione `SecurityEscalationRequired` intercettata da gate approvazione Telegram/CLI per operazioni fuori sandbox.
  - Snapshot atomico preventivo in `.backups/pre_edit/<timestamp>_<filename>` prima di ogni scrittura autorizzata.

---

### Milestone 8: Memoria Cognitiva & Ricerca Ibrida SQLite FTS5
*Obiettivo: Rendere istantanea la ricerca nelle memorie storiche e distillare automaticamente l'esperienza degli agenti.*

- [ ] **M8.1 — Ricerca Ibrida nelle Sessioni Storiche (`cerca_memoria` 2.0)**
  - Superamento della scansione lineare sequenziale $O(N)$ dei file `.jsonl` su disco.
  - Micro-database SQLite FTS5 locale (nativo Python, zero dipendenze esterne) con ranking BM25 sub-millisecondo per le sessioni passate.
  - Indicizzazione automatica e incrementale al rollover o completamento delle sessioni.
- [ ] **M8.2 — Consolidamento Cognitivo della Memoria**
  - Superamento delle regex grezze in `consolidate_memory()`.
  - Processo di distillazione asincrono affidato all'agente con eliminazione di contraddizioni e ridondanze in `memory.md`.

---

### Milestone 9: Flotta Agenti Specialistici & Bus Multi-Agente Asincrono
*Obiettivo: Scalare le capacità operative del sistema con ruoli verticali coordinati.*

- [ ] **M9.1 — Profili Agenti Verticali (Architetto, Coding, Tracker, Archivista)**
  - Configurazione formale di agenti specializzati con directive e toolset dedicati.
- [ ] **M9.2 — Asynchronous Delegation & Abort Propagation**
  - Esecuzione non bloccante della delega e propagazione automatica del comando `/stop` a tutti i subagenti attivi.
- [ ] **M9.3 — Workspace Effimeri per Worker Generici**
  - Cartelle temporanee isolate `main_workspace/_tmp/worker_<uuid>/` per compiti una tantum con auto-cleanup al termine del task.

---

### Milestone 10: Efficienza KV-Cache su Sessioni Lunghe & Skill-Tuning dei Tool
*Obiettivo: Garantire zero-thrashing della cache su conversazioni da 100k+ token e massimizzare l'affidabilità dei tool tramite tuning descrittivo.*

- [ ] **M10.1 — KV-Cache Zero-Thrashing & System Prompt Freezing**
  - **Congelamento System Prompt**: Durante una sessione attiva (anche da 100.000+ token), il System Prompt generato al turno 1 rimane rigidamente immutabile.
  - **Notifiche Append-Only in Chat**:
    * Se scatta un nuovo giorno durante la sessione, non si rigenera il System Prompt (per non invalidare la cache): si inietta una direttiva append-only in chat (`{"role": "system", "content": "📅 Cambio giorno: oggi è YYYY-MM-DD (Giorno)"}`).
    * Se l'agente o l'utente aggiornano `blackboard.md`, l'aggiornamento viene notificato in-chat come evento di sistema in avanti, preservando al 100% la cache prefill esistente.
- [ ] **M10.2 — Skill-Tuning dei Tool Critici (`finanza`, `delega`, `cerca_memoria`, `web_search`)**
  - Ottimizzazione ad alta densità delle definizioni di Function Calling (`tools/*/tool.json` o schemi `BaseTool`):
    * **`finanza`**: Enforzamento `enum` per tipi (`income`, `expense`, `invested`), categorie per ciascun tipo, regola fissa su ripetizioni e divieto esplicito di `balance` a vuoto.
    * **`delega`**: Criteri di routing mirati (`TalpaBot` per ricerca/web, `RiccBot` per contabilità, `general_worker` per file) e gestione chiara di `file_contesto`.
    * **`cerca_memoria`**: Specifiche stringenti per query concise e keyword mirate.
    * **`web_search`**: Indicazioni su quando impostare `fetch_content: false` vs `true`.
  - Rimozione di ambiguità e allucinazioni senza appesantire `instructions.md`.
- [ ] **M10.3 — Reflex Layer / Laya Integration (Architettura Discreta)**
  - Suggerimento riflessivo non forzato con ranking top-K (3-5 scelte plausibili e probabilità).
  - Nessuna rigenerazione a ogni step nei passaggi intermedi delle catene di tool (l'agente si arrangia dopo il primo tool fino al nuovo messaggio utente).
  - Trasparenza totale nei log di contesto e debug separato.

---

## 💡 Backlog Tecnico & Idee Future
Idee e miglioramenti tracciati per le evoluzioni successive:
1. **Comando di Sistema `/diagnostica`:** Stato di raggiungibilità provider (LM Studio, Gemini), saturazione token sessione attiva, prossimi job scheduler su CLI e Telegram.
2. **Micro-Webhook Locale:** Endpoint HTTP asincrono locale (porta configurabile) per ricevere notifiche push da script bash, cron o home automation.
3. **Backup Automatico `/backup`:** Snapshot compresso (`.zip`) di `sessions/`, `agents/*/memory.md` e `main_workspace/` con retention a 14 giorni.


