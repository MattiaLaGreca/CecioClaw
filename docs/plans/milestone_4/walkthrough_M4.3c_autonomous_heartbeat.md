# Walkthrough Milestone M4.3c — Risveglio Periodico Autonomo (Heartbeat Multi-Agente)

## 📋 Sintesi dell'Implementazione

La **Milestone M4.3c** completa il terzo ed ultimo tassello del Background Scheduler di CecioClaw introducendo il **Risveglio Periodico Autonomo (Heartbeat Multi-Agente)**:
un battito cardiaco deterministico sincronizzato all'orologio di sistema (default ogni 30 minuti, esattamente agli orari `:00` e `:30`), capace di risvegliare in background una flotta di agenti per eseguire checklist proattive, verificare anomalie ed ispezionare lo stato del sistema in modo silenzioso ed efficiente.

Tutti i requisiti operativi e di design definiti nel piano `docs/plans/milestone_4/M4.3c_autonomous_heartbeat.md` sono stati implementati e collaudati con successo:

1. **Configurazione Dichiarativa & Default Sicuri**:
   - `main_workspace/heartbeat_template.yaml`: template commentato e documentato in dettaglio per ogni parametro (`enabled`, `interval_minutes`, `active_hours`, `skip_on_overlap`, `silence_token`, `default_channel`, `agents` con `forced_tools` e `checklist`).
   - `main_workspace/heartbeat.yaml`: istanza attiva inizializzata con configurazione sicura disattivata di default (`enabled: false`), pronta all'uso per `BradiBot`, `RiccBot` e `TalpaBot`.

2. **Integrazione nel BackgroundScheduler (`core/scheduler/scheduler.py` & `core/scheduler/__init__.py`)**:
   - **Clock-Synchronized Wakeups**: algoritmo matematico `compute_next_heartbeat` che sincronizza i risvegli con estrema precisione ai marker fissi dell'orologio (es. per 30m, esattamente a `:00` e `:30` con secondi e microsecondi azzerati).
   - **Filtro Finestra Attiva (`is_within_active_hours`)**: rispetta gli orari di operatività (es. `08:00-22:00` o 24/7 con `00:00-23:59`), gestendo correttamente anche finestre che scavalcano la mezzanotte (`22:00-04:00`).
   - **Anti-Overlap Guard (*Skip on Overlap*)**: guard concorrenziale `_heartbeat_in_progress` che salta immediatamente il battito successivo se l'elaborazione del precedente è ancora attiva (evitando code e saturazione di CPU/GPU/token).
   - **Ciclo Multi-Agente con Pre-Fetch dei Tool Forzati**: per ciascun agente configurato ed abilitato, esegue preventivamente e in modo deterministico (zero token LLM) i tool specificati in `forced_tools`, iniettandone gli output formattati nel messaggio di turno.
   - **Preservazione Integrale della KV Cache (System Prompt Intatto)**: il prompt di sistema dell'agente non viene mai modificato o sporcato durante l'heartbeat. Checklist operative, dati pre-fetchati e direttive di silenzio vengono iniettati rigorosamente nel messaggio del turno utente (`compito` di `SubagentRunner`).
   - **Regola del Silenzio (*Quiet by Default*)**: se l'agente restituisce il token speciale `HEARTBEAT_OK`, nessuna notifica viene inviata all'utente, il file di sessione effimero in `sessions/heartbeat/` viene deallocato e lo stato viene salvato come `SILENT_OK`.
   - **Notifiche Proattive & Traccia Causale Selettiva**: se un agente segnala un lavoro reale, una violazione di soglia o un'anomalia urgente, viene inviata una notifica proattiva sul canale configurato (`telegram` o `cli`) e viene depositata una traccia causale sintetica nella sessione attiva dell'utente (`[💓 Heartbeat {agente} alle HH:MM]`), mantenendo la consapevolezza contestuale senza bloat.
   - **Persistenza Atomica dello Stato**: l'esito dell'ultimo ciclo viene salvato atomicamente in `sessions/heartbeat/last_state.json`.

3. **Canale Telegram & Pulsanti Interattivi (`core/channels/telegram_channel.py`)**:
   - Gestione delle callback query:
     - `hb_trigger`: avvia un ciclo di battito cardiaco immediato in background (`scheduler.trigger_heartbeat(manual_force=True)`) con feedback query.
     - `hb_toggle`: attiva o disattiva l'heartbeat al volo (`scheduler.toggle_heartbeat()`) notificando il nuovo stato.

4. **Comando di Sistema `/heartbeat` (`core/engine/commands.py`)**:
   - Registrato con alias `/hb`.
   - `/heartbeat` (o `/heartbeat status`): visualizza stato corrente (attivo/disattivato, intervallo, finestra oraria, prossimo battito, ultimo battito con esito, elenco agenti) con pulsanti inline Telegram `[💓 Forza Battito]` e `[⏸️ Disattiva / ▶️ Attiva]`.
   - `/heartbeat trigger` (alias `/hb run`): forza l'esecuzione manuale immediata del battito cardiaco e riassume gli esiti per ciascun agente.
   - `/heartbeat toggle`: commuta lo stato globale tra abilitato e disabilitato.

5. **Tool Agente `heartbeat` (`tools/heartbeat/tool.py` & `tools/heartbeat/__init__.py`)**:
   - Classe `HeartbeatTool(BaseTool)` con alias `hb` e parametri `azione: 'status' | 'trigger'`.
   - Permette agli agenti stessi di interrogare lo stato dell'heartbeat o richiederne l'esecuzione forzata.

---

## 🧪 Esito dei Test e Collaudo

