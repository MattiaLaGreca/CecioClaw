# Walkthrough - Milestone M3.1: Channel Architecture & Sfoltimento di `main.py`

## 🎯 Obiettivo Raggiunto

Implementazione integrale della Milestone M3.1 per disaccoppiare la gestione dell'I/O dal ciclo di vita principale di CecioClaw, introducendo un'architettura modulare a canali (`core/channels/`).
L'architettura realizzata garantisce:
1. **Sfoltimento Radicale di `main.py`**: ridotto da oltre 530 righe monolitiche a sole **94 righe** (< 100 righe target), trasformandolo in un orchestratore puro, pulito e privo di dettagli implementativi di protocollo.
2. **Architettura a Canali Modulare (`core/channels/`)**:
   - `BaseChannel`: contratto astratto unificato per il ciclo di vita dei canali di comunicazione (`start`, `stop`, `on_config_reload`, `name`, `is_running`).
   - `ChannelManager`: coordinatore centralizzato per registrazione dinamica, avvio concorrente (`start_all`), arresto sincronizzato e resiliente (`stop_all`) e propagazione a caldo delle modifiche di configurazione (`on_config_reload`).
   - `CLIChannel`: canale da riga di comando che incapsula il loop interattivo asincrono, comandi locali (`/exit`, `/quit`, `/restart`), cancellazione pulita durante lo shutdown e isolamento dell'engine CLI.
   - `TelegramChannel`: canale Telegram multi-agente che incapsula gestione dei bot, autorizzazioni per utenti/chat, formattazione e sanitizzazione HTML robusta, registrazione comandi bot (`BotCommand`), pulsanti inline di conferma riavvio e notifiche post-restart.
3. **Piena Retrocompatibilità & Stabilità**:
   - Nessuna modifica alle interfacce esterne utente e bot Telegram.
   - Preservati tutti i flussi di hot-reload di `config.yaml`, gestione del riavvio dinamico (`/restart`) e notifiche post-riavvio (`restart_notify.json`).
4. **Copertura Test Estesa**:
   - 21 nuovi unit e integration test in `test/test_channels.py`.
   - 148 test totali eseguiti e superati con successo (`148 passed`).

---

## 🛠️ Dettaglio delle Modifiche

### 1. Interfaccia Canale Astratta (`core/channels/base_channel.py`)
- Classe astratta `BaseChannel(ABC)`:
  - `@property name -> str`: identificatore univoco del canale (es. `"cli"`, `"telegram"`).
  - `@property is_running -> bool`: stato operativo corrente del canale.
  - `async def start() -> None`: avvio asincrono del canale.
  - `async def stop() -> None`: arresto pulito e rilascio controllato delle risorse.
  - `async def on_config_reload() -> None`: callback per aggiornamento a caldo dello stato del canale al reload di `config.yaml`.

### 2. Gestore Centralizzato Canali (`core/channels/channel_manager.py`)
- Classe `ChannelManager`:
  - `register_channel(channel: BaseChannel)`: registrazione e validazione del tipo del canale.
  - `get_channel(name: str) -> Optional[BaseChannel]`: recupero per nome del canale registrato.
  - `channels -> list[BaseChannel]`: lista dei canali configurati.
  - `is_running -> bool`: verifica dello stato attivo del manager e dei suoi canali.
  - `async def start_all() -> None`:
    - Avvio concorrente (`asyncio.gather`) di tutti i canali registrati.
    - Gestione errori atomica: se un canale fallisce durante lo start, il manager ferma ordinatamente i canali già avviati prima di rilanciare l'eccezione.
  - `async def stop_all() -> None`:
    - Arresto ordinato e sincronizzato di ciascun canale attivo.
    - Resilienza: cattura e logga errori individuali di canale senza interrompere lo shutdown degli altri.
  - `async def on_config_reload() -> None`:
    - Propagazione asincrona e controllata dell'evento di reload a tutti i canali.

### 3. Canale Interattivo CLI (`core/channels/cli_channel.py`)
- Classe `CLIChannel(BaseChannel)`:
  - Nome canale: `"cli"`.
  - Riceve `config_store`, `dispatcher`, `memory_mgr`, `engine`, `input_func`, `on_exit_callback`, `print_banner`.
  - All'avvio esegue `engine.startup_tasks(...)`, stampa il banner informativo e attiva il loop asincrono.
  - Incapsula la lettura asincrona con `asyncio.Task`, consentendo una cancellazione immediata e pulita durante `stop()` senza attendere o lasciare task orfani.
  - Gestisce nativamente comandi locali:
    - `/exit`, `/quit`: arresto pulito del canale e notifica `on_exit_callback`.
    - `/restart`: invocazione della callback registrata `CommandRouter.restart_callback`.
    - Comandi generici e input conversazionale: inoltro a `engine.process_input(...)`.
  - Chiusura dell'istanza `CecioEngine` associata alla CLI durante `stop()`.
  - Hot-reload: `on_config_reload` invoca `engine.async_refresh_config()` e notifica cambi di agente.

