# Walkthrough - Milestone M2.6: Potenziamento `web_search` & Content Fetching

## 🎯 Obiettivo Raggiunto

Implementazione integrale della Milestone M2.6 per potenziare le capacità di navigazione, ricerca e comprensione web degli agenti CecioClaw.
L'architettura garantisce:
1. **SSRF Guard Perimetrale**: blocco assoluto di loopback, subnet private (RFC 1918), link-local (169.254.x.x / metadata AWS), schemi non-HTTP, domini interni/locali e protezione da DNS rebinding.
2. **HTML Cleaner Resiliente**: estrazione di testo pulito con Markdown nativo (titoli `#`, liste `- `, paragrafi), rimozione di script, style, nav, footer e troncamento controllato a `max_chars` con notice esplicito.
3. **Web Fetcher Asincrono con Cache**: client `httpx.AsyncClient` con timeout dedicati, User-Agent realistico, limite rigoroso sui payload a 2 MB, e cache LRU/TTL (15 min) in-memory.
4. **WebSearchTool Potenziato**: supporto per flag `--fetch` e parametro `fetch_content: true` per scaricare e allegare il corpo delle prime pagine web trovate.
5. **Tool Dedicato `FetchWebPageTool`**: lettura diretta e pulita di singoli URL web via function calling o CLI `/fetch_web_page <url> [--max-chars <N>]`, con alias `read_web_page` e `web_fetch`.
6. **Integrazione & Configurazione**: aggiornamento di `tool_loader.py` con registrazione dinamica degli alias dei tool, aggiornamento di `config_template.yaml` e delle istruzioni degli agenti (`BradiBot`, `RiccBot`).
7. **Suite di Test Completa**: 27 test dedicati in `test/test_web_search_enhanced.py`, tutti superati, con 127/127 test passanti nell'intera suite del repository.

---

## 🛠️ Dettaglio delle Modifiche

### 1. Sicurezza Anti-SSRF (`tools/web_search/security.py`)
- Funzione `is_safe_url(url: str) -> tuple[bool, str]`:
  - Parsing schema (solo `http` e `https`).
  - Controllo suffissi e nomi vietati (`localhost`, `*.local`, `*.internal`, `*.lan`, `*.home.arpa`, etc.).
  - Riconoscimento IP raw con modulo standard `ipaddress`:
    - Verifica `is_loopback`, `is_private`, `is_link_local`, `is_reserved`, `is_multicast`, `is_unspecified` e `ipv4_mapped`.
  - Risoluzione DNS preventiva (`socket.getaddrinfo`) per verificare tutti gli IP su cui il dominio si risolve, sventando attacchi di DNS rebinding verso host interni.
- Funzione `validate_url_safety(url: str) -> str` e classe `SSRFSecurityError`.

### 2. Estrattore e Pulitore HTML (`tools/web_search/html_cleaner.py`)
- Classe `HTMLTextExtractor(HTMLParser)`:
  - Ignora tag irrilevanti o pericolosi (`script`, `style`, `noscript`, `nav`, `footer`, `header`, `svg`, `form`, `iframe`, ecc.).
  - Converte elementi strutturali (`h1-h6` in Markdown `#`, `<p>` in doppi a capo, `<li>` in punti elenco `- `, `<br>` in `\n`).
  - Decodifica automatica delle entità HTML (`&amp;`, `&lt;`, `&quot;`, `&nbsp;`).
- Funzione `clean_html(html_content: str, max_chars: Optional[int] = None) -> str`:
  - Normalizza spaziature e multiple linee vuote.
  - Applica il troncamento controllato a `max_chars` con suffisso:
    `"\n\n[... Contenuto troncato a {max_chars} caratteri ...]"`
  - Fornisce fallback tramite regex per gestire HTML non conforme o malformato.

### 3. Fetcher Asincrono con Cache (`tools/web_search/fetcher.py`)
- Classe `InMemoryTTLCache`:
  - Cache LRU basata su `OrderedDict` con scadenza TTL (default 15 minuti / 900s) e dimensione massima (128 voci).
