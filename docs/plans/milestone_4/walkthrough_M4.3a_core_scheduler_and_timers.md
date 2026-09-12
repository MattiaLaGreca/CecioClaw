# Walkthrough Milestone M4.3a — Core Scheduler, Timer Deterministici & Comando `/timer`

## 📋 Sintesi dell'Implementazione

La **Milestone M4.3a** introduce il motore asincrono di base dello scheduler in background (`core/scheduler/`) e il sistema di timer e promemoria deterministici a **zero token e zero latenza**.

Tutti gli obiettivi definiti nel piano `docs/plans/milestone_4/M4.3a_core_scheduler_and_timers.md` sono stati implementati e collaudati con successo:
1. **Core Scheduler (`core/scheduler/scheduler.py` & `core/scheduler/__init__.py`)**:
   - Dataclass `TimerEntry` (`id`, `due_at`, `created_at`, `messaggio`, `agente`, `canale`, `chat_id`, `status`).
   - Classe `BackgroundScheduler`:
     - Parser orari flessibile per intervalli relativi (`in 10s`, `in 5m`, `in 2h`, `in 1d`, `30 secondi`, `15 minuti`, `1h 30m`) e orari assoluti (`19:00`, `domani 08:30`, `domani alle 19:00`, date ISO, formati data europea).
     - Persistenza atomica su disco tramite scrittura su file temporaneo e rename (`sessions/timers.json`).
     - Loop periodico asincrono ad alta precisione con tick al secondo non bloccante.
     - Esecuzione deterministica istantanea (0 ms latenza LLM, 0 token consumati) alla scadenza del timer con invio diretto al canale prescelto tramite `send_proactive_message`.
     - Snooze Matematico a costo zero: ricalcolo puramente matematico (`now + timedelta(minutes=X)`) e salvataggio su disco senza alcuna invocazione di modelli di intelligenza artificiale.
     - Catch-Up Policy al boot: rilevamento dei promemoria pendenti scaduti durante il periodo offline con notifica esplicita dell'orario mancato (*"⏰ [Promemoria scaduto alle HH:MM mentre il sistema era offline]: <messaggio>"*).
2. **Estensione Canali per Invio Proattivo & Callback Inline**:
   - `core/channels/telegram_channel.py`:
     - Metodo `send_proactive_message(agent_name, text, chat_id=None, reply_markup=None)`.
     - Formattazione HTML robusta con fallback a testo pulito.
     - Callback queries per i pulsanti inline del timer:
       - `timer_snooze_{id}_{minutes}`: aggiornamento matematico della scadenza ed edit del messaggio Telegram indicando il nuovo orario.
       - `timer_done_{id}`: cancellazione e completamento del timer con messaggio barrato di conferma.
     - Pulsanti inline allegati alle notifiche di scadenza Telegram: `[💤 +5m]`, `[💤 +15m]`, `[💤 +1h]`, `[✅ Fatto]`.
   - `core/channels/channel_manager.py`:
     - Metodo `send_proactive_message(channel_name, agent_name, text, chat_id=None, reply_markup=None)` con supporto per `auto` (routing dinamico su Telegram se attivo, altrimenti CLI).
   - `core/channels/cli_channel.py`:
     - Metodo `send_proactive_message(agent_name, text)` per stampa pulita e non intrusiva sul prompt del terminale.
3. **Comando di Sistema `/timer` (`core/engine/commands.py`)**:
   - `/timer` (da solo o con `list`): visualizzazione dei promemoria pendenti con ID, orario e testo (con bottoni inline su Telegram per eliminazione e snooze rapido).
   - `/timer cancel <id>`: cancellazione immediata del timer sia dalla memoria che dal disco.
   - `/timer in <tempo> <messaggio>`: registrazione istantanea da riga di comando o chat senza passare dall'inferenza LLM.
4. **Tool Agente `timer` (`tools/timer/tool.py` & `tools/timer/__init__.py`)**:
   - Classe `TimerTool(BaseTool)` con schema standard OpenAI function calling:
     - `quando`: stringa temporale flessibile.
     - `messaggio`: testo del promemoria.
     - `canale`: canale di destinazione (`auto`, `telegram`, `cli`).
   - Alias configurati per invocazione naturale: `promemoria`, `sveglia`.
   - Connessione diretta all'istanza attiva di `BackgroundScheduler`.
5. **Integrazione del Ciclo di Vita in `main.py`**:
   - Istanziazione di `BackgroundScheduler` all'avvio.
   - Collegamento a `telegram_channel.set_scheduler()` e `CommandRouter.scheduler`.
   - Avvio con `await scheduler.start()` prima dei canali.
   - Chiusura corretta con `await scheduler.stop()` nei blocchi di riavvio e `finally:`.

