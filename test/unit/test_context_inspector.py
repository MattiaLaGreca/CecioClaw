"""Tests for ContextInspector (turn context snapshot and breakdown)."""

import pytest
from pathlib import Path
from core.engine.context_inspector import ContextInspector


def test_decompose_system_prompt() -> None:
    prompt = (
        "### Current Date\n2026-09-28 (Lunedì)\n\n"
        "### minimal/user.md\n# User\nMattia\n\n"
        "### identity.md\n# Identity\nRiccBot\n\n"
        "### instructions.md\n# Rules\nDirect action\n\n"
        "### memory.md\n# Memory\nTariffe Greta 20"
    )
    sections = ContextInspector.decompose_system_prompt(prompt)
    assert len(sections) == 5
    titles = [s[0] for s in sections]
    assert "Current Date" in titles
    assert "minimal/user.md" in titles
    assert "identity.md" in titles
    assert "instructions.md" in titles
    assert "memory.md" in titles

    for title, content, char_len, est_tokens in sections:
        assert char_len == len(content)
        assert est_tokens > 0


def test_dump_turn_context_and_append_response(tmp_path: Path) -> None:
    system_prompt = "### Current Date\n2026-09-28\n\n### instructions.md\nRegole operative"
    context_window = [
        {"role": "user", "content": "20 euro ripetizioni greta"},
    ]
    tools_schema = [
        {"type": "function", "function": {"name": "finanza", "description": "Contabilità"}}
    ]

    snap_file, summary = ContextInspector.dump_turn_context(
        agent_name="RiccBot",
        session_id="test_session_123",
        iteration=0,
        system_prompt=system_prompt,
        context_window=context_window,
        tools_schema=tools_schema,
        model_name="qwythos-9b",
    )

    assert snap_file.exists()
    assert "RiccBot" in summary
    assert "Totale:" in summary
    assert "instructions.md" in summary

    content = snap_file.read_text(encoding="utf-8")
    assert "# 🔍 CecioClaw Context Inspector" in content
    assert "Breakdown del Contesto" in content
    assert "Cronologia Attiva" in content
    assert "20 euro ripetizioni greta" in content
    assert "finanza" in content

    # Test appending LLM response
    ContextInspector.append_llm_response(
        snapshot_file=snap_file,
        thinking="The user wants to record an income.",
        content="✅ Registrata entrata di 20€!",
        tool_calls=[{"name": "finanza", "arguments": {"action": "add", "amount": 20}}],
    )

    updated_content = snap_file.read_text(encoding="utf-8")
    assert "Risposta Prodotta dal Modello" in updated_content
    assert "The user wants to record an income." in updated_content
    assert "Registrata entrata di 20€!" in updated_content
    assert "execute_trade" not in updated_content
