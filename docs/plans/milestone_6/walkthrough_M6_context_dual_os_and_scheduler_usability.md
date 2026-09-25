# Walkthrough: Milestone 6 — Efficienza Contesto, Dual OS, Sicurezza Prompt & Usabilità Scheduler

## Obiettivo della Milestone
La Milestone 6 trasforma **CecioClaw** in un sistema ultra-leggero nel consumo di token, pienamente compatibile ed eseguibile 24/7 su server Linux (systemd) e Windows, sicuro e flessibile grazie alle variabili d'ambiente `.env`, protetto da alterazioni allucinate dell'identità degli agenti, e trasparente nell'uso dei meccanismi temporali (Timer, Routine, Heartbeat).

---

## 1. Modifiche Chiave Implementate

### M6.1 — Disaccoppiamento `shared_dirs` (Workspace) vs `shared_context` (Contesto)
- **File:** [`core/engine/context_builder.py`](file:///c:/Users/matti/Desktop/CecioClaw/core/engine/context_builder.py)
- **Cosa è cambiato:** Rimosso il dump massivo del contenuto dei file da `shared_dirs`. Le cartelle di lavoro condivise tornano al loro vero scopo (directory del filesystem accessibili tramite i tool). Nel system prompt viene ora esposto solo l'elenco pulito delle cartelle disponibili:
  ```markdown
  ### Cartelle di Lavoro Condivise (shared_dirs)
  - `main_workspace/data`
  - `main_workspace/ResearchResults`
  *(I file in queste cartelle sono accessibili tramite i tool 'list_directory', 'read_file' e 'write_file')*
  ```
  Il vero contesto testuale da iniettare nel prompt rimane riservato a `main_workspace/_context/minimal/` e `load_optional_context`, abbattendo drasticamente la dimensione del prompt e azzerando la latenza TTFT.

### M6.2 — Dual OS Cross-Platform (Windows & Linux Native)
- **File:** [`core/common/os_helper.py`](file:///c:/Users/matti/Desktop/CecioClaw/core/common/os_helper.py), [`main.py`](file:///c:/Users/matti/Desktop/CecioClaw/main.py), [`deploy/cecioclaw.service`](file:///c:/Users/matti/Desktop/CecioClaw/deploy/cecioclaw.service)
- **Cosa è cambiato:**
  - `setup_graceful_shutdown`: su Linux registra i segnali POSIX `SIGTERM` e `SIGINT` per consentire a `systemd` e Docker di arrestare il bot in modo pulito (salvataggio sessioni, chiusura task); su Windows gestisce in sicurezza senza sollevare `NotImplementedError`.
  - Creato il daemon unit file systemd `deploy/cecioclaw.service` ottimizzato con restart automatico su crash (`Restart=always`), timeout di stop a 25 secondi (`TimeoutStopSec=25`), file `.env` e logging su systemd journal.
  - Funzione `is_filesystem_case_sensitive` per verificare la natura case-sensitive dell'OS ospite.

### M6.3 — Supporto Dinamico `${ENV_VAR:-default}` nel Config
- **File:** [`core/config/read_config.py`](file:///c:/Users/matti/Desktop/CecioClaw/core/config/read_config.py), [`core/config/__init__.py`](file:///c:/Users/matti/Desktop/CecioClaw/core/config/__init__.py)
- **Cosa è cambiato:**
  - `expand_env_vars`: attraversa ricorsivamente dizionari e liste e risolve pattern `${VAR}` e `${VAR:-default}` sui soli valori stringa, senza rischiare di corrompere l'albero YAML.
  - `load_dotenv_if_present`: carica le variabili dal file `.env` alla radice se non già presenti nell'ambiente. Ora token Telegram e API key possono risiedere nel `.env` senza mai essere committati su Git.

### M6.4 — Protezione Immutabile dei Prompt di Sistema
- **File:** [`core/security/security_guard.py`](file:///c:/Users/matti/Desktop/CecioClaw/core/security/security_guard.py), [`tools/write_file/tool.py`](file:///c:/Users/matti/Desktop/CecioClaw/tools/write_file/tool.py)
- **Cosa è cambiato:**
  - Inserito il pattern `r"(^|[\\/])(instructions|agent|identity|subagent_directive)\.md$"` nei `DEFAULT_FORBIDDEN_PATTERNS`.
  - In `write_file`, aggiunto controllo preventivo che blocca qualsiasi tentativo di alterazione con `ToolResult(success=False, output="❌ Accesso negato: i file di identità e prompt di sistema sono immutabili per ragioni di sicurezza.")`.

### M6.5 — Documentazione Inline & Usabilità dello Scheduler (Timer, Routine, Heartbeat)
- **File:** [`config_template.yaml`](file:///c:/Users/matti/Desktop/CecioClaw/config_template.yaml), [`config.yaml`](file:///c:/Users/matti/Desktop/CecioClaw/config.yaml), [`main_workspace/routines.yaml`](file:///c:/Users/matti/Desktop/CecioClaw/main_workspace/routines.yaml), [`main_workspace/heartbeat.yaml`](file:///c:/Users/matti/Desktop/CecioClaw/main_workspace/heartbeat.yaml), [`core/scheduler/scheduler.py`](file:///c:/Users/matti/Desktop/CecioClaw/core/scheduler/scheduler.py)
- **Cosa è cambiato:**
  - Aggiunto il blocco `# <DOC:scheduler>` in `config_template.yaml` e `config.yaml` spiegando dove risiedono i 3 componenti e come funzionano.
  - Inseriti header e spiegazioni approfondite riga per riga in `routines.yaml` e `heartbeat.yaml`.
  - Modificati `_save_routines` e `_save_heartbeat_config` in `scheduler.py` con `ROUTINES_YAML_HEADER` e `HEARTBEAT_YAML_HEADER`: i salvataggi automatici a runtime non cancellano più i commenti e le istruzioni per l'utente.

---

## 2. Risultati della Verifica

La nuova suite dedicata [`test/test_milestone_6.py`](file:///c:/Users/matti/Desktop/CecioClaw/test/test_milestone_6.py) (15 test) valida tutti i singoli requisiti:
1. `test_context_builder_shared_dirs_listing_not_dump`: verifica che il testo dei file non venga riversato nel prompt.
2. `test_context_builder_minimal_context_injected`: verifica che il contesto reale continui ad essere iniettato.
3. `test_os_helper_graceful_shutdown_windows_and_posix`: verifica signal handlers POSIX e Windows safety.
4. `test_systemd_service_file_exists_and_valid`: verifica consistenza di `deploy/cecioclaw.service`.
5. `test_expand_env_vars_dict_and_list`: verifica risoluzione `${VAR}` e `${VAR:-default}`.
6. `test_load_dotenv_if_present`: verifica caricamento da file `.env`.
7. `test_security_guard_blocks_immutable_prompts`: verifica blocco in `SecurityGuard`.
8. `test_write_file_refuses_system_prompt_alteration`: verifica rifiuto in `write_file` con `ToolResult(success=False)`.
9. `test_config_template_and_yaml_have_scheduler_doc`: verifica blocco `<DOC:scheduler>`.
10. `test_scheduler_save_routines_preserves_header`: verifica preservazione commenti in `routines.yaml`.
11. `test_scheduler_save_heartbeat_preserves_header`: verifica preservazione commenti in `heartbeat.yaml`.

### Esito Esecuzione Completa
```
============================= 284 passed in 5.72s =============================
```
100% test superati con successo senza alcuna regressione.
