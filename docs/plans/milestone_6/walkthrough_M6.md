# Walkthrough Milestone 6: Efficienza Contesto, Dual OS, Sicurezza Prompt & Usabilità Scheduler

## Riepilogo degli Interventi Realizzati

La **Milestone 6** ha introdotto importanti ottimizzazioni su consumo di token, compatibilità multipiattaforma (Windows/Linux), sicurezza dei prompt di sistema e trasparenza dello scheduler temporale.

---

### M6.1 — Disaccoppiamento `shared_dirs` vs `shared_context`
- **File:** `core/engine/context_builder.py`
- **Descrizione:**
  - Rimosso il dump massivo del contenuto dei file da `shared_dirs` nel prompt di sistema ad ogni turno.
  - Sostituito con un blocco informativo strutturato:
    ```markdown
    ### Cartelle di Lavoro Condivise (shared_dirs)
    - `main_workspace/data`
    - `main_workspace/ResearchResults`
    *(I file in queste cartelle sono accessibili tramite i tool 'list_directory', 'read_file' e 'write_file')*
    ```
  - Mantenuta l'iniezione automatica del contesto comune da `main_workspace/_context/minimal/` e dei file specificati in `load_optional_context`.
- **Benefici:** Abbattimento dei token iniettati per turno, azzeramento della latenza TTFT e ripristino del ruolo naturale di `shared_dirs` come cartelle di lavoro del filesystem.

---

### M6.2 — Dual OS Cross-Platform (Windows & Linux Native)
- **File:** `core/common/os_helper.py`, `core/common/__init__.py`, `deploy/cecioclaw.service`, `main.py`
- **Descrizione:**
  - Creato `os_helper.py` con `setup_graceful_shutdown(loop, shutdown_callback)`:
    - Su sistemi POSIX (Linux/macOS): registra `SIGTERM` e `SIGINT` tramite `loop.add_signal_handler` e invoca il callback di arresto controllato (anche per coroutine asincrone).
    - Su Windows (`win32`): ritorna `False` in modo sicuro senza sollevare `NotImplementedError` o `AttributeError`.
  - Implementata la funzione `is_filesystem_case_sensitive(path)` con file probe temporaneo per rilevare il comportamento del filesystem ospite.
  - Creato il file systemd daemon `deploy/cecioclaw.service` con riavvio automatico (`Restart=always`), timeout di stop di 25 secondi (`TimeoutStopSec=25`), file d'ambiente e utente dedicato.
  - Integrato `setup_graceful_shutdown` nel ciclo di avvio di `main.py`.

---

### M6.3 — Supporto Dinamico `${ENV_VAR:-default}` nel Config
- **File:** `core/config/read_config.py`, `core/config/__init__.py`
- **Descrizione:**
  - Implementata la funzione ricorsiva `expand_env_vars(data)` con regex compilata `r"\$\{([A-Za-z0-9_]+)(?::-([^}]*))?\}"`. Supporta sia `${VAR}` che fallback `${VAR:-default}`, sostituendo stringa vuota in assenza di default.
  - Implementata `load_dotenv_if_present(env_path)` per caricare variabili da `.env` alla radice di CecioClaw in `os.environ` se non già definite.
  - Integrato il caricamento del `.env` ed espansione delle variabili in `ConfigStore._load_yaml` post `yaml.safe_load`.

---

### M6.4 — Protezione Immutabile dei Prompt di Sistema
- **File:** `core/common/path_resolver.py`, `core/security/security_guard.py`, `tools/write_file/tool.py`
- **Descrizione:**
  - Aggiunto il pattern regex `r"(^|[\\/])(instructions|agent|identity|subagent_directive)\.md$"` a `DEFAULT_FORBIDDEN_PATTERNS`.
  - Esteso `SecurityGuard.check_safety` per supportare pattern regex con `re.search`.
  - In `WriteFileTool.execute`: aggiunto blocco esplicito prima di qualunque scrittura per impedire l'alterazione o cancellazione di `instructions.md`, `agent.md`, `identity.md` e `subagent_directive.md`, restituendo:
    `ToolResult(success=False, output="❌ Accesso negato: i file di identità e prompt di sistema sono immutabili per ragioni di sicurezza.", error="SystemPromptImmutable")`.

---

### M6.5 — Documentazione Inline & Usabilità dello Scheduler
- **File:** `config_template.yaml`, `config.yaml`, `main_workspace/routines.yaml`, `main_workspace/heartbeat.yaml`, `core/scheduler/scheduler.py`, `core/config/validate_config.py`
- **Descrizione:**
  - Aggiunto il blocco `# <DOC:scheduler>` in `config_template.yaml` e `config.yaml` che mappa la triade temporale (`routines.yaml`, `heartbeat.yaml`, `sessions/timers.json`).
  - Arricchiti `routines.yaml` e `heartbeat.yaml` con guide esaustive per ciascun parametro (`misfire_policy`, `session_policy`, `silence_token`, `checklist`, ecc.).
  - Aggiornato `scheduler.py` con le costanti `ROUTINES_YAML_HEADER` e `HEARTBEAT_YAML_HEADER`, prependendole prima di ogni salvataggio atomico affinché il `yaml.dump` runtime non cancelli mai i commenti informativi per l'utente.

---

## Esito dei Test di Validazione

La suite completa `pytest` conta **284 test superati con successo al 100%** (269 preesistenti + 15 nuovi specifici per Milestone 6):

```bash
collected 284 items

test\test_async_abort.py ............                                    [  4%]
test\test_base_tool.py ..........                                        [  7%]
test\test_cerca_memoria.py .......                                       [ 10%]
test\test_channels.py .....................                              [ 17%]
test\test_coherence_and_cleanup.py ..............                        [ 22%]
test\test_config_hardened.py ...............                             [ 27%]
test\test_delega_tool.py ..........                                      [ 31%]
test\test_fallback_and_thinking.py .............                         [ 35%]
test\test_finanza.py ....                                                [ 37%]
test\test_json_repair_and_lock.py ............                           [ 41%]
test\test_kernel_hardening.py .............                              [ 46%]
test\test_logger.py .                                                    [ 46%]
test\test_milestone_6.py ...............                                 [ 51%]
test\test_multiple_tool_calls.py .                                       [ 52%]
test\test_sandboxed_file_tools.py .........                              [ 55%]
test\test_scheduler_heartbeat.py ..........                              [ 58%]
test\test_scheduler_routines.py ..........                               [ 62%]
test\test_scheduler_timers.py ..........                                 [ 65%]
test\test_security_guard.py .........                                    [ 69%]
test\test_speed_metrics.py ...........                                   [ 72%]
test\test_stabilization_m5_6.py ..............                           [ 77%]
test\test_summarize_and_consolidate.py .........                         [ 80%]
test\test_talpa_agent.py .....                                           [ 82%]
test\test_telegram_agent_binding.py ..                                   [ 83%]
test\test_telegram_interactive_buttons.py ............                   [ 87%]
test\test_token_estimator.py ........                                    [ 90%]
test\test_web_search_enhanced.py ...........................             [100%]

============================= 284 passed in 5.67s =============================
```
