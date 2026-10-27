"""
LM Studio - 5-Slot Memory Concurrency & KV Cache Residency Benchmark
Verifica se tutti e 5 gli slot paralleli mantengono in memoria il rispettivo contesto contemporaneamente.
"""

import sys
import os
import time
import json
import argparse
import requests
from typing import Dict, Any, List

DEFAULT_URL = "http://localhost:1234/v1"

TOPIC_SEEDS = [
    ("Slot 1 - Spazio & Astrofisica", "In deep space astrophysics, radio telescopes survey relativistic jets emitted by supermassive black holes across distant galaxy clusters. "),
    ("Slot 2 - Storia & Commercio", "During renaissance Venice, international maritime contracts and merchant banking guilds developed sophisticated double-entry bookkeeping systems. "),
    ("Slot 3 - Biologia Molecolare", "In cellular biology, ribosomal translation mechanisms convert messenger RNA sequences into folded polypeptide chains and active enzymes. "),
    ("Slot 4 - Fisica Quantistica", "Quantum computing architectures leverage superconducting qubits and microwave pulses to generate entanglements in decoherence-free subspaces. "),
    ("Slot 5 - Ingegneria & Materiali", "Structural engineering analyzes high-strength carbon fiber composites subjected to tensile stress and dynamic aerodynamic fatigue cycles. "),
    ("Slot 6 - [EXTRA TEST EVICTION]", "Artificial intelligence neural architectures optimize sparse mixture of experts routing tokens through specialized feed-forward layers. ")
]

def get_loaded_model(base_url: str) -> str:
    url = f"{base_url}/models"
    try:
        r = requests.get(url, timeout=10)
        r.raise_for_status()
        data = r.json()
        models = data.get("data", [])
        if models:
            return models[0]["id"]
    except Exception:
        pass
    return "sharp-spark-x2.5-4b"

def generate_context_text(target_tokens: int, seed_sentence: str, slot_id: int) -> str:
    # circa 30 token per ripetizione
    tokens_per_repeat = 30
    repeats = max(1, int(target_tokens / tokens_per_repeat))
    chunks = [f"[Slot {slot_id} - Paragrafo {i}]: {seed_sentence}" for i in range(repeats)]
    return " ".join(chunks)

def stream_request(base_url: str, model: str, prompt: str, max_tokens: int = 15, timeout: int = 600) -> Dict[str, Any]:
    url = f"{base_url}/chat/completions"
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": max_tokens,
        "temperature": 0.0,
        "stream": True,
        "stream_options": {"include_usage": True}
    }

    t_start = time.perf_counter()
    ttft = None
    prompt_tokens = 0
    completion_tokens = 0
    full_output = ""

    try:
        with requests.post(url, json=payload, stream=True, timeout=timeout) as resp:
            resp.raise_for_status()
            for raw_line in resp.iter_lines():
                if not raw_line:
                    continue
                line = raw_line.decode("utf-8", errors="replace")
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
                            ttft = time.perf_counter() - t_start
                        full_output += token

    except Exception as e:
        t_err = time.perf_counter() - t_start
        return {"success": False, "error": str(e), "total_time": t_err, "ttft": ttft or t_err, "prompt_tokens": prompt_tokens}

    t_end = time.perf_counter()
    total_time = t_end - t_start
    if ttft is None:
        ttft = total_time

    return {
        "success": True,
        "ttft": ttft,
        "total_time": total_time,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "output": full_output[:100].replace("\n", " ")
    }

