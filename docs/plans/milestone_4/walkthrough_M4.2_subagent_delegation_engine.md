# Walkthrough — Milestone M4.2: Subagent Delegation Engine (`delega`) & Lavagna Condivisa

## 🎯 Obiettivo Raggiunto

Implementazione completa e verificata del motore di delega multi-agente nativo attraverso il tool `delega` (alias `delega_task`).
Il sistema consente a `BradiBot` (orchestratore principale) di demandare l'esecuzione di compiti operativi pesanti, complessi o di ricerca a subagenti specialisti (`TalpaBot`, `RiccBot`) o a worker effimeri (`general_worker` / `generico`) in contesti totalmente isolati.
Il passaggio del contesto avviene senza spreco di token tramite percorsi file (`file_contesto: list[str]`), con iniezione automatica delle direttive operative (`subagent_directive.md`) e coordinamento trasversale asincrono tramite la bacheca comune (`blackboard.md`).

---

## 🛠️ Modifiche e Componenti Implementati

### 1. Modulo Motore Subagenti (`core/subagents/`)
- **`core/subagents/runner.py`**:
  - `SubagentConfigStore(ConfigStore)`: derivazione thread-safe e isolata che esegue un deep-copy del dizionario grezzo di configurazione, consentendo l'iniezione dinamica di override specifici per il subagente senza mai inquinare o mutare lo store globale dell'orchestratore.
  - `SubagentRunner`:
    - **Risoluzione target agent**: mapping intelligente sia per specialisti persistenti (`TalpaBot`, `RiccBot`) con risoluzione case-insensitive, sia per worker effimeri (`general_worker`, `generico`, `generic_worker`).
    - **Configurazione worker generico**: configurazione leggera "usa-e-getta" dotata dei soli tool base sicuri (`read_file`, `write_file`, `list_directory`), con sandbox su `main_workspace` e distruzione pulita al termine.
    - **Iniezione contesto & direttive (`build_subagent_prompt`)**: assemblaggio strutturato del prompt con le direttive esecutive in sola lettura da `main_workspace/_context/optional/subagent_directive.md` e il contenuto effettivo dei file passati in `file_contesto: list[str]` (con protezione da troncamento a 50k caratteri).
    - **Istanziazione isolata di `CecioEngine`**: creazione di un engine dedicato con `client_id` univoco (`sub_<agente>_<uuid>`), che mantiene silenziosi i log CLI standard e cattura esclusivamente la sintesi testuale finale (tramite `reply_callback` o fallback su context window).
    - **Guardrail anti-ricorsione (`max_depth = 1`)**: rimozione preventiva del tool `delega` dalla configurazione e dai tool consentiti del subagente; blocco immediato con esito `**Esito:** Fallito (Recursion Denied)` in caso di tentativi di delega nidificata a `depth >= 1`.
    - **Gestione timeout & isolamento errori**: esecuzione protetta da `asyncio.wait_for` (default 180s); in caso di timeout, invio del segnale `abort_current_turn()` e ritorno strutturato di fallimento; isolamento totale delle eccezioni interne.
    - **Pulizia risorse**: chiusura ordinata della sessione HTTP tramite `await sub_engine.close()` nel blocco `finally`.
- **`core/subagents/__init__.py`**: export di `SubagentRunner` e `SubagentConfigStore`.

### 2. Tool Nativo `delega` (`tools/delega/`)
- **`tools/delega/tool.py`**:
  - Classe `DelegaTool(BaseTool)`:
    - `name = "delega"`, `alias = "delega_task"`.
    - Schema OpenAI function calling conforme: parametri obbligatori `agente` e `compito`, parametri opzionali `file_contesto` (`array` di stringhe) e `dettagli` (`string`).
    - Parsing avanzato CLI (`parse_cli_args`) per supportare chiamate via terminale (es. `/delega TalpaBot "Analisi di mercato" --context notes.md -d "Tabella comparativa"`).
    - Esecuzione asincrona con delegazione a `SubagentRunner` impostando `depth = 1` e `parent_agent`.
- **`tools/delega/__init__.py`**: export di `DelegaTool`.

### 3. Dispatcher & Sandbox Path Resolver
- **`core/dispatcher/dispatcher.py`**:
  - Aggiornato `get_tools_schema(self, agent_name: str, depth: int = 0)` per filtrare ed escludere i tool `delega` e `delega_task` se `depth >= 1` o per agenti con prefisso `sub_`.
- **`core/common/path_resolver.py`**:
  - Aggiornato `_get_agent_allowed_dirs(agent_name: str)` per risolvere prefissi subagente (es. `sub_TalpaBot_*` risolve la sandbox di `TalpaBot`) e per associare automaticamente `(ROOT / "main_workspace")` ai worker generici (`general_worker`, `generico`).
- **`tools/write_file/tool.py`**:
  - Aggiunto controllo preventivo di sicurezza a livello 0 in `_resolve_safe_path`: tentativi di scrittura o sovrascrittura di `subagent_directive.md` da parte di subagenti (`sub_*`) o worker generici vengono bloccati con `SecurityAccessDeniedError` e messaggio esplicito di sola lettura.

### 4. Lavagna Condivisa & Aggiornamento Configurazioni / Prompt
- **`main_workspace/_context/minimal/blackboard.md`**:
  - Verificata la bacheca condivisa per obiettivi utente, priorità a lungo termine, progetti aperti e fatti trasversali (caricata automaticamente nel prompt minimale da `ContextBuilder`).
- **`config.yaml` & `config_template.yaml`**:
  - Aggiunto `delega:` sotto `agents.BradiBot.tools` in `config.yaml`.
  - Aggiornata la documentazione dei tool disponibili (`<DOC:agents>`) in entrambi i file includendo `delega (delega_task)`.
