# RFC: Milestone 7 — Motore di Inferenza Avanzato, Cloud Oracle & Privilege Escalation

## 1. Obiettivi
La **Milestone 7** dota CecioClaw di:
1. **Config-Driven Slot Pinning & KV Cache Reuse (M7.1):** instradamento dei prompt e delle chiamate di inferenza verso slot dedicati del server locale (LM Studio / llama.cpp) basato sulle chiavi `inference_slot_id` dichiarate in `config.yaml`, massimizzando il riutilizzo della KV cache dei system prompt ed eliminando il TTFT.
2. **Fast Cloud Oracle (`chiedi_oracolo`) (M7.2):** tool bot-to-bot verso provider cloud veloce (Google Gemini Flash Lite) con system prompt sintetico deterministico, timeout rigido a 12-15s e ritorno strutturato `ToolResult`.
3. **Privilege Escalation Tipizzata con Auto-Backup Pre-Edit (M7.3):** gestione controllata delle operazioni fuori sandbox tramite eccezione `SecurityEscalationRequired`, intercettata dal gate interattivo (Telegram/CLI) con creazione preventiva di uno snapshot atomico in `.backups/pre_edit/<timestamp>_<filename>`.

---

## 2. Architettura & Dettagli Tecnici

### 2.1 M7.1 — Config-Driven Slot Pinning (`inference_slot_id`)
- **Configurazione (`config.yaml` / `config_template.yaml`):**
  Aggiungere per ciascun agente:
  ```yaml
  agents:
    BradiBot:
      inference_slot_id: 0
    RiccBot:
      inference_slot_id: 1
    TalpaBot:
      inference_slot_id: 2
  ```
- **Integrazione in `llm_client.py`:**
  - Quando si invoca un endpoint OpenAI-compatible locale:
    - Se l'agente chiamante ha un `inference_slot_id` configurato, passarlo nel payload API (chiavi `id_slot` / `slot_id`).
    - Gestire un pool di lock per-slot (`_slot_locks: Dict[Any, asyncio.Lock]`) per garantire che le chiamate sullo stesso slot non collidano, mantenendo la coerenza della KV cache del server.

### 2.2 M7.2 — Fast Cloud Oracle (`chiedi_oracolo`)
- **File:** `tools/chiedi_oracolo/tool.py`
- **Descrizione:** Tool che invoca direttamente il provider cloud veloce (`Google/Gemini` o modello configurato) con prompt bot-to-bot deterministico:
  ```markdown
  Sei un oracolo logico e analitico per un assistente AI locale.
  I tuoi compiti: sintesi concisa, estrazione dati, calcoli e validazione tecnica.

  REGOLE RIGIDE:
  1. NON salutare, NON usare preamboli né conclusioni di cortesia.
  2. Rispondi con la massima densità informativa e la minima verbosità.
  3. Se l'utente richiede JSON o dati strutturati, rispondi ESCLUSIVAMENTE con il blocco JSON valido, senza testo all'esterno.
  4. Se i dati forniti sono insufficienti o la domanda è ambigua, restituisci solo: "INSUFFICIENT_DATA: <motivo in 1 riga>".
  5. Non superare i 300 token a meno che non sia esplicitamente richiesto dal task.
  ```
- **Timeout & Error Handling:**
  - Timeout rigido HTTP a 12-15s (`httpx.AsyncClient(timeout=12.0)`).
  - Ritorno di `ToolResult(success=True, output=...)` in caso di successo.
  - In caso di timeout o errore HTTP, ritorno immediato di:
    `ToolResult(success=False, output="❌ L'oracolo cloud non ha risposto entro il tempo limite (timeout 12s). Procedi con le tue risorse locali.", error="OracleTimeout")`
    senza failover lenti che blocchino la chat.

### 2.3 M7.3 — Privilege Escalation Tipizzata con Auto-Backup Pre-Edit
- **File:** `core/security/security_guard.py`, `core/engine/executor.py`
- **Eccezione:**
  ```python
  class SecurityEscalationRequired(Exception):
      def __init__(self, path: Path, operation: str, reason: str):
          self.path = path
          self.operation = operation
          self.reason = reason
          super().__init__(f"Security escalation required for {operation} on {path}: {reason}")
  ```
- **Intercettazione in `executor.py`:**
  - Se un tool solleva `SecurityEscalationRequired`, l'executor interpella `gate_callback`.
  - In caso di approvazione per operazione di scrittura/modifica:
    - Esegue snapshot atomico preventivo: `.backups/pre_edit/{timestamp}_{filename}`.
    - Riesegue l'operazione con flag di override autorizzato.
  - Se negata o scaduta: restituisce `ToolResult(success=False, output="⛔ Operazione bloccata dall'utente.")`.

---

## 3. Piano di Test & Validazione
- Creare `test/test_milestone_7.py` per testare:
  1. Routing e iniezione di `inference_slot_id` nel payload LLM locale e isolamento lock per-slot.
  2. Tool `chiedi_oracolo`: risposta deterministica rapida, rispetto del prompt bot-to-bot, gestione timeout a 12s con `ToolResult(success=False)`.
  3. `SecurityEscalationRequired`: sollevamento, richiesta approvazione gate, creazione snapshot in `.backups/pre_edit/` prima dell'esecuzione.
- Verifica con `pytest test/` (284+ test esistenti + nuovi 100% verdi).
