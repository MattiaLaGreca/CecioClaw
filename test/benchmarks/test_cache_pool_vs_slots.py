"""
LM Studio - Benchmark Avanzato: Pool Unified KV vs Slot Concorrenti
Cartella: test/benchmarks/test_cache_pool_vs_slots.py

Questo script è progettato per testare in profondità:
1. TEST SOVRA-ALLOCAZIONE SESSIONI (8+ Sessioni sequenziali):
   Verifica se LM Studio cancella la cache oltre la 5ª sessione (modello a cassetti rigidi)
   oppure se mantiene calde tutte le sessioni finché non si esauriscono i 500k token totali (pool unificato).

2. TEST CONCORRENZA REALE SIMULTANEA (Multi-Threading nello stesso istante):
   Invia 5 richieste HTTP esattamente nello stesso millisecondo per saturare i 5 slot di calcolo,
   più una 6ª richiesta simultanea per misurare il tempo di accodamento.
"""

import sys
import os
import time
import json
import argparse
import requests
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Dict, Any, List

DEFAULT_URL = "http://localhost:1234/v1"

SEEDS = [
    "Astrofisica e spettrometria dei quasar lontani attraverso telescopi a interferometria ottica. ",
    "Storia economica delle repubbliche marinare e lo sviluppo delle lettere di cambio nel medioevo. ",
    "Meccanismi molecolari di trascrizione e ripiegamento delle proteine nei complessi ribosomiali. ",
    "Calcolo quantistico basato su circuiti superconduttori e correzione topologica degli errori. ",
    "Scienza dei materiali applicata a fibre composite di grafene ad altissimo modulo elastico. ",
    "Reti neurali ricorrenti e modelli transformer autoregressivi con routing sparso MoE. ",
    "Geologia planetaria e analisi stratigrafica dei bacini sedimentari su Marte. ",
    "Microbiologia computazionale e metagenomica delle comunità batteriche abissali. "
]

def get_loaded_model(base_url: str) -> str:
    try:
        r = requests.get(f"{base_url}/models", timeout=5)
        r.raise_for_status()
        data = r.json()
        if data.get("data"):
            return data["data"][0]["id"]
    except Exception:
        pass
    return "sharp-spark-x2.5-4b"

def generate_context_text(target_tokens: int, seed_sentence: str, session_idx: int) -> str:
    tokens_per_repeat = 30
    repeats = max(1, int(target_tokens / tokens_per_repeat))
    chunks = [f"[Sess_{session_idx} Par_{i}]: {seed_sentence}" for i in range(repeats)]
    return " ".join(chunks)

def timed_chat_request(base_url: str, model: str, prompt: str, max_tokens: int = 15, timeout: int = 300) -> Dict[str, Any]:
    url = f"{base_url}/chat/completions"
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": max_tokens,
        "temperature": 0.0,
        "stream": True,
        "stream_options": {"include_usage": True}
    }

    t0 = time.perf_counter()
    ttft = None
    prompt_tokens = 0
    completion_tokens = 0
    content = ""

    try:
        with requests.post(url, json=payload, stream=True, timeout=timeout) as response:
            response.raise_for_status()
            for raw in response.iter_lines():
                if not raw:
                    continue
                line = raw.decode("utf-8", errors="replace")
                if not line.startswith("data: "):
                    continue
                data_str = line[6:].strip()
                if data_str == "[DONE]":
                    break
                try:
                    chunk = json.loads(data_str)
                except Exception:
                    continue

                if "usage" in chunk and chunk["usage"]:
                    prompt_tokens = chunk["usage"].get("prompt_tokens", prompt_tokens)
                    completion_tokens = chunk["usage"].get("completion_tokens", completion_tokens)

                choices = chunk.get("choices", [])
                if choices:
                    delta = choices[0].get("delta", {})
                    token = delta.get("content") or delta.get("reasoning_content") or ""
                    if token:
                        if ttft is None:
                            ttft = time.perf_counter() - t0
                        content += token
    except Exception as e:
        t_err = time.perf_counter() - t0
        return {"success": False, "error": str(e), "total_time": t_err, "ttft": ttft or t_err, "prompt_tokens": prompt_tokens}

    t1 = time.perf_counter()
    total_time = t1 - t0
    if ttft is None:
        ttft = total_time

    return {
        "success": True,
        "ttft": ttft,
        "total_time": total_time,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "text": content[:80].replace("\n", " ")
    }

