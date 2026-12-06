# Il Processo Base (`core/main.py`)

> Specifica del demone headless centrale di CecioClaw: bootstrap, ciclo di vita, hot-reload e shutdown ordinato.

---

## 1. Responsabilità e Ciclo di Vita
Il processo base è il **servizio asincrono unico** avviato da `run.bat` / `run.sh` tramite `python -m core.main` (o in modalità client detachata con `--cli`, gestita da `core/channels/cli/`).

Sequenza di bootstrap in `core/main.py`:
1. **Single-Instance Lock**: acquisisce un lock OS non bloccante su `state/.daemon.lock` (`_DaemonLock` via `msvcrt.locking` / `fcntl.flock`, rilasciato in `finally` prima di eventuali `/riavvia`); se un altro demone è già attivo, logga il PID e termina con exit code `1` (la modalità `--cli` bypassa il lock).
2. **Setup Logging & Dipendenze**: inizializza `LoggerManager` su `logs/` e verifica `requirements.txt` (`check_dependencies()`).
3. **Configurazione & Validazione**: carica `config.yaml` tramite `get_store(Paths.config, Paths.config_template)` e valida lo schema.
4. **Servizi Core**:
   - Carica dinamicamente i tool via `ToolDispatcher.load_tools()`.
   - Istanzia `MemoryManager(config)` e `EventRouter(config_store, dispatcher, memory_mgr)`.
5. **Canali & Scheduler**:
   - Crea `TelegramChannel`, `CLIChannel` (headless IPC server di default; interattivo solo con `--interactive`) e `WebChannel` (solo se `web_station.enabled: true` e `channels.web.auto_launch: false`), raggruppati in `ChannelManager`.
   - Collega `BackgroundScheduler` a `ChannelManager`, `TelegramChannel` e `CommandRouter`.
6. **Config Watcher & Lifecycle Hooks**:
   - Avvia `config.start_watching(poll_interval=2)` con callback thread-safe verso `channel_mgr.on_config_reload()`.
   - Registra `CommandRouter.restart_callback` (`do_restart` tramite `daemon_stop_event`, singolo teardown in `finally` e rilancio come modulo `python -m core.main` via `os.execv` su POSIX / `subprocess.call` su Windows), `CommandRouter.shutdown_callback` (`handle_shutdown` per `/chiudi`) e `setup_graceful_shutdown` per `SIGTERM`/`SIGINT`/`KeyboardInterrupt`.
7. **Pre-warming Opzionale**:
   - Se `ReflexLayer` (Laya) è abilitato, esegue `warmup()`.
8. **Loop Demone, Terminali Separati & Shutdown**:
   - Avvia `scheduler.start()` e `channel_mgr.start_all()`.
   - Se `channels.cli.auto_launch` o `channels.web.auto_launch` sono `true`, avvia `core/channels/cli/run.bat|.sh` e/o `core/channels/web/run.bat|.sh` in terminali separati, poi attende `daemon_stop_event.wait()`.
   - In chiusura (`finally`), ferma nell'ordine: `scheduler`, `channel_mgr`, `event_router` e `config` watcher, quindi rilascia `_DaemonLock`.

---

## 2. Diagramma di Bootstrap e Ciclo di Vita

```mermaid
flowchart TD
    BOOT["run.bat / run.sh -> python -m core.main"] --> MODE{"Flag --cli?"}
    MODE -->|"Sì"| CLIENT["core/channels/cli/ (IPC client TCP; /disconnetti esce solo dal client)"]
    MODE -->|"No"| INIT["Logger + check_dependencies + ConfigStore.validate()"]
    INIT --> SERVICES["ToolDispatcher + MemoryManager + EventRouter"]
    SERVICES --> CH["ChannelManager (Telegram, CLI/IPC, WebChannel)"]
    CH --> SCH["BackgroundScheduler + ConfigWatcher (2s)"]
    SCH --> WARM["Optional: ReflexLayer warmup"]
    WARM --> RUN["scheduler.start() + channel_mgr.start_all() -> wait daemon_stop_event"]
    RUN -->|"SIGINT / SIGTERM / /chiudi"| STOP["Stop: scheduler -> channels -> event_router -> watcher"]
    RUN -->|"/riavvia"| RESTART["Singolo teardown in finally + rilancio python -m core.main (os.execv / subprocess.call)"]
```

---

## 3. Riferimenti nel Codice
- Entrypoint principale: `core/main.py` (`main()`, `check_dependencies()`)
- Client CLI remoto: `core/channels/cli/` (`run_cli_client()`)
- Script avvio OS: `run.bat`, `run.sh` (root: solo demone), `core/channels/cli/run.bat`, `core/channels/cli/run.sh`, `core/channels/web/run.bat`, `core/channels/web/run.sh`
- Config & Path centralizzati: `core/config/` (`read_config.py`, `validate_config.py`), `core/common/paths.py` (`Paths`)
