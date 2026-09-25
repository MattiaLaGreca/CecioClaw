# Walkthrough: Milestone 5.6 — Stabilization, Kernel Hardening Hotfix & Tool Standardization

## Obiettivo della Milestone
Chiudere in modo definitivo le criticità emerse nel secondo audit tecnico post-M5.5:
1. Eliminare il semaphore leak in `inference_lock` durante cancellazioni asincrone su LM Studio.
2. Blindare le scritture su file di `write_file` con `atomic_write_text`.
3. Unificare a livello globale le direttive `working_dir` e `working_directory`.
4. Standardizzare tutti i 12 tool nativi sull'adozione della dataclass `ToolResult`, eliminando falsi positivi e negativi nell'euristica a stringhe di `executor.py`.
5. Bonificare i punti residui di I/O sincrono (scansione memorie, log debug API).
6. Aggiungere il logging con stack trace per le eccezioni non gestite nei task in background di `TaskTracker`.
7. Integrare metodi asincroni thread-safe e per-agent lock in `MemoryManager`.

---

## 1. Modifiche Chiave Implementate

### A. Correzione Semaphore Leak in `inference_lock`
- **File:** [`core/engine/llm_client.py`](file:///c:/Users/matti/Desktop/CecioClaw/core/engine/llm_client.py)
- **Cosa è cambiato:** Nel ramo `if is_background:`, è stato introdotto il flag di possesso `has_lock = False`. In caso di `CancelledError` durante `await asyncio.sleep(0.05)`, il blocco `finally:` rilascia il semaforo **solo** se `has_lock` è `True`. In questo modo il contatore interno del semaforo non può mai superare 1, preservando la mutua esclusione dell'inferenza locale su LM Studio.
- Delegato il file logging sincrono di `api_debug` a `asyncio.to_thread`.

### B. Scritture Atomiche in `tools/write_file`
- **File:** [`tools/write_file/tool.py`](file:///c:/Users/matti/Desktop/CecioClaw/tools/write_file/tool.py)
- **Cosa è cambiato:** Tutte le chiamate sincrone `target_path.write_text(...)` sono state sostituite con `await atomic_write_text(...)` da [`core.common.async_io`](file:///c:/Users/matti/Desktop/CecioClaw/core/common/async_io.py) (file temporaneo `.tmp` + rename atomico `os.replace`). Questo azzera il rischio di file troncati o corrotti in caso di stop o crash improvviso.

### C. Unificazione `working_dir` / `working_directory`
- **File:**
  - [`core/engine/context_builder.py`](file:///c:/Users/matti/Desktop/CecioClaw/core/engine/context_builder.py)
  - [`core/memory/memory_manager.py`](file:///c:/Users/matti/Desktop/CecioClaw/core/memory/memory_manager.py)
  - [`core/common/path_resolver.py`](file:///c:/Users/matti/Desktop/CecioClaw/core/common/path_resolver.py)
  - [`core/engine/engine_manager.py`](file:///c:/Users/matti/Desktop/CecioClaw/core/engine/engine_manager.py)
- **Cosa è cambiato:** Tutti i componenti supportano ora in modo simmetrico sia `working_dir` (come documentato in `config_template.yaml`) sia `working_directory`.

### D. Adozione di `ToolResult` su tutti i Tool Nativi
- **File:** Tutti i tool in [`tools/`](file:///c:/Users/matti/Desktop/CecioClaw/tools/) e [`core/dispatcher/base_tool.py`](file:///c:/Users/matti/Desktop/CecioClaw/core/dispatcher/base_tool.py)
- **Cosa è cambiato:**
  - `read_file`, `write_file`, `list_directory`, `cerca_memoria`, `summarize_session`, `web_search`, `fetch_web_page`, `timer`, `routine`, `delega`, `finanza`, `heartbeat` restituiscono ora istanze tipizzate di `ToolResult(success=True/False, output=..., error=...)`.
  - `ToolResult` implementa `__contains__`, `__eq__` e delega a `self.output` per trasparenza verso codici e test preesistenti.
  - In `executor.py`, eliminati i falsi negativi nell'euristica (es. "nessun errore", "zero errori", "no error" non vengono più classificati erroneamente come fallimenti).
  - In `tools/finanza/tool.py`, catturate le eccezioni con ritorno di `ToolResult(success=False, ...)` pulito senza traceback spuri nei log.
  - In `tools/cerca_memoria/tool.py`, la scansione dei file di sessione `.jsonl` è delegata a thread worker (`asyncio.to_thread`).

### E. TaskTracker Logging & Hardening Telegram
- **File:** [`core/common/task_tracker.py`](file:///c:/Users/matti/Desktop/CecioClaw/core/common/task_tracker.py), [`core/channels/telegram_channel.py`](file:///c:/Users/matti/Desktop/CecioClaw/core/channels/telegram_channel.py)
- **Cosa è cambiato:**
  - La callback `_on_done` di `TaskTracker` intercetta e logga a livello `ERROR` le eccezioni non gestite nei background task.
  - Eliminato il set duplicato `self._background_tasks` in TelegramChannel, centralizzando tutto in `TaskTracker`.
  - Gestione del file `restart_notify.json` con I/O atomico asincrono.

### F. Lock Asincroni in `MemoryManager`
- **File:** [`core/memory/memory_manager.py`](file:///c:/Users/matti/Desktop/CecioClaw/core/memory/memory_manager.py)
- **Cosa è cambiato:** Introdotti i metodi asincroni `append_to_memory_async`, `append_session_summary_async` e `consolidate_memory_async` protetti dal context manager `async with self.get_agent_lock(agent_name):` per prevenire race conditions su scritture concorrenti.

---

## 2. Risultati della Verifica

La nuova suite dedicata [`test/test_stabilization_m5_6.py`](file:///c:/Users/matti/Desktop/CecioClaw/test/test_stabilization_m5_6.py) valida:
1. `test_inference_lock_cancellation_preserves_semaphore_value`: cancellazione task durante attesa turno utente e mantenimento del semaforo a 1.
2. `test_write_file_uses_atomic_write_and_returns_tool_result`: scrittura atomica e tipo di ritorno.
3. `test_working_dir_and_working_directory_symmetry`: equivalenza tra direttive in context builder, memory manager e path resolver.
4. `test_tool_result_adoption_native_tools`: adozione di ToolResult nei tool principali.
5. `test_executor_no_false_negatives_on_benign_error_phrasing`: assenza di falsi negativi su frasi come "nessun errore rilevato".
6. `test_task_tracker_logs_unhandled_exception`: cattura e logging errori in background.
7. `test_memory_manager_async_lock`: sincronizzazione asincrona su `memory.md`.

### Esito Esecuzione Completa
```
============================= 269 passed in 5.46s =============================
```
100% test superati senza alcuna regressione.