### 4. Canale Multi-Agente Telegram (`core/channels/telegram_channel.py`)
- Classe `TelegramChannel(BaseChannel)`:
  - Nome canale: `"telegram"`.
  - Skip elegante: se `python-telegram-bot` non è installato o se nessun agente ha un token valido (o `"IL_TUO_TOKEN_TELEGRAM"`), il canale effettua un bypass pulito senza bloccare o generare eccezioni.
  - Inizializzazione bot per tutti gli agenti con token validi.
  - Pre-inizializzazione degli engine per tutte le entità in `telegram_allowed_users` e `telegram_allowed_chats`, con esecuzione dei relativi `startup_tasks`.
  - Metodi statici di utilità e sanitizzazione:
    - `format_html_message(response_text: str) -> str`: rimozione sequenze di escape ANSI, escaping caratteri HTML (`&`, `<`, `>`), conversione blocchi di codice (``` -> `<pre>`), inline code (` ` -> `<code>`), grassetto (`**` -> `<b>`), header (`#` -> `<b>`), corsivo (`*` -> `<i>`), link Markdown (`[text](url)` -> `<a href="url">text</a>`), blockquote Telegram (`>` -> `<blockquote>`).
    - `sanitize_command_name(name: str) -> str`: conformità alle specifiche Telegram (1-32 caratteri, solo `[a-z0-9_]`).
    - `sanitize_command_desc(raw_desc: str, default_name: str) -> str`: prima riga esplicativa, normalizzazione spazi, troncamento a 256 caratteri.
  - Generazione comandi bot `BotCommand`: estrazione comandi di sistema da `CommandRouter` (escludendo `agent` ed `exit`) e tool schemas da `ToolDispatcher`, registrati con scope globale, gruppi e chat private.
  - Gestione autorizzazioni dinamica: verifica chat ID, user ID e username; rifiuto degli utenti non autorizzati con `⛔ Non sei autorizzato a usare questo agente.`.
  - Gestione del comando `/restart` tramite messaggi con tastiera inline (`InlineKeyboardMarkup`) per conferma (`restart_confirm_{chat_id}`) o annullamento (`restart_cancel`).
  - Salvataggio e verifica della notifica post-riavvio (`restart_notify.json`) per confermare il ripristino del bot all'utente Telegram.
  - Shutdown completo: stop del polling `updater.stop()`, arresto applicazione `app.stop()`, `app.shutdown()` e chiusura di tutti i motori `CecioEngine` registrati.
  - Propagazione del reload di configurazione a tutti gli engine registrati via `on_config_reload`.

### 5. Esportazione Package (`core/channels/__init__.py`)
- Export pubblico di:
  ```python
  from .base_channel import BaseChannel
  from .channel_manager import ChannelManager
  from .cli_channel import CLIChannel
  from .telegram_channel import TelegramChannel
  ```

### 6. Rifattorizzazione di `main.py`
- Ristrutturazione completa in orchestratore compatto (**94 righe** totali):
  - Setup di `LoggerManager` e percorsi standard `Paths`.
  - Controllo dipendenze `check_dependencies()`.
  - Caricamento e validazione `ConfigStore`.
  - Allineamento livello di log globale.
  - Inizializzazione di `ToolDispatcher` e `MemoryManager`.
  - Istanziazione di `ChannelManager` con `TelegramChannel` e `CLIChannel`.
  - Registrazione callback di hot-reload e avvio del watcher `config.start_watching(poll_interval=2)`.
  - Definizione callback `do_restart` per `CommandRouter.restart_callback`.
  - Avvio dei canali con gestione graceful dei segnali `KeyboardInterrupt` / `CancelledError` e blocco `finally` che garantisce `channel_mgr.stop_all()` e `config.stop_watching()`.

---

## 🧪 Validazione e Test

È stata creata la suite di test dedicata `test/test_channels.py` contenente 21 test completi:

1. **Test `BaseChannel` e `ChannelManager`**:
   - `test_base_channel_cannot_be_instantiated`: verifica che `BaseChannel` sia astratta e non istanziabile direttamente.
   - `test_channel_manager_lifecycle`: verifica registrazione canali, avvio concorrente (`start_all`), stato `is_running`, propagazione reload (`on_config_reload`) e arresto (`stop_all`).
   - `test_channel_manager_empty`: comportamento pulito con zero canali registrati.
   - `test_channel_manager_start_error_handling`: rollback e arresto dei canali attivi in caso di fallimento in `start_all`.
   - `test_channel_manager_stop_error_resilience`: resilienza dello shutdown anche in presenza di errori nel singolo canale.
   - `test_channel_manager_reload_error_resilience`: propagazione del reload anche se un canale solleva eccezione.

2. **Test `CLIChannel`**:
   - `test_cli_channel_properties`: verifica proprietà, nome `"cli"`, e default.
   - `test_cli_channel_interactive_input_and_exit`: simulazione input utente interattivo, elaborazione da parte dell'engine e arresto pulito su `/exit`.
   - `test_cli_channel_quit_command`: terminazione pulita su `/quit`.
   - `test_cli_channel_restart_command`: invocazione corretta della callback `CommandRouter.restart_callback`.
   - `test_cli_channel_clean_stop_cancellation`: interruzione pulita del task di lettura asincrono senza eccezioni orfane.
   - `test_cli_channel_on_config_reload`: propagazione reload e aggiornamento config dell'engine CLI.

3. **Test `TelegramChannel`**:
   - `test_telegram_channel_html_sanitization`: verifica esaustiva di sanitizzazione (tag HTML raw come `<script>`, bold, italic, code inline, pre code blocks, links, blockquote/thinking, rimozione codici colore ANSI).
   - `test_telegram_command_sanitization`: rispetto regole Telegram (nomi max 32 caratteri e `[a-z0-9_]`, descrizioni max 256 caratteri su singola riga).
   - `test_telegram_channel_skip_when_no_token`: bypass elegante in assenza di token o con token segnaposto `IL_TUO_TOKEN_TELEGRAM`.
   - `test_telegram_channel_skip_when_no_config_store`: avvio senza errori in assenza di `config_store`.
   - `test_telegram_channel_build_bot_commands`: estrazione comandi bot da router e dispatcher, con esclusione di `agent` ed `exit`.
   - `test_telegram_channel_restart_notify`: lettura del target da `restart_notify.json`, invio messaggio di conferma online e rimozione file.
   - `test_telegram_channel_authorization_and_handlers`: test dei filtri di autorizzazione (blocco utenti sconosciuti con messaggio ⛔, gestione pulsanti `/restart` e annullamento).

4. **Test `main.py` Orchestrator**:
   - `test_main_orchestrator_execution`: verifica che `main()` esegua il bootstrap completo (dipendenze, config, dispatcher, canali) e chiuda ordinatamente.
   - `test_main_orchestrator_keyboard_interrupt`: verifica gestione segnale `KeyboardInterrupt` con arresto pulito dei canali e rilascio del file watcher.

### Esito Esecuzione Test Completa
```bash
python -m pytest test/
============================= 148 passed in 3.27s =============================
```
Tutti i 148 test (127 preesistenti + 21 nuovi) passano al 100% senza alcuna regressione.

---

## 💡 Note & Segnalazioni Tecniche (Fuori Scope)

1. **Inquinamento del `sys.path` da parte di `tools/finanza/tool.py`**:
   - Durante la scrittura dei test per `main.py`, è emerso che `tools/finanza/tool.py` (alle righe 14-16) esegue:
     ```python
     _finanza_dir = Path(__file__).parent
     if str(_finanza_dir) not in sys.path:
         sys.path.insert(0, str(_finanza_dir))
     ```
   - Inserendo `tools/finanza` all'inizio di `sys.path`, qualsiasi successivo `import main` nel runtime del processo Python carica erroneamente `tools/finanza/main.py` invece del file root `main.py`.
   - *Risoluzione adottata*: in `test/test_channels.py` il caricamento di `main.py` è stato isolato in modo sicuro tramite `importlib.util.spec_from_file_location(..., Paths.root / "main.py")`.
   - *Raccomandazione futura (fuori scope per M3.1)*: rimuovere `sys.path.insert(0, str(_finanza_dir))` da `tools/finanza/tool.py` e convertire gli import interni del tool in import assoluti o relativi a package (`from tools.finanza.finance_tracker import FinanceTracker`), evitando effetti collaterali globali sull'interprete Python.

2. **Abilitazione Canali Headless & App di Messaggistica Privata**:
   - L'architettura disaccoppiata introdotta con `ChannelManager` abilita ora nativamente l'esecuzione di CecioClaw in modalità headless (ad esempio in container Docker o su server casalingo senza console interattiva, abilitando solo `TelegramChannel` o un futuro canale WebSocket/REST per la chat privata).

3. **Cancellazione Asincrona dell'Input Terminale su Windows**:
   - La funzione nativa `input()` eseguita in un thread pool su ambiente Windows non risponde a segnali asincroni finché l'utente non preme Invio. L'implementazione di `CLIChannel` gestisce la cancellazione isolando la lettura in un task `asyncio` e cancellando il task prima della chiusura dell'engine, garantendo che il processo principale possa completare lo shutdown senza blocchi.
