---
file_target: "main.py"
role: "entry_point"
status: "attivo"
dipendenze_interne: 
  - "core.common.LoggerManager"
  - "core.common.CecioException"
  - "core.config.ConfigStoreAdapter"
  - "core.engine.CecioEngine"
  - "core.dispatcher.ToolDispatcher"
  - "core.memory.MemoryManager"
---

# ROOT/Main.py

## Flusso
1. **Pre-Avvio:** Setup del `LoggerManager` e dichiarazione percorsi directory.
2. **Dependency Check:** Lettura di `requirements.txt` e auto-installazione silenziosa dei pacchetti mancanti tramite `pip`.
3. **Inizializzazione Core:** 
   - Caricamento della configurazione da `config.yaml` tramite `ConfigStore`.
   - Istanziazione di `CecioEngine`; argomento `ConfigStore`.
   - Istanziazione di  `ToolDispatcher` e relativi `tools`; argomento `ConfigStore`.
   - Istanziazione di `MemoryManager`; argomento `PATH_AGENT_DIR`.
4. **Setup Watcher:** Registrazione della callback `on_config_reload` e avvio del monitoraggio in background di `config.yaml` (polling ogni 2 secondi).
5. **Main Loop (REPL):** Entra in un ciclo `while True` asincrono in attesa di input da terminale.
   - L'input viene passato a `engine.process_input()`.
6. **Shutdown / Cleanup:** In caso di uscita (`exit`, `/quit` o `KeyboardInterrupt`), blocca il watcher della configurazione in modo pulito ed esce.

## 🧱 Metodi e Funzioni

### `check_dependencies() -> bool`
- **Scopo:** Garantire che l'ambiente abbia tutti i pacchetti richiesti prima di istanziare moduli che potrebbero crashare per `ImportError`.
- **Meccanismo:** Parsa `requirements.txt`, usa `importlib.metadata` per verificare l'esistenza del pacchetto, usa `subprocess` per richiamare pip se necessario.
- **Return:** `True` se l'ambiente è pronto, `False` in caso di errori bloccanti.

### `async def main()`
- **Scopo:** Coordinatore principale asincrono.
- **Gestione dello Stato:** Mantiene le istanze attive di `config`, `engine`, `dispatcher` e `memory_mgr`.
- **Callback interna `on_config_reload(new_config_data)`:** 
  - *Comportamento critico:* Se il file di configurazione cambia, questa funzione ricrea l'intera istanza di `CecioEngine` sostituendo la precedente a runtime, permettendo di cambiare agente o parametri senza riavviare lo script.

## 🕸️ Relazioni e Architettura
- **Dependency Injection:** `main.py` funge da orchestratore. Istanzia `ConfigStoreAdapter` e lo inietta in `CecioEngine`. Passa poi l'`engine` al `ToolDispatcher`. Al momento di processare l'input, inietta `dispatcher` e `memory_mgr` nell'engine.
- **Gestione Errori:** Cattura prima le eccezioni di dominio (`CecioException`) e poi fa un fallback generico (`Exception`), garantendo che l'applicazione logghi sempre il motivo del crash prima di spegnersi.

## ⚠️ Istruzioni per l'Agente AI
<ai_rules>
- Questo è il file di bootstrap: NON inserire in questo file logica di business o comportamenti specifici degli agenti.
- Il loop REPL `while True` non deve mai essere bloccato da operazioni sincrone pesanti; assicurarsi che i metodi chiamati internamente (es. `process_input`) rimangano `async`.
- La variabile `engine` nel main viene sovrascritta a runtime dalla callback `on_config_reload`. Qualsiasi riferimento esterno persistente all'engine potrebbe causare memory leak o disallineamenti di stato.
- Non alterare l'ordine di inizializzazione: il logger DEVE essere il primo, seguito dal check delle dipendenze.
</ai_rules>

## Metods
- **def check_dependencies() -> bool**
  - Controlla l'esistenza di `requirements.txt` nella root del progetto.
  - Legge le dipendenze non commentate e verifica se ogni pacchetto è installato tramite `importlib.metadata.version()`.
  - Per i pacchetti mancanti, avvia un'installazione silenziosa con `subprocess.check_call([sys.executable, "-m", "pip", "install", "--quiet"] + missing)`.
  - Effettua il logging delle azioni e restituisce `True` solo se il controllo/ installazione riesce correttamente.
  - In caso di errore blocca l'esecuzione iniziale e restituisce `False`.

- **async def main()**
  - È il punto di ingresso asincrono chiamato da `asyncio.run(main())` quando `main.py` viene eseguito direttamente.
  - Esegue `check_dependencies()` prima di qualsiasi inizializzazione core.
  - Carica la configurazione da `ConfigStore()` e registra su log l'avvenuta configurazione.
  - Istanzia i componenti principali: `CecioEngine(config)`, `ToolDispatcher(engine)`, `MemoryManager()`.
  - Chiama `await dispatcher.load_tools()` per effettuare il caricamento asincrono dei tool.
  - Registra una callback locale `on_config_reload(new_config_data)` su `config.on_reload(...)`.
  - Avvia il watcher di `config.yaml` con `config.start_watching(poll_interval=2)`.
  - Entra in un loop REPL sincrono/asincrono dove legge l'input utente e lo passa a `await engine.process_input(raw_input, dispatcher, memory_mgr)`.
    - **Loop REPL principale**
      - Legge l'input utente con `input()` in un ciclo `while True`.
      - Ignora input vuoti e processa i comandi di shutdown.
      - Passa il testo utente a `engine.process_input(raw_input, dispatcher, memory_mgr)`.
      - Usa `KeyboardInterrupt` per gestire l'interruzione manuale e chiudere l'applicazione pulitamente.
  - Gestisce i comandi di uscita (`exit`, `quit`, `/quit`) e gli errori di dominio (`CecioException`) o generici.
  - In `finally`, ferma il watcher della configurazione con `config.stop_watching()`.

- **def on_config_reload(new_config_data)** (callback interna a `main`)
  - Eseguita quando il watcher di configurazione rileva una modifica in `config.yaml`.
  - Ricrea l'istanza di `CecioEngine` e sostituisce la variabile `engine` catturata da `nonlocal`.
  - Confronta il vecchio agente (`old_agent`) con il nuovo agente (`new_agent`) e logga un warning se cambia.
  - Garantisce che la configurazione aggiornata sia effettivamente applicata senza riavviare l'intero processo.


   
   