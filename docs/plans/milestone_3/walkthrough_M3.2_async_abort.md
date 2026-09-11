# Walkthrough — Milestone M3.2: Abort Asincrono (`/stop` & `Ctrl+C`)

**Branch:** `feature/M3.2-async-abort`  
**Data:** 10 Settembre 2026  
**Autore:** Coding Agent CecioClaw  

---

## 🎯 Obiettivo Raggiunto

Implementazione integrale del meccanismo di **cancellazione cooperativa asincrona** in CecioClaw per consentire l'interruzione tempestiva, sicura e pulita delle generazioni LLM o delle sequenze di tool in corso (sia su Telegram che da terminale CLI), senza provocare crash, deadlock del lock di turno (`_turn_lock`), corruzioni nel formato `.jsonl` o perdite di stato della sessione.

---

## 🛠️ Modifiche Apportate per Componente

### 1. `CecioEngine` (`core/engine/engine_manager.py`)
- **Attributi di stato:** Introdotti `self._current_task: Optional[asyncio.Task] = None` e `self._abort_requested: bool = False`.
- **Metodo `abort_current_turn()`:**
  - Verifica se `self._current_task` esiste, è attivo e non concluso (`not self._current_task.done()`).
  - Se attivo: imposta `self._abort_requested = True`, chiama `self._current_task.cancel()`, cede brevemente il controllo all'event loop con `await asyncio.sleep(0)` per avviare subito la cancellazione e restituisce `True`.
  - Se inattivo: restituisce `False`.
- **Ciclo di vita in `process_input()`:**
  - Memorizza `self._current_task = asyncio.current_task()` e resetta `self._abort_requested = False` all'acquisizione del lock di turno `_turn_lock`.
  - In un blocco `finally:`, garantisce il ripristino di `self._current_task = None` e `self._abort_requested = False` e il rilascio incondizionato del lock `_turn_lock`.

### 2. `LLMClient` (`core/engine/llm_client.py`)
- **Tracking testo parziale:** Aggiunto attributo `self.partial_text: str = ""` aggiornato real-time ad ogni chunk `delta["content"]` ricevuto durante lo streaming HTTP.
- **Gestione display live:** Intercettazione di `asyncio.CancelledError` durante la lettura dei chunk da `client.stream()`, garantendo la chiusura ordinata del `live_display` rich prima di ripropagare la cancellazione.

