"""Context Inspector for CecioClaw.

Provides transparent, structured, and human-readable debugging of:
1. The exact System Prompt breakdown (file by file, character counts, token estimates).
2. The active conversation history (context_window).
3. The registered tool schemas exposed to the model.
4. Generates an instant, beautifully formatted Markdown snapshot for every turn:
   `logs/<current_run>/turn_NNN_<agent>_context.md` and `logs/<current_run>/last_context.md`.
"""

import time
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple

from core.common import LoggerManager, Paths


class ContextInspector:
    """Inspects, analyzes, and dumps the complete context reaching the LLM."""

    _turn_counters: Dict[str, int] = {}

    @classmethod
    def reset_counter(cls, session_id: Optional[str] = None) -> None:
        """Reset turn counter for a session or globally."""
        if session_id:
            cls._turn_counters.pop(session_id, None)
        else:
            cls._turn_counters.clear()

    @classmethod
    def decompose_system_prompt(cls, system_prompt: str) -> List[Tuple[str, str, int, int]]:
        """Decompose system prompt into identified source sections.

        Returns:
            List of (section_title, content, char_count, estimated_tokens) tuples.
        """
        lines = system_prompt.splitlines(keepends=True)
        sections: List[Tuple[str, List[str]]] = []
        current_title = "Header / System Intro"
        current_lines: List[str] = []

        for line in lines:
            if line.startswith("### "):
                if current_lines:
                    sections.append((current_title, current_lines))
                    current_lines = []
                current_title = line.strip().replace("### ", "")
            else:
                current_lines.append(line)

        if current_lines:
            sections.append((current_title, current_lines))

        result: List[Tuple[str, str, int, int]] = []
        for title, raw_lines in sections:
            content = "".join(raw_lines).strip()
            char_count = len(content)
            # Rough token estimate: ~4 chars per token for Italian/technical text
            est_tokens = max(1, char_count // 4)
            result.append((title, content, char_count, est_tokens))

        return result

    @classmethod
    def dump_turn_context(
        cls,
        agent_name: str,
        session_id: str,
        iteration: int,
        system_prompt: str,
        context_window: List[Dict[str, Any]],
        tools_schema: Optional[List[Dict[str, Any]]] = None,
        model_name: str = "",
        reflex_info: Optional[Dict[str, Any]] = None,
    ) -> Tuple[Path, str]:
        """Generate a complete, structured Markdown snapshot of everything sent to the model.

        Args:
            agent_name: Name of active agent.
            session_id: Current session ID.
            iteration: Current REACT iteration (0-indexed).
            system_prompt: Full system prompt string.
            context_window: Current session message history.
            tools_schema: List of tool schemas passed to the LLM.
            model_name: Model identifier string.
            reflex_info: Optional dictionary with Laya System 1 evaluation details.

        Returns:
            Tuple of (Path to written markdown file, 1-line summary string for console logging).
        """
        current_turn = cls._turn_counters.get(session_id, 0) + 1
        cls._turn_counters[session_id] = current_turn

        run_dir = LoggerManager.get_run_dir(Paths.logs)
        if run_dir == Paths.logs:
            run_name = time.strftime("run_%Y-%m-%d_%H-%M-%S")
            run_dir = Paths.logs / run_name
        run_dir.mkdir(parents=True, exist_ok=True)

        is_mock_test = (
            "MagicMock" in str(session_id)
            or str(session_id).startswith(("test_", "tmp_"))
            or "mock" in str(session_id).lower()
            or agent_name == "TestAgent"
        )

        snapshot_file = run_dir / f"turn_{current_turn:03d}_{agent_name}_iter{iteration + 1}_context.md"
        last_file = run_dir / "last_context.md"

        sections = cls.decompose_system_prompt(system_prompt)
        sys_chars = sum(s[2] for s in sections)
        sys_tokens = sum(s[3] for s in sections)

        # Calculate history stats
        history_chars = 0
        for m in context_window:
            history_chars += len(str(m.get("content") or ""))
        history_tokens = max(1, history_chars // 4)

        # Calculate tool schema stats
        tool_count = len(tools_schema) if tools_schema else 0
        import json
        tools_str = json.dumps(tools_schema or [], ensure_ascii=False)
        tools_chars = len(tools_str)
        tools_tokens = max(1, tools_chars // 4)

        total_tokens = sys_tokens + history_tokens + tools_tokens

        # Build Markdown Document
        timestamp = time.strftime("%Y-%m-%d %H:%M:%S")
        md_lines = [
            f"# 🔍 CecioClaw Context Inspector — Turn #{current_turn} (Iter #{iteration + 1})",
            f"- **Agente**: `{agent_name}`",
            f"- **Session ID**: `{session_id}`",
            f"- **Timestamp**: `{timestamp}`",
            f"- **Modello**: `{model_name}`",
            "",
            "---",
            "## 📊 Breakdown del Contesto Inviato all'LLM",
            "",
            "| Componente | Origine / Sezione | Caratteri | Token Stimati (~4ch/tok) | Quota Contesto |",
            "|---|---|---|---|---|",
        ]

        for title, _, char_len, tok_len in sections:
            pct = (tok_len / total_tokens * 100) if total_tokens else 0
            md_lines.append(f"| System Prompt | `{title}` | {char_len:,} | ~{tok_len:,} | {pct:.1f}% |")

        sys_pct = (sys_tokens / total_tokens * 100) if total_tokens else 0
        hist_pct = (history_tokens / total_tokens * 100) if total_tokens else 0
        tools_pct = (tools_tokens / total_tokens * 100) if total_tokens else 0

        md_lines.extend([
            f"| **SUBTOTALE SYSTEM PROMPT** | Tutte le sezioni | **{sys_chars:,}** | **~{sys_tokens:,}** | **{sys_pct:.1f}%** |",
            f"| **CONTEXT WINDOW (Cronologia)** | {len(context_window)} messaggi attivi | **{history_chars:,}** | **~{history_tokens:,}** | **{hist_pct:.1f}%** |",
            f"| **TOOL FUNCTION SCHEMAS** | {tool_count} tool registrati | **{tools_chars:,}** | **~{tools_tokens:,}** | **{tools_pct:.1f}%** |",
            f"| 🏆 **TOTALE CONTESTO INVIATO** | Prompt + Storia + Schemi | **{(sys_chars + history_chars + tools_chars):,}** | **~{total_tokens:,}** | **100.0%** |",
            "",
            "---",
        ])

        # Reflex System 1 Section if present
        if reflex_info:
            md_lines.extend([
                "## ⚡ System 1 Reflex (Laya)",
                f"- **Stato inviato a Laya**: `{reflex_info.get('state', '').strip()}`",
                f"- **Tool candidati considerati**: `{reflex_info.get('candidates', [])}`",
                f"- **Scelta di Laya**: `{reflex_info.get('choice')}` (confidenza: {reflex_info.get('confidence', 0.0)*100:.1f}%)",
                f"- **Probabilità**: `{reflex_info.get('probabilities', {})}`",
                f"- **Suggerimento generato**: `{reflex_info.get('formatted_suggestion', 'Nessuno')}`",
                "",
                "---",
            ])

        # Active Message History
        md_lines.extend([
            f"## 💬 Cronologia Attiva nella Context Window ({len(context_window)} messaggi)",
            "",
        ])
        for idx, msg in enumerate(context_window):
            role = msg.get("role", "unknown").upper()
            content = msg.get("content", "")
            name = msg.get("name")
            header = f"### #{idx + 1} `[{role}]`" + (f" (Tool: `{name}`)" if name else "")
            md_lines.append(header)
            md_lines.append(f"```text\n{content}\n```\n")

        # System Prompt Details
        md_lines.extend([
            "---",
            "## 📜 System Prompt Integrale",
            "",
        ])
        for title, content, char_len, tok_len in sections:
            md_lines.extend([
                f"### 📁 `{title}` ({char_len:,} caratteri, ~{tok_len:,} token)",
                "```markdown",
                content,
                "```",
                "",
            ])

        # Tool Schemas
        md_lines.extend([
            "---",
            f"## 🛠️ Tool Function Calling Schemas ({tool_count} tool attivi)",
            "```json",
            json.dumps(tools_schema or [], indent=2, ensure_ascii=False),
            "```",
            "",
        ])

        full_md = "\n".join(md_lines)
        try:
            snapshot_file.write_text(full_md, encoding="utf-8")
            if not is_mock_test:
                last_file.write_text(full_md, encoding="utf-8")
        except Exception:
            pass

        # Build concise 1-line console summary
        top_sections = sorted(sections, key=lambda x: x[3], reverse=True)[:3]
        top_str = ", ".join(f"{s[0].split('/')[-1]}: ~{s[3]}tok" for s in top_sections)
        console_summary = (
            f"📥 [CONTEXT: {agent_name}] Totale: ~{total_tokens:,} tok "
            f"(System: ~{sys_tokens:,} [{top_str}], History: {len(context_window)} msg (~{history_tokens:,}tok), Tools: {tool_count}) "
            f"| Dump: {snapshot_file.name}"
        )

        return snapshot_file, console_summary

    @classmethod
    def append_llm_response(
        cls,
        snapshot_file: Path,
        thinking: str,
        content: str,
        tool_calls: List[Dict[str, Any]],
    ) -> None:
        """Append model reasoning, tool calls and output text to the context snapshot file."""
        try:
            import json
            lines = [
                "---",
                "## 🤖 Risposta Prodotta dal Modello",
                "",
            ]
            if thinking and thinking.strip():
                lines.extend([
                    "### 🧠 Ragionamento Interno (<think>)",
                    "```text",
                    thinking.strip(),
                    "```",
                    "",
                ])
            if tool_calls:
                lines.extend([
                    f"### ⚙️ Tool Calls Richieste ({len(tool_calls)})",
                    "```json",
                    json.dumps(tool_calls, indent=2, ensure_ascii=False),
                    "```",
                    "",
                ])
            if content and content.strip():
                lines.extend([
                    "### 💬 Testo Risposta per l'Utente",
                    "```markdown",
                    content.strip(),
                    "```",
                    "",
                ])
            with open(snapshot_file, "a", encoding="utf-8") as f:
                f.write("\n" + "\n".join(lines) + "\n")

            last_file = snapshot_file.parent / "last_context.md"
            is_mock = False
            try:
                header_snippet = snapshot_file.read_text(encoding="utf-8")[:500]
                if (
                    "MagicMock" in header_snippet
                    or "TestAgent" in header_snippet
                    or "mock" in header_snippet.lower()
                    or "Session ID: `test_" in header_snippet
                    or "Session ID: `tmp_" in header_snippet
                ):
                    is_mock = True
            except Exception:
                pass

            if not is_mock and last_file.exists():
                with open(last_file, "a", encoding="utf-8") as f:
                    f.write("\n" + "\n".join(lines) + "\n")
        except Exception:
            pass

