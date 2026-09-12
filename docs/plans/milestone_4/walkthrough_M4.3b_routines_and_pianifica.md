# Walkthrough Milestone M4.3b — Engine Unificato `routine` & Comando `/pianifica`

## 📋 Sintesi dell'Implementazione

La **Milestone M4.3b** estende il motore asincrono dello scheduler (`core/scheduler/`) introducendo l'engine unificato per la gestione di **routine pianificate** (sia One-Shot che Periodiche / Cron), supportando l'esecuzione deterministica a zero token (`tipo: "tool"`), agentica (`tipo: "agentico"`) ed ibrida (`tipo: "ibrido"` con pre-fetch dei dati e iniezione nel prompt dell'agente).

Tutti gli obiettivi definiti nel piano `docs/plans/milestone_4/M4.3b_routines_and_pianifica.md` sono stati implementati e collaudati con successo:

1. **Configurazione Dichiarativa Unificata**:
   - `main_workspace/routines_template.yaml`: template commentato e documentato in dettaglio per ogni campo (`id`, `nome`, `quando`, `ripeti`, `tipo`, `tool`, `tool_args`, `prompt`, `agente`, `canale`, `ask_before_execute`, `misfire_policy`, `session_policy`, `enabled`).
   - `main_workspace/routines.yaml`: istanza attiva inizializzata con 3 routine esemplificative (bacheca deterministica, rassegna notizie AI agentica con gate, digest finanziario ibrido).

2. **Core Engine delle Routine (`core/scheduler/scheduler.py` & `core/scheduler/__init__.py`)**:
   - Modello dati `RoutineEntry` con validazione rigorosa dei campi obbligatori per ciascun tipo di esecuzione.
   - Algoritmo autonomo e nativo in Python puro per il calcolo di cron standard a 5 campi (`compute_next_cron`) e intervalli temporali (`compute_next_run`, es. `ogni 30m`, `ogni 1h`, `in 15m`, orari assoluti) a **zero dipendenze esterne**.
   - Supporto ai 3 tipi di esecuzione:
     - `tipo: "tool"`: esecuzione deterministica diretta via `ToolDispatcher` (zero token LLM), notifica proattiva del risultato al canale.
     - `tipo: "agentico"`: invocazione isolata dell'agente assegnato tramite `SubagentRunner`, estrazione sintesi e recapito.
     - `tipo: "ibrido"`: esecuzione preventiva del tool per estrarre dati freschi/strutturati e iniezione diretta nel prompt di partenza dell'agente per la sintesi finale.
   - **Interactive Gate (`ask_before_execute: true`)**: notifica Telegram interattiva prima dell'avvio con bottoni `[✅ Esegui ora]` (`routine_approve_{id}`) e `[❌ Salta]` (`routine_skip_{id}`).
   - **Misfire Policy con Coalescing al Boot**: per routine periodiche saltate mentre il sistema era spento, se `misfire_policy == "run_once"`, applica il coalescing eseguendo l'azione al massimo 1 volta al boot per poi riagganciare la regolare cadenza futura.
   - **Traccia Causale Compatta con Output Oscurato**: deposita nella sessione attiva dell'utente la traccia compatta (`[Azione programmata '{nome}' eseguita alle HH:MM]`, `Tool chiamato: /{tool} {args} (output elaborato e verificato)`, `Risposta agente: {sintesi}`), prevenendo pattern drift e context bloat.
   - **Isolamento della Sessione (`session_policy`)**: esecuzione in `sessions/routines/`, con eliminazione automatica al termine se `ephemeral`.

3. **Canale Telegram & Callback Queries (`core/channels/telegram_channel.py`)**:
   - Gestione delle callback interattive:
     - `routine_approve_{id}`: avvio immediato della routine approvata e aggiornamento del messaggio.
     - `routine_skip_{id}`: salto dell'esecuzione corrente e avanzamento alla prossima scadenza.
     - `routine_run_{id}`: esecuzione manuale forzata su richiesta.
     - `routine_toggle_{id}`: abilitazione/disabilitazione al volo con risposta tramite notifica query.

4. **Comando di Sistema `/pianifica` (`core/engine/commands.py`)**:
   - Registrato con alias `/schedule`, `/routine`, `/routines`.
   - `/pianifica`: visualizzazione dell'elenco delle routine (one-shot e periodiche) con ID, nome, prossima esecuzione, stato attivo/disattivo e pulsanti inline Telegram `[▶️ Esegui {id}]` e `[⏸️ Attiva/Disattiva {id}]`.
   - `/pianifica run <id>`: esecuzione immediata forzata.
   - `/pianifica toggle <id>`: commutazione al volo dello stato abilitato/disabilitato.

5. **Tool Agente `routine` (`tools/routine/tool.py` & `tools/routine/__init__.py`)**:
   - Tool `RoutineTool(BaseTool)` con alias `pianifica`.
   - Consente agli agenti di creare o aggiornare una routine in `main_workspace/routines.yaml` quando richiesto in linguaggio naturale.

6. **Integrazione del Ciclo di Vita (`main.py`)**:
   - Inizializzazione di `BackgroundScheduler` passando `dispatcher` e `memory_mgr` per consentire l'esecuzione integrata dei tool e delle sessioni agentiche.

---

## 🧪 Esito dei Test e Verifica

È stata creata la suite di test dedicata in `test/test_scheduler_routines.py` composta da 10 test esaustivi ad alta copertura:
1. `test_load_and_validate_routines_yaml`: parsing e validazione di `main_workspace/routines.yaml` rispetto al template e controllo errori di validazione schema.
2. `test_cron_and_interval_calculations`: verifica del calcolo delle scadenze cron standard (5 campi) e intervalli (`ogni 30m`, `ogni 2h`).
3. `test_periodic_tool_execution_zero_token`: esecuzione deterministica del tool senza LLM e recapito proattivo.
4. `test_periodic_agentic_execution`: esecuzione agentica in sessione isolata su prompt dedicato.
5. `test_hybrid_execution_prefetch_and_synthesis`: esecuzione ibrida con pre-fetch tool e iniezione nel prompt dell'agente.
6. `test_compact_causal_trace_injection`: verifica dell'iniezione nella sessione attiva della traccia causale compatta con output oscurato (anti-bloat).
7. `test_ask_before_execute_gate`: verifica del gate interattivo Telegram con approvazione ed esecuzione o salto.
8. `test_misfire_coalescing_boot`: verifica del coalescing (massimo 1 esecuzione al boot) per eventi mancati offline con `misfire_policy: "run_once"`.
9. `test_command_pianifica`: routing ed esecuzione di `/pianifica`, `/pianifica run <id>`, `/pianifica toggle <id>`.
10. `test_agent_routine_tool`: registrazione e aggiornamento di una routine da parte di un agente tramite function calling o CLI.

### Risultato Esecuzione Pytest Completa:
```bash
python -m pytest test/
============================= 218 passed in 5.35s =============================
```
- **Test preesistenti**: 208 (100% superati, zero regressioni).
- **Nuovi test M4.3b**: 10 (100% superati).
- **Totale**: 218 test superati con successo.

---

## 📁 File Creati e Modificati

| File | Operazione | Descrizione |
|---|---|---|
| `docs/plans/milestone_4/M4.3b_routines_and_pianifica.md` | **Nuovo** | Documento formale di specifica tecnica Milestone M4.3b |
| `main_workspace/routines_template.yaml` | **Nuovo** | Template dichiarativo commentato per tutti i campi delle routine |
| `main_workspace/routines.yaml` | **Nuovo** | Istanza attiva delle routine inizializzata dal template |
| `core/scheduler/__init__.py` | **Modificato** | Export di `RoutineEntry`, `compute_next_cron`, `compute_next_run` |
| `core/scheduler/scheduler.py` | **Modificato** | Motore unificato routine, parser cron autonomo, esecuzione deterministica/agentica/ibrida, gate interattivo, coalescing, causal trace |
| `core/channels/telegram_channel.py` | **Modificato** | Gestione callback pulsanti inline (`routine_approve_`, `routine_skip_`, `routine_run_`, `routine_toggle_`) |
| `core/engine/commands.py` | **Modificato** | Registrazione e gestione comando `/pianifica` (list, run, toggle) |
| `tools/routine/__init__.py` | **Nuovo** | Export di `RoutineTool` |
| `tools/routine/tool.py` | **Nuovo** | Tool per agenti `routine` con alias `pianifica` |
| `main.py` | **Modificato** | Inizializzazione `BackgroundScheduler` con `dispatcher` e `memory_mgr` |
| `test/test_scheduler_routines.py` | **Nuovo** | Suite completa di test unitari e di integrazione per le routine |
| `docs/plans/milestone_4/walkthrough_M4.3b_routines_and_pianifica.md` | **Nuovo** | Questo documento di sintesi e resoconto tecnico |

---

## 💡 Note & Segnalazioni Tecniche (Fuori Scope)

1. **Parser Cron Nativo in Python Puro (Zero External Dependencies)**:
   Invece di introdurre una dipendenza esterna come `croniter` (che potrebbe non essere installata o fallire in ambienti offline/sandboxed privi di rete), è stato sviluppato un motore di valutazione cron a 5 campi conforme allo standard POSIX direttamente in `core/scheduler/scheduler.py`. L'algoritmo effettua salti temporali intelligenti su mesi, giorni e ore non corrispondenti, garantendo prestazioni istantanee senza impatto sulla CPU.

2. **Integrazione con M4.3c (Heartbeat Multi-Agente)**:
   La struttura a routine con supporto a sessioni effimere e traccia causale compatta predispone in modo pulito l'introduzione di M4.3c (Heartbeat periodico `:00` e `:30` con token `HEARTBEAT_OK`), che potrà essere orchestrato dallo scheduler come routine specializzata senza duplicazione di logica asincrona.

3. **Isolamento Sandbox `sessions/routines/`**:
   Le routine agentiche e ibride creano file di sessione dedicati all'interno di `sessions/routines/`. Il flag `session_policy: "ephemeral"` garantisce che tali file vengano puliti automaticamente alla conclusione del task, prevenendo la proliferazione incontrollata di file JSON di sessione nel repository.
