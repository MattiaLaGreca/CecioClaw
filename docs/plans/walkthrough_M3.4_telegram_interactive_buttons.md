# Walkthrough — Milestone M3.4: Bottoni Interattivi Telegram & Tool Approval Gating

**Branch:** `feature/M3.4-telegram-interactive-buttons`  
**Data:** 10 Settembre 2026  
**Autore:** Coding Agent & System Architect CecioClaw  

---

## 🎯 Obiettivo Raggiunto

Implementazione integrale del gating di sicurezza asincrono ed interattivo per i tool (`gate_before_use`):
1. **Eliminazione del Deadlock Headless/Telegram**:
   - Rimosso l'obbligo del blocco terminale sincrono `input()` per i canali headless e Telegram.
   - Introdotta la callback asincrona `gate_callback(tool_name: str, tool_args: dict) -> Awaitable[bool]`.
   - Mantenuto il prompt da console `input()` come fallback trasparente e retrocompatibile unicamente per il client CLI (`client_id == "cli"`).
2. **Inline Keyboard & Flusso di Approvazione Telegram (`TelegramChannel`)**:
   - Generazione dinamica di messaggi di richiesta approvazione con tastiera inline `[✅ Approva]` (`gate_approve_{approval_id}`) e `[❌ Rifiuta]` (`gate_deny_{approval_id}`).
   - Gestione asincrona tramite `asyncio.Future` indicizzati per `approval_id` univoco (`uuid4().hex[:8]`).
   - Timeout automatico di sicurezza a 120s con editing del messaggio a `⏰ Richiesta scaduta (timeout). Tool non eseguito.` e rifiuto automatico.
   - Intercettazione in `button_callback_handler` con acknowledge immediato `query.answer()` e aggiornamento visuale dell'esito (`edit_message_text`).
3. **Resilienza con `/stop` e Cancellazione Pulita**:
   - All'invocazione di `/stop` (o `/abort`, `/annulla`) o al fermo del canale (`stop()`), cancellazione tempestiva di tutti i Future in sospeso ed editing del messaggio con `🛑 Richiesta annullata (/stop). Tool non eseguito.`.
4. **Validazione della Test Suite**:
   - 12 nuovi test unitari, asincroni ed end-to-end in `test/test_telegram_interactive_buttons.py`.
   - **183 test totali superati al 100%** (`183 passed in 4.01s`).

---

## 🛠️ Modifiche per Componente

### 1. `CecioEngine` (`core/engine/engine_manager.py`)
- Aggiornata la firma del metodo `process_input`:
  ```python
  async def process_input(
      self,
      raw_text: str,
      dispatcher,
      memory_mgr,
      reply_callback=None,
      gate_callback=None,
  ) -> None:
  ```
- Propagazione diretta di `gate_callback` verso `EngineExecutor.process_input(...)`.

### 2. `EngineExecutor` (`core/engine/executor.py`)
- Propagato `gate_callback` lungo la catena `process_input -> _react_loop -> _run_react_iterations`.
- Rifattorizzato il controllo di sicurezza `gate_before_use`:
  - Se `gate_callback` è fornito, invoca `approved = await gate_callback(tool_name, tool_args)` protetto da gestione delle eccezioni.
  - Se `gate_callback` è assente e l'engine appartiene alla console CLI (`self._engine.client_id == "cli"`), esegue il prompt interattivo con `input()`.
  - Negli altri casi (headless / non-CLI senza callback), `approved = False`.
  - In caso di rifiuto (`not approved`), interrompe l'esecuzione del tool registrando nel `context_window` e nel session writer il messaggio canonico `User denied execution of tool '{tool_name}'.`.

### 3. `TelegramChannel` (`core/channels/telegram_channel.py`)
- Strutture dati di stato in `__init__`:
  - `self.pending_approvals: Dict[str, asyncio.Future[bool]]`
  - `self._pending_approval_meta: Dict[str, Dict[str, Any]]`
- Metodo `request_tool_approval(message, chat_id, tool_name, tool_args, timeout=120.0)`:
  - Composizione sicura del messaggio HTML (con escape e protezione contro overflow di caratteri oltre 1000 caratteri).
  - Creazione della tastiera `InlineKeyboardMarkup` con i bottoni `[✅ Approva]` e `[❌ Rifiuta]`.
  - Attesa asincrona del `Future` tramite `asyncio.wait_for`.
  - Gestione del timeout con aggiornamento del messaggio ed emissione di `False`.
  - Gestione di `asyncio.CancelledError` con marcatura dell'annullamento da `/stop`.
- Metodo `cancel_pending_approvals(chat_id=None)`:
  - Cancellazione atomica di tutte le approvazioni pendenti per la chat specificata (o globali).
- Callback `tg_gate_callback(tool_name, tool_args)` agganciata a `tg_message_handler` e propagata a `process_input`.
- Integrazione in `button_callback_handler`:
  - Riconoscimento dei prefissi `gate_approve_` e `gate_deny_`.
  - Risoluzione del `Future` a `True` o `False`.
  - Acknowledge tramite `await query.answer()`.
  - Aggiornamento contestuale con `query.edit_message_text`.
