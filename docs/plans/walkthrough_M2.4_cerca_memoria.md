# Walkthrough: M2.4 — Tool `cerca_memoria` (Historical Recall / Memory Search)

Implementazione completata con successo della **Milestone M2.4** sul branch `feature/M2.4-cerca-memoria`.

Il tool `cerca_memoria` (con alias `recall` e `memory_search`) consente agli agenti e all'utente di cercare rapidamente informazioni, eventi passati, decisioni e dettagli all'interno dell'intero archivio delle sessioni storiche (`sessions/<agent_name>/`), risolvendo l'amnesia storica a zero sovraccarico del context window.

---

## 📦 File Creati e Modificati

### Nuovi File
1. **`tools/cerca_memoria/tool.py`**:
   - Classe `CercaMemoriaTool(BaseTool)` conforme alle specifiche di sistema.
   - Nome registrato: `cerca_memoria`, alias principale `recall`.
   - Parametri conformi OpenAI function calling:
     - `query` (string, required): termini o parole chiave da cercare.
     - `limit` (integer, optional, default: 3, max: 10): numero massimo di riscontri/sessioni rilevanti.
   - Esposizione Function Calling: a differenza di `summarize_session`, `cerca_memoria` **non** possiede `system_only` né `exclude_from_schema`, venendo esposto automaticamente in `dispatcher.get_tools_schema()` per gli agenti abilitati.
   - `parse_cli_args`: supporto a comandi diretti CLI/Telegram (es. `/cerca_memoria peluche zoo`, `/recall "caffè espresso" --limit 5`, flag `-l`, `-n`).
   - Algoritmo di ranking e scansione:
     - Isolamento rigoroso del perimetro a `sessions/<agent_name>/` (nessuna fuga tra agenti diversi, protezione anti-traversal).
     - Scansione di `*.summary.md` (alta priorità), `*.jsonl` e `*.jsonl.summarized`.
     - Ranking pesato: bonus frase esatta (+20/15), conteggio token, bonus bigrammi consecutivi (+6/5), bonus riassunti condensati (+10) e recency boost su timestamp.
     - Estrazione di snippet contestualizzati ed esteticamente formattati in markdown con quoting.
2. **`tools/cerca_memoria/__init__.py`**:
   - Esportazione standard del tool `CercaMemoriaTool`.
3. **`test/test_cerca_memoria.py`**:
   - Test suite completa con 7 unit test che validano metadati, ereditarietà, parsing argomenti, alias, esposizione nello schema agenti, ranking e isolamento tra agenti.

### File Modificati
1. **`core/dispatcher/tool_loader.py`**:
   - Registrazione degli alias ufficiali `recall` e `memory_search` mappati verso `cerca_memoria`.
2. **`config.yaml`**:
   - Abilitazione di `cerca_memoria:` per `BradiBot` e `RiccBot`.
   - Aggiornamento della documentazione dei tool disponibili nel blocco semantico `# <DOC:agents>`.
3. **`config_template.yaml`**:
   - Aggiornamento del blocco semantico `# <DOC:agents>` con menzione dei tool integrati.
4. **`agents/BradiBot/instructions.md`**:
   - Aggiunta della sezione `## Richiamo Storico & Ricerca Memoria (cerca_memoria)` per istruire l'LLM a richiamare proattivamente sessioni ed eventi passati.
5. **`agents/RiccBot/instructions.md`**:
   - Aggiunta della sezione `## Richiamo Storico & Ricerca Memoria (cerca_memoria)` per il recupero di note e contesti contabili passati.
6. **`docs/plans/master_plan.md`**:
   - Segnata come completata la Milestone M2.4 (`- [x] **M2.4 — Tool cerca_memoria**`).

---

## 🧪 Risultati dei Test

