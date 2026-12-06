# Scheduler Autonomo (`core/scheduler/scheduler.py`)

> Specifica delle automazioni temporali asincrone di CecioClaw: timer deterministici, routine pianificate e heartbeat multi-agente.

---

## 1. I Tre Pilastri Temporali
`BackgroundScheduler` (`core/scheduler/scheduler.py`) gira nel processo base senza dipendere dalla UI dei canali, notificando gli esiti tramite `ChannelManager.send_proactive_message(...)`:

1. **Timer Rapidi (`state/timers.json`)**:
   - Sveglie deterministiche one-shot o ricorrenti (zero LLM a runtime).
   - Creabili via `/promemoria` o tool `promemoria`, con salvataggio atomico e recupero al riavvio; alla scadenza emettono `InteractiveAction` non bloccanti (posticipo / completamento) prive di scadenza automatica.
2. **Routine Pianificate (`routines.yaml`, template in `templates/routines.template.yaml`)**:
   - Pianificazioni cron a 5 campi (o one-shot con `ripeti: false`).
   - Tre modalità (`tipo`):
     - `"tool"`: esecuzione deterministica pura (pipeline di tool senza chiamare l'LLM).
     - `"agentico"`: esecuzione tramite prompt LLM e tool abilitati dell'agente.
     - `"ibrido"`: esegue prima il tool deterministico e passa l'output all'LLM.
   - Supporta `misfire_policy` (`run_once`, `skip`, `catchup`), `session_policy` (`ephemeral` / `persistent`) e `ask_before_execute`.
3. **Heartbeat Multi-Agente (`heartbeat.yaml`, template in `templates/heartbeat.template.yaml`)**:
   - Risveglio periodico di background (`interval_minutes`, `active_hours`, `skip_on_overlap`).
   - Esegue eventuali `forced_tools` e valuta una `checklist` per agente; se l'output corrisponde a `silence_token` (`HEARTBEAT_OK`), il messaggio viene soppresso.

---

## 2. Diagramma dello Scheduler

```mermaid
flowchart TD
    SCH["BackgroundScheduler (core/scheduler/scheduler.py)"]
    TIM["state/timers.json\n(Timer deterministici)"]
    ROU["routines.yaml\n(tool / agentico / ibrido)"]
    HB["heartbeat.yaml\n(Checklist periodica + HEARTBEAT_OK)"]

    SCH --> TIM & ROU & HB
    TIM -->|"Notifica diretta"| CM["ChannelManager.send_proactive_message()"]
    ROU -->|"tipo=tool"| DISP["ToolDispatcher (zero LLM)"]
    ROU -->|"tipo=agentico/ibrido"| ENG["CecioEngine"]
    HB -->|"!HEARTBEAT_OK"| CM
    DISP & ENG --> CM
```

---

## 3. Riferimenti nel Codice e Configurazione
- Motore scheduler: `core/scheduler/scheduler.py` (`BackgroundScheduler`)
- Tool di interfaccia: `core/system_tools/promemoria/`, `core/system_tools/automazione/`, `core/system_tools/battito/` (con azioni interattive agnostiche al canale via `InteractiveAction`).
- File operativi & template: `state/timers.json`, `routines.yaml`, `heartbeat.yaml`, `templates/routines.template.yaml`, `templates/heartbeat.template.yaml`
