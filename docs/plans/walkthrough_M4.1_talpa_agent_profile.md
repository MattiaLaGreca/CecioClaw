# Walkthrough — Milestone M4.1: Profilo Agente "TalpaBot" 🦡

**Branch:** `feature/M4.1-talpa-agent-profile`  
**Data:** 10 Settembre 2026  
**Autore:** Coding Agent & System Architect CecioClaw  

---

## 🎯 Obiettivo Raggiunto

Implementazione integrale della Milestone M4.1 definita in [`docs/plans/M4.1_talpa_agent_profile.md`](file:///c:/Users/matti/Desktop/CecioClaw/docs/plans/M4.1_talpa_agent_profile.md):
1. **Creazione dell'Agente Specializzato TalpaBot (🦡)**:
   - Strutturata l'identità, il perimetro di competenze, le istruzioni operative per *deep research* e la memoria a lungo termine a due livelli all'interno di `agents/TalpaBot/`.
   - Sostituito formalmente il prototipo `ResearchBot`.
2. **Creazione del Workspace Condiviso**:
   - Creata la cartella `main_workspace/ResearchResults/` con file `.gitkeep` per archiviare report di ricerca condivisi tra TalpaBot, BradiBot e l'utente.
3. **Aggiornamento Configurazione di Sistema (`config.yaml`)**:
   - Definito il profilo completo di TalpaBot: modello primario `LMStudio/Qwen3.6-35b-general`, fallback `Google/Gemini`, working directory `agents/TalpaBot`, cartella condivisa `main_workspace/ResearchResults`, suite di 6 tool (`web_search`, `fetch_web_page`, `read_file`, `write_file`, `list_directory`, `cerca_memoria`).
4. **Allineamento Test Preesistenti (`test/test_config_hardened.py`)**:
   - Aggiornato il test sui fallback opzionali ereditati dal template a runtime (`streaming=True`, `new_session_on_startup=False`) per verificare `agents.TalpaBot`.
5. **Nuova Suite di Test Dedicata (`test/test_talpa_agent.py`)**:
   - 5 test completi che validano: caricamento configurazione, assemblaggio system prompt via `ContextBuilder`, guardrail di sicurezza e sandbox via `SecurityGuard`, esposizione corretta dei soli tool autorizzati via `ToolDispatcher`, e cambio agente a runtime via comando CLI `/agent TalpaBot`.
6. **Zero Regressioni**:
   - Esecuzione dell'intera suite pytest: **188 test superati al 100%** (183 preesistenti + 5 nuovi).

---

## 🛠️ Modifiche per File e Componente

### 1. `agents/TalpaBot/identity.md` [NEW]
- Definisce l'identità di TalpaBot (Emoji: `🦡`).
- Personalità: talpa AI instancabile ricercatrice, metodica, curiosa, rigorosamente orientata ai fatti e alla verifica analitica delle fonti primarie.
- Vibe e stile: tono analitico, trasparente sulle discrepanze e privo di speculazioni infondate.

### 2. `agents/TalpaBot/agent.md` [NEW]
- Competenze primarie: ricerca web multi-source avanzata, estrazione e pulizia di contenuti web (`fetch_web_page`), fact-checking incrociato, sintesi critica gerarchica, redazione e archiviazione report in Markdown, continuità storica tramite memoria.
- Limiti operativi:
  - Divieto assoluto di allucinazione (citazioni e link solo se riscontrati).
  - Rispetto rigoroso del perimetro di sandbox (`agents/TalpaBot/` e `main_workspace/ResearchResults/`).
  - Divieto di trattare dati contabili/finanziari (esclusiva di RiccBot).
  - File di sistema di prompt considerati in sola lettura.
  - Divieto di modificare codice di sistema o `config.yaml`.

### 3. `agents/TalpaBot/instructions.md` [NEW]
- Workflow step-by-step per deep research:
  1. *Scomposizione del quesito* in sotto-temi e parole chiave specifiche.
  2. *Ispezione preliminare e continuità* (`cerca_memoria`, `list_directory`, `read_file`).
  3. *Esplorazione e ricerca web* (`web_search`).
  4. *Estrazione approfondita dei contenuti* (`fetch_web_page`).
  5. *Cross-checking e verifica incrociata* tra fonti indipendenti.
  6. *Redazione e archiviazione del report* in `main_workspace/ResearchResults/<nome_argomento>_<YYYYMMDD>.md` tramite `write_file`.
  7. *Sintesi finale all'utente* con TL;DR e riferimenti puntuali.
- Linee guida e parametri per ciascuno dei 6 tool abilitati.
- Descrizione della memoria a lungo termine a due livelli.

### 4. `agents/TalpaBot/memory.md` [NEW]
- Struttura canonica a due livelli:
  - `## Generale`
  - `## Lezioni Apprese` (es. verifica incrociata preventiva, precisione nelle citazioni, trasparenza sulle divergenze, rispetto dei perimetri)
  - `## Sessioni Chiuse (non promosse a memoria principale)`

### 5. `main_workspace/ResearchResults/.gitkeep` [NEW]
- Assicura l'esistenza del workspace condiviso tracciato su Git per la memorizzazione dei report di ricerca.

### 6. `config.yaml` [MODIFY]
- Sostituita la sezione obsoleta `ResearchBot` con `TalpaBot`:
  ```yaml
    TalpaBot:
      model: "LMStudio/Qwen3.6-35b-general"
      fallback_model: "Google/Gemini"
      working_dir: "agents/TalpaBot"
      shared_dirs:
        - "main_workspace/ResearchResults"
      tools:
        web_search:
        fetch_web_page:
        read_file:
        write_file:
        list_directory:
        cerca_memoria:
  ```

### 7. `test/test_config_hardened.py` [MODIFY]
- In `test_optional_fallback_agent_fields()`, aggiornata l'asserzione per interrogare `agents.TalpaBot.streaming` e `agents.TalpaBot.new_session_on_startup`.

### 8. `test/test_talpa_agent.py` [NEW]
- `test_talpa_config_loaded_and_valid`: Validazione deterministica del profilo da `ConfigStore` (modello primario, fallback, directory, tool abilitati e default ereditati dal template).
- `test_talpa_context_builder_system_prompt`: Generazione system prompt asincrona e verifica puntuale della presenza dei file `identity.md`, `agent.md`, `instructions.md` e `memory.md`.
- `test_talpa_sandbox_security_guard`: Verifica isolamento sandbox (`agents/TalpaBot/` e `main_workspace/ResearchResults/`) e blocco degli accessi a cartelle di altri agenti (`agents/BradiBot/`, `agents/RiccBot/`), percorsi vietati (`main_workspace/Contabilità`, `.git`, `.env*`) e file protetti (`config.yaml`).
- `test_talpa_tools_schema_exposure`: Verifica che `ToolDispatcher.get_tools_schema("TalpaBot")` esponga tutti e soli i 6 tool abilitati e nessuno dei tool riservati (es. `finanza`, `summarize_session`).
- `test_talpa_cli_agent_switch`: Verifica dello switch a runtime tramite comando `/agent TalpaBot`, con aggiornamento focus, configurazione, context e session writer.

---

## 🧪 Validazione ed Esito Test

Comando eseguito:
```powershell
python -m pytest test/
```

Output:
```
============================= test session starts =============================
platform win32 -- Python 3.12.10, pytest-9.0.3, pluggy-1.6.0
rootdir: C:\Users\matti\Desktop\CecioClaw
plugins: anyio-4.12.1, asyncio-1.3.0
asyncio: mode=Mode.STRICT, debug=False
collected 188 items

test\test_async_abort.py ............                                    [  6%]
test\test_base_tool.py ..........                                        [ 11%]
test\test_cerca_memoria.py .......                                       [ 15%]
test\test_channels.py .....................                              [ 26%]
test\test_config_hardened.py ...............                             [ 34%]
test\test_fallback_and_thinking.py .............                         [ 41%]
test\test_finanza.py ....                                                [ 43%]
test\test_json_repair_and_lock.py ............                           [ 50%]
test\test_logger.py .                                                    [ 50%]
test\test_multiple_tool_calls.py .                                       [ 51%]
test\test_sandboxed_file_tools.py .........                              [ 55%]
test\test_security_guard.py .........                                    [ 60%]
test\test_speed_metrics.py ...........                                   [ 66%]
test\test_summarize_and_consolidate.py .........                         [ 71%]
test\test_talpa_agent.py .....                                           [ 73%]
test\test_telegram_agent_binding.py ..                                   [ 75%]
test\test_telegram_interactive_buttons.py ............                   [ 81%]
test\test_token_estimator.py ........                                    [ 85%]
test\test_web_search_enhanced.py ...........................             [100%]

============================= 188 passed in 3.63s =============================
```

---

## 💡 Note & Segnalazioni Tecniche (Fuori Scope)

1. **Protezione di `config.yaml` nel `.gitignore`**:
   - Il file `config.yaml` è inserito nel `.gitignore` del repository per impedire il commit accidentale di credenziali o token sensibili (chiavi Google Gemini, token Telegram, endpoint locali).
   - Di conseguenza, in `git status` non apparirà come modificato dal tracciamento Git standard, sebbene sia stato effettivamente aggiornato su filesystem e testato con successo sia nei test di hardening sia nei test dedicati a TalpaBot.

2. **Template Merging per `agents.<agent_name>.tools` in `ConfigStore`**:
   - Il `ConfigStore` esegue un deep-merge tra la configurazione attiva e il template `config_template.yaml`.
   - Il template include la voce generica `<tool_name>:` per definire i flag predefiniti dei singoli tool (`gate_before_use`, `keep_to_context`, ecc.).
   - Quando si recupera il dizionario dei tool con `store.get_dict("agents.<agent_name>.tools")`, la chiave `<tool_name>` è presente a livello di dizionario grezzo.
   - `ToolDispatcher.get_tools_schema` gestisce correttamente questo aspetto, consultando solo i tool registrati nel registro tool e ignorando `<tool_name>`. Nei test che verificano i tool configurati da `ConfigStore`, è opportuno filtrare le chiavi che matchano i placeholder `<...>` del template.

3. **Comportamento di `fixed_agent` in `CecioEngine`**:
   - `CecioEngine` include il supporto all'assegnazione rigida di un agente via parametro `agent_name` nel costruttore (`self.fixed_agent = agent_name`), concepito per canali come Telegram in cui ogni bot è vincolato permanentemente al proprio agente specifico.
   - Per i client interattivi CLI dove è consentito il comando `/agent <nome>`, l'engine va istanziato omettendo `agent_name` (assumendo il default da `global.default_agent`), lasciando `self.fixed_agent = None` e consentendo il cambio dinamico a runtime.

4. **Fix import `asyncio` in `core/engine/llm_client.py`**:
   - Rilevato un errore di riferimento a runtime (`Could not find name asyncio`) alla riga 496 (`except asyncio.CancelledError:`). È stato aggiunto `import asyncio` negli import del modulo, risolvendo il problema.
