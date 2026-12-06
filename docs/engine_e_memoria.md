# Engine ReAct, Contesto e Memoria

> Specifica del loop di esecuzione AI, gestione della KV-cache, compattazione a 2 fasi e persistenza sessioni/memoria.

---

## 1. Ciclo Esecutivo (`CecioEngine` + `EngineExecutor`)
- `CecioEngine` (`core/engine/engine_manager.py`) coordina configurazione agente, stato della `context_window`, `SessionWriter`, `ContextBuilder`, `LLMClient` ed `EngineExecutor`.
- `EngineExecutor` (`core/engine/executor.py`) esegue il loop ReAct basato su OpenAI Function Calling (`max_iterations`, default `25`):
  - **Isolamento del reasoning**: `extract_thinking()` (`core/engine/llm_client.py`) separa `clean_content` e `reasoning_content` (`<think>` / `<thought>`). In chat l'output visibile è controllato dalle opzioni di visibilità, mentre il reasoning resta tracciato nel `.jsonl`.
  - **Soppressione zero-token (`<no_output>`)**: la direttiva viene cercata solo nel testo visibile finale (fuori da `<think>`); se presente al termine di una catena tool esaustiva, la risposta utente viene soppressa senza messaggi ridondanti.
  - **Abort asincrono (`/ferma`)**: interrompe il task corrente tramite `asyncio.CancelledError`.
  - **Concorrenza per singolo agente**: `CecioEngine.process_input()` serializza i turni tramite `AgentConcurrencyQueue` solo per lo stesso agente persistente cross-canale; agenti distinti e subagenti isolati (`use_agent_queue=False`) eseguono in parallelo senza lock globale GPU in `LLMClient`.
  - **Reasoning runtime (`/ragionamento`)**: attiva/disattiva `show_thinking` in RAM senza riavvii.
  - **Catena strumenti runtime (`/strumenti`)**: attiva/disattiva `show_tools` in RAM (default `off`) per mostrare in output la sequenza compatta dei soli nomi dei tool eseguiti nel turno (`🔧 tool_a → tool_b`), senza argomenti né output.

---

## 2. System Prompt Congelato (`ContextBuilder`)
- `ContextBuilder` (`core/engine/context_builder.py`) legge i file identitari dell'agente (`identity.md`, `instructions.md`, `memory.md`, eventuale contesto opzionale e perimetro filesystem) con cache in memoria basata su `st_mtime` (senza riferimenti hardcodati a nomi di tool).
- **Frozen System Prompt**: una volta costruito per la `session_id` attiva, il system prompt resta immutabile per massimizzare il riuso della KV-cache nei modelli locali (TTFT minimo).

---

## 3. Compattazione Automatica a 2 Livelli
Al termine del turno (`post_turn_compaction` in `core/engine/engine_manager.py`, o manualmente con `/compatta` per la Fase 1 e `/riassumi` per la Fase 2), se i token superano `trigger_ratio` (default `0.85` di `max_context_tokens`):
1. **Fase 1 — Trim meccanico in RAM (costo 0 LLM)**:
   - Sui soli turni passati (lasciando intatto il turno attivo), rimuove i blocchi `<think>` (`cut_thinking: true`) e tronca i vecchi output tool a `max_tool_output_chars` (default `100`).
   - Ricalcola i token in modo proporzionale: se rientra sotto `target_ratio` (default `0.60`), la sessione prosegue in RAM senza chiamate LLM.
2. **Fase 2 — Riassunto su Hot KV-Cache & Rollover (`SessionSummarizer`)**:
   - Se dopo la Fase 1 resta sopra `target_ratio`, `SessionSummarizer` (`core/memory/session_summarizer.py`) sfrutta il contesto già caldo in VRAM per generare il riassunto, archivia la sessione in `sessions/<agent>/` e avvia una nuova sessione attiva con il sommario.

*(In pre-turno esiste inoltre `_check_context_saturation()` con soglie di guardia `0.75` / `0.90`.)*

---

## 4. Persistenza Sessioni e Memoria (`SessionWriter` & `MemoryManager`)
- **Sessioni (`sessions/<agent>/<session_id>.jsonl`)**: salvataggio append-only con metadati iniziali, turni utente/assistente, `tool_calls` completi e `reasoning`.
- **Memoria a lungo termine (`MemoryManager` in `core/memory/memory_manager.py`)**: gestisce `memory.md` dell'agente con lock per-agente (`asyncio.Lock`), rolling buffer dei riassunti recenti (`memory.rolling_buffer_size`, default `3`), ricerca BM25 (`core/memory/memory_search.py` usata dal system tool `cerca_memoria`), riassunto sessioni (`SessionSummarizer` / `/riassumi`) e promozione semantica (`/consolida`).
- **Agenti effimeri (`ephemeral: true`)**: saltano `memory.md` e la summarization automatica (usati ad es. da `general_worker`).

---

## 5. Diagramma del Loop e Compaction

```mermaid
flowchart TD
    U["Input Utente"] --> PRE["_check_context_saturation()"]
    PRE --> CTX["ContextBuilder (Frozen System Prompt)"]
    CTX --> REACT["EngineExecutor: Loop ReAct"]
    REACT -->|"tool_calls"| TOOL["ToolDispatcher -> Risultato"]
    TOOL --> REACT
    REACT -->|"risposta finale"| FILT{"Contiene <no_output> visibile?"}
    FILT -->|"Sì"| SUPP["Sopprimi output utente (log DebugChannel)"]
    FILT -->|"No"| SEND["Invia risposta pulita + salva SessionWriter (.jsonl)"]
    SUPP & SEND --> COMP{"post_turn_compaction\ntokens > trigger_ratio (0.85)?"}
    COMP -->|"No"| DONE["Fine Turno"]
    COMP -->|"Sì — Fase 1"| TRIM["Trim RAM: taglia <think> e crop tool (100 char)"]
    TRIM -->|"<= target_ratio (0.60)"| DONE
    TRIM -->|"> target_ratio (0.60) — Fase 2"| ROLL["Riassunto Hot KV-Cache + Rollover sessione"]
```

---

## 6. Riferimenti nel Codice
- Orchestratore Engine: `core/engine/engine_manager.py` (`CecioEngine`)
- Loop ReAct: `core/engine/executor.py` (`EngineExecutor`)
- Prompt & Cache: `core/engine/context_builder.py` (`ContextBuilder`)
- Client LLM & Thinking: `core/engine/llm_client.py` (`LLMClient`, `extract_thinking()`)
- Persistenza & Stima/Telemetria: `core/engine/session_writer.py`, `core/engine/token_estimator.py`, `core/engine/telemetry.py`, `core/engine/context_inspector.py`
- Memoria: `core/memory/memory_manager.py` (`MemoryManager`)
