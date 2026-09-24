# Walkthrough M5.1 — Audit di Coerenza, Affidabilità Operativa & Canale di Debug Telegram

## Obiettivo della Milestone
La Milestone 5.1 ha eliminato il debito tecnico pregresso, risolto problemi critici di concorrenza e blocco all'avvio su Telegram, isolato le sessioni dei test per non inquinare la produzione, introdotto il supporto per un canale di debug Telegram e rafforzato la sicurezza RBAC delle interazioni bot.

---

## 1. Modifiche Architetturali e Tecniche

### 1.1 Unificazione Canonica `shared_dirs`
- **Problema:** `core/engine/engine_manager.py` conteneva una mutazione run-time ad-hoc (`raw["shared_directories"] = raw.pop("shared_dirs")`) che creava disallineamenti con i resolver di percorsi e la configurazione YAML.
- **Risoluzione:** Rimossa la mutazione. In [`core/engine/context_builder.py`](file:///c:/Users/matti/Desktop/CecioClaw/core/engine/context_builder.py), il resolver consulta prioritariamente `shared_dirs` con fallback trasparente su `shared_directories` sia se fornite come lista che come stringa.

### 1.2 Bonifica Import `tools/finanza/tool.py`
- **Problema:** `sys.path.insert(0, str(_finanza_dir))` inquinava il namespace globale dell'interprete Python.
- **Risoluzione:** Rimosso completamente `sys.path.insert`. Adottato import relativo standard con fallback:
  ```python
  try:
      from .finance_tracker import FinanceTracker
  except ImportError:
      from tools.finanza.finance_tracker import FinanceTracker
  ```

### 1.3 Isolamento Sessioni nei Test & Protezione `startup_tasks`
- **Problema:** I test asincroni (es. in `test/test_async_abort.py`) scrivevano direttamente nella directory di produzione `sessions/BradiBot/`, lasciando decine di file orfani `test_abort_*`.
- **Risoluzione:**
  - [`core/engine/session_writer.py`](file:///c:/Users/matti/Desktop/CecioClaw/core/engine/session_writer.py) e [`core/engine/engine_manager.py`](file:///c:/Users/matti/Desktop/CecioClaw/core/engine/engine_manager.py) ora supportano il parametro opzionale `base_dir` / `sessions_dir` (default `Paths.sessions`).
  - `test/test_async_abort.py` reindirizzato rigorosamente su `tmp_path`.
  - In `startup_tasks`, file con prefisso `test_` o `tmp_` vengono ignorati a priori e la rinomina in `.summarized` è protetta da `try/except FileNotFoundError` contro race conditions.

### 1.4 Avvio Immediato Polling Telegram & Startup Tasks in Background
- **Problema:** Il metodo `start()` di Telegram eseguiva `startup_tasks` in modo sincrono/bloccante prima di avviare il polling. Se un agente impiegava minuti a compattare le sessioni, Telegram restava offline e i messaggi utente venivano persi o bloccati.
- **Risoluzione:**
  - Polling avviato **immediatamente** (< 1s) per tutti i bot configurati.
  - `startup_tasks` viene eseguito in background tramite `asyncio.create_task` tracciato in `self._background_tasks`.
  - I messaggi in arrivo durante i task di startup vengono accodati in sicurezza da `_turn_lock` dell'engine senza perdite.

### 1.5 Canale / Chat di Debug Telegram & Notifiche di Sistema
- **Funzionalità:** Aggiunto il supporto per `debug_chat_id` (configurabile a livello di canale in `channels.telegram.debug_chat_id`, globale o per-agente).
- **Notifiche Automatiche:**
  - 🚀 **Avvio Sistema:** `🚀 CecioClaw Online — Tutti i bot Telegram sono avviati e pronti. Agenti attivi: [Nomi]`
  - ⏳ **Inizio Manutenzione:** `⏳ [Agente] Avvio riassunto sessioni pregresse...`
  - ✅ **Fine Manutenzione:** `✅ [Agente] Riassunto sessioni completato (N sessioni compattate).`
- Metodo centralizzato `send_debug_notification(text)` resiliente agli errori e protetto da try/except.

### 1.6 Sicurezza RBAC Bottoni & Bottoni Orfani Post-Riavvio
- **RBAC:** In `_pending_approval_meta` viene registrato il richiedente originario (`user_id`). Utenti diversi o non amministratori ricevono un alert modale nativo (`show_alert=True`) bloccante.
- **Orphaned Buttons:** Clic su pulsanti di gate generati prima di un riavvio del bot mostrano un avviso esplicito di scadenza e aggiornano il messaggio in `Richiesta scaduta o annullata dal riavvio`, senza approvazioni fantasma o crash.

---

## 2. Configurazione nel `config.yaml`

Per attivare il canale di debug su Telegram, basta specificare l'ID della chat/canale/gruppo desiderato:

```yaml
channels:
  telegram:
    enabled: true
    debug_chat_id: -100xxxxxxxxxx # ID del tuo canale, gruppo o chat privata di debug/admin
```

---

## 3. Validazione della Test Suite

È stato creato il test suite dedicato [`test/test_coherence_and_cleanup.py`](file:///c:/Users/matti/Desktop/CecioClaw/test/test_coherence_and_cleanup.py) con 12 nuovi test di unità e integrazione.

Risultato esecuzione test suite:
```text
============================= 240 passed in 4.84s =============================
```
- **Totale test:** 240 (12 nuovi + 228 preesistenti).
- **Esito:** 100% PASS, 0 warning o errori.
- **Ispezione sessioni di produzione:** 0 file orfani creati in `sessions/BradiBot/`.