def run_5_slot_concurrency_test(base_url: str, model: str, context_size: int = 25000, test_eviction: bool = True):
    print("=" * 86)
    print(" TEST CONCORRENZA MEMORIA SU TUTTI E 5 GLI SLOT - LM STUDIO")
    print(f" Modello: {model} | Server: {base_url}")
    print(f" Dimensione target per singolo slot: ~{context_size} token")
    print(f" Memoria cumulativa stimata per i 5 slot: ~{context_size * 5:,} token")
    print("=" * 86)

    session_id = time.time_ns()
    slot_contexts = {}

    # Genera i documenti per i 5 slot
    for i in range(5):
        slot_num = i + 1
        name, seed = TOPIC_SEEDS[i]
        doc = generate_context_text(context_size, seed, slot_num)
        prefix = f"### SESSIONE {slot_num} ({session_id}) - {name}\n{doc}\n\n"
        slot_contexts[slot_num] = {
            "name": name,
            "prefix": prefix
        }

    # FASE 1: Caricamento a Freddo
    print("\n[FASE 1] POPOLAMENTO A FREDDO DEI 5 SLOT (1 -> 5)")
    print("-" * 86)
    print(f"{'Slot':<32} | {'Prompt Tok':>10} | {'Cold TTFT (s)':>13} | {'Totale (s)':>10} | {'Stato':>6}")
    print("-" * 86)

    cold_stats = {}
    for slot_num in range(1, 6):
        info = slot_contexts[slot_num]
        prompt = f"{info['prefix']}DOMANDA 1: Riassumi in tre parole il tema principale di questa sessione."
        res = stream_request(base_url, model, prompt)
        cold_stats[slot_num] = res
        if res["success"]:
            print(f"{info['name']:<32} | {res['prompt_tokens']:>10} | {res['ttft']:>13.2f} | {res['total_time']:>10.2f} | OK")
        else:
            print(f"{info['name']:<32} | {'ERR':>10} | {res['ttft']:>13.2f} | {res['total_time']:>10.2f} | FAIL")
        time.sleep(0.5)

    # FASE 2: Round-Robin Warm Verification (1 -> 5)
    print("\n[FASE 2] VERIFICA RESIDENZA IN MEMORIA (Round-Robin: 1 -> 5)")
    print("Obiettivo: Verificare se lo Slot 1 (e tutti i successivi) sono ANCORA caldi in VRAM/RAM.")
    print("-" * 86)
    print(f"{'Slot':<32} | {'Prompt Tok':>10} | {'Warm TTFT (s)':>13} | {'Speedup':>9} | {'Verdetto':<15}")
    print("-" * 86)

    warm_stats = {}
    resident_count = 0
    for slot_num in range(1, 6):
        info = slot_contexts[slot_num]
        cold_ttft = cold_stats[slot_num]["ttft"]
        prompt = f"{info['prefix']}DOMANDA 2: Fornisci una conclusione sintetica basata su questo contesto."
        res = stream_request(base_url, model, prompt)
        warm_stats[slot_num] = res

        if res["success"]:
            speedup = cold_ttft / res["ttft"] if res["ttft"] > 0 else 1.0
            is_resident = speedup > 3.0 or res["ttft"] < (cold_ttft * 0.3)
            if is_resident:
                resident_count += 1
                verdict = "RESIDENTE (Hit)"
            else:
                verdict = "ESPULSO (Miss)"
            print(f"{info['name']:<32} | {res['prompt_tokens']:>10} | {res['ttft']:>13.2f} | {speedup:>8.1f}x | {verdict:<15}")
        else:
            print(f"{info['name']:<32} | {'ERR':>10} | {res['ttft']:>13.2f} | {'N/A':>9} | ERROR")
        time.sleep(0.5)

    print("\n" + "=" * 86)
    print(f" RISULTATO CONCORRENZA: {resident_count}/5 SLOT ANCORA RESIDENTI IN MEMORIA!")
    if resident_count == 5:
        print(" [OTTIMO] Tutti e 5 gli slot mantengono la KV cache concorrentemente senza alcuno sfratto!")
    elif resident_count > 0:
        print(f" [PARZIALE] {resident_count} slot sono rimasti in memoria, i restanti hanno subito ricalcolo.")
    else:
        print(" [FALLITO] Nessuno slot concorrente mantenuto in memoria.")
    print("=" * 86)

    # FASE 3: Test Eviction con Slot 6
    if test_eviction:
        print("\n[FASE 3 - EXTRA] TEST EVICTION: INSERIMENTO 6° CONTESTO OLTRE IL LIMITE (PARALLEL: 5)")
        print("Obiettivo: Testare quale slot viene espulso (es. FIFO o LRU) quando si richiede un 6° contesto.")
        name_6, seed_6 = TOPIC_SEEDS[5]
        doc_6 = generate_context_text(context_size, seed_6, 6)
        prefix_6 = f"### SESSIONE 6 ({session_id}) - {name_6}\n{doc_6}\n\n"
        prompt_6 = f"{prefix_6}DOMANDA 1: Riassumi questo nuovo tema in tre parole."
        
        print("-> Caricamento Slot 6...")
        res_6 = stream_request(base_url, model, prompt_6)
        print(f"   Slot 6 caricato in {res_6['ttft']:.2f}s (Prompt: {res_6['prompt_tokens']} tok).")

        print("-> Verifica se Slot 1 è stato espulso (LRU eviction)...")
        prompt_1_check = f"{slot_contexts[1]['prefix']}DOMANDA 3: Verifica se lo Slot 1 è ancora caldo o ricalcola."
        res_1_check = stream_request(base_url, model, prompt_1_check)
        cold_1 = cold_stats[1]["ttft"]
        if res_1_check["ttft"] > (cold_1 * 0.7):
            print(f"   [CONFERMATO] Slot 1 espulso! TTFT tornato a {res_1_check['ttft']:.2f}s (era {warm_stats[1]['ttft']:.2f}s a caldo).")
            print("   Dimostrazione: LM Studio gestisce rigorosamente 5 slot concorrenti con eviction LRU/FIFO.")
        else:
            print(f"   Slot 1 ancora caldo ({res_1_check['ttft']:.2f}s)! LM Studio conserva memoria su più sessioni.")

    # Salvataggio risultati
    out_file = "test/benchmarks/slot_concurrency_results.json"
    results = {
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "model": model,
        "context_size_target": context_size,
        "resident_slots_count": resident_count,
        "total_slots": 5,
        "cold_stats": cold_stats,
        "warm_stats": warm_stats
    }
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2, ensure_ascii=False)
    print(f"\n[+] Risultati salvati in: {out_file}")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Test Concorrenza 5 Slot LM Studio")
    parser.add_argument("--url", default=DEFAULT_URL, help="Base URL di LM Studio")
    parser.add_argument("--model", default=None, help="Modello da testare")
    parser.add_argument("--context-size", type=int, default=20000, help="Dimensione token per singolo slot (default: 20000)")
    parser.add_argument("--no-eviction", action="store_true", help="Disabilita il test del 6° slot")
    args = parser.parse_args()

    model_name = args.model or get_loaded_model(args.url)
    run_5_slot_concurrency_test(args.url, model_name, context_size=args.context_size, test_eviction=not args.no_eviction)
