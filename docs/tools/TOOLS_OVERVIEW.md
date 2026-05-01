# Gestione Tool - Panoramica Generale

## Introduzione

Il sistema di gestione tool di CecioClaw fornisce un framework estensibile e modularizzato per registrare, validare ed eseguire strumenti (tool) che possono essere richiamati dagli agenti AI.

## Obiettivi del Sistema

- **Separazione dei Compiti**: Dispatcher e tool sono completamente separati
- **Estensibilità**: Aggiungere nuovi tool non richiede modifiche al dispatcher
- **Robustezza**: Validazione e error handling centralizzati
- **Flessibilità**: Supporto per tool in linguaggi diversi (Python, JavaScript, Batch, etc.)
- **Tracciabilità**: Logging dettagliato di tutte le operazioni

## Componenti Principali

### 1. ToolDispatcher (`tools/dispatcher.py`)
Centro nevralgico del sistema che:
- Gestisce il registry dei tool
- Carica dinamicamente i tool dai moduli
- Esegue i tool su richiesta
- Valida configurazioni e argomenti
- Gestisce alias di comando

### 2. Moduli Tool Dedicati
Ogni tool risiede in una cartella con struttura standardizzata:
```
tools/tool_name/
├── __init__.py       # Esporta la classe principale
├── tool.py          # Implementazione principale
└── [assets]/        # Script supporto (js, cmd, etc.)
```

### 3. Tool Registry
Mappa centralizzata di tutti i tool registrati nel dispatcher con:
- Nome del tool
- Funzione callable
- Configurazione (gate_pause, descrizione, parametri)

## Flusso di Esecuzione

```
┌─────────────────────────────────────────────────────────┐
│ Richiesta di Esecuzione Tool                             │
│ (da agente o comando diretto)                            │
└────────────────────┬────────────────────────────────────┘
                     │
                     ▼
        ┌────────────────────────┐
        │ ToolDispatcher         │
        │ execute_tool()         │
        │ execute_direct()       │
        └────────────┬───────────┘
                     │
        ┌────────────▼───────────────┐
        │ Validazione Argomenti      │
        │ Lookup nel Registry        │
        └────────────┬───────────────┘
                     │
        ┌────────────▼──────────────────────┐
        │ Tool Instance                      │
        │ execute(args, agent)               │
        └────────────┬──────────────────────┘
                     │
        ┌────────────▼─────────────────────┐
        │ Esecuzione e Gestione Errori      │
        │ Logging dell'operazione           │
        └────────────┬─────────────────────┘
                     │
                     ▼
        ┌──────────────────────────┐
        │ Ritorno del Risultato    │
        │ (stringa)                │
        └──────────────────────────┘
```

## Concetti Chiave

### Tool
Interfaccia standardizzata che:
- Eredita una classe base (o implementa il protocollo)
- Implementa metodo `async execute(args: List[str], agent: str) -> str`
- Gestisce i propri errori e logging
- Supporta argomenti variabili

### Tool Registry
Dizionario mantenuto dal dispatcher che associa:
- **Nome del tool** (stringa) → **ToolConfig** (classe dataclass)

### ToolConfig
Informazioni di configurazione di un tool:
- `name`: identificatore univoco
- `func`: funzione asincrona callable
- `gate_pause`: se richiede conferma prima dell'esecuzione
- `description`: descrizione leggibile
- `parameters`: schema dei parametri (OpenAI-compatible)

### Alias di Comando
Mappatura di comandi brevi a nomi di tool:
```python
command_aliases = {
    "search": "web_search",
    "summarize": "_summarize_session",
}
```
Consente: `/search query` → esecuzione di `web_search`

## Modalità di Esecuzione

### 1. Esecuzione Diretta (Command-based)
L'agente esegue un comando diretto:
```
/search my query
```
- Parsed da `execute_direct()`
- Risolve alias di comando
- Esegue il tool corrispondente

### 2. Esecuzione da Tool Call (AI-generated)
Il modello AI genera una tool call:
```json
{
  "name": "web_search",
  "arguments": {"query": "my query"}
}
```
- Eseguita da `execute_tool()`
- Validazione della struttura
- Lookup nel registry
- Esecuzione con argomenti

## Gestione Errori

Il sistema implementa due livelli di gestione errori:

### Livello Dispatcher
- Validazione di configurazione e registry
- Intercetta errori durante l'esecuzione
- Cattura eccezioni specifiche

### Livello Tool
- Gestione errori interni
- Logging dettagliato
- Ritorno di messaggi di errore chiari

## Logging

Il sistema utilizza logging strutturato:
- **Logger principale**: `cecioclaw.tools`
- **Logger tool**: `cecioclaw.tools.{tool_name}`
- **Livelli**: DEBUG, INFO, WARNING, ERROR
- **Tracciamento**: Agente, tool, parametri, risultati

## File di Documentazione

La documentazione è organizzata in più file:

| File | Contenuto |
|------|----------|
| [TOOLS_OVERVIEW.md](TOOLS_OVERVIEW.md) | Questa panoramica |
| [TOOLS_ARCHITECTURE.md](TOOLS_ARCHITECTURE.md) | Architettura dettagliata e diagrammi |
| [TOOLS_DISPATCHER.md](TOOLS_DISPATCHER.md) | Funzionamento del dispatcher |
| [TOOLS_CREATION.md](TOOLS_CREATION.md) | Guida per creare nuovi tool |
| [TOOLS_EXAMPLES.md](TOOLS_EXAMPLES.md) | Esempi pratici e casi d'uso |

## Passi Successivi

- Per capire come creare un nuovo tool, vedi [TOOLS_CREATION.md](TOOLS_CREATION.md)
- Per dettagli sull'architettura, vedi [TOOLS_ARCHITECTURE.md](TOOLS_ARCHITECTURE.md)
- Per esempi di implementazione, vedi [TOOLS_EXAMPLES.md](TOOLS_EXAMPLES.md)
