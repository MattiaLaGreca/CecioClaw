"""
LM Studio Stress Test & Benchmark Suite
- Context Scaling Benchmark (fino a 100k token)
- KV Cache Reuse Verification (Cold vs Warm vs Partial)
- Context Switching Benchmark (Ping-pong tra sessioni distinte)
"""

import sys
import os
import time
import json
import argparse
import requests
from typing import Dict, Any, List, Optional, Tuple

DEFAULT_URL = "http://localhost:1234/v1"

# Base text blocks to build large contexts
LOREM_SENTENCE = (
    "In deep space exploration, autonomous multi-agent systems coordinate complex navigation, "
    "telemetry analysis, resource allocation, and fault tolerance across distributed sensor networks. "
)

HISTORICAL_SENTENCE = (
    "During the renaissance era in Mediterranean cities, maritime commerce established complex banking systems, "
    "double-entry bookkeeping, and legal maritime contracts that formed modern international trade. "
)

def get_loaded_model(base_url: str) -> str:
    """Fetch the active model id from LM Studio."""
    url = f"{base_url}/models"
    try:
        r = requests.get(url, timeout=10)
        r.raise_for_status()
        data = r.json()
        models = data.get("data", [])
        if models:
            return models[0]["id"]
    except Exception as e:
        print(f"[!] Errore recupero modelli da {url}: {e}")
    return "sharp-spark-x2.5-4b"

def generate_text_of_approx_tokens(num_tokens: int, seed_sentence: str = LOREM_SENTENCE) -> str:
    """
    Approssimazione: 1 parola ~ 1.3 token, la nostra sentence ha ~25 parole ~ 32 token.
    Ripetiamo la frase per avvicinarci al numero di token desiderato.
    """
    # Misura empirica: circa 30 token per frase
    tokens_per_repeat = 30
    repeats = max(1, int(num_tokens / tokens_per_repeat))
    # Aggiungiamo un prefisso numerato per evitare compressioni banali se applicabili
    chunks = [f"[Block {i}]: {seed_sentence}" for i in range(repeats)]
    return " ".join(chunks)

def stream_chat_completion(
    base_url: str,
    model: str,
    messages: List[Dict[str, str]],
    max_tokens: int = 30,
    temperature: float = 0.0,
    timeout: int = 600
) -> Dict[str, Any]:
    """
    Esegue una richiesta streaming a /chat/completions e calcola con precisione:
    - Time To First Token (TTFT)
    - Total Time
    - Generation Time
    - Prompt Tokens (da usage)
    - Completion Tokens
    - Prefill Speed (tokens/s)
    - Decode Speed (tokens/s)
    """
    url = f"{base_url}/chat/completions"
    payload = {
        "model": model,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "stream": True,
        "stream_options": {"include_usage": True}
    }

    t_start = time.perf_counter()
    ttft = None
    chunks_received = 0
    full_content = ""
    prompt_tokens = 0
    completion_tokens = 0

    try:
        with requests.post(url, json=payload, stream=True, timeout=timeout) as response:
            response.raise_for_status()
            for raw_line in response.iter_lines():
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
                except json.JSONDecodeError:
                    continue

                # Check usage if present
                if "usage" in chunk and chunk["usage"]:
                    u = chunk["usage"]
                    prompt_tokens = u.get("prompt_tokens", prompt_tokens)
                    completion_tokens = u.get("completion_tokens", completion_tokens)

                choices = chunk.get("choices", [])
                if choices:
                    delta = choices[0].get("delta", {})
                    # reasoning o content
                    text_piece = delta.get("content") or delta.get("reasoning_content") or ""
                    if text_piece:
                        if ttft is None:
                            ttft = time.perf_counter() - t_start
                        chunks_received += 1
                        full_content += text_piece

    except Exception as e:
        t_err = time.perf_counter() - t_start
        return {
            "success": False,
            "error": str(e),
            "total_time": t_err,
            "ttft": ttft or t_err,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens
        }

    t_end = time.perf_counter()
    total_time = t_end - t_start
    if ttft is None:
        ttft = total_time

    decode_time = max(0.001, total_time - ttft)
    # Se completion_tokens non è arrivato da usage, stimiamo da chunks
    if completion_tokens == 0:
        completion_tokens = max(1, chunks_received)

    prefill_speed = (prompt_tokens / ttft) if (prompt_tokens > 0 and ttft > 0) else 0.0
    decode_speed = (completion_tokens / decode_time) if decode_time > 0 else 0.0

    return {
        "success": True,
        "ttft": ttft,
        "total_time": total_time,
        "decode_time": decode_time,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "prefill_speed": prefill_speed,
        "decode_speed": decode_speed,
        "sample_output": full_content[:150].replace("\n", " ")
    }