- Classe `WebFetcher`:
  - Client asincrono con `User-Agent` realistico e timeout granulari (5s connect, 10s read, 15s total).
  - Gestione sicura dei reindirizzamenti (fino a 5 hop), con validazione SSRF ad ogni singolo passaggio (`next_url`) per prevenire open-redirect verso `localhost`.
  - Limite a 2 MB per payload: ispezione preliminare dell'header `Content-Length` e streaming con interruzione immediata se i chunk superano 2 MB.
  - Controllo `Content-Type` per filtrare file binari (immagini, PDF, archivi).
  - Decodifica charset automatica o con fallback UTF-8.
  - Metodo `fetch_page(url: str, max_chars: int = 4000) -> str` con cattura eccezioni e messaggi chiari (prefissati da `⚠️`).

### 4. Aggiornamento `WebSearchTool` (`tools/web_search/tool.py`)
- Eredita da `BaseTool`.
- Nome canonico `"web_search"`, alias `"search"`, `aliases = ["search", "duckduckgo", "cerca_web"]`.
- Nuovi parametri nello schema OpenAI Function Calling:
  - `query`: string (obbligatorio)
  - `fetch_content`: boolean (default: False)
  - `max_results`: integer (default: 5, range 1-10)
- Invocazione CLI tramite `parse_cli_args`:
  - Supporta query diretta (`"ricerca esempio"`)
  - Supporta flag `--fetch` / `-f`
  - Supporta flag `--max-results <N>` / `-n <N>`
  - Mantiene piena retrocompatibilità (restituisce solo `{"query": ...}` se i flag opzionali non sono specificati).
- Esecuzione:
  - Se `fetch_content: false`: restituisce titoli, link e snippet sintetici da DuckDuckGo.
  - Se `fetch_content: true`: scarica il contenuto delle prime pagine trovate e restituisce il testo formattato depurato da markup superfluo.

### 5. Nuovo Tool Dedicato: `FetchWebPageTool` (`tools/fetch_web_page/`)
- Tool autonomo in `tools/fetch_web_page/tool.py` e `__init__.py`.
- Nome canonico `"fetch_web_page"`, alias `"read_web_page"`, `aliases = ["read_web_page", "web_fetch"]`.
- Schema parametri: `url` (obbligatorio) e `max_chars` (opzionale, default 4000, max 12000).
- Supporto CLI: `/fetch_web_page <url> [--max-chars <N>]`.
- Gestione integrata SSRF e formattazione con header `=== Contenuto Estratto da: {url} ===`.

### 6. Aggiornamento `core/dispatcher/tool_loader.py`
- Rilevamento dinamico di `tool_instance.alias` e `tool_instance.aliases` per registrare automaticamente gli alias dichiarati da ciascun tool nel dizionario `dispatcher.command_aliases`.
- Aggiunta degli alias statici per `web_search` (`search`, `duckduckgo`, `cerca_web`) e `fetch_web_page` (`read_web_page`, `web_fetch`).

### 7. Configurazione & Istruzioni Agenti
- `config_template.yaml`: aggiornato il commento semantico `# <DOC:agents>` con `fetch_web_page` e i relativi alias.
- `agents/BradiBot/instructions.md`: aggiunta la sezione per la ricerca web avanzata e lettura diretta pagine.
- `agents/RiccBot/instructions.md`: aggiunta la nota sull'uso di risorse esterne per verifiche fiscali e normative.

---

## 🧪 Validazione e Test

La suite di test dedicata `test/test_web_search_enhanced.py` include 27 unit e integration test:
1. **SSRF Guard**:
   - Blocco loopback IPv4/IPv6 (`127.0.0.1`, `0.0.0.0`, `localhost`, `[::1]`).
   - Blocco subnet private RFC 1918 (`10.x`, `172.16-31.x`, `192.168.x`).
   - Blocco link-local e cloud metadata (`169.254.169.254`, `[fe80::1]`).
   - Blocco schemi non consentiti (`file://`, `ftp://`, `gopher://`).
   - Blocco suffissi interni (`.local`, `.internal`, `.lan`, `.home.arpa`).
   - Blocco domini che si risolvono tramite DNS a IP privati (DNS rebinding).
   - Autorizzazione per domini web pubblici validi (`example.com`).
