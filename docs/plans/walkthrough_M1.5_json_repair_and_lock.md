# Walkthrough: M1.5 — JSON Repair & Concurrency Lock

Implementazione completata del modulo centralizzato di riparazione e normalizzazione dei payload JSON (`json_repair`), unificazione del parsing degli argomenti dei tool tra LLM streaming ed esecutore REACT, e sincronizzazione della concorrenza (`asyncio.Lock`) tra turni di conversazione ed hot-reload della configurazione.

---

## 1. Riepilogo delle Modifiche

| File Modificato / Aggiunto | Descrizione dell'intervento |
| :--- | :--- |
| [`core/common/json_repair.py`](file:///c:/Users/matti/Desktop/CecioClaw/core/common/json_repair.py) | **[NEW] Modulo Centralizzato di Riparazione JSON**: implementate le funzioni `repair_json` e `normalize_tool_arguments`. Gestione automatica di markdown code fences (````json ... ````), prefissi delta streaming orfani (`{}`), apici singoli al posto di doppi apici, costanti Python (`True`, `False`, `None`), trailing commas prima di chiusure `}` o `]`, doppio escaping e stringhe stringified JSON, ed estrazione di payload JSON da commenti conversazionali. Fallback intelligente per testo libero (`query` o `command`). |
| [`core/common/__init__.py`](file:///c:/Users/matti/Desktop/CecioClaw/core/common/__init__.py) | Esportazione pubblica di `repair_json` e `normalize_tool_arguments` nel namespace `core.common` e aggiornamento di `__all__`. |
| [`core/engine/engine_manager.py`](file:///c:/Users/matti/Desktop/CecioClaw/core/engine/engine_manager.py) | **Turn Concurrency Lock**: inizializzato `self._turn_lock = asyncio.Lock()` in `__init__`. Protetto `process_input()` con `async with self._turn_lock:` per garantire che l'intero turno REACT sia mutuamente esclusivo. Aggiunto metodo `async_refresh_config()` per hot-reload asincrono sotto lock (mantenendo `refresh_config()` sincrono per retrocompatibilità). |
| [`core/engine/llm_client.py`](file:///c:/Users/matti/Desktop/CecioClaw/core/engine/llm_client.py) | Rimossa la logica frammentata di pulizia manuale e parsing ad-hoc degli argomenti dei tool calls (linee 514-527) in favore della chiamata standard a `normalize_tool_arguments(args_str, tool_name=tool_name)`. |
| [`core/engine/executor.py`](file:///c:/Users/matti/Desktop/CecioClaw/core/engine/executor.py) | Integrazione di `normalize_tool_arguments` nella serializzazione del messaggio assistant nel `context_window` e prima dell'invocazione di ciascun tool registrato. Protezione isolata per singolo tool call: se uno dei tool call multipli ha payload non recuperabile o malformato, l'errore viene registrato nel contesto e nella sessione senza far crashare il ciclo REACT per gli altri tool call. |
| [`main.py`](file:///c:/Users/matti/Desktop/CecioClaw/main.py) | Nel callback `reload_components()`, invocazione di `await engine.async_refresh_config()` e `await tg_eng.async_refresh_config()` per aggiornamenti di configurazione atomici e non concorrenti con turni in esecuzione. |
| [`test/test_json_repair_and_lock.py`](file:///c:/Users/matti/Desktop/CecioClaw/test/test_json_repair_and_lock.py) | **[NEW] Suite di Test Dedicata**: 12 test automatici che coprono markdown fences, prefissi delta streaming, apici singoli, booleani Python, trailing commas, doppio escaping, estrazione da testo, fallback testo libero, resilienza a payload misti su tool multipli e sincronizzazione del lock di concorrenza. |

---

## 2. Dettaglio Tecnico

### Pipeline di Riparazione e Normalizzazione JSON (`core/common/json_repair.py`)
La pipeline di `repair_json` e `normalize_tool_arguments` opera in passaggi progressivi a tolleranza incrementale:
1. **Verifica Input & Fast Path**: se l'input è già `dict` o `list`, viene ritornato immediatamente; se è stringa, tenta prima un `json.loads` diretto a costo minimo.
2. **Double Escaping & Unquoting**: se la stringa è un JSON serializzato due volte (es. `"\"{\\\"query\\\": \\\"test\\\"}\""`), viene scompattato ricorsivamente.
3. **Rimozione Artefatti LLM**: stripping dei blocchi markdown fence (````json ... ```` o ```` ... ````) e rimozione dei prefissi `{}` lasciati vuoti da alcuni tokenizer locali durante i delta chunk.
4. **Rimozione Trailing Commas**: pulizia tramite regex di virgole orfane prima di parentesi quadre e graffe (`,\s*([\]}])` -> `\1`).
5. **Normalizzazione Costanti e Sintassi Python**:
   - Tentativo di deserializzazione con `ast.literal_eval` per sintassi nativa Python (`{'key': 'val', 'active': True, 'empty': None}`).
   - Conversione delle costanti lowercase JSON (`true`/`false`/`null`) in `True`/`False`/`None` per consentire il parsing con `ast.literal_eval`.
   - Conversione di apici singoli esterni in doppi apici e costanti Python in costanti JSON standard.
6. **Estrazione di Oggetti JSON da Testo**: se l'LLM include spiegazioni o commenti conversazionali prima/dopo il JSON, il modulo individua e ritaglia il blocco delimitato da `{...}` o `[...]` e ne effettua la riparazione.
7. **Normalizzatore Standard per Tool (`normalize_tool_arguments`)**:
   - Garantisce che qualsiasi valore passato ai tool registrati sia **sempre** un dizionario (`dict`).
   - Se l'input è `None` o vuoto -> `{}`.
   - Se è una lista o scalare -> formattato in dizionario sotto la chiave del tool.
   - Se è testo libero non strutturato -> incapsulato automaticamente in `{"query": text}` per tool di ricerca/lookup oppure in `{"command": text}` per tool basati su comandi e CLI.

### Concurrency Turn Lock (`CecioEngine._turn_lock`)
- In `CecioEngine`, `self._turn_lock = asyncio.Lock()` sincronizza le operazioni asincrone sull'engine.
- Durante l'esecuzione di `process_input()`, il lock viene acquisito (`async with self._turn_lock:`) per l'intera durata del ciclo di reasoning e interazione con i tool.
- Quando il file watcher rileva una modifica a `config.yaml` e attiva `reload_components()`, il refresh viene eseguito tramite `await engine.async_refresh_config()`.
- Se un turno REACT è in corso, l'hot-reload attende l'uscita dal ciclo prima di aggiornare `current_agent`, `model_config` e `context_max_tokens`, evitando qualsiasi sovrascrittura di stato a metà elaborazione.

---

## 3. Test Eseguiti & Output Pytest

Esecuzione della nuova suite dedicata `test/test_json_repair_and_lock.py`:

```
============================= test session starts =============================
platform win32 -- Python 3.12.10, pytest-9.0.3, pluggy-1.6.0
rootdir: C:\Users\matti\Desktop\CecioClaw
plugins: anyio-4.12.1, asyncio-1.3.0
asyncio: mode=Mode.STRICT, debug=False, asyncio_default_fixture_loop_scope=None, asyncio_default_test_loop_scope=function
collected 12 items

test\test_json_repair_and_lock.py ............                           [100%]

============================= 12 passed in 0.43s ==============================
```

---

## 4. Verifica Non Regressione

Esecuzione della suite completa di test del progetto:

```
============================= test session starts =============================
platform win32 -- Python 3.12.10, pytest-9.0.3, pluggy-1.6.0
rootdir: C:\Users\matti\Desktop\CecioClaw
plugins: anyio-4.12.1, asyncio-1.3.0
asyncio: mode=Mode.STRICT, debug=False, asyncio_default_fixture_loop_scope=None, asyncio_default_test_loop_scope=function
collected 62 items

test\test_config_hardened.py ...............                             [ 24%]
test\test_fallback_and_thinking.py .............                         [ 45%]
test\test_finance_tracker.py .                                           [ 46%]
test\test_json_repair_and_lock.py ............                           [ 66%]
test\test_logger.py .                                                    [ 67%]
test\test_multiple_tool_calls.py .                                       [ 69%]
test\test_security_guard.py .........                                    [ 83%]
test\test_telegram_agent_binding.py ..                                   [ 87%]
test\test_token_estimator.py ........                                    [100%]

============================= 62 passed in 1.61s ==============================
```

Tutti i **50 test preesistenti** e i **12 nuovi test** sono passati al 100% (62/62 test verdi).

---

## 5. 💡 Note & Segnalazioni Tecniche (Fuori Scope)

1. **`core/dispatcher/tool_loader.py` - Tokenizzazione Argomenti per Tool non-dict (`expects_dict=False`)**:
   - In `tool_loader.py` (linee 72-82), i tool che non espongono `expects_dict = True` utilizzano `shlex.split(cmd_str)` per trasformare la stringa di comando in una lista di argomenti da passare alla funzione.
   - In caso di stringhe con apici spaiati (es. `shlex.split` solleva `ValueError("No closing quotation")`), il codice esegue un fallback su `cmd_str.split()`.
   - *Suggerimento per future milestone*: uniformare la tokenizzazione o standardizzare tutti i tool per ricevere sempre e solo il dizionario normalizzato da `normalize_tool_arguments`.
2. **`main.py` - Registro Engine Telegram (`telegram_engines_registry`)**:
   - Se Telegram non è abilitato in `config.yaml`, `telegram_engines_registry` rimane una lista vuota e il ciclo di refresh itera su una lista vuota in modo del tutto trasparente e senza overhead.
