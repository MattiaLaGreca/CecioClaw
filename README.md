# 🐾 CecioClaw

> **Sistema Operativo Multi-Agente AI Locale, Asincrono, Autonomo e Sandboxed.**

CecioClaw è un assistente AI multi-agente progettato per operare primariamente con modelli linguistici locali (es. tramite **LM Studio** o **llama.cpp**), con supporto al failover su provider cloud (es. **Google Gemini**), garantendo la massima privacy, sicurezza sandboxed su disco e operatività continua 24/7 tramite CLI e bot dedicati su Telegram.

---

## 🌟 Caratteristiche Principali

- **🧠 Architettura Multi-Agente Specializzata:**
  - Esecuzione concorrente di agenti con workspace (`working_dir`) e cartelle condivise (`shared_dirs`) rigorosamente isolate.
  - Subagent delegation gerarchica tramite il tool nativo `delega`.
- **🛡️ Sicurezza & Sandboxing Rigoroso:**
  - `SecurityGuard` impedisce accessi cross-directory non autorizzati o path traversal.
  - Meccanismo di **Gating Interattivo**: richiede l'approvazione dell'utente (`gate_before_use`, `gate_after_use`) via bottoni Telegram o console prima di eseguire azioni sensibili.
  - RBAC (Role-Based Access Control) nativo per bottoni Telegram con verifica del mittente autorizzato.
- **⚡ Engine Reattivo & Loop REACT:**
  - Parsing nativo di `tool_calls` con anti-leak del reasoning interno (`<think>...</think>`).
  - Budgeting e tracking dei token con guardia pre-flight al 95% della finestra di contesto e rollover automatico con sintesi.
  - Boot istantaneo (< 1 secondo) con polling asincrono non bloccante.
- **⏰ Scheduler Autonomo & Risveglio Periodico:**
  - **Timers:** Gestione promemoria con pulsanti interattivi snooze su Telegram (`[💤 +5m]`, `[💤 +15m]`, `[💤 +1h]`, `[✅ Fatto]`) e catch-up automatico dei timer scaduti a PC spento.
  - **Routines:** Azioni pianificate (one-shot, intervalli e cron a 5 campi), sia deterministiche che agentiche.
  - **Heartbeat Autonomo:** Risveglio periodico sincronizzato (es. `:00` e `:30`) per ispezioni proattive con regola del silenzio (*Quiet by default* tramite token `HEARTBEAT_OK`).
- **📱 Canale di Debug Telegram Dedicato:**
  - Notifiche push di sistema separate dalle chat private: alert di avvio (🚀), avanzamento manutenzione sessioni (⏳, ✅) ed errori critici (⚠️).
- **🐧 Compatibilità Cross-Platform (Windows & Linux):**
  - Script dedicati per Windows (`run.bat`, `run_tests.bat`) e Linux/POSIX (`run.sh`, `run_tests.sh`).

---

## 🧰 I 12 Tool Nativi

| Tool | Descrizione |
| :--- | :--- |
| `cerca_memoria` | Ricerca semantica e testuale all'interno dello storico delle sessioni passate. |
| `delega` | Assegna un task a un altro agente specializzato in un sottoturno dedicato. |
| `fetch_web_page` | Scarica e ripulisce il contenuto testuale di una pagina web tramite HTTP asincrono. |
| `finanza` | Gestione di finanze, portafoglio investimenti e tracciamento spese/entrate. |
| `heartbeat` | Ispezione dello stato e trigger manuale del battito cardiaco autonomo. |
| `list_directory` | Elenca file e cartelle all'interno della sandbox consentita. |
| `read_file` | Legge file di testo entro i limiti di sicurezza dell'agente. |
| `routine` | Ispeziona, crea e gestisce routine pianificate one-shot o ricorrenti. |
| `summarize_session` | Riassume vecchie sessioni compattandole nella memoria a lungo termine. |
| `timer` | Imposta, elenca e cancella promemoria e timer con notifiche push. |
| `web_search` | Esegue ricerche web in tempo reale tramite DuckDuckGo. |
| `write_file` | Crea e modifica file in modo atomico all'interno della sandbox dell'agente. |

---

## ⌨️ Comandi di Sistema

Disponibili sia da console interattiva CLI sia nella chat Telegram con i bot:

- `/new_session` — Archivia la sessione corrente, esegue il riassunto e apre una nuova sessione pulita.
- `/agent <nome>` — Passa a un altro agente (es. `/agent RiccBot`).
- `/status` — Mostra lo stato di sistema, token consumati, modello attivo e memoria.
- `/model [nome]` — Mostra o cambia al volo il modello LLM in uso.
- `/timer [tempo] [messaggio]` — Imposta un timer (es. `/timer 15m Controllare forno`).
- `/pianifica` (alias `/schedule`) — Gestisce e ispeziona le routine pianificate.
- `/stop` (alias `/abort`, `/annulla`) — Interrompe istantaneamente la generazione o operazione in corso.
- `/restart` — Riavvia CecioClaw in modo pulito (con conferma interattiva).

---

## 🚀 Avvio Rapido

### Prerequisiti
- **Python 3.12+**
- Un provider LLM locale attivo (es. **LM Studio** su `http://127.0.0.1:1234/v1`) oppure credenziali API per provider cloud.

### Installazione

1. Clona il repository o naviga nella cartella di progetto:
   ```bash
   cd CecioClaw
   ```

2. Crea e attiva l'ambiente virtuale:
   ```bash
   # Windows
   python -m venv venv
   venv\Scripts\activate

   # Linux / macOS
   python3 -m venv venv
   source venv/bin/activate
   ```

3. Installa le dipendenze:
   ```bash
   pip install -r requirements.txt
   ```

4. Configura il file `config.yaml` (puoi copiare la struttura da `config_template.yaml` inserendo token Telegram e modelli desiderati).

### Avvio dell'Applicazione

- **Windows:**
  Fai doppio clic su `run.bat` oppure esegui da prompt dei comandi:
  ```cmd
  run.bat
  ```

- **Linux / macOS:**
  ```bash
  chmod +x run.sh
  ./run.sh
  ```

---

## 🧪 Esecuzione della Test Suite

CecioClaw include una suite completa di test unitari e di integrazione deterministici (242+ test, zero dipendenze esterne di rete):

- **Windows:**
  ```cmd
  run_tests.bat
  ```

- **Linux / macOS:**
  ```bash
  chmod +x run_tests.sh
  ./run_tests.sh
  ```

- **Oppure direttamente con pytest:**
  ```bash
  pytest
  ```

---

## 📄 Licenza & Note

Progetto rilasciato per uso personale e sviluppo locale. Costruito con amore e rigore ingegneristico per garantire la massima sovranità sui propri dati e sul proprio workflow digitale.