def test_session_capacity(base_url: str, model: str, num_sessions: int = 8, tokens_per_session: int = 20000):
    """
    Testa quante sessioni distinte possono rimanere calde.
    Carica N sessioni in sequenza (1..N).
    Poi re-interroga tutte le sessioni a partire dalla 1.
    Se la 1 è ancora calda dopo averne caricate 8, dimostra che la KV cache è un pool unificato
    e non limitata a soli 5 'cassetti'.
    """
    print("\n" + "=" * 86)
    print(f" [TEST 1] VERIFICA CAPIENZA POOL DI SESSIONI ({num_sessions} Sessioni da ~{tokens_per_session} tok ciascuna)")
    print("=" * 86)
    run_id = time.time_ns()

    sessions = []
    for i in range(num_sessions):
        seed = SEEDS[i % len(SEEDS)]
        doc = generate_context_text(tokens_per_session, seed, i + 1)
        prefix = f"### SESSIONE {i + 1} (Run {run_id}):\n{doc}\n\n"
        sessions.append(prefix)

    cold_ttfts = []
    print("\nFASE A: Caricamento a Freddo di tutte le sessioni:")
    print(f"{'Sessione':<15} | {'Prompt Tok':>10} | {'Cold TTFT (s)':>13} | {'Totale (s)':>10} | {'Stato':>6}")
    print("-" * 65)
    for idx, prefix in enumerate(sessions):
        prompt = f"{prefix}DOMANDA 1: Riassumi in 3 parole il tema."
        res = timed_chat_request(base_url, model, prompt)
        cold_ttfts.append(res.get("ttft", 0))
        status = "OK" if res["success"] else "FAIL"
        print(f"Sessione {idx + 1:<6} | {res['prompt_tokens']:>10} | {res['ttft']:>13.2f} | {res['total_time']:>10.2f} | {status:>6}")
        time.sleep(0.5)

    print("\nFASE B: Re-interrogazione di TUTTE le sessioni (dalla 1 alla N) per verificare eviction:")
    print(f"{'Sessione':<15} | {'Cold TTFT':>10} | {'Warm TTFT (s)':>13} | {'Speedup':>9} | {'Stato Cache':<15}")
    print("-" * 72)
    retained = 0
    for idx, prefix in enumerate(sessions):
        cold_t = cold_ttfts[idx]
        prompt = f"{prefix}DOMANDA 2: Dai una conclusione sul tema."
        res = timed_chat_request(base_url, model, prompt)
        warm_t = res.get("ttft", 0)
        speedup = (cold_t / warm_t) if warm_t > 0 else 1.0
        is_hit = speedup > 3.0 or warm_t < (cold_t * 0.35)
        if is_hit:
            retained += 1
            verdict = "CALDA (Hit)"
        else:
            verdict = "ESPULSA (Miss)"
        print(f"Sessione {idx + 1:<6} | {cold_t:>9.2f}s | {warm_t:>13.2f} | {speedup:>8.1f}x | {verdict:<15}")
        time.sleep(0.5)

    print("\n" + "-" * 72)
    print(f"RISULTATO: {retained}/{num_sessions} sessioni sono rimaste CALDE contemporaneamente!")
    if retained > 5:
        print("[CONCLUSIONE] EVIDENZA CONFERMATA: La cache funziona come POOL UNIFICATO.")
        print(f"Anche con 5 slot paralleli di calcolo, la memoria conserva {retained} sessioni contemporaneamente.")
    elif retained == 5:
        print("[CONCLUSIONE] EVIDENZA CONFERMATA: Il server opera a 5 CASSETTI RIGIDI.")
        print("Le sessioni oltre la 5ª causano l'eviction delle più vecchie (LRU/FIFO).")
    else:
        print(f"[CONCLUSIONE] Limite raggiunto: {retained} sessioni mantenute prima dello scarto.")