def run_context_scaling_test(base_url: str, model: str, token_steps: List[int], gen_tokens: int = 25) -> List[Dict[str, Any]]:
    print("\n" + "="*80)
    print(" [FASE 1] TEST VELOCITÀ CONTESTI SCALABILI (Fino a 100k token)")
    print("="*80)
    print(f"Modello: {model}")
    print(f"Step configurati: {token_steps}")
    print(f"Token generati per step: {gen_tokens}\n")

    results = []
    print(f"{'Target Tok':>10} | {'Prompt Tok':>10} | {'TTFT (s)':>9} | {'Prefill (t/s)':>14} | {'Decode (t/s)':>13} | {'Totale (s)':>10} | {'Stato':>7}")
    print("-" * 88)

    for target in token_steps:
        # Genera testo unico per evitare cache hit precedenti
        unique_marker = f"Unique Run ID {time.time_ns()} - Context Target {target}."
        body_text = generate_text_of_approx_tokens(target, seed_sentence=LOREM_SENTENCE)
        prompt = f"{unique_marker}\n\nDOCUMENT:\n{body_text}\n\nTASK: In 5 words, summarize what this document describes."

        messages = [{"role": "user", "content": prompt}]
        res = stream_chat_completion(base_url, model, messages, max_tokens=gen_tokens, timeout=900)

        if res["success"]:
            print(f"{target:>10} | {res['prompt_tokens']:>10} | {res['ttft']:>9.2f} | {res['prefill_speed']:>14.1f} | {res['decode_speed']:>13.1f} | {res['total_time']:>10.2f} | OK")
        else:
            print(f"{target:>10} | {'ERR':>10} | {res.get('ttft', 0):>9.2f} | {'N/A':>14} | {'N/A':>13} | {res['total_time']:>10.2f} | FALLITO")
            print(f"   [!] Errore: {res.get('error')}")

        res["target"] = target
        results.append(res)
        # Breve pausa per stabilizzare memoria
        time.sleep(1)

    return results

