"""Summarize session tool for CecioClaw.

Generates summaries of active or archived sessions using cache-aware LLM prefixing
or deterministic structural extraction, archiving summaries to .summary.md and
updating the rolling buffer in memory.md.
"""

import json
import logging
import shlex
from pathlib import Path
from typing import Dict, Any, List, Optional, Union

import httpx

from core.common import Paths
from core.common.async_io import safe_read_text, atomic_write_text
from core.config import get_store
from core.dispatcher.base_tool import BaseTool, ToolResult

logger = logging.getLogger("cecioclaw.tools.summarize_session")


class SummarizeSessionTool(BaseTool):
    """Tool per riassumere sessioni attive o archiviate su disco."""

    name = "summarize_session"
    alias = "summarize"
    aliases = ["summarize"]
    description = (
        "Riassume una sessione (attiva o da disco) producendo un sommario "
        "strutturato o via LLM, salvandolo su file .summary.md e aggiornando memory.md."
    )

    # Restrizione: non esporre questo tool nello schema function calling dell'agente
    system_only = True
    exclude_from_schema = True

    parameters: Dict[str, Any] = {
        "type": "object",
        "properties": {
            "session_id": {
                "type": "string",
                "description": (
                    "ID della sessione da riassumere. Se omesso, individua automaticamente "
                    "la sessione attiva corrente o l'ultima sessione registrata su disco."
                )
            },
            "mode": {
                "type": "string",
                "enum": ["auto", "structural", "llm"],
                "default": "auto",
                "description": (
                    "Modalità di esecuzione: 'auto' (tenta sintesi LLM poi fallback strutturale "
                    "deterministico), 'structural' (estrazione deterministica offline a costo zero token), "
                    "'llm' (forza sintesi LLM)."
                )
            },
            "model": {
                "type": "string",
                "description": "Modello opzionale da usare per la sintesi (se diverso dal default dell'agente)."
            }
        },
        "required": []
    }

    def get_primary_parameter(self) -> str:
        return "session_id"

    def parse_cli_args(self, raw_args: Union[str, list, dict]) -> Dict[str, Any]:
        """Parse CLI arguments into structured dictionary.
        
        Supports:
          /summarize
          /summarize <session_id>
          /summarize --structural / --no-llm
          /summarize <session_id> --mode structural / llm / auto
          /summarize --model <model_name>
        """
        if isinstance(raw_args, dict):
            return raw_args

        if isinstance(raw_args, list):
            tokens = [str(x) for x in raw_args]
        elif isinstance(raw_args, str):
            try:
                tokens = shlex.split(raw_args)
            except ValueError:
                tokens = raw_args.split()
        else:
            tokens = [str(raw_args)]

        args: Dict[str, Any] = {
            "mode": "auto"
        }

        positional: List[str] = []
        i = 0
        while i < len(tokens):
            tok = tokens[i]
            if tok in ("--structural", "--no-llm", "-s"):
                args["mode"] = "structural"
            elif tok in ("--llm",):
                args["mode"] = "llm"
            elif tok in ("--mode", "-m") and i + 1 < len(tokens):
                args["mode"] = tokens[i + 1].lower()
                i += 1
            elif tok.startswith("--mode="):
                args["mode"] = tok.split("=", 1)[1].lower()
            elif tok == "--model" and i + 1 < len(tokens):
                args["model"] = tokens[i + 1]
                i += 1
            elif tok.startswith("--model="):
                args["model"] = tok.split("=", 1)[1]
            elif not tok.startswith("-"):
                positional.append(tok)
            i += 1

        if positional:
            args["session_id"] = positional[0]

        return args

    async def execute(self, args: Dict[str, Any], agent_name: str = "default") -> Union[ToolResult, str]:
        """Execute session summarization and archive to disk and memory.md.

        Args:
            args: Dictionary containing 'session_id', 'mode' ('auto', 'structural', 'llm'), and optional 'model'.
            agent_name: Name of the agent whose session is summarized. Defaults to "default".

        Returns:
            ToolResult containing summary result message or error.
        """
        mode = str(args.get("mode", "auto")).lower()
        if mode not in ("auto", "structural", "llm"):
            mode = "auto"

        requested_model = args.get("model")
        config = get_store()

        sess_dir = Paths.root / "sessions" / agent_name
        sess_dir.mkdir(parents=True, exist_ok=True)

        session_id = args.get("session_id")
        active_session_id = args.get("active_session_id")
        context_messages = args.get("context_messages") or args.get("active_context_messages")

        # 1. Determine session_id
        if not session_id:
            if active_session_id:
                session_id = active_session_id
            else:
                files = [f for f in sess_dir.glob("*.jsonl") if not f.name.endswith(".summarized")]
                if not files:
                    files = list(sess_dir.glob("*.jsonl*"))
                if files:
                    latest = max(files, key=lambda p: p.stat().st_mtime)
                    session_id = latest.stem.replace(".jsonl", "")
                else:
                    return ToolResult(success=False, output=f"❌ Nessuna sessione trovata per l'agente '{agent_name}'.", error="No session found")

        # 2. Determine message source (in-memory for prefix caching hit vs on-disk)
        messages: List[Dict[str, Any]] = []
        is_active_context = False

        if context_messages and (session_id == active_session_id or not active_session_id):
            messages = list(context_messages)
            is_active_context = True
        else:
            target_file = sess_dir / f"{session_id}.jsonl"
            if not target_file.exists():
                target_file = sess_dir / f"{session_id}.jsonl.summarized"
            if not target_file.exists():
                matches = list(sess_dir.glob(f"{session_id}*.jsonl*"))
                if matches:
                    target_file = matches[0]

            if target_file.exists():
                try:
                    file_text = await safe_read_text(target_file, encoding="utf-8")
                    for line in file_text.splitlines():
                        if not line.strip():
                            continue
                        try:
                            entry = json.loads(line)
                            messages.append(entry)
                        except json.JSONDecodeError:
                            continue
                except Exception as e:
                    logger.error("Failed to read session file %s: %s", target_file, e)
                    return ToolResult(success=False, output=f"❌ Errore nella lettura del file sessione '{target_file}': {e}", error=str(e))
            else:
                if not messages:
                    return ToolResult(success=False, output=f"❌ File sessione '{session_id}' non trovato in {sess_dir}.", error="Session file not found")

        # Discard and eliminate empty or unanswered sessions (<= 1 message and no assistant response)
        has_assistant = any(isinstance(m, dict) and m.get("role") == "assistant" for m in messages)
        if len(messages) <= 1 and not has_assistant:
            logger.info(
                "🗑️ [MEMORIA] Sessione '%s' ha solo %d messaggi e nessuna risposta assistant: eliminata a priori.",
                session_id, len(messages)
            )
            target_file = sess_dir / f"{session_id}.jsonl"
            if not target_file.exists():
                target_file = sess_dir / f"{session_id}.jsonl.summarized"
            if not target_file.exists():
                matches = list(sess_dir.glob(f"{session_id}*.jsonl*"))
                if matches:
                    target_file = matches[0]
            if target_file.exists():
                try:
                    target_file.unlink()
                    logger.info("🗑️ Rimosso file sessione non valida: %s", target_file)
                except Exception as e:
                    logger.warning("Impossibile eliminare il file sessione %s: %s", target_file, e)

            stale_summary = sess_dir / f"{session_id}.summary.md"
            if stale_summary.exists():
                try:
                    stale_summary.unlink()
                except Exception:
                    pass

            return ToolResult(
                success=False,
                output=f"⚠️ Sessione '{session_id}' eliminata a priori: contiene solo {len(messages)} messaggio/i senza risposta assistant.",
                error="Empty or unanswered session discarded",
            )

        logger.info(
            "📝 [MEMORIA] Inizio riassunto sessione '%s' (%d messaggi) per l'agente '%s' [Modalità: %s, In-Memory: %s]",
            session_id, len(messages), agent_name, mode, is_active_context
        )

        # 3. Generate summary according to mode
        summary_text = ""
        llm_error = None

        if mode in ("auto", "llm"):
            try:
                summary_text = await self._summarize_via_llm(
                    messages=messages,
                    session_id=session_id,
                    agent_name=agent_name,
                    model_override=requested_model,
                    is_active_context=is_active_context,
                )
            except Exception as e:
                llm_error = e
                logger.warning(f"LLM summarization failed: {e}")

        if not summary_text:
            if mode == "llm":
                return ToolResult(success=False, output=f"❌ Errore nella sintesi LLM: {llm_error}", error=str(llm_error))
            # Fallback (auto or structural)
            summary_text = self._summarize_structural(session_id, messages)

        # 4. Save to disk archive: sessions/<agent_name>/<session_id>.summary.md
        summary_file = sess_dir / f"{session_id}.summary.md"
        try:
            await atomic_write_text(summary_file, summary_text, encoding="utf-8")
            logger.info("💾 [MEMORIA] Archivio riassunto salvato in: %s", summary_file)
        except Exception as e:
            logger.error("Failed to write summary file %s: %s", summary_file, e)

        # Log generated summary preview
        summary_preview = "\n".join("   " + line for line in summary_text.strip().splitlines()[:6])
        logger.info("📄 [MEMORIA] Sommario generato per sessione '%s':\n%s\n   ...", session_id, summary_preview)

        # 5. Update memory.md rolling buffer
        if args.get("update_memory", True):
            try:
                from core.memory import MemoryManager
                mem_mgr = MemoryManager(config)
                if hasattr(mem_mgr, "append_session_summary_async"):
                    await mem_mgr.append_session_summary_async(
                        agent_name=agent_name,
                        session_id=session_id,
                        summary=summary_text,
                        max_rolling=3
                    )
                else:
                    mem_mgr.append_session_summary(
                        agent_name=agent_name,
                        session_id=session_id,
                        summary=summary_text,
                        max_rolling=3
                    )
                logger.info("🔄 [MEMORIA] Aggiornato rolling buffer in agents/%s/memory.md (max 3 sessioni chiuse)", agent_name)
            except Exception as e:
                logger.warning("Failed to update memory.md rolling buffer: %s", e)

        return ToolResult(success=True, output=summary_text)


    async def _summarize_via_llm(
        self,
        messages: List[Dict[str, Any]],
        session_id: str,
        agent_name: str,
        model_override: Optional[str] = None,
        is_active_context: bool = False,
    ) -> str:
        """Call LLM API using cache-aware prefixing if session is active in context."""
        config = get_store()
        agent_data = config.get_dict(f"agents.{agent_name}") or {}

        model_key = model_override or agent_data.get("model") or config.get_default("global.default_model", "")
        if "/" in model_key:
            provider_name, model_name = model_key.split("/", 1)
        else:
            provider_name = agent_data.get("provider", "LMStudio")
            model_name = model_key

        provider_config = config.get_dict(f"providers.{provider_name}") or {}
        base_url = provider_config.get("base_url", "http://127.0.0.1:1234/v1/chat/completions")
        api_key = provider_config.get("api_key", "")

        models_dict = provider_config.get("models") or {}
        model_config = models_dict.get(model_name) or {}
        model_id = model_config.get("id") or model_name

        from core.engine.llm_client import normalize_endpoint
        endpoint = normalize_endpoint(base_url)

        directive = (
            "Genera un riassunto conciso ed efficace (in italiano, massimo 4-6 punti salienti) "
            "della sessione di lavoro appena conclusa. Evidenzia: 1) Obiettivi e richieste principali; "
            "2) Tool o comandi eseguiti e risultati; 3) Eventuali decisioni prese o informazioni utili da ricordare."
        )

        api_messages: List[Dict[str, Any]] = []
        if is_active_context and messages:
            for m in messages:
                role = m.get("role")
                if role in ("system", "user", "assistant"):
                    api_messages.append({"role": role, "content": str(m.get("content", ""))})
            api_messages.append({"role": "user", "content": directive})
        else:
            transcript_lines = []
            for m in messages:
                role = m.get("role", "")
                content = m.get("content", "")
                name = m.get("name", "")
                if role in ("user", "user_tool"):
                    transcript_lines.append(f"Utente: {content}")
                elif role in ("ai", "assistant"):
                    transcript_lines.append(f"Assistente: {content}")
                elif role == "tool":
                    transcript_lines.append(f"Tool [{name}]: {content[:300]}")

            transcript_text = "\n".join(transcript_lines)
            if len(transcript_text) > 12000:
                transcript_text = transcript_text[:6000] + "\n...[OMESSO]...\n" + transcript_text[-6000:]

            api_messages = [
                {
                    "role": "system",
                    "content": (
                        "Sei l'assistente di sintesi e memoria di CecioClaw. "
                        "Il tuo compito è distillare e riassumere in modo chiaro e conciso le sessioni di lavoro."
                    )
                },
                {
                    "role": "user",
                    "content": f"Ecco la trascrizione della sessione {session_id}:\n\n{transcript_text}\n\n{directive}"
                }
            ]

        payload = {
            "model": model_id,
            "messages": api_messages,
            "temperature": 0.3,
            "max_tokens": 1024,
        }

        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        async with httpx.AsyncClient(timeout=45.0) as client:
            resp = await client.post(endpoint, json=payload, headers=headers)
            resp.raise_for_status()
            data = resp.json()

        choices = data.get("choices") or []
        if not choices:
            raise RuntimeError("Nessuna risposta generata dall'LLM")

        content = choices[0].get("message", {}).get("content", "").strip()
        from core.engine.llm_client import extract_thinking
        clean_content, _ = extract_thinking(content)
        return clean_content or content

    def _summarize_structural(self, session_id: str, messages: List[Dict[str, Any]]) -> str:
        """Generate deterministic, token-free structural summary from session events."""
        user_turns: List[str] = []
        tools_executed: Dict[str, int] = {}
        total_events = len(messages)

        for m in messages:
            role = m.get("role")
            content = str(m.get("content", "")).strip()

            if role == "user":
                clean_msg = content
                if clean_msg.startswith("[") and "]" in clean_msg[:8]:
                    clean_msg = clean_msg.split("]", 1)[1].strip()
                if clean_msg:
                    user_turns.append(clean_msg)

            elif role == "user_tool":
                cmd = content.split()[0] if content else "/tool"
                tools_executed[cmd] = tools_executed.get(cmd, 0) + 1

            elif role == "tool":
                tool_name = m.get("name", "tool")
                tools_executed[tool_name] = tools_executed.get(tool_name, 0) + 1

            if "tool_calls" in m and isinstance(m["tool_calls"], list):
                for tc in m["tool_calls"]:
                    fn_name = tc.get("function", {}).get("name") or tc.get("name")
                    if fn_name:
                        tools_executed[fn_name] = tools_executed.get(fn_name, 0) + 1

        tools_str_parts = [f"`{name}` ({cnt})" for name, cnt in tools_executed.items()]
        tools_summary = ", ".join(tools_str_parts) if tools_str_parts else "Nessun tool eseguito"

        topics_str = ""
        if user_turns:
            sample_turns = user_turns[:4]
            topics_lines = []
            for t in sample_turns:
                t_trunc = t[:90] + "..." if len(t) > 90 else t
                topics_lines.append(f"  - {t_trunc}")
            topics_str = "\n".join(topics_lines)
        else:
            topics_str = "  - Nessuna interazione utente rilevata."

        lines = [
            f"### Session {session_id}",
            f"- **Turni Utente**: {len(user_turns)} interazioni",
            f"- **Tool Eseguiti**: {tools_summary}",
            f"- **Richieste Principali**:\n{topics_str}",
            f"- **Esito**: Sessione archiviata con {total_events} eventi registrati."
        ]
        return "\n".join(lines)
