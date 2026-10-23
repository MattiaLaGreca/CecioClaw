"""Cerca Memoria Tool for CecioClaw.

Historical recall and memory search across past sessions (*.summary.md, *.jsonl, *.jsonl.summarized)
in sessions/<agent_name>/ to resolve historical amnesia with zero context window overhead.
"""

import asyncio
import json
import logging
import re
import shlex
from pathlib import Path
from typing import Dict, Any, List, Optional, Union

from core.common import Paths
from core.dispatcher.base_tool import BaseTool, ToolResult

logger = logging.getLogger("cecioclaw.tools.cerca_memoria")

STOPWORDS = {
    "il", "lo", "la", "i", "gli", "le", "un", "uno", "una",
    "di", "a", "da", "in", "con", "su", "per", "tra", "fra",
    "e", "ed", "o", "od", "che", "cui", "chi", "cosa", "come",
    "dove", "quando", "perché", "perche", "se", "del", "dello",
    "della", "dei", "degli", "delle", "al", "allo", "alla", "ai",
    "agli", "alle", "dal", "dallo", "dalla", "dai", "dagli", "dalle",
    "nel", "nello", "nella", "nei", "negli", "nelle", "sul", "sullo",
    "sulla", "sui", "sugli", "sulle", "the", "a", "an", "and", "or",
    "in", "on", "at", "to", "for", "with", "of", "is", "it", "this", "that"
}


