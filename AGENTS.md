# CecioClaw — Guida Rapida per Antigravity

## 1. Cos'è CecioClaw
**CecioClaw** è un harness leggero e deterministico in **Python 3.12+** per eseguire agenti AI locali (es. LM Studio / `llama.cpp`) e cloud (es. Gemini) su task rapide, automazioni periodiche e flussi multi-canale (CLI, Telegram, Web Station).

Principio guida: **semplicità, determinismo e isolamento** — il codice Python gestisce orchestrazione, sicurezza e persistenza; l'LLM esegue compiti circoscritti senza sovraccarico di contesto.

---

## 2. Gateway Documentale (Obbligatorio)
Prima di modificare moduli, flussi o contratti di sistema, consulta il gateway centrale:
- **[ARCHITECTURE.md](ARCHITECTURE.md)** — Indice dell'architettura, diagramma d'insieme e collegamenti ai documenti modulari in `docs/`.

---

## 3. Direttive Operative per l'Agente
- **Niente esplorazioni a vuoto**: non scansionare l'intero repository per task locali o su singoli file. Usa [ARCHITECTURE.md](ARCHITECTURE.md) per orientarti e vai direttamente sul file target.
- **Approccio chirurgico**: modifica solo i file strettamente necessari alla richiesta.
- **Sincronizzazione Config**: ogni modifica a campi o commenti `<DOC:...>` di `config.yaml` va mantenuta coerente con `templates/config.template.yaml`.
- **Verifica**: prima di chiudere una modifica al codice, esegui `pytest` (o i test mirati in `test/`).
- **Anti-obsolescenza**: se modifichi entrypoint, contratti tra canali/core, package o comandi di test, aggiorna `ARCHITECTURE.md` e i relativi file in `docs/`.

---

## 4. Comandi Essenziali
- **Avvio demone headless** (`core/main.py`): `run.bat` / `./run.sh` (avvia opzionalmente CLI e Web Station in terminali separati se `channels.cli.auto_launch` / `channels.web.auto_launch` sono `true` in `config.yaml`)
- **Client CLI collegato al demone**: `core/channels/cli/run.bat` / `./core/channels/cli/run.sh` (oppure `python -m core.channels.cli` / `python -m core.main --cli`)
- **Avvio standalone Web Station** (`core.channels.web.web_channel`): `core/channels/web/run.bat` / `./core/channels/web/run.sh`
- **Portale documentazione interattiva** (`docs/server.py`): `docs/run_docs.bat` / `./docs/run_docs.sh`
- **Test suite deterministica**: `pytest` oppure `test/run_test.bat` / `./test/run_test.sh`
