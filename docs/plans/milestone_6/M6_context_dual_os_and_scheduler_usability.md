# RFC: Milestone 6 — Efficienza Contesto, Dual OS, Sicurezza Prompt & Usabilità Scheduler

## 1. Obiettivi della Milestone
La **Milestone 6** si concentra sul rendere CecioClaw leggero nel consumo di token, pienamente compatibile ed eseguibile 24/7 su ambienti server Linux (systemd) e workstation Windows, configurabile in sicurezza tramite variabili d'ambiente `.env`, protetto da alterazioni allucinate dei prompt di sistema, e con un'infrastruttura temporale (Timer, Routine, Heartbeat) trasparente, intuitiva e auto-documentata nei file di configurazione.

---

## 2. Dettaglio Tecnico delle Sotto-Componenti

### M6.1 — Disaccoppiamento `shared_dirs` vs `shared_context`
- **File:** `core/engine/context_builder.py`
- **Comportamento attuale:** `ContextBuilder` scandisce tutti i file `.md` e `.txt` dentro ciascuna cartella in `shared_dirs` e ne appende il contenuto integrale nel prompt di sistema ad ogni turno, generando context bloat e latenza TTFT.
- **Nuovo comportamento:**
  - `shared_dirs` sono cartelle di lavoro condivise nel filesystem (autorizzate in `path_resolver.py` per tool come `read_file`, `write_file`, `list_directory`).
  - Nel system prompt, `ContextBuilder` non inietta più i contenuti integrali, ma espone un sommario esplicito delle cartelle di lavoro disponibili all'agente:
    ```markdown
    ### Cartelle di Lavoro Condivise (shared_dirs)
    - `main_workspace/data`
    - `main_workspace/ResearchResults`
    *(I file in queste cartelle sono accessibili tramite i tool 'list_directory', 'read_file' e 'write_file')*
    ```
  - Il contesto condiviso reale e intenzionale rimane riservato a:
    - `main_workspace/_context/minimal/` (sempre iniettato per tutti gli agenti).
    - `load_optional_context` (file specifici da `main_workspace/_context/optional/`).

### M6.2 — Dual OS Cross-Platform (Windows & Linux Native)
- **File:** `core/common/os_helper.py`, `main.py`, `deploy/cecioclaw.service`
- **Gestione Segnali POSIX:**
  - Su Linux, `systemd` e `docker` inviano `SIGTERM` o `SIGINT` per richiedere l'arresto.
  - Implementare `setup_graceful_shutdown(loop, shutdown_coroutine)`:
    - Su piattaforme non-Windows (`sys.platform != "win32"`): registra i signal handler con `loop.add_signal_handler(sig, ...)`.
    - Su Windows: non solleva `NotImplementedError` e si affida al canonico `KeyboardInterrupt` o gestione eventi Windows.
- **Systemd Unit File:**
  - Creare `deploy/cecioclaw.service` con riavvio automatico (`Restart=always`, `RestartSec=5`), timeout arresto controllato (`TimeoutStopSec=25`), file `.env` e utente dedicato.
- **Verifica Case-Sensitivity:**
  - Garantire che i percorsi interni (`main_workspace`, `agents`, `sessions`) usino naming coerente e case-sensitive.

### M6.3 — Supporto Dinamico `${ENV_VAR:-default}` nel Config
- **File:** `core/config/read_config.py`
- **Implementazione:**
  - Definire funzione ricorsiva `expand_env_vars(data: Any) -> Any` che processa dizionari, liste e stringhe post `yaml.safe_load`.
  - Regex compilata: `r"\$\{([A-Za-z0-9_]+)(?::-([^}]*))?\}"`.
  - Supportare sia `${NOME_VAR}` che fallback `${NOME_VAR:-valore_default}`.
  - Non corrompe la sintassi YAML poiché opera sull'albero dati deserializzato.
  - Caricare facoltativamente il file `.env` locale alla radice se presente.

### M6.4 — Protezione Immutabile dei Prompt di Sistema
- **File:** `core/security/security_guard.py`, `tools/write_file/tool.py`
- **Implementazione:**
  - Aggiungere `instructions.md`, `agent.md`, `identity.md`, `subagent_directive.md` a `DEFAULT_FORBIDDEN_PATTERNS`.
  - In `write_file` ed eventuali tool di editing, intercettare i tentativi di modifica su questi file protetti e restituire:
    `ToolResult(success=False, output="❌ Accesso negato: i file di identità e prompt di sistema sono immutabili per ragioni di sicurezza.", error="SystemPromptImmutable")`.

### M6.5 — Documentazione Inline & Usabilità dello Scheduler (Timer, Routine, Heartbeat)
- **File:** `config_template.yaml`, `config.yaml`, `main_workspace/routines.yaml`, `main_workspace/heartbeat.yaml`, `core/scheduler/scheduler.py`
- **Implementazione:**
  - Aggiungere sezione `# <DOC:scheduler>` in `config_template.yaml` e sincronizzare in `config.yaml`, spiegando chiaramente dove risiedono e cosa fanno Timer, Routine e Heartbeat.
  - Arricchire `main_workspace/routines.yaml` e `main_workspace/heartbeat.yaml` con commenti e documentazione esplicita per ciascun campo.
  - In `scheduler.py`: fare in modo che `_save_routines` e `_save_heartbeat_config` preservino gli header descrittivi e i commenti informativi, evitando che `yaml.dump` nudo cancelli la documentazione al cambio di stato runtime.

---

## 3. Piano di Test & Validazione
- Creazione della suite `test/test_milestone_6.py`:
  1. `ContextBuilder`: verifica che `shared_dirs` non inietti i file completi ma esponga il sommario delle cartelle disponibili.
  2. `os_helper`: verifica che `setup_graceful_shutdown` non fallisca su Windows e configuri i signal handler su Linux/mock.
  3. `deploy/cecioclaw.service`: validazione sintassi e direttive del service file.
  4. `read_config`: verifica espansione variabili d'ambiente `${TEST_VAR}` e fallback `${TEST_VAR:-default}` su dizionari e liste.
  5. `SecurityGuard` / `write_file`: verifica rifiuto immutabile su `instructions.md`, `agent.md`, `identity.md`.
  6. `scheduler`: verifica preservazione commenti/header in `routines.yaml` e `heartbeat.yaml`.
- Esecuzione completa di tutti i test (269+ esistenti + nuovi) con `pytest`, assicurando 100% pass rate.