### 3. `EngineExecutor` (`core/engine/executor.py`)
- **Cattura e gestione `asyncio.CancelledError`:**
  - Controllo cooperativo `if getattr(self._engine, "_abort_requested", False) is True:` all'inizio di ogni iterazione REACT.
  - Intercettazione esplicita di `asyncio.CancelledError` durante l'esecuzione del tool: appende e salva nel `.jsonl` un messaggio con marcatore `[Interrotto dall'utente: tool '<nome>' interrotto]` per garantire la corretta associazione dei `tool_call_id` in contesto.
  - Intercettazione di `asyncio.CancelledError` nel loop REACT: se presente testo parziale in `self._llm_client.partial_text`, lo pulisce dai tag di thinking e lo salva sia nel `context_window` che nel session writer con marcatore `[Interrotto dall'utente]`. Se assente testo parziale, registra `[Interrotto dall'utente]`.
  - Blocco `finally:` in `_react_loop`: garantisce sempre la pulizia dei messaggi effimeri e l'anti-leak pruning dei blocchi `<think>` a fine turno, anche in caso di abort.

### 4. `TelegramChannel` (`core/channels/telegram_channel.py`)
- **Intercettazione pre-lock:** I comandi `/stop`, `/abort`, `/annulla` e `/stop@<bot_username>` vengono intercettati PRIMA di invocare `process_input()` e senza attendere `_turn_lock`.
- **Risposte visive:**
  - Se il turno era attivo (`was_aborted is True`): risponde con `🛑 <b>Generazione o operazione interrotta.</b>` in formato HTML.
  - Se nessun turno era in corso (`was_aborted is False`): risponde con `ℹ️ <i>Nessuna operazione in corso da interrompere.</i>`.
- **Registrazione `BotCommand`:** Il comando `/stop` è registrato tra i comandi ufficiali di Telegram tramite `build_bot_commands()`.
- **Gestione eccezioni:** In `tg_message_handler`, cattura ordinata di `asyncio.CancelledError` evitando messaggi d'errore spuri all'utente.

### 5. `CLIChannel` (`core/channels/cli_channel.py`)
- **Isolamento task di turno:** L'elaborazione di ciascun comando utente viene incapsulata in un task asincrono dedicato `self._turn_task = asyncio.create_task(...)`.
- **Gestione `Ctrl+C` durante il turno:** La cattura di `KeyboardInterrupt` o `asyncio.CancelledError` durante `await self._turn_task` invoca tempestivamente `engine.abort_current_turn()`, attende lo spegnimento pulito del turno, stampa `\n🛑 Elaborazione interrotta.` e ritorna immediatamente al prompt `> ` senza terminare il processo applicativo.
- **Gestione `/stop` tra i turni:** Se l'utente digita `/stop` a prompt vuoto, invoca `abort_current_turn()` e notifica `ℹ️ Nessuna operazione in corso da interrompere.`.
- **Uscita pulita:** `Ctrl+C` premuto al prompt `> ` termina normalmente la sessione con `👋 Goodbye!`.

### 6. `CommandRouter` (`core/engine/commands.py`)
- Registrato `SystemCommand`:
  - `name`: `"stop"`
  - `aliases`: `["abort", "annulla"]`
  - `description`: `"Interrompe l'elaborazione o l'inferenza in corso"`
  - `usage`: `"/stop"`
  - `handler`: `self._cmd_stop`
- Metodo `_cmd_stop`: risponde con `ℹ️ Nessuna operazione in corso da interrompere.` se invocato quando non vi sono operazioni in background.

### 7. `core/engine/__init__.py`
- Esposto `EngineExecutor` nel modulo `__init__.py`.

---

## 🧪 Suite di Test (`test/test_async_abort.py`)

Creata la suite dedicata con 12 nuovi test asincroni:
1. `test_engine_abort_active_turn`: verifica interruzione tempestiva di un turno attivo, sblocco immediato di `_turn_lock` e disponibilità al turno successivo.
2. `test_engine_abort_idle_returns_false`: verifica che invocare l'abort a riposo restituisca `False` senza errori.
3. `test_telegram_channel_stop_active_turn`: verifica intercettazione di `/stop` in chat Telegram attiva con risposta di interruzione e rilascio immediato del lock.
4. `test_telegram_channel_stop_idle_chat`: verifica `/stop` su chat Telegram a riposo con notifica appropriata.
5. `test_telegram_channel_stop_aliases_and_mentions`: verifica alias `/abort`, `/annulla` e menzioni di gruppo `/stop@cecio_bot`.
6. `test_memory_integrity_with_partial_content`: verifica che la cancellazione a metà streaming conservi il testo parziale nel `.jsonl` e in `context_window` con `[Interrotto dall'utente]`.
7. `test_memory_integrity_without_partial_content`: verifica che la cancellazione prima dei token scriva `[Interrotto dall'utente]`.
8. `test_tool_cancellation_preserves_context_structure`: verifica che l'abort durante l'esecuzione di un tool registri il messaggio di cancellazione del tool garantendo l'integrità strutturale del dialogo.
9. `test_cli_channel_ctrl_c_during_turn`: verifica che la cancellazione durante un turno in CLIChannel stampi `🛑 Elaborazione interrotta.` e torni al prompt.
10. `test_cli_channel_stop_between_turns`: verifica comando `/stop` a prompt inattivo in CLI.
11. `test_command_router_stop_registered`: verifica registrazione e routing di `stop`, `abort`, `annulla` nel `CommandRouter`.
12. `test_telegram_channel_build_bot_commands_includes_stop`: verifica presenza di `stop` nei comandi visibili nell'interfaccia di Telegram.

---

## 📊 Esito Esecuzione Test

Esecuzione completa tramite `python -m pytest test/`:
```text
============================= test session starts =============================
platform win32 -- Python 3.12.10, pytest-9.0.3, pluggy-1.6.0
rootdir: C:\Users\matti\Desktop\CecioClaw
plugins: anyio-4.12.1, asyncio-1.3.0
asyncio: mode=Mode.STRICT, debug=False
collected 160 items

test\test_async_abort.py ............                                    [  7%]
test\test_base_tool.py ..........                                        [ 13%]
test\test_cerca_memoria.py .......                                       [ 18%]
test\test_channels.py .....................                              [ 31%]
test\test_config_hardened.py ...............                             [ 40%]
test\test_fallback_and_thinking.py .............                         [ 48%]
test\test_finanza.py ....                                                [ 51%]
test\test_json_repair_and_lock.py ............                           [ 58%]
test\test_logger.py .                                                    [ 59%]
test\test_multiple_tool_calls.py .                                       [ 60%]
test\test_sandboxed_file_tools.py .........                              [ 65%]
test\test_security_guard.py .........                                    [ 71%]
test\test_summarize_and_consolidate.py .........                         [ 76%]
test\test_telegram_agent_binding.py ..                                   [ 78%]
test\test_token_estimator.py ........                                    [ 83%]
test\test_web_search_enhanced.py ...........................             [100%]

============================= 160 passed in 3.38s =============================
```

**Esito:** 160 test passati su 160 (100% successo).

---

## 📁 File Modificati

- `core/engine/engine_manager.py`
- `core/engine/llm_client.py`
- `core/engine/executor.py`
- `core/engine/commands.py`
- `core/engine/__init__.py`
- `core/channels/telegram_channel.py`
- `core/channels/cli_channel.py`
- `test/test_async_abort.py` (Nuovo file di test)
- `docs/plans/walkthrough_M3.2_async_abort.md` (Questo documento)

---

## 💡 Note & Segnalazioni Tecniche (Fuori Scope)

1. **Subprocessi sincroni/bloccanti nei Tool:** Se un tool invoca comandi esterni bloccanti senza `asyncio.to_thread` o `asyncio.create_subprocess_exec` (es. chiamate di rete o elaborazioni pesanti su socket bloccanti in librerie terze), l'annullamento asincrono del task non può interrompere la syscall del sistema operativo fino al suo completamento o timeout. Si consiglia in future milestone di standardizzare l'uso di subprocess asincroni o timeout espliciti su tutti i tool computazionalmente onerosi.
2. **Streaming chunk per client Telegram:** Attualmente `tg_reply` in `telegram_channel.py` invia il messaggio completo a fine generazione o tramite blocchi di tool. Con l'infrastruttura di abort tempestivo ora attiva, in una milestone futura si potrebbe introdurre lo streaming live o aggiornamento periodico (`edit_message_text`) dei messaggi intermedi su Telegram, migliorando ulteriormente il feedback utente prima di un eventuale `/stop`.
3. **MagicMock Truthiness in Test:** Si segnala che nei mock di test `mock_engine = MagicMock()`, attributi booleani come `_abort_requested` valutano a `True` se non esplicitamente definiti a `False` a causa della natura truthy di `MagicMock`. L'utilizzo di controlli espliciti `is True` nel core di `executor.py` garantisce l'immunità sia con istanze reali che con oggetti mock generici.