- Pulizia in `TelegramChannel.stop()` per garantire lo svuotamento di eventuali approval pendenti.

### 4. Test Suite Dedicata (`test/test_telegram_interactive_buttons.py`)
- `test_executor_gate_callback_approved`: approvazione asincrona del tool ed esecuzione completata.
- `test_executor_gate_callback_denied`: rifiuto asincrono del tool con registrazione `User denied execution of tool '...'`.
- `test_executor_gate_callback_exception_treated_as_denied`: resilienza su errori della callback.
- `test_executor_cli_fallback_input_prompt`: retrocompatibilità del fallback interattivo per la CLI.
- `test_executor_non_cli_without_callback_denies_by_default`: sicurezza per client headless senza callback.
- `test_telegram_request_tool_approval_approve_flow`: generazione bottoni e click su "Approva".
- `test_telegram_request_tool_approval_deny_flow`: generazione bottoni e click su "Rifiuta".
- `test_telegram_request_tool_approval_timeout`: scadenza automatica del timeout con messaggio e valore `False`.
- `test_telegram_stop_command_cancels_pending_approval`: cancellazione immediata del gate al comando `/stop`.
- `test_telegram_channel_stop_cleans_all_pending`: pulizia globale di tutti i pending al fermo del canale.
- `test_telegram_message_handler_passes_gate_callback`: verifica del pass-through della callback.
- `test_telegram_end_to_end_gated_tool_execution`: simulazione completa del ciclo di vita utente-agente-gate.

---

## 🧪 Esito Verifica della Test Suite

Comando di esecuzione:
```powershell
python -m pytest test/
```

Output di esecuzione:
```
============================= test session starts =============================
platform win32 -- Python 3.12.10, pytest-9.0.3, pluggy-1.6.0
rootdir: C:\Users\matti\Desktop\CecioClaw
plugins: anyio-4.12.1, asyncio-1.3.0
asyncio: mode=Mode.STRICT, debug=False, asyncio_default_fixture_loop_scope=None, asyncio_default_test_loop_scope=function
collected 183 items

test\test_async_abort.py ............                                    [  6%]
test\test_base_tool.py ..........                                        [ 12%]
test\test_cerca_memoria.py .......                                       [ 15%]
test\test_channels.py .....................                              [ 27%]
test\test_config_hardened.py ...............                             [ 35%]
test\test_fallback_and_thinking.py .............                         [ 42%]
test\test_finanza.py ....                                                [ 44%]
test\test_json_repair_and_lock.py ............                           [ 51%]
test\test_logger.py .                                                    [ 51%]
test\test_multiple_tool_calls.py .                                       [ 52%]
test\test_sandboxed_file_tools.py .........                              [ 57%]
test\test_security_guard.py .........                                    [ 62%]
test\test_speed_metrics.py ...........                                   [ 68%]
test\test_summarize_and_consolidate.py .........                         [ 73%]
test\test_telegram_agent_binding.py ..                                   [ 74%]
test\test_telegram_interactive_buttons.py ............                   [ 80%]
test\test_token_estimator.py ........                                    [ 85%]
test\test_web_search_enhanced.py ...........................             [100%]

============================= 183 passed in 4.01s =============================
```

---

## 💡 Note & Segnalazioni Tecniche (Fuori Scope)

1. **Autorizzazione Utente Specifica nei Gruppi Telegram**:
   - Attualmente la tastiera inline viene presentata nella chat del bot (privata o di gruppo). Qualsiasi utente autorizzato presente nel gruppo (`telegram_allowed_users`) può cliccare su `[✅ Approva]` o `[❌ Rifiuta]`.
   - *Miglioria futura suggerita:* È possibile vincolare l'accettazione del callback esclusivamente all'utente (`user_id`) che ha originato la richiesta che ha innescato il tool, rispondendo agli altri membri con un toast `query.answer("⛔ Solo chi ha avviato il comando può approvare questo tool.", show_alert=True)`.

2. **Persistenza Stato Approval su Riavvio Improvviso**:
   - I `pending_approvals` sono mantenuti in-memory come `asyncio.Future`. Se il demone CecioClaw venisse terminato forzatamente dal sistema operativo prima del click dell'utente, al riavvio i pulsanti Telegram preesistenti risulterebbero orfani (cliccandoli non troveranno l'`approval_id` e l'handler non effettuerà alcuna azione critica, garantendo il principio di fail-safe).
   - *Miglioria futura suggerita:* Registrare gli `approval_id` pendenti in un file di sessione volatile; al riavvio, il bot potrebbe editare i messaggi orfani notificando che la sessione precedente è terminata.

3. **Gating Parallelo su Chiamate Multi-Tool**:
   - In caso di risposte del modello con chiamate multiple a tool sequenziali dotati di `gate_before_use: true`, ogni tool presenterà il proprio messaggio di approvazione in sequenza (il secondo gate apparirà solo dopo che il primo sarà stato approvato ed eseguito). Questo flusso garantisce la massima trasparenza e sicurezza per l'utente, prevenendo l'esecuzione incontrollata di pipeline sensibili.
