# Walkthrough: M1.1 — Config & Template Hardening

Implementazione completata con successo della specifica [M1.1_config_hardening.md](file:///c:/Users/matti/Desktop/CecioClaw/docs/plans/M1.1_config_hardening.md). Il sottosistema di configurazione di CecioClaw è ora blindato con validazione deterministica esplicita, fallback on-demand trasparente via placeholder, snapshot dei file invalidi con diagnostica avanzata, iniezione di commenti semantici taggati (`# <DOC:...>`) e test automatizzati completi.

---

## Modifiche Implementate

### 1. Template con Commenti Semantici e Documentazione Pulita
- **[config_template.yaml](file:///c:/Users/matti/Desktop/CecioClaw/config_template.yaml)**:
  - Introdotti blocchi semantici taggati:
    - `# <DOC:header>` ... `# </DOC:header>`
    - `# <DOC:global>` ... `# </DOC:global>`
    - `# <DOC:providers>` ... `# </DOC:providers>`
    - `# <DOC:agents>` ... `# </DOC:agents>`
  - Documentazione in italiano con netta distinzione tra campi `(obbligatorio)` e campi `(opzionale, default: ...)`.
- **[config.yaml](file:///c:/Users/matti/Desktop/CecioClaw/config.yaml)**:
  - Allineato con i blocchi taggati sopra ogni sezione preservando integralmente tutti i token, modelli, percorsi e impostazioni utente.

### 2. Validatore Deterministico e Processore Commenti
- **[core/config/validate_config.py](file:///c:/Users/matti/Desktop/CecioClaw/core/config/validate_config.py)**:
  - Sostituita la validazione ricorsiva fragile con una validazione esplicita e deterministica:
    - `global.default_agent`: stringa non vuota.
    - `global.default_model`: formato `provider/model` valido e non vuoto.
    - `providers`: almeno 1 provider con `base_url` e `models` con almeno 1 modello avente `id`.
    - `agents`: almeno 1 agente, contenente obbligatoriamente `default_agent`.
  - Controlli di coerenza relazionale:
    - `default_agent` deve essere presente in `agents`.
    - Provider e modello di `default_model` devono esistere nella sezione `providers`.
    - Per ogni agente, se `model` o `fallback_model` sono specificati, formato `provider/model` ed entrambi devono esistere in `providers`.
  - Messaggi di errore espliciti e contestualizzati in lingua italiana.
  - Funzione `inject_semantic_docs(config_path, template_path)` per sincronizzare automaticamente i commenti semantici dal template al config senza alterare valori e formattazione utente.
  - Funzione `run_validation(config_path, template_path)` con gestione di report diagnostico a video e salvataggio snapshot invalido.

### 3. Gestione Snapshot Invalidi e Rotazione Backup
- **[core/config/config_backup.py](file:///c:/Users/matti/Desktop/CecioClaw/core/config/config_backup.py)**:
  - Implementata `save_invalid_snapshot(config_path, errors)`:
    - Cartella dedicata: `.backups/config/invalid/`.
    - File YAML errato: `config_invalid_YYYYMMDD_HHMMSS.yaml`.
    - Log diagnostico: `config_invalid_YYYYMMDD_HHMMSS.log` con data, ora, percorso file ed elenco puntato di tutti gli errori.
    - Rotazione automatica degli snapshot invalidi oltre la quota massima (`MAX_BACKUPS = 20`).
  - Mantenute le funzioni di backup e restore dei file validi in `.backups/config/`.

### 4. Fallback Dinamico On-Demand e Feedback Visivo
- **[core/config/read_config.py](file:///c:/Users/matti/Desktop/CecioClaw/core/config/read_config.py)**:
  - Perfezionato `_get_template_value(path)` e `_resolve(path)` per supportare la risoluzione trasparente di chiavi con placeholder (`<provider_name>`, `<model_name>`, `<agent_name>`, `<tool_name>`), anche in presenza di punti nei nomi (es. `Qwen3.6-35b-general`).
  - `ConfigStore.validate()`:
    - In caso di errore: salva lo snapshot invalido in `.backups/config/invalid/`, stampa una notifica chiara a console con percorso del log e tenta il ripristino dell'ultimo backup valido.
    - In caso di successo: inietta i commenti semantici e genera un nuovo backup valido.
- **[core/config/__init__.py](file:///c:/Users/matti/Desktop/CecioClaw/core/config/__init__.py)**:
  - Esportate `save_invalid_snapshot` e `inject_semantic_docs`.

---

## Verifica e Test

### Test Automatizzati Dedicati: `test/test_config_hardened.py`
È stata creata una suite con 15 test specifici che coprono tutti i casi d'uso:
1. `test_current_config_is_valid`: validazione del config attuale.
2. `test_config_store_validate_and_backup`: validazione e creazione backup tramite `ConfigStore`.
3. `test_optional_fallback_agent_fields`: fallback di campi agente omessi (`streaming`, `new_session_on_startup`).
4. `test_optional_fallback_model_fields`: fallback per modelli (anche con punti nel nome, es. `temperature`, `max_tokens`).
5. `test_optional_fallback_tool_flags`: fallback per flag tool omessi (`gate_before_use`, `keep_to_context`).
6. `test_non_existent_key_raises`: eccezione `ConfigKeyError` per percorsi inesistenti.
7. `test_missing_default_agent`: errore obbligatorio su `default_agent`.
8. `test_default_agent_not_in_agents`: errore relazionale se l'agente non è in `agents`.
9. `test_invalid_default_model_format`: errore di formato su `default_model`.
10. `test_default_model_provider_not_found`: errore se il provider del modello default non esiste.
11. `test_provider_missing_base_url_and_models`: errori su provider privi di URL o modelli.
12. `test_model_missing_id`: errore su modelli senza `id`.
13. `test_agent_model_or_fallback_not_found`: errori su modelli agenti non registrati in `providers`.
14. `test_invalid_snapshot_and_restore`: generazione `.yaml` + `.log` in `.backups/config/invalid/` e ripristino automatico.
15. `test_semantic_docs_re_injection`: re-iniezione corretta dei blocchi `# <DOC:...>` senza perdita di dati.

```text
============================= test session starts =============================
test/test_config_hardened.py::test_current_config_is_valid PASSED        [  6%]
test/test_config_hardened.py::test_config_store_validate_and_backup PASSED [ 13%]
test/test_config_hardened.py::test_optional_fallback_agent_fields PASSED [ 20%]
test/test_config_hardened.py::test_optional_fallback_model_fields PASSED [ 26%]
test/test_config_hardened.py::test_optional_fallback_tool_flags PASSED   [ 33%]
test/test_config_hardened.py::test_non_existent_key_raises PASSED        [ 40%]
test/test_config_hardened.py::test_missing_default_agent PASSED          [ 46%]
test/test_config_hardened.py::test_default_agent_not_in_agents PASSED    [ 53%]
test/test_config_hardened.py::test_invalid_default_model_format PASSED   [ 60%]
test/test_config_hardened.py::test_default_model_provider_not_found PASSED [ 66%]
test/test_config_hardened.py::test_provider_missing_base_url_and_models PASSED [ 73%]
test/test_config_hardened.py::test_model_missing_id PASSED               [ 80%]
test/test_config_hardened.py::test_agent_model_or_fallback_not_found PASSED [ 86%]
test/test_config_hardened.py::test_invalid_snapshot_and_restore PASSED   [ 93%]
test/test_config_hardened.py::test_semantic_docs_re_injection PASSED     [100%]
============================= 15 passed in 0.44s ==============================
```

### Test Suite Esistente
Eseguiti con successo tutti i test preesistenti senza alcuna regressione:
- `test/test_logger.py` (PASSED)
- `test/test_finance_tracker.py` (PASSED)
- `test/test_telegram_agent_binding.py` (PASSED)
