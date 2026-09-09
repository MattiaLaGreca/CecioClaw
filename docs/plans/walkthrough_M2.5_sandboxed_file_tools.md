# Walkthrough: M2.5 — Tool Sandboxed per Operazioni su File (`read_file`, `write_file`, `list_directory`)

Implementazione completata con successo della **Milestone M2.5** sul branch `feature/M2.5-sandboxed-file-tools`.

La suite di strumenti dedicata (`read_file`, `write_file`, `list_directory`) consente agli agenti e all'utente di interagire direttamente e in modo sicuro con il filesystem all'interno del proprio perimetro autorizzato (`working_dir` e `shared_dirs`), proteggendo al 100% file contabili riservati, configurazioni, metadati e directory di sistema tramite i guardrail di `SecurityGuard` / `Paths.assert_safe`.

---

## 📦 File Creati e Modificati

### Nuovi File
1. **`tools/read_file/tool.py`**:
   - Classe `ReadFileTool(BaseTool)`.
   - Nome registrato: `read_file`.
   - Parametri conformi OpenAI:
     - `path` (string, obbligatorio): percorso del file all'interno della sandbox.
     - `offset` (integer, opzionale, default: 1): riga di partenza (1-based).
     - `limit` (integer, opzionale, default: 200, max: 1000): numero massimo di righe.
   - Paginazione con numerazione `L<N>: ...` e notifica automatica delle righe residue e offset successivo.
   - `parse_cli_args`: supporto a comandi diretti e flag (`--offset`, `-o`, `--limit`, `-l`, `-n`).
2. **`tools/read_file/__init__.py`**:
   - Esportazione del modulo e della classe `ReadFileTool`.
3. **`tools/write_file/tool.py`**:
   - Classe `WriteFileTool(BaseTool)`.
   - Nome registrato: `write_file`.
   - Parametri conformi OpenAI:
     - `path` (string, obbligatorio): percorso del file da scrivere o modificare.
     - `content` (string, obbligatorio): contenuto testuale.
     - `mode` (string, enum: `["overwrite", "append", "replace_lines"]`, default: `"overwrite"`).
     - `start_line` (integer, opzionale, default: 1): riga iniziale inclusiva per `replace_lines`.
     - `end_line` (integer, opzionale): riga finale inclusiva per `replace_lines`.
   - Creazione automatica di cartelle intermedie (`mkdir(parents=True, exist_ok=True)`).
   - `parse_cli_args`: supporto comandi con flag (`--append`, `--overwrite`, `--mode`, `--start-line`, `--end-line`).
4. **`tools/write_file/__init__.py`**:
   - Esportazione del modulo e della classe `WriteFileTool`.
5. **`tools/list_directory/tool.py`**:
   - Classe `ListDirectoryTool(BaseTool)`.
   - Nome registrato: `list_directory`, alias principale: `ls`.
   - Parametri conformi OpenAI:
     - `path` (string, opzionale, default: `"."`).
     - `recursive` (boolean, opzionale, default: False).
     - `max_depth` (integer, opzionale, default: 2, max: 5).
   - Formattazione estetica: distinzione icone (📁 directory, 📄 file), dimensioni leggibili (`KB`, `MB`), scansione ad albero ricorsiva con indentazione grafica (`├──`, `└──`).
   - Esclusione trasparente di elementi nascosti e di sistema (`.git`, `.env*`, `__pycache__`, `Contabilità`).
   - `parse_cli_args`: supporto a comandi e flag (`--recursive`, `-r`, `--max-depth`, `-d`).
6. **`tools/list_directory/__init__.py`**:
   - Esportazione del modulo e della classe `ListDirectoryTool`.
7. **`test/test_sandboxed_file_tools.py`**:
   - Test suite dedicata completa di 9 scenari per validare metadati, conformità `BaseTool`, esposizione negli schemi, parsing argomenti, funzionalità operative ed esecuzione di tutti i blocchi di sicurezza.

### File Modificati
1. **`core/dispatcher/tool_loader.py`**:
   - Registrazione degli alias ufficiali `"ls": "list_directory"` e `"dir": "list_directory"`.
2. **`config.yaml`**:
   - Abilitati `read_file`, `write_file` e `list_directory` per `BradiBot` e `RiccBot`.
   - Documentati i tool nel blocco commenti `# <DOC:agents>`.
3. **`config_template.yaml`**:
   - Documentati `read_file`, `write_file` e `list_directory` nel blocco commenti `# <DOC:agents>`.
4. **`agents/BradiBot/instructions.md`**:
   - Aggiunta della sezione operativa `## Operazioni su File (read_file, write_file, list_directory)`.
5. **`agents/RiccBot/instructions.md`**:
   - Aggiunta della sezione operativa `## Operazioni su File (read_file, write_file, list_directory)`.