class CercaMemoriaTool(BaseTool):
    """Tool per la ricerca e il richiamo storico nelle sessioni passate dell'agente."""

    name = "cerca_memoria"
    alias = "recall"
    aliases = ["recall", "memory_search"]
    description = (
        "Cerca informazioni, fatti, eventi passati, decisioni e comandi all'interno "
        "dell'archivio delle sessioni storiche dell'agente (*.summary.md, *.jsonl, *.jsonl.summarized). "
        "Permette di richiamare dettagli da conversazioni precedenti non presenti nel contesto attivo o in memory.md."
    )

    parameters: Dict[str, Any] = {
        "type": "object",
        "properties": {
            "query": {
                "type": "string",
                "description": "Termini o parole chiave da cercare nello storico delle sessioni."
            },
            "limit": {
                "type": "integer",
                "description": "Numero massimo di riscontri/sessioni rilevanti da restituire (default: 3, max: 10).",
                "default": 3
            }
        },
        "required": ["query"]
    }

    def parse_cli_args(self, raw_args: Union[str, list, dict]) -> Dict[str, Any]:
        """Parse CLI arguments into structured dictionary.

        Supports:
          /cerca_memoria <query>
          /recall "query con spazi" --limit 5
          /memory_search query -l 2
        """
        if isinstance(raw_args, dict):
            query = str(raw_args.get("query", "")).strip()
            limit = raw_args.get("limit", 3)
            try:
                limit = int(limit)
            except (ValueError, TypeError):
                limit = 3
            return {"query": query, "limit": limit}

        if isinstance(raw_args, list):
            tokens = [str(x) for x in raw_args]
        elif isinstance(raw_args, str):
            try:
                tokens = shlex.split(raw_args)
            except ValueError:
                tokens = raw_args.split()
        else:
            tokens = [str(raw_args)]

        limit = 3
        positional: List[str] = []
        i = 0
        while i < len(tokens):
            tok = tokens[i]
            if tok in ("--limit", "-l", "-n") and i + 1 < len(tokens):
                try:
                    limit = int(tokens[i + 1])
                    i += 2
                    continue
                except ValueError:
                    pass
            elif tok.startswith("--limit="):
                try:
                    limit = int(tok.split("=", 1)[1])
                    i += 1
                    continue
                except ValueError:
                    pass
            positional.append(tok)
            i += 1

        query_str = " ".join(positional).strip()
        # Remove outer enclosing quotes if present
        if (query_str.startswith('"') and query_str.endswith('"')) or (
            query_str.startswith("'") and query_str.endswith("'")
        ):
            query_str = query_str[1:-1].strip()

        return {"query": query_str, "limit": limit}

    async def execute(self, args: Dict[str, Any], agent_name: str = "default") -> Union[ToolResult, str]:
        """Esegue la scansione e il ranking istantaneo delle sessioni storiche.

        Args:
            args: Argomenti strutturati contenenti 'query' e opzionale 'limit'.
            agent_name: Nome dell'agente chiamante per l'isolamento delle sessioni.

        Returns:
            ToolResult formattato con i riscontri storici rilevanti trovati.
        """
        query = str(args.get("query", "")).strip()
        if not query:
            return ToolResult(success=False, output="❌ Specificare una query di ricerca per lo storico delle sessioni.", error="Missing query")

        raw_limit = args.get("limit", 3)
        try:
            limit = max(1, min(10, int(raw_limit)))
        except (ValueError, TypeError):
            limit = 3

        # Isolamento per agente: perimetro ristretto unicamente a sessions/<agent_name>/
        sess_base = Paths.sessions.resolve()
        agent_dir = (sess_base / agent_name).resolve()

        # Sicurezza: verifica che agent_dir sia all'interno di Paths.sessions
        try:
            agent_dir.relative_to(sess_base)
        except ValueError:
            return ToolResult(success=False, output=f"❌ Accesso negato: percorso non valido per l'agente '{agent_name}'.", error="Access denied")

        if not agent_dir.exists() or not agent_dir.is_dir():
            msg = f"Nessun riscontro trovato per '{query}' nelle sessioni storiche di {agent_name}."
            return ToolResult(success=True, output=msg)

        # Raccoglie i file storici in modo gerarchico e senza ridondanze:
        # 1. Include tutti i riassunti distillati (*.summary.md)
        # 2. Include log grezzi (*.jsonl, *.jsonl.summarized) SOLO se la sessione non ha già un .summary.md
        summary_files = []
        raw_files = []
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
            msg = f"Nessun riscontro trovato per '{query}' nelle sessioni storiche di {agent_name}."
            return ToolResult(success=True, output=msg)

        # Tokenizzazione e normalizzazione query
        all_tokens = [t.lower() for t in re.findall(r'[\w\-]+', query) if t.strip()]
        if not all_tokens:
            msg = f"Nessun riscontro trovato per '{query}' nelle sessioni storiche di {agent_name}."
            return ToolResult(success=True, output=msg)

        meaningful_tokens = [t for t in all_tokens if t not in STOPWORDS and len(t) > 1]
        if not meaningful_tokens:
            meaningful_tokens = all_tokens

        bigrams = [
            f"{meaningful_tokens[j]} {meaningful_tokens[j+1]}"
            for j in range(len(meaningful_tokens) - 1)
        ]

        logger.info(
            "🔍 [MEMORIA] Inizio scansione storico per agente '%s' | Query: '%s' | Limite: %d | File candidati: %d",
            agent_name, query, limit, len(target_files)
        )

        query_lower = query.lower()

        # Scansione non bloccante delegata a thread pool
        def _scan_sync() -> str:
            matches: List[Dict[str, Any]] = []

            # 1. Scansione memoria consolidata attiva (agents/<agent_name>/memory.md)
            agent_mem_path = Paths.resolve(f"agents/{agent_name}/memory.md")
            if agent_mem_path.exists():
                try:
                    mem_text = agent_mem_path.read_text(encoding="utf-8", errors="replace")
                    mem_lower = mem_text.lower()
                    matched_mem_tokens = [t for t in meaningful_tokens if t in mem_lower]
                    if matched_mem_tokens:
                        score = 15.0
                        if query_lower in mem_lower:
                            score += 25.0
                        for t in matched_mem_tokens:
                            count = len(re.findall(r'\b' + re.escape(t) + r'\b', mem_lower))
                            score += min(count, 5) * 3.0
                        for bg in bigrams:
                            if bg in mem_lower:
                                score += 8.0
                        snippet = self._extract_snippet(mem_text, matched_mem_tokens, query_lower)
                        matches.append({
                            "session_id": "memory.md",
                            "source_type": "Memoria Consolidata",
                            "file": f"agents/{agent_name}/memory.md",
                            "score": score,
                            "snippet": snippet,
                            "mtime": agent_mem_path.stat().st_mtime
                        })
                except Exception as e:
                    logger.debug("Non-fatal error reading memory.md for search: %s", e)

            # 2. Scansione file storici su disco
            for fpath in target_files:
                try:
                    mtime = fpath.stat().st_mtime
                except OSError:
                    mtime = 0.0

                recency_boost = min(3.0, max(0.0, (mtime - 1700000000.0) / 50000000.0))

                if fpath.name.endswith(".summary.md"):
                    try:
                        text = fpath.read_text(encoding="utf-8", errors="replace")
                    except Exception as e:
                        logger.warning("Errore nella lettura di %s: %s", fpath, e)
                        continue

                    text_lower = text.lower()
                    matched_tokens = [t for t in meaningful_tokens if t in text_lower]
                    if not matched_tokens:
                        continue

                    score = 0.0
                    if query_lower in text_lower:
                        score += 20.0

                    for t in matched_tokens:
                        count = len(re.findall(r'\b' + re.escape(t) + r'\b', text_lower))
                        score += min(count, 5) * 3.0

                    for bg in bigrams:
                        if bg in text_lower:
                            score += 6.0

                    score += 10.0 + recency_boost
                    snippet = self._extract_snippet(text, matched_tokens, query_lower)
                    session_id = fpath.name.replace(".summary.md", "")
                    matches.append({
                        "session_id": session_id,
                        "source_type": "Riassunto Sessione",
                        "file": fpath.name,
                        "score": score,
                        "snippet": snippet,
                        "mtime": mtime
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

                                turn_score = 0.0
                                if query_lower in content_lower:
                                    turn_score += 15.0

                                for t in matched_tokens:
                                    count = len(re.findall(r'\b' + re.escape(t) + r'\b', content_lower))
                                    turn_score += min(count, 5) * 2.0

                                for bg in bigrams:
                                    if bg in content_lower:
                                        turn_score += 5.0

                                if turn_score > best_turn_score:
                                    best_turn_score = turn_score
                                    turn_snippet = self._extract_snippet(content, matched_tokens, query_lower)
                                    best_turn_snippet = f"[{role.capitalize()}]: {turn_snippet}"

                        if best_turn_score > 0.0:
                            clean_sid = fpath.name.replace(".jsonl.summarized", "").replace(".jsonl", "")
                            matches.append({
                                "session_id": clean_sid,
                                "source_type": "Log Sessione",
                                "file": fpath.name,
                                "score": best_turn_score + recency_boost,
                                "snippet": best_turn_snippet,
                                "mtime": mtime
                            })
                    except Exception as e:
                        logger.warning("Errore nella lettura del file %s: %s", fpath, e)
                        continue

            if not matches:
                logger.info("ℹ️ [MEMORIA] Nessun riscontro trovato per '%s' nelle sessioni storiche di '%s'.", query, agent_name)
                return f"Nessun riscontro trovato per '{query}' nelle sessioni storiche di {agent_name}."

            session_best: Dict[str, Dict[str, Any]] = {}
            for m in sorted(matches, key=lambda x: (x["score"], x["mtime"]), reverse=True):
                sid = m["session_id"]
                if sid not in session_best:
                    session_best[sid] = m

            top_results = sorted(session_best.values(), key=lambda x: (x["score"], x["mtime"]), reverse=True)[:limit]

            logger.info(
                "🎯 [MEMORIA] Ricerca completata per '%s': %d riscontri trovati across %d sorgenti (top %d selezionati)",
                query, len(matches), len(session_best), len(top_results)
            )
            for r in top_results:
                logger.info("   ↳ [%s] score: %.1f | %s | snippet: %s", r["session_id"], r["score"], r["file"], r["snippet"][:80])

            output_lines = [
                f"### 🔍 Risultati ricerca memoria per '{query}' ({len(top_results)} riscontri in {agent_name}):\n"
            ]

            for i, res in enumerate(top_results, start=1):
                sid = res["session_id"]
                stype = res["source_type"]
                snippet = res["snippet"]
                fname = res["file"]
                score = res["score"]

                output_lines.append(f"{i}. **Sessione `{sid}`** — *{stype}* (rilevanza: {score:.1f})")
                output_lines.append(f"   > {snippet}")
                output_lines.append(f"   *Fonte: `{fname}`*\n")

            return "\n".join(output_lines).strip()

        output_str = await asyncio.to_thread(_scan_sync)
        return ToolResult(success=True, output=output_str)

    def _extract_snippet(self, text: str, matched_tokens: List[str], full_query: str) -> str:
        """Estrae uno snippet contestualizzato attorno ai termini ricercati."""
        clean_text = " ".join(text.split())
        lower_text = clean_text.lower()

        # Trova la prima occorrenza rilevante (frase completa o miglior token)
        pos = lower_text.find(full_query)
        target_len = len(full_query)
        if pos == -1:
            for t in matched_tokens:
                p = lower_text.find(t)
                if p != -1:
                    pos = p
                    target_len = len(t)
                    break

        if pos == -1:
            snippet = clean_text[:200]
            return snippet + "..." if len(clean_text) > 200 else snippet

        # Calcola la finestra di contesto attorno al match (~200 caratteri)
        start = max(0, pos - 80)
        end = min(len(clean_text), pos + target_len + 120)

        # Regola ai bordi delle parole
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