def run_cache_reuse_test(base_url: str, model: str, context_size: int = 35000, gen_tokens: int = 25) -> Dict[str, Any]:
    print("\n" + "="*80)
    print(f" [FASE 2] TEST KV / PROMPT CACHE REUSE (~{context_size} token base)")
    print("="*80)
    print("Obiettivo: Verificare se LM Studio riutilizza la cache per prefissi condivisi.")
    print("Pass 1: Richiesta da freddo (Cold Cache)")
    print("Pass 2: Stesso documento base + domanda diversa (Warm Cache Hit)")
    print("Pass 3: Stessa identica richiesta (Exact Repeat)")
    print("Pass 4: Documento base + append 2k token + domanda (Partial Prefix Cache)\n")

    base_doc = generate_text_of_approx_tokens(context_size, seed_sentence=LOREM_SENTENCE)
    base_prefix = f"DOCUMENT SESSION ID {time.time_ns()}:\n{base_doc}\n\n"

    # Pass 1: Cold
    print("[1/4] Esecuzione Pass 1 (Cold Cache)... Attendere elaborazione prefill...")
    msg1 = [{"role": "user", "content": f"{base_prefix}DOMANDA 1: Qual è il focus principale del testo?"}]
    res_cold = stream_chat_completion(base_url, model, msg1, max_tokens=gen_tokens, timeout=600)
    print(f"      -> Prompt Tok: {res_cold['prompt_tokens']} | TTFT: {res_cold['ttft']:.3f}s | Prefill: {res_cold['prefill_speed']:.1f} t/s")

    # Pass 2: Warm with different question
    print("[2/4] Esecuzione Pass 2 (Warm Cache - Stesso Documento, Domanda 2)...")
    msg2 = [{"role": "user", "content": f"{base_prefix}DOMANDA 2: Elenca 3 concetti chiave citati nel documento."}]
    res_warm = stream_chat_completion(base_url, model, msg2, max_tokens=gen_tokens, timeout=600)
    print(f"      -> Prompt Tok: {res_warm['prompt_tokens']} | TTFT: {res_warm['ttft']:.3f}s | Prefill: {res_warm['prefill_speed']:.1f} t/s")

    # Pass 3: Exact Repeat
    print("[3/4] Esecuzione Pass 3 (Exact Repeat - Stessa identica query di Pass 2)...")
    res_repeat = stream_chat_completion(base_url, model, msg2, max_tokens=gen_tokens, timeout=600)
    print(f"      -> Prompt Tok: {res_repeat['prompt_tokens']} | TTFT: {res_repeat['ttft']:.3f}s | Prefill: {res_repeat['prefill_speed']:.1f} t/s")

    # Pass 4: Partial prefix append (+2k tokens)
    extra_text = generate_text_of_approx_tokens(2000, seed_sentence="Additional updates appended to the mission dossier.")
    print("[4/4] Esecuzione Pass 4 (Partial Cache - Base + 2000 token aggiunti)...")
    msg4 = [{"role": "user", "content": f"{base_prefix}ADDENDUM:\n{extra_text}\n\nDOMANDA 3: Riassumi l'addendum."}]
    res_partial = stream_chat_completion(base_url, model, msg4, max_tokens=gen_tokens, timeout=600)
    print(f"      -> Prompt Tok: {res_partial['prompt_tokens']} | TTFT: {res_partial['ttft']:.3f}s | Prefill: {res_partial['prefill_speed']:.1f} t/s")

    speedup_warm = (res_cold['ttft'] / res_warm['ttft']) if res_warm['ttft'] > 0 else 1.0
    speedup_repeat = (res_cold['ttft'] / res_repeat['ttft']) if res_repeat['ttft'] > 0 else 1.0

    print("\n--- RISULTATI CACHE REUSE ---")
    print(f"Cold TTFT        : {res_cold['ttft']:.3f}s")
    print(f"Warm TTFT (Diff Q): {res_warm['ttft']:.3f}s  -> Speedup: {speedup_warm:.2f}x")
    print(f"Repeat TTFT      : {res_repeat['ttft']:.3f}s  -> Speedup: {speedup_repeat:.2f}x")
    print(f"Partial TTFT     : {res_partial['ttft']:.3f}s")

    if speedup_warm > 2.0:
        verdict = "VERIFICATO E FUNZIONANTE (Il modello riutilizza la KV cache del prefisso condiviso senza ricalcolo completo)."
    else:
        verdict = "ATTENZIONE: Nessun speedup significativo rilevato (possibile ricalcolo del prompt o cache disabilitata)."

    print(f"Verdetto: {verdict}")

    return {
        "cold": res_cold,
        "warm": res_warm,
        "repeat": res_repeat,
        "partial": res_partial,
        "speedup_warm": speedup_warm,
        "speedup_repeat": speedup_repeat,
        "verdict": verdict
    }

