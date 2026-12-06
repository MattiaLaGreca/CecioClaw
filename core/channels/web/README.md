# CecioClaw Web Station

Interfaccia web leggera (FastAPI + Vanilla JS su porta `8055`) per interagire con gli agenti e le sandbox di **CecioClaw**.

---

## Sezioni Principali

- **Hub CecioClaw**: stato della connessione al demone centrale (`in_process` / `IPC`), riepilogo degli agenti configurati in `config.yaml` con accesso rapido alla chat, stato dei canali (`Web`, `Telegram`, `CLI`), conteggio di routine/heartbeat/timer e ultimi run in `logs/`.
- **Chat Agenti**: canale web unificato collegato all'`EventRouter` condiviso (o al demone via TCP IPC), con cronologia condivisa con CLI e Telegram.
- **Laboratorio Sandbox**: ambienti isolati (`sandboxes/`) per testare prompt, parametri, tool e file su `EngineExecutor` senza toccare il workspace di produzione.

---

## Avvio Standalone

- **Windows**: `core\channels\web\run.bat`
- **Linux / macOS**: `./core/channels/web/run.sh`
- **Modulo Python**: `python -m core.channels.web.web_channel`

Apri nel browser: [http://127.0.0.1:8055](http://127.0.0.1:8055)