6. **`docs/plans/master_plan.md`**:
   - Segnata come completata la Milestone M2.5 (`- [x] **M2.5 — Tool Sandboxed per Operazioni su File**`).

---

## 🧪 Risultati dei Test

### 1. Test Suite Dedicata (`test/test_sandboxed_file_tools.py`)
```text
============================= test session starts =============================
platform win32 -- Python 3.12.10, pytest-9.0.3, pluggy-1.6.0
rootdir: C:\Users\matti\Desktop\CecioClaw
plugins: anyio-4.12.1, asyncio-1.3.0
asyncio: mode=Mode.STRICT, debug=False

test/test_sandboxed_file_tools.py::test_file_tools_metadata_and_inheritance PASSED [ 11%]
test/test_sandboxed_file_tools.py::test_loader_registers_file_tools_and_aliases PASSED [ 22%]
test/test_sandboxed_file_tools.py::test_parse_cli_args_all_tools PASSED  [ 33%]
test/test_sandboxed_file_tools.py::test_read_file_execution PASSED       [ 44%]
test/test_sandboxed_file_tools.py::test_write_file_execution PASSED      [ 55%]
test/test_sandboxed_file_tools.py::test_list_directory_execution PASSED  [ 66%]
test/test_sandboxed_file_tools.py::test_security_blocks_contabilita PASSED [ 77%]
test/test_sandboxed_file_tools.py::test_security_blocks_system_secrets_and_traversal PASSED [ 88%]
test/test_sandboxed_file_tools.py::test_security_blocks_cross_agent_isolation PASSED [100%]

============================== 9 passed in 0.66s ==============================
```

### 2. Test Suite Globale del Progetto (`python -m pytest test/`)
```text
============================= test session starts =============================
platform win32 -- Python 3.12.10, pytest-9.0.3, pluggy-1.6.0
rootdir: C:\Users\matti\Desktop\CecioClaw
plugins: anyio-4.12.1, asyncio-1.3.0
asyncio: mode=Mode.STRICT, debug=False
collected 100 items

test\test_base_tool.py ..........                                        [ 10%]
test\test_cerca_memoria.py .......                                       [ 17%]
test\test_config_hardened.py ...............                             [ 32%]
test\test_fallback_and_thinking.py .............                         [ 45%]
test\test_finanza.py ....                                                [ 49%]
test\test_json_repair_and_lock.py ............                           [ 61%]
test\test_logger.py .                                                    [ 62%]
test\test_multiple_tool_calls.py .                                       [ 63%]
test\test_sandboxed_file_tools.py .........                              [ 72%]
test\test_security_guard.py .........                                    [ 81%]
test\test_summarize_and_consolidate.py .........                         [ 90%]
test\test_telegram_agent_binding.py ..                                   [ 92%]
test\test_token_estimator.py ........                                    [100%]

============================= 100 passed in 2.59s =============================
```
Tutti i **100 test** del repository sono passati al 100% senza alcuna regressione.

---

## 💡 Note & Segnalazioni Tecniche (Fuori Scope)

1. **Centralizzazione della Risoluzione del Percorso Agente (`Paths.resolve_agent_path`)**:
   In `read_file`, `write_file` e `list_directory` abbiamo implementato `_resolve_safe_path` che distingue rigorosamente tra percorsi top-level del workspace (es. `main_workspace/`, `agents/`, `core/`, `docs/`) e percorsi locali relativi alla cartella di lavoro dell'agente (`working_dir`). Se un percorso top-level viola la sandbox o tocca pattern riservati (es. `main_workspace/Contabilità`), viene intercettato immediatamente evitando fallback ambigui. In vista della Milestone M5 (Consolidamento), questa funzione di risoluzione e validazione può essere promossa a metodo ufficiale e centralizzato `Paths.resolve_agent_path(path, agent_name)` in `core/common/path_resolver.py`.

2. **Scrittura Atomica e Concorrenza su File Condivisi (`shared_dirs`)**:
   Attualmente `write_file` effettua la scrittura diretta con `target_path.write_text(...)`. Quando nella Milestone M4 più agenti concorrenti opereranno contemporaneamente su file o cartelle condivise (`shared_dirs`), potrebbe essere opportuno introdurre una scrittura atomica su file temporaneo con rename (`atomic_write`) o un lock cooperativo per prevenire corruzioni da scritture parziali simultanee.

3. **Streaming ed Efficienza di Memoria per File di Grandi Dimensioni**:
   `read_file` applica una paginazione controllata con limite massimo di 1000 righe. Tuttavia, per file di dimensioni molto elevate (> 50 MB) o contenenti righe senza a capo (es. JSON minificati), il parsing completo in memoria con `splitlines()` potrebbe consumare risorse. Nelle milestone future di scaling si potrà valutare l'uso di uno stream iterativo a buffer (`io.TextIOWrapper` con `itertools.islice`).