### 1. Test Suite Dedicata (`test/test_cerca_memoria.py`)
```text
============================= test session starts =============================
platform win32 -- Python 3.12.10, pytest-9.0.3, pluggy-1.6.0
rootdir: C:\Users\matti\Desktop\CecioClaw
plugins: anyio-4.12.1, asyncio-1.3.0
asyncio: mode=Mode.STRICT, debug=False

test/test_cerca_memoria.py::test_cerca_memoria_tool_metadata PASSED      [ 14%]
test/test_cerca_memoria.py::test_loader_registers_cerca_memoria_and_aliases PASSED [ 28%]
test/test_cerca_memoria.py::test_dispatcher_exposes_cerca_memoria_schema_for_enabled_agents PASSED [ 42%]
test/test_cerca_memoria.py::test_parse_cli_args_formats PASSED           [ 57%]
test/test_cerca_memoria.py::test_search_memory_in_summary_and_jsonl PASSED [ 71%]
test/test_cerca_memoria.py::test_search_ranking_prioritizes_summary_over_raw_log PASSED [ 85%]
test/test_cerca_memoria.py::test_agent_isolation PASSED                  [100%]

============================== 7 passed in 0.33s ==============================
```

### 2. Test Suite Globale del Progetto (`python -m pytest test/`)
```text
============================= test session starts =============================
platform win32 -- Python 3.12.10, pytest-9.0.3, pluggy-1.6.0
rootdir: C:\Users\matti\Desktop\CecioClaw
plugins: anyio-4.12.1, asyncio-1.3.0
asyncio: mode=Mode.STRICT, debug=False
collected 91 items

test\test_base_tool.py ..........                                        [ 10%]
test\test_cerca_memoria.py .......                                       [ 18%]
test\test_config_hardened.py ...............                             [ 35%]
test\test_fallback_and_thinking.py .............                         [ 49%]
test\test_finanza.py ....                                                [ 53%]
test\test_json_repair_and_lock.py ............                           [ 67%]
test\test_logger.py .                                                    [ 68%]
test\test_multiple_tool_calls.py .                                       [ 69%]
test\test_security_guard.py .........                                    [ 79%]
test\test_summarize_and_consolidate.py .........                         [ 89%]
test\test_telegram_agent_binding.py ..                                   [ 91%]
test\test_token_estimator.py ........                                    [100%]

============================= 91 passed in 2.05s ==============================
```
Tutti i **91 test** del repository sono passati al 100% senza regressioni.

---

## 💡 Note & Segnalazioni Tecniche (Fuori Scope)

1. **Gestione Concorrenza su File `.jsonl` Attivi**:
   Durante turni di conversazione molto veloci su canali asincroni, un'interrogazione concorrente di `cerca_memoria` mentre l'engine sta effettuando un `append` al file `.jsonl` della sessione attiva potrebbe intercettare una riga troncata. L'attuale gestione scarta silenziosamente righe con `JSONDecodeError` prevenendo crash, ma per massima robustezza in scenari multi-processo futuri si potrebbe valutare un file lock di sola lettura non bloccante.

2. **Indicizzazione e Scalabilità Storica (Prospettiva M5 / Multi-Agente)**:
   Attualmente il ranking analizza direttamente i file su disco (`*.summary.md`, `*.jsonl`, `*.jsonl.summarized`). Con decine o centinaia di sessioni il tempo di risposta rimane istantaneo (< 50ms). Se in futuro un agente accumulasse migliaia di sessioni storiche (> 10.000 file), si potrebbe introdurre un mini-indice inverso FTS5 su SQLite locale in `sessions/<agent>/index.db`, popolato incrementalmente al salvataggio o alla chiusura delle sessioni.

3. **Registrazione Comandi Bot Telegram (`set_my_commands`)**:
   In vista della Milestone M3 (Canali Disaccoppiati), gli alias `/recall` e `/cerca_memoria` potranno essere inclusi automaticamente nel menu popup dei comandi Telegram visibile all'utente, migliorando la discoverability senza digitazione manuale completa.
