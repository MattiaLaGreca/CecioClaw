# Walkthrough — Milestone M3.3: Telemetria Locale & Speed Metrics

**Branch:** `feature/M3.3-speed-metrics`  
**Data:** 10 Settembre 2026  
**Autore:** Coding Agent & System Architect CecioClaw  

---

## 🎯 Obiettivo Raggiunto

Implementazione della telemetria prestazionale in tempo reale per le inferenze con modelli locali (LM Studio / backend OpenAI-compatibili):
1. **Misurazione ad Alta Precisione**:
   - **TTFT (Time To First Token)**: calcolo della latenza di prefill tra l'invio HTTP e il primo chunk emesso (supporta sia content che reasoning_content per modelli tipo DeepSeek R1).
   - **Throughput di Generazione (`tok/s`)**: calcolato come `completion_tokens / (total_duration - ttft)`.
   - **Token Accounting**: estrazione esatta del blocco `usage` SSE di LM Studio / OpenAI (`stream_options: {"include_usage": true}`) con fallback automatico e trasparente su `TokenEstimator`.
2. **Dataclass `GenerationMetrics` (`core/engine/telemetry.py`)**:
   - Struttura tipizzata con protezioni da `ZeroDivisionError` ed edge-case.
   - Metodi di formattazione: `format_cli()` (riga discreta in stile ANSI dim/grigio con simbolo ⚡) e `format_telegram()`.
3. **Integrazione Non-Invasiva nel Runtime e nei Canali**:
   - Stampa automatica a fine streaming per la CLI (se `global.telemetry.show_in_cli: true`).
   - Memorizzazione in `engine.last_generation_metrics` ed esposizione dettagliata nel comando `/status`.
   - Parametri di configurazione dedicati in `config_template.yaml`.
4. **Validazione della Test Suite**:
   - 11 nuovi test unitari e di integrazione in `test/test_speed_metrics.py`.
   - 171 test totali eseguiti e superati con successo (`171 passed`).

---

## 🛠️ Modifiche per Componente

### 1. Modulo Telemetria (`core/engine/telemetry.py`)
- Dataclass `GenerationMetrics`:
  - Proprietà: `ttft_seconds`, `total_duration_seconds`, `generation_duration_seconds`, `prompt_tokens`, `completion_tokens`, `total_tokens`, `tokens_per_second`, `model_name`.
  - Factory method `compute(...)` con calcolo dinamico e protezione su durate minime (`gen_dur > 0.0001`).
  - `format_cli()`: output elegante a terminale con codici ANSI dim `[90m...[0m`.
  - `format_compact()`: formato sintetico a riga singola.
  - `format_telegram()`: formato in corsivo HTML per il canale Telegram.

### 2. `LLMClient` (`core/engine/llm_client.py`)
- Timestamp iniziale `api_started_at = time.perf_counter()`.
- Rilevamento istantaneo di `first_token_at` al primo chunk non vuoto di testo o reasoning.
- Estrazione del blocco finale `usage` inviato dal server in streaming SSE.
- Fallback a più livelli tramite `TokenEstimator.estimate_text` e `TokenEstimator.estimate_messages`.
- Assegnazione a `self._engine.last_generation_metrics = metrics`.
- Emissione discreta su console CLI a fine streaming se abilitato da configurazione.

### 3. `TokenEstimator` (`core/engine/token_estimator.py`)
- Introdotto il metodo canonico `estimate_messages(messages)` per stimare con precisione i token dei messaggi strutturati in assenza di `usage.prompt_tokens`.

### 4. `CommandRouter` (`core/engine/commands.py`)
- Aggiornato il comando `/status`:
  - Se `last_generation_metrics` è presente, aggiunge la sezione `⚡ Ultima Inferenza:` con velocità (tok/s), TTFT (ms), ripartizione token (completamento/prompt) e durata totale.

### 5. `config_template.yaml`
- Aggiunta la sezione globale con documentazione inline:
  ```yaml
  global:
    telemetry:
      # <DOC: Abilita la stampa discreta delle metriche di velocità a fine streaming su terminale CLI (tok/s, TTFT, token). Default: true>
      show_in_cli: true
      # <DOC: Abilita il footer delle metriche prestazionali nei messaggi inviati su Telegram. Default: false>
      show_in_telegram: false
  ```

---

## 🧪 Validazione e Test (`test/test_speed_metrics.py`)

La suite include 11 test dedicati:
1. `test_generation_metrics_compute_and_properties`: verifica calcolo corretto di TTFT, durata di generazione e tok/s.
2. `test_generation_metrics_zero_division_guard`: verifica immunità da divisione per zero in chiamate istantanee o con zero token.
3. `test_generation_metrics_format_cli`: verifica formattazione ANSI e simboli informativi.
4. `test_generation_metrics_format_telegram`: verifica formattazione HTML compatibile con Telegram.
5. `test_llm_client_stream_metrics_with_usage`: test con stream mock che emette il blocco esatto di `usage`.
6. `test_llm_client_stream_metrics_fallback`: test con stream privo di blocco `usage` e verifica del fallback su `TokenEstimator`.
7. `test_llm_client_first_token_detection_on_reasoning`: verifica misurazione accurata del TTFT su modelli con `reasoning_content`.
8. `test_status_command_without_metrics`: output pulito di `/status` in assenza di inferenze pregresse.
9. `test_status_command_with_metrics`: inclusione della sezione telemetria in `/status`.
10. `test_telemetry_config_flag_cli`: verifica del rispetto del flag `show_in_cli: false`.
11. `test_token_estimator_estimate_messages`: test del metodo di stima token su array di messaggi.

```text
============================= 171 passed in 3.36s =============================
```

---

## 💡 Note & Segnalazioni Tecniche (Fuori Scope)

1. **Integrazione Telegram Live (Target M3.4):**
   Il flag `show_in_telegram: false` e il metodo `format_telegram()` sono già predisposti. Nella Milestone M3.4 (Bottoni Interattivi e UX avanzata) sarà possibile incorporare le metriche come footer compatto o tramite aggiornamenti di messaggio `edit_message_text`.
2. **Buffer Storico Metriche (Target M5.3):**
   Attualmente l'engine conserva unicamente l'ultima inferenza (`last_generation_metrics`). Per analisi storiche approfondite (p50/p95 o throughput medio di sessione) si potrà introdurre un ring-buffer circolare all'interno del consolidamento di Milestone 5.
