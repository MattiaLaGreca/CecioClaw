"""Standalone Laya System 1 Demo for CecioClaw.

Run this script independently to inspect and evaluate Laya's reactive tool
recommendations without running the full CecioClaw agent engine.

Usage:
    python demo_laya.py --agent RiccBot --input "20 euro ripetizioni greta oggi"
    python demo_laya.py --agent TalpaBot --input "cerca su google notizie su deepseek"
    python demo_laya.py --agent BradiBot --input "metti un timer di 10 minuti"
    python demo_laya.py --interactive
"""

import argparse
import asyncio
import sys
import time
from typing import Dict, Any

if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


from core.common import Paths
from core.config import get_store
from core.dispatcher import ToolDispatcher
from core.engine.reflex_layer import ReflexLayer


def format_table(rows: list, headers: list) -> str:
    """Format tabular data as a clean ASCII table."""
    widths = [len(h) for h in headers]
    for row in rows:
        for i, val in enumerate(row):
            widths[i] = max(widths[i], len(str(val)))

    sep = "┌" + "┬".join("─" * (w + 2) for w in widths) + "┐"
    head_str = "│ " + " │ ".join(f"{h:<{widths[i]}}" for i, h in enumerate(headers)) + " │"
    mid_sep = "├" + "┼".join("─" * (w + 2) for w in widths) + "┤"
    bot_sep = "└" + "┴".join("─" * (w + 2) for w in widths) + "┘"

    lines = [sep, head_str, mid_sep]
    for row in rows:
        line_str = "│ " + " │ ".join(f"{str(val):<{widths[i]}}" for i, val in enumerate(row)) + " │"
        lines.append(line_str)
    lines.append(bot_sep)
    return "\n".join(lines)


async def evaluate_query(
    layer: ReflexLayer,
    dispatcher: ToolDispatcher,
    config: Any,
    agent_name: str,
    query: str,
) -> None:
    """Evaluate a query with Laya and print full inspection details."""
    agent_tools_cfg = config.get_dict(f"agents.{agent_name}.tools") or {}
    available_tools: Dict[str, str] = {}
    for t_name in agent_tools_cfg.keys():
        if not t_name or t_name.startswith("<"):
            continue
        t_conf = dispatcher.get_tool_config(t_name)
        desc = t_conf.description if t_conf else t_name
        first_line = desc.strip().split("\n")[0] if desc else t_name
        available_tools[t_name] = first_line[:120]

    if not available_tools:
        print(f"❌ Nessun tool configurato per l'agente '{agent_name}'.")
        return

    print(f"\n{'='*75}")
    print(f"🎯 [LAYA DEMO] Valutazione Richiesta per '{agent_name}'")
    print(f"{'='*75}")
    print(f"👤 Agente        : {agent_name}")
    print(f"📝 Ruolo Semantico: {layer._get_agent_profile(agent_name)}")
    print(f"💬 Richiesta     : \"{query}\"")
    print(f"🛠️ Candidati ({len(available_tools)}): {list(available_tools.keys())}")

    state = layer.build_state(query, context_window=None, agent_name=agent_name)
    print(f"\n--- [STATO INVIATO A MODERNBERT] ---")
    print(state)
    print(f"------------------------------------")

    questions = layer.build_questions(available_tools)

    t0 = time.perf_counter()
    pred = layer._agent.predict(state, questions)
    elapsed_ms = (time.perf_counter() - t0) * 1000

    rec = pred.get("answers", {}).get("recommended_tool", {})
    choice = rec.get("choice")
    conf = float(rec.get("answer_confidence") or rec.get("confidence", 0.0))
    probs = rec.get("probabilities", {})

    print(f"\n⏱️ Tempo di Inferenza: {elapsed_ms:.2f} ms")
    print(f"🏆 Scelta Primaria   : '{choice}' (confidenza: {conf*100:.2f}%)")

    # Table of all probabilities
    table_rows = []
    sorted_probs = sorted(probs.items(), key=lambda x: x[1], reverse=True)
    for rank, (t, p) in enumerate(sorted_probs, start=1):
        is_winner = "⭐️ WINNER" if t == choice else ""
        table_rows.append([rank, t, f"{p*100:.2f}%", f"{p:.4f}", is_winner])

    print("\n📊 Distribuzione Probabilità:")
    print(format_table(table_rows, ["#", "Tool Candidato", "Probabilità %", "Score", "Stato"]))

    # Test suggest_tools output
    res = await layer.suggest_tools(query, available_tools, agent_name=agent_name)
    if isinstance(res, tuple) and len(res) == 2 and isinstance(res[1], dict):
        suggestions, estimated_params = res
    else:
        suggestions, estimated_params = res, {}
    banner = layer.format_suggestion_text(suggestions, estimated_params)
    if estimated_params:
        print(f"\n🧩 Parametri Categoriali Predetti: {estimated_params}")
    print(f"\n💡 Banner Direttiva Generato per l'Agente:")
    if banner:
        print(f"   {banner}")
    else:
        print("   (Nessun tool raccomandato -> Risposta diretta conversazionale senza tool)")
    print(f"{'='*75}\n")


async def main() -> None:
    parser = argparse.ArgumentParser(description="Standalone Laya System 1 Demo for CecioClaw")
    parser.add_argument("--agent", default="RiccBot", help="Agent name (default: RiccBot)")
    parser.add_argument("--input", default="20 euro ripetizioni greta oggi", help="Input query to classify")
    parser.add_argument("--interactive", action="store_true", help="Launch interactive testing loop")
    args = parser.parse_args()

    print("🚀 Inizializzazione Laya Demo...")
    config = get_store(Paths.config, Paths.config_template)
    dispatcher = ToolDispatcher()
    await dispatcher.load_tools()

    layer = ReflexLayer(config={"enabled": True, "threshold": 0.50, "top_k": 3})
    ready = await asyncio.to_thread(layer._ensure_model_sync)
    if not ready:
        print("❌ Impossibile caricare il modello Laya. Verifica l'installazione di 'laya'.")
        return

    print("✅ Modello Laya caricato con successo!")

    if args.interactive:
        current_agent = args.agent
        print(f"\nModalità interattiva attiva (Agente corrente: {current_agent}).")
        print("Digita ':agent <nome>' per cambiare agente, o 'exit' per uscire.\n")
        while True:
            try:
                line = input(f"[{current_agent}] Inserisci richiesta > ").strip()
                if not line:
                    continue
                if line.lower() in ("exit", "quit", ":q"):
                    break
                if line.startswith(":agent "):
                    current_agent = line.split(" ", 1)[1].strip()
                    print(f"Switched to agent: {current_agent}")
                    continue

                await evaluate_query(layer, dispatcher, config, current_agent, line)
            except (KeyboardInterrupt, EOFError):
                break
    else:
        await evaluate_query(layer, dispatcher, config, args.agent, args.input)


if __name__ == "__main__":
    asyncio.run(main())