2. **HTML Cleaner**:
   - Rimozione pulita di `<script>`, `<style>`, `<nav>`, `<footer>`, `<header>`, `<form>`.
   - Conversione titoli (`#`, `##`, `###`), elenchi (`- `) e ritorni a capo.
   - Decodifica entità HTML (`&amp;`, `&lt;`, `&quot;`, `&nbsp;`).
   - Troncamento esatto a `max_chars` con append del marcatore di troncamento.
   - Resilienza con stringhe vuote o HTML non valido.
3. **Web Fetcher**:
   - Estrazione da risposte 200 OK HTML.
   - Hit della cache in-memory TTL/LRU (nessuna seconda richiesta HTTP).
   - Gestione errori HTTP 404, 500, timeout di rete.
   - Rifiuto tipi di contenuto non supportati (PDF, immagini).
   - Blocco SSRF immediato prima della chiamata HTTP.
   - Blocco di reindirizzamenti non sicuri (open redirect verso `127.0.0.1`).
4. **WebSearchTool & FetchWebPageTool**:
   - Ricerca standard con snippet.
   - Ricerca con `fetch_content: true` ed estrazione corpo pagina.
   - Normalizzazione argomenti CLI con flag `--fetch`, `-n`, `--max-chars`.
   - Formattazione output ed errori.
5. **ToolDispatcher Integration**:
   - Registrazione e scoperta automatica di `web_search` e `fetch_web_page`.
   - Risoluzione di tutti gli alias (`search`, `duckduckgo`, `cerca_web`, `read_web_page`, `web_fetch`).
   - Generazione corretta dello schema Function Calling per gli agenti.

### Esito Esecuzione Test
```bash
pytest test/
127 passed in 2.99s
```
Tutti i 127 test (100 preesistenti + 27 nuovi) passano al 100% senza alcuna regressione.

---

## 💡 Note & Segnalazioni Tecniche (Fuori Scope)

1. **Gestione Pagine SPA / Javascript-Heavy**:
   - L'estrattore attuale si basa su richieste HTTP pure (`httpx`) e parser HTML standard, garantendo velocità elevata (~50-150ms) e zero dipendenze pesanti.
   - Siti web che renderizzano l'intero contenuto esclusivamente lato client tramite framework SPA (React, Vue, Angular) senza Server-Side Rendering (SSR) restituiranno solo il payload HTML iniziale (spesso un div vuoto come `<div id="root"></div>`).
   - *Possibile evoluzione futura (fuori scope per M2.6)*: valutare un fallback opzionale verso un browser headless leggero (es. Playwright headless o Chromium sidecar) limitatamente a pagine che non producono testo utile, qualora diventi un'esigenza frequente per gli agenti.

2. **DuckDuckGo Rate-Limiting & Upstream Provider**:
   - La libreria `ddgs` (DuckDuckGo Search) invoca l'interfaccia pubblica web di DuckDuckGo. In caso di molteplici ricerche consecutive ravvicinate in scenari ad alto carico, DuckDuckGo potrebbe applicare un temporaneo rate-limit o captchas.
   - Il caching introdotto in `WebFetcher` attenua questo problema per il fetch dei contenuti delle pagine, ma non per le chiamate a `DDGS().text()`.
   - *Possibile evoluzione futura (fuori scope per M2.6)*: valutare il caching delle query di ricerca `DDGS` stesse con un breve TTL (es. 5 minuti) o l'integrazione di motori di ricerca alternativi di backup (es. SearXNG, Brave Search API).

3. **Dimensione Cache In-Memory e Process Lifecycle**:
   - La cache in-memory `InMemoryTTLCache` risiede nel processo Python runtime. Quando il bot o l'engine viene riavviato, la cache riparte vuota. Per il caso d'uso attuale di CecioClaw (sessioni interattive e consultazioni veloci) questo comportamento è ottimale e privo di overhead di I/O.
