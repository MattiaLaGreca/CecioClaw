# Walkthrough: M1.3 — Heuristic Token Estimator & Pre-flight Saturation Guard

Implementazione completata con successo della specifica [M1.3_token_estimator.md](file:///c:/Users/matti/Desktop/CecioClaw/docs/plans/M1.3_token_estimator.md). CecioClaw è ora protetto a livello pre-flight contro errori HTTP 400 (*Context window exceeded*) provenienti da LM Studio, grazie a un modulo di stima euristica conservativa dei token (`TokenEstimator`), al controllo proattivo di saturazione della context window impostato alla soglia di sicurezza del **95%**, e al troncamento automatico degli output dei tool che superano da soli il **50%** del budget token disponibile.

---

## 1. Riepilogo delle Modifiche

### File Creati
- **[core/engine/token_estimator.py](file:///c:/Users/matti/Desktop/CecioClaw/core/engine/token_estimator.py)**:
  Modulo dedicato per il calcolo euristico conservativo dei token e troncamento sicuro di testi voluminosi. Supporta `tiktoken` in modo trasparente se installato nell'ambiente, con fallback automatico all'euristica standard.
- **[test/test_token_estimator.py](file:///c:/Users/matti/Desktop/CecioClaw/test/test_token_estimator.py)**:
  Suite di test automatizzati per validare l'accuratezza di stima su testi/codice/messaggi, il troncamento testa/coda, il calcolo ibrido `max(exact, estimated)`, la soglia di saturazione al 95% e il pre-flight guard nell'executor.

### File Modificati
- **[core/engine/__init__.py](file:///c:/Users/matti/Desktop/CecioClaw/core/engine/__init__.py)**:
  Esportazione della classe `TokenEstimator` nei moduli pubblici di `core.engine`.
- **[core/engine/engine_manager.py](file:///c:/Users/matti/Desktop/CecioClaw/core/engine/engine_manager.py)**:
  - Inizializzazione di `token_estimator` e del tracking `estimated_context_tokens`.
  - Aggiornamento di `_get_context_size_info(extra_messages=None, tools=None)` con strategia ibrida: `tokens = max(exact, estimated)`.
  - Aggiornamento di `_check_context_saturation(dispatcher, memory_mgr, estimated_tokens=None, threshold_ratio=0.95)` con soglia di default al 95% e rollover preventivo della sessione.
  - Azzeramento coordinato dei contatori token in `_init_session_state` e `_auto_roll_session`.
- **[core/engine/executor.py](file:///c:/Users/matti/Desktop/CecioClaw/core/engine/executor.py)**:
  - **Pre-flight Saturation Guard**: immediatamente prima della chiamata `call_lmstudio()`, stima preventiva del payload complessivo (`full_context` + `tools_schema`). Se il contesto stimato raggiunge o supera il 95% di `context_max_tokens`, innesca `_auto_roll_session()` ed evita la chiamata HTTP 400.
  - **Giant Tool Output Protection**: all'esecuzione di qualsiasi tool, se `tool_result_str` supera il 50% di `context_max_tokens`, applica il troncamento testa/coda con marker diagnostico prima di inserirlo nel `context_window` e nel file di sessione.
- **[docs/plans/master_plan.md](file:///c:/Users/matti/Desktop/CecioClaw/docs/plans/master_plan.md)**:
  Spuntata la milestone M1.3 come completata.

---

## 2. Dettaglio Implementazione

### Classe `TokenEstimator` (`core/engine/token_estimator.py`)
- **Formula Euristica**:
  $$\text{token stimati} = \lceil \text{caratteri} / 3.5 \rceil + 4 \text{ token per messaggio}$$
  Costanti: `CHARS_PER_TOKEN = 3.5`, `MESSAGE_OVERHEAD_TOKENS = 4`, `SYSTEM_PROMPT_EXTRA_TOKENS = 3`.
- **Supporto Opzionale Tiktoken**:
  All'inizializzazione tenta il caricamento di `tiktoken` con encoding `cl100k_base`. Se `tiktoken` non è presente o solleva eccezioni, fallback automatico e silenzioso all'euristica dei caratteri.
- **Stima Messaggi Strutturati & Tool Calls**:
  `estimate_message()` somma l'overhead ChatML, il ruolo, il nome, il content, e itera ricorsivamente sulle definizioni e gli argomenti serializzati JSON delle `tool_calls`.
- **Stima Schemi Tool**:
  `estimate_tools_schema()` serializza la lista dei tool registrati e conteggia i token aggiungendo 10 token di framing system prompt.
- **Troncamento Protettivo**:
  `truncate_tool_output(content, max_tokens)` calcola i token; se superano la soglia, divide a metà il budget residuo di caratteri inserendo al centro il marker:
  `\n\n[OUTPUT TRONCATO PER ECCESSO TOKEN: stimati X > limite Y]\n\n`.

### Integrazione in `CecioEngine` e `EngineExecutor`
- **Strategia Ibrida di Conteggio**:
  In `_get_context_size_info()`, il conteggio effettivo `tokens` è dato da `max(self.exact_context_tokens, estimated)`. In questo modo, finché non arriva la prima risposta dell'API (o appena vengono aggiunti nuovi messaggi/tool prima della risposta), la stima euristica fa da guardia; non appena LM Studio invia l'uso esatto (`include_usage`), il valore reale ha la precedenza.
- **Pre-flight Check Anti-Crash**:
  Nel ciclo `_react_loop` di `EngineExecutor`, appena prima di invocare `_llm_client.call_lmstudio()`, viene calcolato `preflight_tokens = token_estimator.estimate_context(full_context, tools_schemas=tools_schema)`. Se `preflight_tokens >= int(context_max_tokens * 0.95)`, l'esecuzione blocca la chiamata API pericolosa e innesca immediatamente il rollover della sessione.
- **Protezione Output Tool al 50%**:
  Se un tool restituisce un output sproporzionato (es. lettura di un log enorme), viene troncato alla soglia del 50% di `context_max_tokens` prima che possa intasare il contesto.

---

## 3. Test Eseguiti & Output Pytest

La nuova suite mirata [test/test_token_estimator.py](file:///c:/Users/matti/Desktop/CecioClaw/test/test_token_estimator.py) valida:
1. `test_token_estimator_text_estimation`: precisione stima per stringhe vuote, brevi, paragrafi in italiano e snippet Python.
2. `test_token_estimator_message_estimation`: calcolo accurato su messaggi strutturati e payload `tool_calls`.
3. `test_token_estimator_context_with_tools_schemas`: stima aggregata di context window con schemi dei tool.
4. `test_truncate_tool_output_logic`: troncamento corretto con mantenimento di testa, coda e marker diagnostico.
5. `test_get_context_size_info_hybrid`: comportamento ibrido `max(exact, estimated)`.
6. `test_engine_check_context_saturation`: rollover preventivo alla soglia del 95%.
7. `test_preflight_saturation_guard_rolls_session`: simulazione di payload al 95% che innesca l'auto-roll senza effettuare la chiamata API.
8. `test_tool_output_truncation_in_executor`: tool con output di 10.000 caratteri troncato a monte dall'executor.

### Output Esecuzione Pytest Suite M1.3
```
============================= test session starts =============================
platform win32 -- Python 3.12.10, pytest-9.0.3, pluggy-1.6.0 -- C:\Users\matti\AppData\Local\Programs\Python\Python312\python.exe
cachedir: .pytest_cache
rootdir: C:\Users\matti\Desktop\CecioClaw
plugins: anyio-4.12.1, asyncio-1.3.0
asyncio: mode=Mode.STRICT, debug=False, asyncio_default_fixture_loop_scope=None, asyncio_default_test_loop_scope=function
collecting ... collected 8 items

test/test_token_estimator.py::test_token_estimator_text_estimation PASSED [ 12%]
test/test_token_estimator.py::test_token_estimator_message_estimation PASSED [ 25%]
test/test_token_estimator.py::test_token_estimator_context_with_tools_schemas PASSED [ 37%]
test/test_token_estimator.py::test_truncate_tool_output_logic PASSED     [ 50%]
test/test_token_estimator.py::test_get_context_size_info_hybrid PASSED   [ 62%]
test/test_token_estimator.py::test_engine_check_context_saturation PASSED [ 75%]
test/test_token_estimator.py::test_preflight_saturation_guard_rolls_session PASSED [ 87%]
test/test_token_estimator.py::test_tool_output_truncation_in_executor PASSED [100%]

============================== 8 passed in 0.24s ==============================
```

---

## 4. Verifica Non Regressione

Esecuzione completa dell'intera suite di test del repository CecioClaw (37 test totali):

```
============================= test session starts =============================
platform win32 -- Python 3.12.10, pytest-9.0.3, pluggy-1.6.0 -- C:\Users\matti\AppData\Local\Programs\Python\Python312\python.exe
cachedir: .pytest_cache
rootdir: C:\Users\matti\Desktop\CecioClaw
plugins: anyio-4.12.1, asyncio-1.3.0
asyncio: mode=Mode.STRICT, debug=False, asyncio_default_fixture_loop_scope=None, asyncio_default_test_loop_scope=function
collecting ... collected 37 items

test/test_config_hardened.py::test_current_config_is_valid PASSED        [  2%]
test/test_config_hardened.py::test_config_store_validate_and_backup PASSED [  5%]
test/test_config_hardened.py::test_optional_fallback_agent_fields PASSED [  8%]
test/test_config_hardened.py::test_optional_fallback_model_fields PASSED [ 10%]
test/test_config_hardened.py::test_optional_fallback_tool_flags PASSED   [ 13%]
test/test_config_hardened.py::test_non_existent_key_raises PASSED        [ 16%]
test/test_config_hardened.py::test_missing_default_agent PASSED          [ 18%]
test/test_config_hardened.py::test_default_agent_not_in_agents PASSED    [ 21%]
test/test_config_hardened.py::test_invalid_default_model_format PASSED   [ 24%]
test/test_config_hardened.py::test_default_model_provider_not_found PASSED [ 27%]
test/test_config_hardened.py::test_provider_missing_base_url_and_models PASSED [ 29%]
test/test_config_hardened.py::test_model_missing_id PASSED               [ 32%]
test/test_config_hardened.py::test_agent_model_or_fallback_not_found PASSED [ 35%]
test/test_config_hardened.py::test_invalid_snapshot_and_restore PASSED   [ 37%]
test/test_config_hardened.py::test_semantic_docs_re_injection PASSED     [ 40%]
test/test_finance_tracker.py::test_finance_tracker PASSED                [ 43%]
test/test_logger.py::test_logger_setup_creates_run_folder PASSED         [ 45%]
test/test_multiple_tool_calls.py::test_multiple_tool_calls_execution PASSED [ 48%]
test/test_security_guard.py::test_security_exception_inheritance PASSED  [ 51%]
test/test_security_guard.py::test_legal_paths_allowed PASSED             [ 54%]
test/test_security_guard.py::test_forbidden_contabilita_blocked PASSED   [ 56%]
test/test_security_guard.py::test_forbidden_system_files_blocked PASSED  [ 59%]
test/test_security_guard.py::test_path_traversal_attempts_blocked PASSED [ 62%]
test/test_security_guard.py::test_external_paths_blocked PASSED          [ 64%]
test/test_security_guard.py::test_agent_sandbox_isolation PASSED         [ 67%]
test/test_security_guard.py::test_security_guard_with_custom_base PASSED [ 70%]
test/test_security_guard.py::test_custom_forbidden_paths PASSED          [ 72%]
test/test_telegram_agent_binding.py::test_telegram_engine_agent_binding_on_refresh PASSED [ 75%]
test/test_telegram_agent_binding.py::test_cmd_agent_blocked_on_telegram PASSED [ 78%]
test/test_token_estimator.py::test_token_estimator_text_estimation PASSED [ 81%]
test/test_token_estimator.py::test_token_estimator_message_estimation PASSED [ 83%]
test/test_token_estimator.py::test_token_estimator_context_with_tools_schemas PASSED [ 86%]
test/test_token_estimator.py::test_truncate_tool_output_logic PASSED     [ 89%]
test/test_token_estimator.py::test_get_context_size_info_hybrid PASSED   [ 91%]
test/test_token_estimator.py::test_engine_check_context_saturation PASSED [ 94%]
test/test_token_estimator.py::test_preflight_saturation_guard_rolls_session PASSED [ 97%]
test/test_token_estimator.py::test_tool_output_truncation_in_executor PASSED [100%]

============================= 37 passed in 0.87s ==============================
```

Tutti i 29 test preesistenti (M1.1, M1.2, tools, telegram binding) e gli 8 nuovi test di M1.3 risultano al 100% verdi.

---

## 5. 💡 Note & Segnalazioni Tecniche (Fuori Scope)

Durante l'analisi e l'integrazione con i moduli del motore sono state riscontrate le seguenti anomalie/opportunità di ottimizzazione, segnalate senza aver modificato i file di appartenenza:

1. **Gestione indici `show_output_chars` in `core/engine/executor.py` (linee 203-207)**:
   La logica attuale di visualizzazione parziale:
   ```python
   if show_output_chars > 0 and len(display_text) > show_output_chars:
       half = (show_output_chars - 5) // 2
       display_text = display_text[:half] + " ... " + display_text[-half:]
   ```
   Se un utente imposta un valore basso di `show_output_chars` (es. minore o uguale a 5), `(show_output_chars - 5) // 2` diventa $\le 0$. Nel caso di slice Python, un indice negativo all'inizio e positivo alla fine produce un comportamento inatteso invertito. Conviene inserire un check di sicurezza (es. `if show_output_chars > 10:`).

2. **Allocazione continua di `httpx.AsyncClient` in `core/engine/llm_client.py` (linea 273)**:
   In `LLMClient.call_lmstudio`, a ogni singola iterazione di chiamata API viene aperto e chiuso un nuovo client:
   ```python
   async with httpx.AsyncClient(timeout=1800.0) as client:
   ```
   Questo causa l'apertura e chiusura continua del pool di connessioni TCP, con rispettivo handshake TLS per ogni turno. Mantenere un client persistente a livello di istanza `LLMClient` (con chiusura su shutdown) ridurrebbe sensibilmente la latenza di rete locale.

3. **Parsing euristico `args_str` in `core/engine/llm_client.py` (linee 400-405)**:
   La rimozione dei backtick markdown (` ```json `, ` ``` `) e prefissi `{}` vuoti viene gestita con catene di controlli su stringa. Questo punto beneficia già della futura pianificazione della milestone **M1.5 — JSON Repair & Concurrency Lock**, che formalizzerà la sanitizzazione con un parser/repairer dedicato.

4. **Etichetta hardcoded `(from API usage)` in `core/engine/commands.py` (linea 174)**:
   Nel comando `/status`, la riga contestuale riporta `Context: X/Y tokens (from API usage)`. Ora che il motore supporta la stima preventiva prima ancora che l'API abbia risposto, sarebbe opportuno differenziare l'etichetta indicando `(estimated)` se `exact_context_tokens == 0`, e `(from API usage)` una volta sincronizzato il valore reale.