def run_context_switching_test(base_url: str, model: str, context_size: int = 30000, gen_tokens: int = 20) -> List[Dict[str, Any]]:
    print("\n" + "="*80)
    print(f" [FASE 3] TEST CONTEXT SWITCHING (Ping-Pong tra 2 contesti distinti da ~{context_size} token)")
    print("="*80)
    print("Obiettivo: Misurare la latenza quando si passa alternativamente da un contesto A a un contesto B.")
    print("Verifica se LM Studio mantiene entrambi gli slot in VRAM/RAM o se ricalcola ad ogni switch.\n")

    doc_a = generate_text_of_approx_tokens(context_size, seed_sentence=LOREM_SENTENCE)
    doc_b = generate_text_of_approx_tokens(context_size, seed_sentence=HISTORICAL_SENTENCE)

    id_session = time.time_ns()
    prefix_a = f"SESSION_A_{id_session}:\n{doc_a}\n\n"
    prefix_b = f"SESSION_B_{id_session}:\n{doc_b}\n\n"

    sequence = [
        ("A1 (Cold A)", prefix_a, "Domanda A1: Riassumi il contesto A in 3 parole."),
        ("B1 (Switch Cold B)", prefix_b, "Domanda B1: Riassumi il contesto B in 3 parole."),
        ("A2 (Switch Warm A)", prefix_a, "Domanda A2: Qual è l'argomento chiave di A?"),
        ("B2 (Switch Warm B)", prefix_b, "Domanda B2: Qual è l'argomento chiave di B?"),
        ("A3 (Switch Warm A)", prefix_a, "Domanda A3: Dammi una conclusione su A.")
    ]

    switch_results = []
    print(f"{'Step':<20} | {'Contesto':<10} | {'Prompt Tok':>10} | {'TTFT (s)':>9} | {'Totale (s)':>10} | {'Tipo Evento':<20}")
    print("-" * 88)

    for label, prefix, query in sequence:
        messages = [{"role": "user", "content": f"{prefix}{query}"}]
        res = stream_chat_completion(base_url, model, messages, max_tokens=gen_tokens, timeout=600)
        
        event_type = "Cold Prefill" if "Cold" in label else "Context Switch"
        print(f"{label:<20} | {res['prompt_tokens']:>10} | {res['ttft']:>9.2f} | {res['total_time']:>10.2f} | {event_type:<20}")
        
        res["label"] = label
        res["event_type"] = event_type
        switch_results.append(res)
        time.sleep(1)

    return switch_results

def main():
    parser = argparse.ArgumentParser(description="LM Studio Stress Test & Benchmark")
    parser.add_argument("--url", default=DEFAULT_URL, help="Base URL di LM Studio (default: http://localhost:1234/v1)")
    parser.add_argument("--model", default=None, help="Nome del modello (default: rilevato automaticamente)")
    parser.add_argument("--steps", nargs="+", type=int, default=[4000, 16000, 32000, 64000, 100000], help="Scaglioni token per scaling test")
    parser.add_argument("--cache-ctx", type=int, default=35000, help="Dimensione contesto base per cache reuse test")
    parser.add_argument("--switch-ctx", type=int, default=30000, help="Dimensione contesto per context switching test")
    parser.add_argument("--gen-tokens", type=int, default=25, help="Token generati per ogni misurazione")
    parser.add_argument("--skip-scaling", action="store_true", help="Salta il test di scaling del contesto")
    parser.add_argument("--skip-cache", action="store_true", help="Salta il test di cache reuse")
    parser.add_argument("--skip-switch", action="store_true", help="Salta il test di context switching")
    parser.add_argument("--output", default="benchmark_results.json", help="File JSON dove salvare i risultati completi")

    args = parser.parse_args()

    model_name = args.model or get_loaded_model(args.url)
    print("="*80)
    print(" AVVIO LM STUDIO STRESS TEST SUITE")
    print(f" Server URL : {args.url}")
    print(f" Modello    : {model_name}")
    print(f" Scaling    : {not args.skip_scaling} (Steps: {args.steps})")
    print(f" Cache Reuse: {not args.skip_cache} (Base Ctx: ~{args.cache_ctx} tok)")
    print(f" Switching  : {not args.skip_switch} (Ctx: ~{args.switch_ctx} tok)")
    print("="*80)

    report_data = {
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "model": model_name,
        "url": args.url,
        "config": {
            "steps": args.steps,
            "cache_ctx": args.cache_ctx,
            "switch_ctx": args.switch_ctx,
            "gen_tokens": args.gen_tokens
        }
    }

    # 1. Scaling
    if not args.skip_scaling:
        report_data["context_scaling"] = run_context_scaling_test(args.url, model_name, args.steps, gen_tokens=args.gen_tokens)

    # 2. Cache Reuse
    if not args.skip_cache:
        report_data["cache_reuse"] = run_cache_reuse_test(args.url, model_name, context_size=args.cache_ctx, gen_tokens=args.gen_tokens)

    # 3. Context Switching
    if not args.skip_switch:
        report_data["context_switching"] = run_context_switching_test(args.url, model_name, context_size=args.switch_ctx, gen_tokens=args.gen_tokens)

    # Salva JSON
    with open(args.output, "w", encoding="utf-8") as f:
        json.dump(report_data, f, indent=2, ensure_ascii=False)
    print(f"\n[+] Risultati salvati con successo in: {os.path.abspath(args.output)}")

if __name__ == "__main__":
    main()
