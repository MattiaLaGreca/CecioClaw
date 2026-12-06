# Roadmap & Backlog Futuro — CecioClaw

> Raccolta sintetica delle evoluzioni non ancora implementate, estratta dal precedente `master_plan.md` prima della pulizia dei documenti storici.

---

## 1. Ricerca e Memoria Cognitiva (ex M8)
- **`cerca_memoria` 2.0 (SQLite FTS5)**: sostituire la scansione lineare dei `.jsonl` con indice locale SQLite FTS5 + ranking BM25 aggiornato al rollover delle sessioni.
- **Consolidamento cognitivo**: distillazione asincrona di `memory.md` guidata da agente per rimuovere contraddizioni e ridondanze.

---

## 2. Flotta Agenti & Delega Asincrona (ex M9)
- **Profili verticali dedicati**: ulteriori agenti specializzati con toolset verticali.
- **Delega asincrona & abort propagation**: propagazione automatica di `/ferma` verso i subagenti attivi e workspace effimeri temporanei (`_tmp/worker_<uuid>/`) con auto-cleanup.

---

## 3. Efficienza KV-Cache Avanzata (ex M10)
- **Notifiche append-only in chat**: evitare qualsiasi invalidazione del system prompt al cambio giorno o aggiornamento di `blackboard.md`, iniettando eventi append-only in conversazione.
- **Skill-tuning tool**: affinamento mirato degli schemi JSON Function Calling per i tool ad alto utilizzo.

---

## 4. Utility di Sistema (Backlog)
- **`/diagnostica`**: comando rapido con stato provider, saturazione token e prossimi job scheduler.
- **Micro-webhook locale**: endpoint HTTP opzionale per trigger da cron esterni o automazioni locali.
- **`/backup`**: snapshot compresso di sessioni, memorie e workspace con retention configurabile.