È stata implementata una suite di test dedicata in `test/test_scheduler_heartbeat.py` composta da 10 test esaustivi ad alta copertura:

1. `test_heartbeat_config_loading_and_defaults`: parsing e validazione di `main_workspace/heartbeat.yaml` rispetto al template, caricamento selettivo e fallback con default sicuri (`enabled: false`).
2. `test_clock_synchronized_wakeups`: verifica della sincronizzazione esatta del battito alle scadenze fisse dell'orologio (`:00` e `:30`).
3. `test_active_hours_filter`: verifica del rispetto delle finestre orarie attive (inclusi casi standard `08:00-22:00` e cross-midnight `22:00-04:00`).
4. `test_skip_on_overlap`: verifica del blocco concorrenziale e salto del battito successivo in caso di sovrapposizione temporale.
5. `test_quiet_by_default_silence_protocol`: verifica della soppressione delle notifiche e marcatura `SILENT_OK` in presenza del token `HEARTBEAT_OK`.
6. `test_proactive_notification_on_anomaly`: recapito della notifica proattiva sul canale e iniezione della traccia causale nella sessione attiva in caso di anomalie/report.
7. `test_forced_tools_pre_fetch`: esecuzione deterministica pre-fetch dei tool e corretta iniezione dei risultati nel turno utente.
8. `test_kv_cache_and_system_prompt_preservation`: garanzia di non alterazione del system prompt durante l'heartbeat per preservare l'hit rate della KV cache.
9. `test_system_command_heartbeat`: routing, output, pulsanti inline e commutazione di `/heartbeat` (`status`, `trigger`, `toggle`).
10. `test_heartbeat_tool_execution`: parsing CLI ed esecuzione del tool `HeartbeatTool` (`status` e `trigger`).

### Risultato Esecuzione Pytest Completa:
```bash
python -m pytest test/
============================= 228 passed in 5.62s =============================
```
- **Test preesistenti**: 218 superati (100% pass, zero regressioni).
- **Nuovi test M4.3c**: 10 superati (100% pass).
- **Totale**: 228 test superati con successo su tutta la suite.

---

## 📁 File Creati e Modificati

| File | Operazione | Descrizione |
|---|---|---|
| `docs/plans/milestone_4/M4.3c_autonomous_heartbeat.md` | **Nuovo** | Documento formale di specifica tecnica RFC per Milestone M4.3c |
| `main_workspace/heartbeat_template.yaml` | **Nuovo** | Template dichiarativo per la configurazione dell'heartbeat |
| `main_workspace/heartbeat.yaml` | **Nuovo** | File di configurazione attivo (disattivato di default con `enabled: false`) |
| `core/scheduler/__init__.py` | **Modificato** | Export di `HeartbeatConfig`, `HeartbeatAgentConfig`, `compute_next_heartbeat`, `is_within_active_hours` |
| `core/scheduler/scheduler.py` | **Modificato** | Motore Heartbeat: clock sync `:00`/:30, active hours, anti-overlap, quiet-by-default, forced tools, causal trace, state persistence |
| `core/channels/telegram_channel.py` | **Modificato** | Handler per callback query `hb_trigger` e `hb_toggle` |
| `core/engine/commands.py` | **Modificato** | Registrazione e gestione comando di sistema `/heartbeat` (alias `/hb`) |
| `tools/heartbeat/__init__.py` | **Nuovo** | Package init per tool agente `heartbeat` |
| `tools/heartbeat/tool.py` | **Nuovo** | Implementazione `HeartbeatTool(BaseTool)` con supporto ad azioni `status` e `trigger` |
| `test/test_scheduler_heartbeat.py` | **Nuovo** | Suite completa di test unitari e di integrazione per l'Heartbeat (10 test) |
| `docs/plans/master_plan.md` | **Modificato** | Spunta completamento Milestone M4.3c |
| `docs/plans/milestone_4/walkthrough_M4.3c_autonomous_heartbeat.md` | **Nuovo** | Questo documento di walkthrough e sintesi finale |

---

## 💡 Note & Segnalazioni Tecniche (Fuori Scope)

1. **Preservazione Massima della KV Cache su Modelli Locali & Cloud**:
   La decisione architetturale di iniettare la checklist operativa e il protocollo di silenzio rigorosamente all'interno del messaggio di turno dell'utente (`compito`), lasciando il system prompt invariato (che include staticamente `blackboard.md` generato da `ContextBuilder`), assicura il riutilizzo integrale dei prefissi memorizzati in cache sia su Ollama/llama.cpp (prompt caching) che sulle API cloud (es. Anthropic/OpenAI prompt cache), riducendo drasticamente i tempi di inferenza e il consumo di calcolo del battito cardiaco.

2. **Isolamento e Garbage Collection delle Sessioni**:
   Tutte le sessioni generate durante l'heartbeat per valutare gli agenti vengono contrassegnate con prefisso `sess_hb_` e posizionate in `sessions/heartbeat/`. Se l'esito è silenzioso (`HEARTBEAT_OK`), il file di sessione viene immediatamente cancellato da disco per prevenire l'accumulo di log inutili. Se invece viene prodotta una notifica reale, il file viene conservato per verifiche e audit post-esecuzione.

3. **Disaccoppiamento tra Scheduler e ChannelManager**:
   L'invio delle notifiche e l'aggiornamento della traccia causale non dipendono strettamente da un singolo canale: in assenza di Telegram o CLI attivo (ad esempio durante l'esecuzione di test isolati o in modalità headless), il motore instrada i log su standard output in fallback sicuro senza mai sollevare eccezioni bloccanti.
