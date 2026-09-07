# Walkthrough: M1.2 — Security & Privacy Guard (Forbidden Paths)

Implementazione completata con successo della specifica [M1.2_security_guard.md](file:///c:/Users/matti/Desktop/CecioClaw/docs/plans/M1.2_security_guard.md). CecioClaw è ora protetto a livello di runtime da un guardrail di sicurezza invalicabile che confina le operazioni sui file all'interno della sandbox dell'agente, neutralizza tentativi di Path Traversal con risoluzione canonica, protegge directory riservate e file di configurazione sensibili, ed espone messaggi diagnostici descrittivi in italiano tramite un'eccezione dedicata.

---

## Modifiche Implementate

### 1. Eccezione di Sicurezza Dedicata
- **[core/common/exceptions.py](file:///c:/Users/matti/Desktop/CecioClaw/core/common/exceptions.py)**:
  - Aggiunta di `SecurityAccessDeniedError` (sottoclasse di `CecioException`), utilizzata per segnalare violazioni dei confini di sicurezza, accessi fuori root o tentativi di lettura/scrittura su percorsi vietati senza causare crash non gestiti.
- **[core/common/__init__.py](file:///c:/Users/matti/Desktop/CecioClaw/core/common/__init__.py)**:
  - Esportazione di `SecurityAccessDeniedError` e `SecurityGuard`.

### 2. SecurityGuard e Risoluzione Canonica Anti-Traversal
- **[core/common/path_resolver.py](file:///c:/Users/matti/Desktop/CecioClaw/core/common/path_resolver.py)**:
  - **`DEFAULT_FORBIDDEN_PATTERNS`**:
    - `main_workspace/Contabilità`
    - `main_workspace/data/Contabilità`
    - `.git`
    - `.env*`
    - `.backups`
    - `config.yaml`
  - **`SecurityGuard.check_safety()`**, **`SecurityGuard.is_safe()`** e **`SecurityGuard.assert_safe()`**:
    - Risolve canonicamente qualsiasi percorso (`Path.resolve()`) neutralizzando sequenze ingannevoli come `../` o link simbolici.
    - Controlla il confinamento rigido all'interno della root del progetto (`Paths.root`), gestendo il confronto case-insensitive per ambienti Windows.
    - **Isolamento Sandbox Agente (`agent_name`)**: se specificato, verifica che il percorso ricada esclusivamente all'interno del `working_dir` o dei `shared_dirs` autorizzati per quell'agente (recuperati dinamicamente da `ConfigStore`).
    - **Controllo Pattern Vietati**: intercetta sia percorsi specifici (relativi a `Paths.root`) sia pattern basati su wildcard (`.env*`) o componenti di percorso (`.git`, `.backups`, `config.yaml`).
    - Supporta percorsi vietati aggiuntivi personalizzabili tramite `global.forbidden_paths` in `config.yaml`.
  - **Integrazione trasparente in `Paths`**:
    - `Paths.is_safe(path, *, base=None, agent_name=None) -> bool`
    - `Paths.assert_safe(path, *, base=None, agent_name=None) -> Path`

### 3. Configurazione & Validazione dei Percorsi Vietati
- **[config_template.yaml](file:///c:/Users/matti/Desktop/CecioClaw/config_template.yaml)** e **[config.yaml](file:///c:/Users/matti/Desktop/CecioClaw/config.yaml)**:
  - Documentato e aggiunto il parametro opzionale `forbidden_paths: []` nel blocco `# <DOC:global>` e nella sezione `global:`.
- **[core/config/validate_config.py](file:///c:/Users/matti/Desktop/CecioClaw/core/config/validate_config.py)**:
  - Aggiunta la validazione deterministica del tipo per `global.forbidden_paths` (se presente, deve essere una lista di stringhe).

---

## Risultati della Verifica

### Test Automatizzati
Esecuzione della nuova suite [test/test_security_guard.py](file:///c:/Users/matti/Desktop/CecioClaw/test/test_security_guard.py) e della suite complessiva del progetto:

```
collected 29 items

test/test_config_hardened.py::test_current_config_is_valid PASSED        [  3%]
test/test_config_hardened.py::test_config_store_validate_and_backup PASSED [  6%]
test/test_config_hardened.py::test_optional_fallback_agent_fields PASSED [ 10%]
test/test_config_hardened.py::test_optional_fallback_model_fields PASSED [ 13%]
test/test_config_hardened.py::test_optional_fallback_tool_flags PASSED   [ 17%]
test/test_config_hardened.py::test_non_existent_key_raises PASSED        [ 20%]
test/test_config_hardened.py::test_missing_default_agent PASSED          [ 24%]
test/test_config_hardened.py::test_default_agent_not_in_agents PASSED    [ 27%]
test/test_config_hardened.py::test_invalid_default_model_format PASSED   [ 31%]
test/test_config_hardened.py::test_default_model_provider_not_found PASSED [ 34%]
test/test_config_hardened.py::test_provider_missing_base_url_and_models PASSED [ 37%]
test/test_config_hardened.py::test_model_missing_id PASSED               [ 41%]
test/test_config_hardened.py::test_agent_model_or_fallback_not_found PASSED [ 44%]
test/test_config_hardened.py::test_invalid_snapshot_and_restore PASSED   [ 48%]
test/test_config_hardened.py::test_semantic_docs_re_injection PASSED     [ 51%]
test/test_finance_tracker.py::test_finance_tracker PASSED                [ 55%]
test/test_logger.py::test_logger_setup_creates_run_folder PASSED         [ 58%]
test/test_multiple_tool_calls.py::test_multiple_tool_calls_execution PASSED [ 62%]
test/test_security_guard.py::test_security_exception_inheritance PASSED  [ 65%]
test/test_security_guard.py::test_legal_paths_allowed PASSED             [ 68%]
test/test_security_guard.py::test_forbidden_contabilita_blocked PASSED   [ 72%]
test/test_security_guard.py::test_forbidden_system_files_blocked PASSED  [ 75%]
test/test_security_guard.py::test_path_traversal_attempts_blocked PASSED [ 79%]
test/test_security_guard.py::test_external_paths_blocked PASSED          [ 82%]
test/test_security_guard.py::test_agent_sandbox_isolation PASSED         [ 86%]
test/test_security_guard.py::test_security_guard_with_custom_base PASSED [ 89%]
test/test_security_guard.py::test_custom_forbidden_paths PASSED          [ 93%]
test/test_telegram_agent_binding.py::test_telegram_engine_agent_binding_on_refresh PASSED [ 96%]
test/test_telegram_agent_binding.py::test_cmd_agent_blocked_on_telegram PASSED [100%]

============================= 29 passed in 0.79s ==============================
```

Tutti i 9 test di sicurezza e i 20 test preesistenti sono verdi (100% passati).
