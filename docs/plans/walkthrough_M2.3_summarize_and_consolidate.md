# Walkthrough: Milestone M2.3 — Summarize & Consolidate

Implementazione completa del ciclo di memoria a lungo termine in CecioClaw: creazione del tool ufficiale `SummarizeSessionTool(BaseTool)`, isolamento rigoroso dello schema function calling dell'agente, strategia di riassunto cache-aware (ibrida LLM + fallback strutturale deterministico offline), archiviazione su disco in `.summary.md`, rolling buffer anti-saturazione in `memory.md`, comando e procedura di consolidamento/distillazione (`/consolidate`) e micro-fix di resilienza cartelle nel modulo contabile.

---

## 📦 File Creati e Modificati

### 1. Nuovi Componenti e Tool
- **`tools/summarize_session/__init__.py`**: package entry point per il tool.
- **`tools/summarize_session/tool.py`**:
  - Classe `SummarizeSessionTool(BaseTool)` con `name = "summarize_session"` e `alias = "summarize"`.
  - Attributi di sicurezza `system_only = True` ed `exclude_from_schema = True`.
  - Definizione parametri JSON (`session_id`, `mode`, `model`).
  - `parse_cli_args`: parser flessibile per flag da terminale (`--structural`, `--no-llm`, `--llm`, `--mode`, `--model`, `session_id`).
  - `execute`:
    - Individuazione automatica della sessione attiva (in VRAM) o da disco (`sessions/<agent>/<session_id>.jsonl`).
    - Cache-aware prefix optimization: se la sessione è attiva nel contesto in memoria, riutilizza il prefisso dei token per massimizzare l'hit rate della cache KV in LM Studio.
    - Modalità `auto` con fallback trasparente a `structural` deterministico se l'LLM è offline o va in errore.
    - Archiviazione permanente su file markdown: `sessions/<agent>/<session_id>.summary.md`.
    - Aggiornamento automatico del buffer compatto in `memory.md`.

### 2. Dispatcher & Isolamento dello Schema
- **`core/dispatcher/dispatcher.py`**:
  - Aggiornato `get_tools_schema(agent_name)` per filtrare esplicitamente qualsiasi tool contrassegnato da `system_only`, `exclude_from_schema` o con nome `summarize_session`/`summarize`.
  - Garantisce che l'agente non veda mai il tool nello schema JSON di function calling OpenAI, evitando auto-troncamenti e chiamate ricorsive durante il loop REACT.

### 3. Gestore della Memoria (`MemoryManager`)
- **`core/memory/memory_manager.py`**:
  - `append_session_summary(agent_name, session_id, summary, max_rolling=3)`:
    - Inserisce o aggiorna il sommario della sessione sotto `## Sessioni Chiuse (non promosse a memoria principale)`.
    - Mantiene al massimo `max_rolling` blocchi (default: 3), espellendo i più vecchi per evitare il prompt bloat.
  - `get_closed_sessions(agent_name)`: estrae e parsa le sessioni chiuse attualmente nel buffer.
  - `consolidate_memory(agent_name, distilled_general, distilled_lessons)`:
    - Promuove le informazioni stabili e le lezioni apprese nelle sezioni permanenti `## Generale` e `## Lezioni Apprese`.
    - Svuota completamente il buffer temporaneo `## Sessioni Chiuse`, mantenendo il System Prompt leggero.
    - Supporta anche l'auto-distillazione strutturata quando invocato senza liste esplicite.

### 4. Engine & Command Router
- **`core/engine/commands.py`**:
  - Aggiunto `SystemCommand` `/consolidate` (con alias `/promuovi_memoria` e `/promuovi-memoria`).
  - In `_execute_direct_tool`: autorizzazione diretta dei system tool (`summarize_session`, `summarize`) per esecuzione manuale da parte dell'utente da CLI/Telegram, con iniezione del contesto attivo (`active_session_id`, `active_context_messages`).
- **`core/engine/engine_manager.py`**:
  - In `startup_tasks`: invocazione di `summarize_session` con parametro strutturato `{"session_id": file.stem}` e memorizzazione tramite `memory_mgr.append_session_summary(..., max_rolling=3)`.
  - In `_auto_roll_session`: passaggio del contesto attivo `{"session_id": self.session_id, "context_messages": self.context_window}` e aggiornamento con `memory_mgr.append_session_summary(..., max_rolling=3)`.

### 5. Istruzioni Agenti
- **`agents/BradiBot/instructions.md`** & **`agents/RiccBot/instructions.md`**:
  - Aggiunta sezione dedicata alla struttura a due livelli della memoria (`memory.md`): memoria permanente/stabile vs buffer temporaneo di sessioni chiuse.

