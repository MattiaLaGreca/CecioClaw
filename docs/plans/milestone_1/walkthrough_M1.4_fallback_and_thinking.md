# Walkthrough: M1.4 — Fallback Model & Gestione Thinking

Implementazione completata del failover automatico su modello alternativo (`fallback_model`), estrazione e visualizzazione del flusso `<think>` in streaming (CLI e Telegram), potatura automatica del reasoning per prevenire il context leakage tra turni, supporto a `preserve_thinking_in_loop`, connessione HTTP persistente con connection pooling, normalizzazione endpoint e micro-fix vari.

---

## 1. Riepilogo delle Modifiche

| File Modificato / Aggiunto | Descrizione dell'intervento |
| :--- | :--- |
| [`core/engine/llm_client.py`](file:///c:/Users/matti/Desktop/CecioClaw/core/engine/llm_client.py) | **Failover & Thinking**: introdotto `call_api()` con alias retrocompatibile `call_lmstudio()`. Supporto `fallback_model` su errore di connessione o HTTP 5xx con notifica immediata via console e `reply_callback`. Estrazione in streaming e disaccoppiamento del reasoning (`reasoning_content` e tag `<think>`). Client `httpx.AsyncClient` persistente con connection pooling e metodo `close()`. Helper `normalize_endpoint(url)` e `extract_thinking(text, delta)`. |
| [`core/engine/executor.py`](file:///c:/Users/matti/Desktop/CecioClaw/core/engine/executor.py) | **Gestione Thinking & Anti-Leak Pruning**: gestione di risposte a 2 o 3 elementi, supporto `preserve_thinking_in_loop` (se attivo preserva il reasoning nei passaggi intermedi dei tool call). Potatura anti-leak su tutto il `context_window` all'uscita dal ciclo REACT. Salvataggio del reasoning nei log di sessione `.jsonl`. Risoluzione micro-bug di slicing per `show_output_chars <= 5`. |
| [`core/engine/commands.py`](file:///c:/Users/matti/Desktop/CecioClaw/core/engine/commands.py) | **Etichetta Sorgente Token `/status`**: indicazione esplicita se il conteggio token deriva dall'API (`(esatto da API)`) o dalla stima preventiva (`(stima preventiva)`). Supporto callbacks sia sincrone che asincrone in `_send_output()`. |
| [`core/engine/engine_manager.py`](file:///c:/Users/matti/Desktop/CecioClaw/core/engine/engine_manager.py) | **Lifecycle Management**: aggiunto metodo `close()` per la chiusura controllata delle risorse e del client HTTP persistente. |
| [`main.py`](file:///c:/Users/matti/Desktop/CecioClaw/main.py) | **Rendering Telegram & Shutdown**: supporto al blocco quote Telegram (`<blockquote>`) per le sezioni thinking. Chiusura pulita degli engine CLI e Telegram in blocco `finally`. |
| [`config_template.yaml`](file:///c:/Users/matti/Desktop/CecioClaw/config_template.yaml) & [`config.yaml`](file:///c:/Users/matti/Desktop/CecioClaw/config.yaml) | Aggiunto parametro facoltativo `preserve_thinking_in_loop: false` documentato sotto `agents:`. |
| [`test/test_fallback_and_thinking.py`](file:///c:/Users/matti/Desktop/CecioClaw/test/test_fallback_and_thinking.py) | **Suite di test dedicata**: 13 test automatici per failover su errore 500 / connessione, assenza fallback, separazione thinking, potatura anti-leak, `preserve_thinking_in_loop`, micro-fix slicing output, etichetta `/status` e ciclo di vita del client persistente. |

---

## 2. Dettaglio Architetturale

### Failover Automatico su Fallback Model
- Se la richiesta HTTP verso il provider primario fallisce con `httpx.RequestError` (connessione rifiutata, server offline, timeout) o riceve un codice di errore HTTP 5xx (500, 502, 503):
  1. Il sistema verifica se per l'agente corrente è configurato `fallback_model` (es. `Google/Gemini`).
  2. Invia una notifica visibile sia in console CLI (`⚠️ Modello primario non disponibile... Attivazione automatica fallback`) sia tramite `reply_callback` su Telegram.
  3. Risolve configurazione provider, credenziali, URL e parametri specifici del modello alternativo tramite `_resolve_model_info()`.
  4. Esegue la chiamata al modello di riserva. In caso di ulteriore fallimento, solleva un `LMStudioError` aggregato ed esplicativo.

### Gestione del Thinking ed Anti-Leak Pruning
- **Estrazione Duale**: riconosce sia i delta SSE `reasoning_content` (DeepSeek-R1, cloud provider) sia i tag `<think>...</think>` nel testo generato da modelli locali.
- **Visualizzazione Separata**:
  - In CLI: streaming elegante del reasoning (con formattazione `rich` o terminal escape).
  - Su Telegram: formattazione dedicata con `<blockquote>` per il ragionamento seguito dalla risposta pulita.
- **Anti-Leak tra Turni**:
  - Alla conclusione di ogni turno utente (uscita dal loop REACT in `executor.py`), tutti i messaggi assistant nel `context_window` vengono scansionati e ripuliti dai blocchi `<think>...</think>`.
  - In questo modo, l'API non riceve mai indietro il reasoning dei turni precedenti, evitando context leakage e saturazione token prematura.
- **Multi-Step CoT (`preserve_thinking_in_loop`)**:
  - Se impostato a `true`, tra un tool call e il successivo nello stesso turno il reasoning viene mantenuto nel contesto per conservare la catena di pensiero. A fine turno, la potatura interviene comunque garantendo la pulizia prima del turno successivo.

### Connessioni Persistenti & Pooling HTTP
- `LLMClient` adotta un'istanza persistente `httpx.AsyncClient` con connection pooling (`_get_client()`), evitando l'apertura e chiusura continua di socket TCP ad ogni iterazione del loop. Il client viene chiuso al termine dell'applicazione via `await engine.close()`.

---

## 3. Test Eseguiti & Output Pytest

La nuova suite `test/test_fallback_and_thinking.py` copre in modo esaustivo tutte le casistiche previste:

```
============================= test session starts =============================
platform win32 -- Python 3.12.10, pytest-9.0.3, pluggy-1.6.0 -- C:\Users\matti\AppData\Local\Programs\Python\Python312\python.exe
cachedir: .pytest_cache
rootdir: C:\Users\matti\Desktop\CecioClaw
plugins: anyio-4.12.1, asyncio-1.3.0
asyncio: mode=Mode.STRICT, debug=False, asyncio_default_fixture_loop_scope=None, asyncio_default_test_loop_scope=function
collecting ... collected 13 items

test/test_fallback_and_thinking.py::test_normalize_endpoint PASSED       [  7%]
test/test_fallback_and_thinking.py::test_extract_thinking_with_tags PASSED [ 15%]
test/test_fallback_and_thinking.py::test_extract_thinking_unclosed_tag PASSED [ 23%]
test/test_fallback_and_thinking.py::test_extract_thinking_with_reasoning_delta PASSED [ 30%]
test/test_fallback_and_thinking.py::test_extract_thinking_none PASSED    [ 38%]
test/test_fallback_and_thinking.py::test_fallback_automatic_on_connection_error PASSED [ 46%]
test/test_fallback_and_thinking.py::test_fallback_automatic_on_server_500_error PASSED [ 53%]
test/test_fallback_and_thinking.py::test_fallback_raises_when_no_fallback_configured PASSED [ 61%]
test/test_fallback_and_thinking.py::test_anti_leak_thinking_pruning_at_turn_end PASSED [ 69%]
test/test_fallback_and_thinking.py::test_preserve_thinking_in_loop_enabled PASSED [ 76%]
test/test_fallback_and_thinking.py::test_show_output_chars_microfix PASSED [ 84%]
test/test_fallback_and_thinking.py::test_status_command_token_source_label PASSED [ 92%]
test/test_fallback_and_thinking.py::test_persistent_http_client_lifecycle PASSED [100%]

============================= 13 passed in 0.74s ==============================
```

---

## 4. Verifica Non Regressione

Esecuzione dell'intera suite di test del repository (50 test totali: 37 storici + 13 nuovi):

```
============================= test session starts =============================
platform win32 -- Python 3.12.10, pytest-9.0.3, pluggy-1.6.0
rootdir: C:\Users\matti\Desktop\CecioClaw
plugins: anyio-4.12.1, asyncio-1.3.0
asyncio: mode=Mode.STRICT, debug=False, asyncio_default_fixture_loop_scope=None, asyncio_default_test_loop_scope=function
collected 50 items

test\test_config_hardened.py ...............                             [ 30%]
test\test_fallback_and_thinking.py .............                         [ 56%]
test\test_finance_tracker.py .                                           [ 58%]
test\test_logger.py .                                                    [ 60%]
test\test_multiple_tool_calls.py .                                       [ 62%]
test\test_security_guard.py .........                                    [ 80%]
test\test_telegram_agent_binding.py ..                                   [ 84%]
test\test_token_estimator.py ........                                    [100%]

============================= 50 passed in 1.40s ==============================
```

Tutti i 50 test passano con successo (100% verde).

---

## 5. 💡 Note & Segnalazioni Tecniche (Fuori Scope)

1. **Gestione del Restart Telegram (`restart_notify.json`)**:
   - In [`main.py`](file:///c:/Users/matti/Desktop/CecioClaw/main.py#L337-L345), il salvataggio dei dati per la notifica post-riavvio scrive direttamente su file sincrono tramite `notify_file.write_text(json.dumps(...))`. Si consiglia per coerenza futura di incapsulare questa logica in un helper dedicato in `SessionWriter` o `LoggerManager`.
2. **Sanitizzazione Argomenti JSON dei Tool**:
   - Sia in `llm_client.py` sia in altri moduli di parsing, la pulizia dei blocchi ````json ... ```` avviene tramite controlli stringa multipli e consecutivi. Sarebbe opportuno centralizzare la funzione di sanitizzazione JSON in `core/common.py` per standardizzare il parsing in tutti i moduli.
3. **Scrittura sincrona file di debug API**:
   - In `llm_client.py`, quando `global.api_debug: true`, i file `api_debug.log` e `api_debug_messages.md` vengono aggiornati tramite `open(..., "a")` all'interno del loop asincrono. Per carichi elevati o turni veloci con molti messaggi lunghi, potrebbe essere vantaggioso delegare l'I/O su file al thread pool con `loop.run_in_executor`.
