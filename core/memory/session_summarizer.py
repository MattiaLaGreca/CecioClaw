"""Core session summarization service for CecioClaw.

Handles cache-aware LLM summarization and deterministic structural fallback,
empty-session pruning, .summary.md archiving, and rolling buffer updates.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx

from core.common import Paths
from core.common.file_io import atomic_write_text, safe_read_text
from core.config import get_store
from core.dispatcher.base_tool import ToolResult

logger = logging.getLogger("cecioclaw.memory.summarizer")


class SessionSummarizer:
    """Core service for summarizing active or archived agent sessions."""

    @staticmethod
    def summarize_structural(session_id: str, messages: List[Dict[str, Any]]) -> str:
        """Generate deterministic, token-free structural summary from session events."""
        user_turns: List[str] = []
        tools_executed: Dict[str, int] = {}
        total_events = len(messages)

        for msg in messages:
            role = msg.get("role")
            content = str(msg.get("content", "")).strip()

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
                tool_name = msg.get("name", "tool")
                tools_executed[tool_name] = tools_executed.get(tool_name, 0) + 1

            if "tool_calls" in msg and isinstance(msg["tool_calls"], list):
                for tc in msg["tool_calls"]:
                    fn_name = tc.get("function", {}).get("name") or tc.get("name")
                    if fn_name:
                        tools_executed[fn_name] = tools_executed.get(fn_name, 0) + 1

        tools_parts = [f"`{name}` ({cnt})" for name, cnt in tools_executed.items()]
        tools_summary = ", ".join(tools_parts) if tools_parts else "Nessun tool eseguito"

        if user_turns:
            topics_lines = [
                f"  - {t[:90] + '...' if len(t) > 90 else t}"
                for t in user_turns[:4]
            ]
            topics_str = "\n".join(topics_lines)
        else:
            topics_str = "  - Nessuna interazione utente rilevata."

        return "\n".join([
            f"### Session {session_id}",
            f"- **Turni Utente**: {len(user_turns)} interazioni",
            f"- **Tool Eseguiti**: {tools_summary}",
            f"- **Richieste Principali**:\n{topics_str}",
            f"- **Esito**: Sessione archiviata con {total_events} eventi registrati.",
        ])

    @staticmethod
    async def summarize_via_llm(
        messages: List[Dict[str, Any]],
        session_id: str,
        agent_name: str,
        model_override: Optional[str] = None,
        is_active_context: bool = False,
        config_store: Optional[Any] = None,
    ) -> str:
        """Call configured LLM endpoint using cache-aware prefixing when active."""
        config = config_store or get_store()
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

        from core.engine.llm_client import extract_thinking, normalize_endpoint
        endpoint = normalize_endpoint(base_url)

        directive = (
            "Genera un riassunto conciso ed efficace (in italiano, massimo 4-6 punti salienti) "
            "della sessione di lavoro appena conclusa. Evidenzia: 1) Obiettivi e richieste principali; "
            "2) Tool o comandi eseguiti e risultati; 3) Eventuali decisioni prese o informazioni utili da ricordare."
        )

        api_messages: List[Dict[str, Any]] = []
        if is_active_context and messages:
            for msg in messages:
                role = msg.get("role")
                if role in ("system", "user", "assistant"):
                    api_messages.append({"role": role, "content": str(msg.get("content", ""))})
            api_messages.append({"role": "user", "content": directive})
        else:
            transcript_lines = []
            for msg in messages:
                role = msg.get("role", "")
                content = msg.get("content", "")
                name = msg.get("name", "")
                if role in ("user", "user_tool"):
                    transcript_lines.append(f"Utente: {content}")
                elif role in ("ai", "assistant"):
                    transcript_lines.append(f"Assistente: {content}")
                elif role == "tool":
                    transcript_lines.append(f"Tool [{name}]: {str(content)[:300]}")

            transcript_text = "\n".join(transcript_lines)
            if len(transcript_text) > 12000:
                transcript_text = transcript_text[:6000] + "\n...[OMESSO]...\n" + transcript_text[-6000:]

            api_messages = [
                {
                    "role": "system",
                    "content": (
                        "Sei l'assistente di sintesi e memoria di CecioClaw. "
                        "Il tuo compito è distillare e riassumere in modo chiaro e conciso le sessioni di lavoro."
                    ),
                },
                {
                    "role": "user",
                    "content": f"Ecco la trascrizione della sessione {session_id}:\n\n{transcript_text}\n\n{directive}",
                },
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
        clean_content, _ = extract_thinking(content)
        return clean_content or content

    @classmethod
    async def summarize_session(
        cls,
        agent_name: str = "default",
        session_id: Optional[str] = None,
        mode: str = "auto",
        model: Optional[str] = None,
        active_session_id: Optional[str] = None,
        context_messages: Optional[List[Dict[str, Any]]] = None,
        update_memory: bool = True,
        sessions_dir: Optional[Path] = None,
        memory_mgr: Optional[Any] = None,
        config_store: Optional[Any] = None,
    ) -> ToolResult:
        """Summarize an active or archived session, archive .summary.md, and update rolling buffer."""
        eff_mode = str(mode or "auto").lower()
        if eff_mode not in ("auto", "structural", "llm"):
            eff_mode = "auto"

        config = config_store or get_store()
        sess_dir = (Path(sessions_dir) / agent_name) if sessions_dir is not None else (Paths.sessions / agent_name)
        sess_dir.mkdir(parents=True, exist_ok=True)

        target_sid = session_id
        if not target_sid:
            if active_session_id:
                target_sid = active_session_id
            else:
                files = [f for f in sess_dir.glob("*.jsonl") if not f.name.endswith(".summarized")]
                if not files:
                    files = list(sess_dir.glob("*.jsonl*"))
                if files:
                    latest = max(files, key=lambda p: p.stat().st_mtime)
                    target_sid = latest.stem.replace(".jsonl", "")
                else:
                    return ToolResult(
                        success=False,
                        output=f"❌ Nessuna sessione trovata per l'agente '{agent_name}'.",
                        error="No session found",
                    )

        messages: List[Dict[str, Any]] = []
        is_active_context = False

        if context_messages and (target_sid == active_session_id or not active_session_id):
            messages = list(context_messages)
            is_active_context = True
        else:
            target_file = sess_dir / f"{target_sid}.jsonl"
            if not target_file.exists():
                target_file = sess_dir / f"{target_sid}.jsonl.summarized"
            if not target_file.exists():
                matches = list(sess_dir.glob(f"{target_sid}*.jsonl*"))
                if matches:
                    target_file = matches[0]

            if target_file.exists():
                try:
                    file_text = await safe_read_text(target_file, encoding="utf-8")
                    for line in file_text.splitlines():
                        if not line.strip():
                            continue
                        try:
                            messages.append(json.loads(line))
                        except json.JSONDecodeError:
                            continue
                except Exception as exc:
                    logger.error("Failed to read session file %s: %s", target_file, exc)
                    return ToolResult(
                        success=False,
                        output=f"❌ Errore nella lettura del file sessione '{target_file}': {exc}",
                        error=str(exc),
                    )
            elif not messages:
                return ToolResult(
                    success=False,
                    output=f"❌ File sessione '{target_sid}' non trovato in {sess_dir}.",
                    error="Session file not found",
                )

        # Discard empty or unanswered sessions (<= 1 non-metadata message and no assistant response)
        conv_messages = [
            m for m in messages
            if isinstance(m, dict) and m.get("_type") != "metadata"
        ]
        has_assistant = any(m.get("role") in ("assistant", "ai") for m in conv_messages)
        if len(conv_messages) <= 1 and not has_assistant:
            logger.info(
                "🗑️ [MEMORIA] Sessione '%s' ha solo %d messaggi e nessuna risposta assistant: eliminata a priori.",
                target_sid,
                len(conv_messages),
            )
            target_file = sess_dir / f"{target_sid}.jsonl"
            if not target_file.exists():
                target_file = sess_dir / f"{target_sid}.jsonl.summarized"
            if not target_file.exists():
                matches = list(sess_dir.glob(f"{target_sid}*.jsonl*"))
                if matches:
                    target_file = matches[0]
            if target_file.exists():
                try:
                    target_file.unlink()
                except Exception as exc:
                    logger.warning("Impossibile eliminare il file sessione %s: %s", target_file, exc)

            stale_summary = sess_dir / f"{target_sid}.summary.md"
            if stale_summary.exists():
                try:
                    stale_summary.unlink()
                except Exception:
                    pass

            return ToolResult(
                success=False,
                output=f"⚠️ Sessione '{target_sid}' eliminata a priori: contiene solo {len(conv_messages)} messaggio/i senza risposta assistant.",
                error="Empty or unanswered session discarded",
            )

        logger.info(
            "📝 [MEMORIA] Inizio riassunto sessione '%s' (%d messaggi) per l'agente '%s' [Modalità: %s, In-Memory: %s]",
            target_sid,
            len(messages),
            agent_name,
            eff_mode,
            is_active_context,
        )

        summary_text = ""
        llm_error: Optional[Exception] = None
        if eff_mode in ("auto", "llm"):
            try:
                summary_text = await cls.summarize_via_llm(
                    messages=messages,
                    session_id=target_sid,
                    agent_name=agent_name,
                    model_override=model,
                    is_active_context=is_active_context,
                    config_store=config,
                )
            except Exception as exc:
                llm_error = exc
                logger.warning("LLM summarization failed: %s", exc)

        if not summary_text:
            if eff_mode == "llm":
                return ToolResult(
                    success=False,
                    output=f"❌ Errore nella sintesi LLM: {llm_error}",
                    error=str(llm_error),
                )
            summary_text = cls.summarize_structural(target_sid, messages)

        summary_file = sess_dir / f"{target_sid}.summary.md"
        try:
            await atomic_write_text(summary_file, summary_text, encoding="utf-8")
            logger.info("💾 [MEMORIA] Archivio riassunto salvato in: %s", summary_file)
        except Exception as exc:
            logger.error("Failed to write summary file %s: %s", summary_file, exc)

        if update_memory:
            try:
                from core.memory import MemoryManager

                mgr = memory_mgr or MemoryManager(config)
                if hasattr(mgr, "append_session_summary_async"):
                    await mgr.append_session_summary_async(
                        agent_name=agent_name,
                        session_id=target_sid,
                        summary=summary_text,
                        max_rolling=3,
                    )
                else:
                    mgr.append_session_summary(
                        agent_name=agent_name,
                        session_id=target_sid,
                        summary=summary_text,
                        max_rolling=3,
                    )
            except Exception as exc:
                logger.warning("Failed to update memory.md rolling buffer: %s", exc)

        return ToolResult(success=True, output=summary_text)


__all__ = ["SessionSummarizer"]
