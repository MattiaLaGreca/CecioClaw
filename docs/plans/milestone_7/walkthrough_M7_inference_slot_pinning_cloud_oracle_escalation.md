# Walkthrough — Milestone 7: Motore di Inferenza Avanzato, Cloud Oracle & Privilege Escalation

## Riepilogo Implementazione

La Milestone 7 potenzia l'efficienza computazionale del motore locale di CecioClaw, introduce una valvola di sfogo deterministica e ultra-veloce verso provider cloud e implementa un protocollo sicuro di privilege escalation con auto-backup preventivo.

---

### 1. M7.1 — Config-Driven Slot Pinning & KV Cache Reuse
- **Configurazione Dichiarativa**: In `config_template.yaml` e `config.yaml`, ogni agente può specificare `inference_slot_id: <int>` (es. `BradiBot: 0`, `RiccBot: 1`, `TalpaBot: 2`).
- **Iniezione Payload Locale**: In `core/engine/llm_client.py`, le chiamate verso server compatibili OpenAI / llama.cpp / LM Studio includono i parametri `"id_slot"` e `"slot_id"` quando valorizzati.
- **Serializzazione Concorrente per Slot (`_slot_locks`)**: Istanziato un dizionario di lock asincroni per-slot. Chiamate contemporanee per lo stesso agente o per lo stesso slot vengono serializzate evitando il cache thrashing della KV cache GPU.
- **Integrazione con CecioEngine**: `core/engine/engine_manager.py` recupera `inference_slot_id` dall'agente attivo e lo propaga al client LLM durante l'esecuzione del turno.

### 2. M7.2 — Fast Cloud Oracle (`chiedi_oracolo`)
- **Tool Nativo Bot-to-Bot**: Creato `tools/chiedi_oracolo/tool.py` e relativo manifesto schema.
- **Prompt Rigido & Deterministico**: Istruzioni bot-to-bot essenziali (zero saluti, zero cortesie, alta densità informativa, conformità pura a JSON/codice, max 300 token se non diversamente specificato).
- **Timeout Rigido & Fallback Senza Blocco**: Richiesta HTTP asincrona con timeout a 12.0s via `httpx`. In caso di timeout o errore di rete, restituisce `ToolResult(success=False, ...)` con messaggio chiaro che permette all'agente di proseguire con risorse locali senza congelarsi.
- **Estrazione Configurazione**: Riconoscimento automatico delle chiavi e del modello da `providers.Google` o fallback su modello compatto cloud.

### 3. M7.3 — Privilege Escalation Tipizzata con Auto-Backup Pre-Edit
- **Eccezione `SecurityEscalationRequired`**: Definita in `core/security/security_guard.py` e `core/common/path_resolver.py`. Viene sollevata o segnalata quando un'operazione su file tenta di accedere a percorsi al di fuori delle cartelle consentite (`allowed_dirs`).
- **Gating Interattivo con Richiesta d'Approvazione**: In `core/engine/executor.py`, l'intercettazione dell'escalation attiva la callback di gating (`gate_callback`), richiedendo il consenso esplicito all'utente (via bottoni Telegram o conferma CLI).
- **Snapshot Preventivo Atomico Pre-Edit**: In caso di approvazione per modifica o riscrittura di un file esistente, prima della scrittura viene creato un backup atomico in `Paths.root / ".backups" / "pre_edit" / f"{timestamp}_{filename}"`.
- **Esecuzione con Permesso Concesso**: Se approvato, il tool viene rieseguito con `allow_escalation=True`. Se negato o non autorizzato, viene restituito un `ToolResult(success=False, error="EscalationDenied")`.

---

## Suite di Test & Verifica

- File di test dedicato: `test/test_milestone_7.py` (12 test specifici per slot pinning, chiedi_oracolo e privilege escalation con auto-backup).
- Suite complessiva: **296 test eseguiti, 296 superati (100% green, 0 regressioni)**.
