# Delega e Reflex Layer

> Specifica dei subagenti isolati e del classificatore rapido System 1 basato su Laya.

---

## 1. Delega tra Agenti

Il tool `delega` (`core/system_tools/delega/`) crea un `SubagentRunner` (`core/subagents/runner.py`) per affidare un compito a:

- Un agente specialistico configurato in `agents.<nome>`.
- `general_worker`, il worker generico effimero usato per task isolati.

Il runner esegue il sottocompito in una nuova istanza di `CecioEngine` con:

- Un `client_id` univoco (`sub_<agente>_<uuid>`).
- Un `SubagentConfigStore` isolato ottenuto da una copia della configurazione globale.
- Un `ToolDispatcher` isolato che conserva i tool disponibili, ma rimuove `delega` per prevenire deleghe ricorsive.
- Un timeout proveniente da `subagents.default_timeout` o dallo specifico parametro di chiamata.

### Guardrail

- **Anti-recursion**: `SubagentRunner.depth` non puo raggiungere `subagents.max_depth`.
- **Anti-self-delegation**: un agente non puo delegare a se stesso.
- **Pin dello slot inferenza**: il subagente usa `subagents.delegation_slot_id` per proteggere la KV-cache dell'orchestratore.
- **Concorrenza isolata**: i subagenti eseguono con `use_agent_queue=False` e non si accodano dietro la coda `AgentConcurrencyQueue` dell'agente persistente (le chiamate API locali non hanno più un lock globale condiviso in `LLMClient`).
- **Contesto a portata limitata**: `file_contesto` viene risolto e registrato in `SecurityService`; i file restano consultabili on-demand tramite `leggi_file`, senza incorporare il contenuto nel prompt.
- **Cleanup**: alla conclusione vengono rimossi i permessi scoped e chiusa l'istanza engine del subagente.

```mermaid
flowchart TD
    ORCH["Agente orchestratore"] --> TOOL["Tool delega"]
    TOOL --> RUN["SubagentRunner.run()"]
    RUN --> GUARD{"Depth / self-delega / timeout?"}
    GUARD -->|"Non valido"| FAIL["Esito strutturato di fallimento"]
    GUARD -->|"Valido"| STORE["SubagentConfigStore isolato"]
    STORE --> ENG["CecioEngine subagente"]
    ENG --> RESULT["Ultima risposta / sintesi"]
    RESULT --> ORCH
```

### Output

Il runner cattura gli ultimi messaggi di risposta del subagente e restituisce all'orchestratore la sintesi finale. In caso di assenza di testo usa l'ultimo messaggio assistente nel context window. Timeout ed eccezioni restituiscono messaggi strutturati con esito, sintesi, dettagli e file modificati.

---

## 2. Reflex Layer (System 1)

`core/engine/reflex_layer.py` contiene il `ReflexLayer`, un classificatore non-autoregressivo basato su Laya. Il componente puo suggerire rapidamente tool candidati e stimare parametri discreti prima o in parallelo all'inferenza principale.

La configurazione `reflex` controlla:

- `enabled`: attivazione del layer.
- `model`: modello HuggingFace di Laya.
- `subfolder`: checkpoint multilingue.
- `threshold`: soglia minima della stima.
- `top_k`: numero massimo di tool suggeriti, compreso tra 1 e 5.

Il layer espone due operazioni principali:

- `suggest_tools(...)`: costruisce lo stato semantico, valuta i tool disponibili e restituisce una lista ordinata per confidenza con eventuali parametri stimati.
- `check_post_tool_relevance(...)`: distingue una risposta post-tool utile da una conferma ovvia o superflua.

Il modello viene caricato una sola volta tramite il singleton `ReflexLayer.get_instance()` e puo essere pre-riscaldato durante l'avvio. Le operazioni sono eseguite in un worker thread con `asyncio.to_thread()` per non bloccare l'event loop.

---

## 3. Integrazione e Limiti

Il Reflex Layer mantiene separato il ragionamento autoregressivo dell'LLM principale:

- Non sostituisce il loop ReAct.
- Non esegue direttamente tool o modifica file.
- Produce suggerimenti orientativi; la decisione effettiva resta nel loop `EngineExecutor`.
- Con `enabled=false` o modello non disponibile, fallback senza suggerimenti.
- I suggerimenti passati vengono rimossi dal context window per evitare di contaminarlo tra turni.

```mermaid
flowchart LR
    INPUT["Messaggio utente"] --> STATE["Stato semantico senza alterare system prompt"]
    STATE --> LAYA["Laya ReflexLayer"]
    LAYA --> RANK["Top-K tool + parametri"]
    RANK --> REACT["EngineExecutor / loop ReAct"]
    REACT --> RESULT["Tool + risposta finale"]
```

---

## 4. Riferimenti nel Codice

- Delega: `core/system_tools/delega/`
- Runner: `core/subagents/runner.py`
- Configurazione subagenti: `subagents.*` in `config.yaml`
- Reflex: `core/engine/reflex_layer.py`
- Demo standalone: `core/engine/demo/demo_laya.py`
- Configurazione Reflex: `reflex.*` in `config.yaml`