---

## 🧪 Esito dei Test e Verifica

È stata creata la suite di test dedicata in `test/test_scheduler_timers.py` composta da 10 test ad alta copertura:
1. `test_parse_time_relative`: parsing di durate relative in secondi, minuti, ore e giorni (inclusi intervalli composti come `in 1h 30m`).
2. `test_parse_time_absolute`: parsing di orari odierni, domani, formati ISO e gestione automatica di orari già passati oggi verso domani.
3. `test_schedule_and_atomic_persistence`: verifica scrittura atomica su file JSON e ricaricamento tra istanze.
4. `test_cancel_timer`: cancellazione corretta da memoria e disco.
5. `test_deterministic_execution_zero_token`: verifica recapito proattivo senza chiamata LLM, con markup bottoni inline.
6. `test_mathematical_snooze`: verifica slittamento matematico (+15m) e riattivazione stato `pending`.
7. `test_catch_up_policy_on_boot`: verifica notifica promemoria scaduti mentre il sistema era offline.
8. `test_command_timer`: verifica routing ed esecuzione del comando `/timer` (list, cancel, in).
9. `test_agent_timer_tool`: verifica esecuzione del tool da parte degli agenti e parsing argomenti CLI.
10. `test_telegram_proactive_and_callbacks`: verifica invio proattivo bot Telegram e callback dei pulsanti `timer_snooze_` e `timer_done_`.

### Risultato Esecuzione Pytest Completa:
```bash
python -m pytest test/
============================= 208 passed in 4.63s =============================
```
- **Test preesistenti**: 198 (100% superati, zero regressioni).
- **Nuovi test M4.3a**: 10 (100% superati).
- **Totale**: 208 test passati con successo.

---

## 📁 File Creati e Modificati

| File | Operazione | Descrizione |
|---|---|---|
| `core/scheduler/__init__.py` | **Nuovo** | Export di `BackgroundScheduler` e `TimerEntry` |
| `core/scheduler/scheduler.py` | **Nuovo** | Motore del core scheduler, parser orari, tick loop, atomic JSON, catch-up policy |
| `tools/timer/__init__.py` | **Nuovo** | Export di `TimerTool` |
| `tools/timer/tool.py` | **Nuovo** | Tool per agenti `timer` con alias `promemoria` e `sveglia` |
| `test/test_scheduler_timers.py` | **Nuovo** | Suite completa di test unitari e di integrazione |
| `core/channels/telegram_channel.py` | **Modificato** | Aggiunto `send_proactive_message`, `set_scheduler` e gestione callback `timer_snooze_` e `timer_done_` |
| `core/channels/channel_manager.py` | **Modificato** | Esposizione di `send_proactive_message` a livello manageriale |
| `core/channels/cli_channel.py` | **Modificato** | Implementazione di `send_proactive_message` per output pulito su CLI |
| `core/engine/commands.py` | **Modificato** | Registrazione comando di sistema `/timer` con supporto `reply_markup` |
| `main.py` | **Modificato** | Inizializzazione, avvio e arresto pulito di `BackgroundScheduler` nel lifecycle |
| `docs/plans/milestone_4/walkthrough_M4.3a_core_scheduler_and_timers.md` | **Nuovo** | Questo documento di sintesi e resoconto tecnico |

---

## 💡 Note & Segnalazioni Tecniche (Fuori Scope)

1. **Predisposizione per M4.3b (Routines & Cron)**:
   La struttura asincrona del tick loop in `BackgroundScheduler` è stata progettata per accogliere in modo naturale nella successiva milestone M4.3b la valutazione di espressioni periodiche / cron definite in `main_workspace/routines.yaml` senza dover riscrivere il loop temporale o alterare la gestione atomica dei file di stato.
2. **Formattazione Callback Query Telegram con ID composti**:
   Durante lo sviluppo è emerso che gli ID dei timer (es. `tm_a1b2c3`) contengono essi stessi il carattere underscore `_`. Il parsing del callback query `timer_snooze_{id}_{minutes}` è stato pertanto implementato utilizzando `rsplit("_", 1)` sulla parte residua per garantire che qualsiasi ID (anche contenente underscore multipli) separi sempre in modo inequivocabile i minuti di snooze posti all'ultimo posto.
3. **Persistenza e Cache Pytest in Ambienti Sandboxed**:
   Nei controlli terminale Windows in modalità Standard Sandbox (`BypassSandbox: false`), l'interprete python installato in `AppData` locale non è raggiungibile se non eseguito con permessi di bypass. I test automatizzati in ambiente CI/CD o con interprete nel virtualenv dedicato al workspace funzioneranno in modalità trasparente standard.