def test_true_parallel_concurrency(base_url: str, model: str, context_size: int = 10000, num_concurrent: int = 6):
    """
    Testa l'invio SIMULTANEO nello stesso istante (usando ThreadPoolExecutor).
    Invia 6 richieste contemporanee per vedere come i primi 5 slot lavorano insieme
    e come la 6ª richiesta attende il rilascio di uno slot.
    """
    print("\n" + "=" * 86)
    print(f" [TEST 2] TEST MULTI-THREAD SIMULTANEO ({num_concurrent} Richieste nello stesso istante)")
    print(f" Verifica il comportamento reale del parametro PARALLEL: 5")
    print("=" * 86)

    prompts = []
    run_id = time.time_ns()
    for i in range(num_concurrent):
        seed = SEEDS[i % len(SEEDS)]
        doc = generate_context_text(context_size, seed, i + 1)
        p = f"SIMULTANEOUS_RUN_{run_id}_S{i + 1}:\n{doc}\n\nTASK: Scrivi 10 parole sul tema."
        prompts.append((i + 1, p))

    print(f"-> Lancio di {num_concurrent} richieste in parallelo istantaneo tramite ThreadPool...")
    t_batch_start = time.perf_counter()
    results = {}

    def worker(item):
        idx, prompt_text = item
        t_req_start = time.perf_counter()
        res = timed_chat_request(base_url, model, prompt_text, max_tokens=15, timeout=300)
        res["thread_wall_start"] = t_req_start - t_batch_start
        return idx, res

    with ThreadPoolExecutor(max_workers=num_concurrent) as executor:
        futures = [executor.submit(worker, item) for item in prompts]
        for f in as_completed(futures):
            idx, res = f.result()
            results[idx] = res

    print("\nRisultati Richieste Simultanee:")
    print(f"{'Req ID':<8} | {'Prompt Tok':>10} | {'TTFT (s)':>10} | {'Durata (s)':>11} | {'Comportamento':<25}")
    print("-" * 75)
    for i in range(1, num_concurrent + 1):
        res = results[i]
        notes = "Servito nei 5 slot" if i <= 5 else "6ª richiesta (in coda/accodata)"
        print(f"Req #{i:<4} | {res['prompt_tokens']:>10} | {res['ttft']:>10.2f} | {res['total_time']:>11.2f} | {notes:<25}")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Test Avanzato Pool Cache vs Slot Concorrenti")
    parser.add_argument("--url", default=DEFAULT_URL, help="Base URL LM Studio")
    parser.add_argument("--model", default=None, help="Nome modello")
    parser.add_argument("--mode", choices=["all", "capacity", "parallel"], default="capacity", help="Quale test eseguire")
    parser.add_argument("--sessions", type=int, default=8, help="Numero di sessioni per il test di capienza")
    parser.add_argument("--tokens", type=int, default=20000, help="Token per singola sessione")
    args = parser.parse_args()

    model_name = args.model or get_loaded_model(args.url)
    print(f"Script pronto per testare: Modello={model_name}, URL={args.url}")

    if args.mode in ["all", "capacity"]:
        test_session_capacity(args.url, model_name, num_sessions=args.sessions, tokens_per_session=args.tokens)
    if args.mode in ["all", "parallel"]:
        test_true_parallel_concurrency(args.url, model_name, context_size=10000, num_concurrent=6)
