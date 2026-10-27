# Inference Monitor — PC & LLM Analytics Suite

> **Dashboard indipendente di telemetria hardware e monitoraggio inferenza in tempo reale**, pensata per operare in parallelo con **CecioClaw** e server locali come **LM Studio**, **llama.cpp** e **Ollama** senza toccare in alcun modo il codice o la configurazione di CecioClaw.

---

## 💡 Come Funziona (Sniffing Non-Invasivo)

**Inference Monitor** non richiede alcuna modifica a CecioClaw né reindirizzamenti di porta:
1. **Sniffing di LM Studio**: monitora in background il log del server di LM Studio (`~/.lmstudio/server-logs/...`) estraendo in tempo reale token di prompt, velocità di prefill (tok/s), latenza al primo token (TTFT), token generati, velocità di decodifica (tok/s) e riutilizzo della KV cache (*graphs reused*).
2. **Correlazione con CecioClaw**: quando viene rilevata un'inferenza, il monitor legge contemporaneamente i log di esecuzione di CecioClaw (`logs/run_*`), associando automaticamente alla chiamata:
   - Nome dell'agente attivo (`TalpaBot`, `RiccBot`, `BradiBot`, ecc.)
   - Prompt dell'utente
   - Tool eseguiti durante il turno (`read_file`, `web_search`, `finanza`, ecc.)
   - Blocco di ragionamento/thinking espandibile
3. **Telemetria Hardware in Tempo Reale**: interroga direttamente le risorse del PC (GPU AMD Radeon RX 9060 XT VRAM dedicata, carico %, temperatura, potenza, CPU Ryzen 5 5600, RAM di sistema e Disk I/O).

---

## 🖥️ Sezioni della Dashboard

- **Live Monitor (HUD Principale)**:
  - Stato dell'engine di inferenza (*Idle*, *Prefill*, *Generating*) con barra di avanzamento e velocità istantanea.
  - **8 Sparklines in tempo reale**: Speed (Decode & Prefill tok/s), carico GPU, VRAM utilizzata, temperatura GPU, Power (W), PCIe, CPU (%), Disk read (MB/s).
  - **Context & Memory Gauge**: indicatore circolare a 270° dell'occupazione del contesto, VRAM dedicata e RAM.
  - **Mini-tabella esecuzioni recenti**: ultime chiamate catturate in tempo reale.
- **Runs & History**:
  - Tabella completa e ricercabile di tutte le chiamate catturate.
  - **Ispettore dettagliato (Modal)**: cliccando su *Inspect* viene aperta la scheda analitica con:
    - Agente CecioClaw e modello
    - Statistiche di velocità (tok/s decode, tok/s prefill, TTFT, durata totale, token prompt/output)
    - Chip dei tool eseguiti
    - Prompt dell'utente
    - Blocco di ragionamento (*Thinking*)
    - Risposta dell'assistente
    - Log grezzo dell'evento
- **Playground**:
  - Console di test rapida per inviare prompt al modello locale e verificare la risposta in streaming direttamente dal browser.
- **System & Models**:
  - Dettagli hardware del PC e modelli rilevati.
  - **Pulsante Free VRAM**: svuota all'istante la memoria video della GPU tramite le API native di LM Studio.

---

## 🚀 Avvio Rapido

### 1. Avvio su Windows
Doppio clic su `run.bat` o da terminale:
```cmd
cd c:\Users\matti\Desktop\CecioClaw\inference_monitor
run.bat
```

### 2. Avvio su Linux / macOS
```bash
cd inference_monitor
chmod +x run.sh
./run.sh
```

Apri il browser su:  
👉 **[http://127.0.0.1:8055](http://127.0.0.1:8055)**