### 6. Micro-Fix Resilienza Cartelle Finanza
- **`tools/finanza/lib.py`**: `csv_path.parent.mkdir(parents=True, exist_ok=True)` prima della scrittura atomica in `write_transactions_csv`.
- **`tools/finanza/finance_tracker.py`**: `state_path.parent.mkdir(parents=True, exist_ok=True)` prima della serializzazione di `state.json`.

---

## 🧪 Validazione & Test Eseguiti

### Test Suite Dedicata (`test/test_summarize_and_consolidate.py`)
Creata suite con 9 test specifici:
1. `test_summarize_session_tool_metadata_and_schema_isolation`: eredità `BaseTool`, alias `summarize`, esclusione da `dispatcher.get_tools_schema()`.
2. `test_summarize_cli_args_parsing`: test di parsing CLI (`--structural`, `--no-llm`, `--llm`, `--mode`, `--model`, ID sessione).
3. `test_summarize_structural_execution`: estrazione strutturata offline, conteggio turni utente, tool eseguiti, salvataggio su `.summary.md` e scrittura in `memory.md`.
4. `test_summarize_auto_fallback_on_llm_failure`: simulazione crash LLM con fallback automatico e trasparente alla modalità strutturale.
5. `test_memory_rolling_buffer`: inserimento di 5 sessioni e verifica che rimangano solo le ultime 3 (con aggiornamento in-place del blocco).
6. `test_consolidate_memory`: promozione esplicita in `## Generale` e `## Lezioni Apprese` con svuotamento di `## Sessioni Chiuse`.
7. `test_consolidate_memory_structural_autodistill`: consolidamento con auto-distillazione strutturata senza parametri.
8. `test_finanza_mkdir_resilience`: scrittura in percorsi annidati inesistenti con creazione automatica delle cartelle intermedie.
9. `test_command_router_consolidate`: verifica instradamento di `/consolidate` e `/promuovi_memoria`.

### Esito Test
```bash
$ python -m pytest test/
============================= test session starts =============================
platform win32 -- Python 3.12.10, pytest-9.0.3, pluggy-1.6.0
rootdir: C:\Users\matti\Desktop\CecioClaw
plugins: anyio-4.12.1, asyncio-1.3.0
collected 84 items

test\test_base_tool.py ..........                                        [ 11%]
test\test_config_hardened.py ...............                             [ 29%]
test\test_fallback_and_thinking.py .............                         [ 45%]
test\test_finanza.py ....                                                [ 50%]
test\test_json_repair_and_lock.py ............                           [ 64%]
test\test_logger.py .                                                    [ 65%]
test\test_multiple_tool_calls.py .                                       [ 66%]
test\test_security_guard.py .........                                    [ 77%]
test\test_summarize_and_consolidate.py .........                         [ 88%]
test\test_telegram_agent_binding.py ..                                   [ 90%]
test\test_token_estimator.py ........                                    [100%]

============================= 84 passed in 2.15s ==============================
```

---

## 💡 Note & Segnalazioni Tecniche (Fuori Scope)

1. **Uniformità di Chiamata nei Bot Telegram per i Comandi di Sistema**:
   Attualmente, da Telegram i comandi di sistema come `/help` o `/status` sono gestiti tramite il bridge dell'engine associato alla chat. Il nuovo comando `/consolidate` è già pienamente accessibile da Telegram tramite routing diretto, ma non compare ancora nella lista dei bottoni o comandi registrati con `set_my_commands` su BotFather/Telegram API (che verrà standardizzata nella Milestone M3.1 / M3.4).

2. **Gestione del Lock durante il Consolidamento Concorrente**:
   In scenari in cui più bot Telegram o istanze condividessero lo stesso file `memory.md` (attualmente ogni agente ha la propria cartella `agents/<agent_name>/memory.md`), le operazioni di consolidamento usano riscrittura atomica su file, ma non un file-lock cross-process a livello OS (es. `portalocker` o `msvcrt.locking`). Poiché CecioClaw opera con un singolo processo Python async, il concurrency lock `_turn_lock` dell'engine protegge già le scritture all'interno del processo, ma per istanze parallele multiple esterne potrebbe essere opportuno un file-lock in Milestone 5.

3. **Pruning delle Sessioni Fisiche su Disco (.jsonl.summarized)**:
   Le sessioni riassunte vengono rinominate con suffisso `.jsonl.summarized` e archiviate con il file `.summary.md`. Con il passare del tempo e centinaia di sessioni, la cartella `sessions/<agent_name>/` accumulerà file storici. Sarà utile in M2.4 (Historical Recall) o M5 introdurre una policy di compressione zip o archiviazione in sottocartella `archive/` per mantenere pulita la root delle sessioni.