- **`agents/BradiBot/instructions.md`**:
  - Aggiunta la sezione operativa dettagliata sulla delega multi-agente (`TalpaBot` per ricerche approfondite/web report, `RiccBot` per finanza e calcoli, `general_worker` per task circoscritti, allegando `file_contesto`) e sulle buone pratiche di consultazione e aggiornamento incrementale di `blackboard.md`.

---

## 🧪 Validazione & Risultati dei Test

Creata la suite dedicata **`test/test_delega_tool.py`** con 10 test mirati:
1. `test_delega_tool_registration_and_schema`: verifica caricamento dinamico di `delega`, alias `delega_task`, schema OpenAI e inclusione nei tool di `BradiBot`.
2. `test_delega_parse_cli_args`: verifica parsing da dict e da stringa con opzioni `--context` e `--details`.
3. `test_subagent_runner_specialist_talpa`: verifica esecuzione isolata con mock engine, client_id `sub_TalpaBot_*`, esclusione di `delega` dagli strumenti del subagente e ritorno della sintesi esecutiva.
4. `test_subagent_runner_general_worker`: verifica risoluzione di `generico` -> `general_worker`, allocazione configurazione effimera con soli 3 tool base (`read_file`, `write_file`, `list_directory`) e chiusura dell'engine.
5. `test_build_subagent_prompt_injection`: verifica inclusione delle direttive e iniezione del contenuto effettivo di file di contesto su disco nel prompt del subagente.
6. `test_anti_recursion_guard_in_schema_and_runner`: verifica che a `depth >= 1` o con prefisso `sub_` `delega` non sia visibile nello schema e che `SubagentRunner.run()` rifiuti esplicitamente la ricorsione.
7. `test_subagent_timeout_handling`: verifica gestione timeout con invocazione di `sub_engine.abort_current_turn()` e ritorno del messaggio strutturato di fallimento per timeout.
8. `test_subagent_error_isolation`: verifica cattura pulita delle eccezioni dell'engine e restituzione di esito strutturato senza crash dell'orchestratore.
9. `test_subagent_cannot_overwrite_subagent_directive`: verifica che tentativi di scrittura su `subagent_directive.md` da parte di subagenti o `general_worker` vengano bloccati.
10. `test_delega_tool_execute_flow`: verifica end-to-end della chiamata `DelegaTool.execute()` verso `SubagentRunner`.

### Esito Esecuzione Pytest
```
============================= test session starts =============================
platform win32 -- Python 3.12.10, pytest-9.0.3, pluggy-1.6.0
rootdir: C:\Users\matti\Desktop\CecioClaw
collected 198 items

test\test_async_abort.py ............                                    [  6%]
test\test_base_tool.py ..........                                        [ 11%]
test\test_cerca_memoria.py .......                                       [ 14%]
test\test_channels.py .....................                              [ 25%]
test\test_config_hardened.py ...............                             [ 32%]
test\test_delega_tool.py ..........                                      [ 37%]
test\test_fallback_and_thinking.py .............                         [ 44%]
test\test_finanza.py ....                                                [ 46%]
test\test_json_repair_and_lock.py ............                           [ 52%]
test\test_logger.py .                                                    [ 53%]
test\test_multiple_tool_calls.py .                                       [ 53%]
test\test_sandboxed_file_tools.py .........                              [ 58%]
test\test_security_guard.py .........                                    [ 62%]
test\test_speed_metrics.py ...........                                   [ 68%]
test\test_summarize_and_consolidate.py .........                         [ 72%]
test\test_talpa_agent.py .....                                           [ 75%]
test\test_telegram_agent_binding.py ..                                   [ 76%]
test\test_telegram_interactive_buttons.py ............                   [ 82%]
test\test_token_estimator.py ........                                    [ 86%]
test\test_web_search_enhanced.py ...........................             [100%]

============================= 198 passed in 3.89s =============================
```
- **198 test passati al 100% (188 preesistenti + 10 nuovi).**
- **Zero regressioni rilevate.**
- **Validazione configurazione YAML conforme.**

---

## 💡 Note & Segnalazioni Tecniche (Fuori Scope)

1. **Persistenza Sessioni dei Subagenti (`sessions/`)**:
   - I subagenti generano file di sessione in `sessions/<target_agent>/<timestamp>_sub_<target_agent>_<uuid>.jsonl`. Tali file rimangono sul disco come traccia analitica del lavoro svolto. Sebbene utili per audit e debugging, nelle sessioni ad alta frequenza potrebbero accumularsi molti file JSONL effimeri. Si suggerisce di valutare in futuro una policy di cleanup o un flag opzionale `retain_subagent_sessions: false`.
2. **Streaming a Video del Progresso Subagente su Canali Interattivi**:
   - Al momento `SubagentRunner` cattura la risposta finale in silenzio (evitando di intasare la console o la chat Telegram con decine di tool call intermedi). In una milestone successiva (es. M4.3 o M5.x) si potrebbe valutare un feedback visuale sintetico o un messaggio di status Telegram di tipo `typing` o "🦡 TalpaBot al lavoro..." per task a lunga durata (> 30s).
3. **Controllo Dinamico della Dimensione Totale di `file_contesto`**:
   - `SubagentRunner.build_subagent_prompt` applica una soglia di sicurezza di 50.000 caratteri per singolo file allegato. Nel caso in cui un orchestratore allegasse contemporaneamente decine di file di grandi dimensioni, la dimensione aggregata potrebbe avvicinarsi alla soglia di saturazione del modello del subagente. Si suggerisce in futuro un controllo token cumulativo tramite `TokenEstimator` prima dell'avvio del turn.
