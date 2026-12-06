"""Historical memory and session archive search for CecioClaw."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from pathlib import Path
from typing import Any, Dict, List

from core.common import Paths
from core.dispatcher.base_tool import ToolResult

logger = logging.getLogger("cecioclaw.memory.search")

STOPWORDS = {
    "il", "lo", "la", "i", "gli", "le", "un", "uno", "una",
    "di", "a", "da", "in", "con", "su", "per", "tra", "fra",
    "e", "ed", "o", "od", "che", "cui", "chi", "cosa", "come",
    "dove", "quando", "perché", "perche", "se", "del", "dello",
    "della", "dei", "degli", "delle", "al", "allo", "alla", "ai",
    "agli", "alle", "dal", "dallo", "dalla", "dai", "dagli", "dalle",
    "nel", "nello", "nella", "nei", "negli", "nelle", "sul", "sullo",
    "sulla", "sui", "sugli", "sulle", "the", "a", "an", "and", "or",
    "in", "on", "at", "to", "for", "with", "of", "is", "it", "this", "that",
}


def extract_snippet(text: str, matched_tokens: List[str], full_query: str) -> str:
    """Extract a contextual snippet around matched query terms."""
    clean_text = " ".join(text.split())
    lower_text = clean_text.lower()

    pos = lower_text.find(full_query)
    target_len = len(full_query)
    if pos == -1:
        for token in matched_tokens:
            idx = lower_text.find(token)
            if idx != -1:
                pos = idx
                target_len = len(token)
                break

    if pos == -1:
        snippet = clean_text[:200]
        return snippet + "..." if len(clean_text) > 200 else snippet

    start = max(0, pos - 80)
    end = min(len(clean_text), pos + target_len + 120)

    if start > 0:
        space_idx = clean_text.find(" ", start)
        if space_idx != -1 and space_idx < pos:
            start = space_idx + 1

    if end < len(clean_text):
        space_idx = clean_text.rfind(" ", pos + target_len, end)
        if space_idx != -1:
            end = space_idx

    snippet = clean_text[start:end].strip()
    prefix = "..." if start > 0 else ""
    suffix = "..." if end < len(clean_text) else ""
    return f"{prefix}{snippet}{suffix}"


def _score_text(text_lower: str, query_lower: str, meaningful_tokens: List[str], bigrams: List[str], base: float, token_weight: float, exact_weight: float, bigram_weight: float) -> float:
    matched = [t for t in meaningful_tokens if t in text_lower]
    if not matched:
        return 0.0
    score = base
    if query_lower in text_lower:
        score += exact_weight
    for tok in matched:
        count = len(re.findall(r"\b" + re.escape(tok) + r"\b", text_lower))
        score += min(count, 5) * token_weight
    for bg in bigrams:
        if bg in text_lower:
            score += bigram_weight
    return score


async def search_agent_memory(
    query: str,
    agent_name: str = "default",
    limit: int = 3,
) -> ToolResult:
    """Search agent memory.md and historical sessions (*.summary.md, *.jsonl, *.jsonl.summarized)."""
    clean_query = str(query or "").strip()
    if not clean_query:
        return ToolResult(
            success=False,
            output="❌ Specificare una query di ricerca per lo storico delle sessioni.",
            error="Missing query",
        )

    try:
        eff_limit = max(1, min(10, int(limit)))
    except (ValueError, TypeError):
        eff_limit = 3

    sess_base = Paths.sessions.resolve()
    agent_dir = (sess_base / agent_name).resolve()

    try:
        agent_dir.relative_to(sess_base)
    except ValueError:
        return ToolResult(
            success=False,
            output=f"❌ Accesso negato: percorso non valido per l'agente '{agent_name}'.",
            error="Access denied",
        )

    if not agent_dir.exists() or not agent_dir.is_dir():
        return ToolResult(
            success=True,
            output=f"Nessun riscontro trovato per '{clean_query}' nelle sessioni storiche di {agent_name}.",
        )

    summary_files: List[Path] = []
    raw_files: List[Path] = []
    summarized_sids = set()

    for p in agent_dir.rglob("*"):
        if not p.is_file():
            continue
        name = p.name
        if name.endswith(".summary.md"):
            summary_files.append(p)
            summarized_sids.add(name[:-11])
        elif name.endswith(".jsonl.summarized") or name.endswith(".jsonl"):
            raw_files.append(p)

    target_files = list(summary_files)
    for p in raw_files:
        sid = p.name.replace(".jsonl.summarized", "").replace(".jsonl", "")
        if sid not in summarized_sids and not sid.startswith(("test_", "tmp_")):
            target_files.append(p)

    if not target_files:
        return ToolResult(
            success=True,
            output=f"Nessun riscontro trovato per '{clean_query}' nelle sessioni storiche di {agent_name}.",
        )

    all_tokens = [t.lower() for t in re.findall(r"[\w\-]+", clean_query) if t.strip()]
    if not all_tokens:
        return ToolResult(
            success=True,
            output=f"Nessun riscontro trovato per '{clean_query}' nelle sessioni storiche di {agent_name}.",
        )

    meaningful_tokens = [t for t in all_tokens if t not in STOPWORDS and len(t) > 1] or all_tokens
    bigrams = [f"{meaningful_tokens[j]} {meaningful_tokens[j + 1]}" for j in range(len(meaningful_tokens) - 1)]
    query_lower = clean_query.lower()

    logger.info(
        "🔍 [MEMORIA] Inizio scansione storico per agente '%s' | Query: '%s' | Limite: %d | File candidati: %d",
        agent_name,
        clean_query,
        eff_limit,
        len(target_files),
    )

    def _scan_sync() -> str:
        matches: List[Dict[str, Any]] = []

        agent_mem_path = Paths.resolve(f"agents/{agent_name}/memory.md")
        if agent_mem_path.exists():
            try:
                mem_text = agent_mem_path.read_text(encoding="utf-8", errors="replace")
                mem_lower = mem_text.lower()
                matched_mem_tokens = [t for t in meaningful_tokens if t in mem_lower]
                if matched_mem_tokens:
                    score = _score_text(mem_lower, query_lower, meaningful_tokens, bigrams, 15.0, 3.0, 25.0, 8.0)
                    matches.append({
                        "session_id": "memory.md",
                        "source_type": "Memoria Consolidata",
                        "file": f"agents/{agent_name}/memory.md",
                        "score": score,
                        "snippet": extract_snippet(mem_text, matched_mem_tokens, query_lower),
                        "mtime": agent_mem_path.stat().st_mtime,
                    })
            except Exception as exc:
                logger.debug("Non-fatal error reading memory.md for search: %s", exc)

        for fpath in target_files:
            try:
                mtime = fpath.stat().st_mtime
            except OSError:
                mtime = 0.0

            recency_boost = min(3.0, max(0.0, (mtime - 1700000000.0) / 50000000.0))

            if fpath.name.endswith(".summary.md"):
                try:
                    text = fpath.read_text(encoding="utf-8", errors="replace")
                except Exception as exc:
                    logger.warning("Errore nella lettura di %s: %s", fpath, exc)
                    continue

                text_lower = text.lower()
                matched_tokens = [t for t in meaningful_tokens if t in text_lower]
                if not matched_tokens:
                    continue

                score = _score_text(text_lower, query_lower, meaningful_tokens, bigrams, 10.0, 3.0, 20.0, 6.0) + recency_boost
                matches.append({
                    "session_id": fpath.name.replace(".summary.md", ""),
                    "source_type": "Riassunto Sessione",
                    "file": fpath.name,
                    "score": score,
                    "snippet": extract_snippet(text, matched_tokens, query_lower),
                    "mtime": mtime,
                })
            else:
                try:
                    best_turn_score = 0.0
                    best_turn_snippet = ""
                    with open(fpath, "r", encoding="utf-8", errors="replace") as f:
                        for line in f:
                            line_str = line.strip()
                            if not line_str:
                                continue
                            try:
                                entry = json.loads(line_str)
                            except json.JSONDecodeError:
                                continue

                            role = entry.get("role", "message")
                            content = entry.get("content")
                            if not content or not isinstance(content, str):
                                continue

                            content_lower = content.lower()
                            matched_tokens = [t for t in meaningful_tokens if t in content_lower]
                            if not matched_tokens:
                                continue

                            turn_score = _score_text(content_lower, query_lower, meaningful_tokens, bigrams, 0.0, 2.0, 15.0, 5.0)
                            if turn_score > best_turn_score:
                                best_turn_score = turn_score
                                turn_snippet = extract_snippet(content, matched_tokens, query_lower)
                                best_turn_snippet = f"[{role.capitalize()}]: {turn_snippet}"

                    if best_turn_score > 0.0:
                        clean_sid = fpath.name.replace(".jsonl.summarized", "").replace(".jsonl", "")
                        matches.append({
                            "session_id": clean_sid,
                            "source_type": "Log Sessione",
                            "file": fpath.name,
                            "score": best_turn_score + recency_boost,
                            "snippet": best_turn_snippet,
                            "mtime": mtime,
                        })
                except Exception as exc:
                    logger.warning("Errore nella lettura del file %s: %s", fpath, exc)
                    continue

        if not matches:
            logger.info("ℹ️ [MEMORIA] Nessun riscontro trovato per '%s' nelle sessioni storiche di '%s'.", clean_query, agent_name)
            return f"Nessun riscontro trovato per '{clean_query}' nelle sessioni storiche di {agent_name}."

        session_best: Dict[str, Dict[str, Any]] = {}
        for m in sorted(matches, key=lambda x: (x["score"], x["mtime"]), reverse=True):
            sid = m["session_id"]
            if sid not in session_best:
                session_best[sid] = m

        top_results = sorted(session_best.values(), key=lambda x: (x["score"], x["mtime"]), reverse=True)[:eff_limit]
        output_lines = [
            f"### 🔍 Risultati ricerca memoria per '{clean_query}' ({len(top_results)} riscontri in {agent_name}):\n"
        ]
        for idx, res in enumerate(top_results, start=1):
            output_lines.append(
                f"{idx}. **Sessione `{res['session_id']}`** — *{res['source_type']}* (rilevanza: {res['score']:.1f})"
            )
            output_lines.append(f"   > {res['snippet']}")
            output_lines.append(f"   *Fonte: `{res['file']}`*\n")
        return "\n".join(output_lines).strip()

    output_str = await asyncio.to_thread(_scan_sync)
    return ToolResult(success=True, output=output_str)


__all__ = ["STOPWORDS", "extract_snippet", "search_agent_memory"]
