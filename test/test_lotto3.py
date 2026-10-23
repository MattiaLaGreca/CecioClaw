"""Unit tests for Lotto 3 (Kernel LLM, REACT Loop & Persistenza)."""

import json
import asyncio
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
import pytest

from core.engine.session_writer import SessionWriter
from core.engine.context_builder import ContextBuilder
from core.engine.engine_manager import CecioEngine
from core.engine.executor import EngineExecutor
from core.engine.llm_client import LLMClient, extract_thinking
from core.channels.telegram_channel import TelegramChannel
from core.dispatcher.base_tool import ToolResult


# ── 1. Session Persistence & SessionWriter (FIX-58, FIX-59, FIX-60, FIX-61) ────

@pytest.mark.asyncio
async def test_session_writer_metadata_header_and_iso_timestamp(tmp_path):
    """Verify FIX-60 and FIX-59: canonical metadata header and ISO 8601 timestamps."""
    writer = SessionWriter(
        agent="TestAgent",
        session_id="sess_123",
        base_dir=tmp_path,
        parent_agent="ParentAgent",
        parent_session_id="parent_sess_001",
    )

    await writer.append_async({"role": "user", "content": "Ciao"})
    await writer.append_async({"role": "ai", "content": "Salve!"})

    sess_file = tmp_path / "TestAgent" / "sess_123.jsonl"
    assert sess_file.exists()

    lines = [json.loads(line) for line in sess_file.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(lines) == 3

    # Header check (FIX-60)
    header = lines[0]
    assert header["_type"] == "metadata"
    assert header["session_id"] == "sess_123"
    assert header["agent"] == "TestAgent"
    assert header["parent_agent"] == "ParentAgent"
    assert header["parent_session_id"] == "parent_sess_001"
    assert "created_at" in header
    datetime.fromisoformat(header["created_at"])  # Must be valid ISO 8601

    # Timestamp check on appended entries (FIX-59)
    assert lines[1]["role"] == "user"
    assert lines[1]["content"] == "Ciao"
    assert "timestamp" in lines[1]
    datetime.fromisoformat(lines[1]["timestamp"])

    assert lines[2]["role"] == "ai"
    assert lines[2]["content"] == "Salve!"
    assert "timestamp" in lines[2]
    datetime.fromisoformat(lines[2]["timestamp"])


@pytest.mark.asyncio
async def test_session_writer_concurrent_appends(tmp_path):
    """Verify FIX-61: asyncio.Lock protects concurrent writes without file corruption."""
    writer = SessionWriter(agent="ConcurrentAgent", session_id="conc_001", base_dir=tmp_path)

    async def worker(idx: int):
        await writer.append_async({"role": "user", "content": f"msg_{idx}"})

    tasks = [worker(i) for i in range(25)]
    await asyncio.gather(*tasks)

    sess_file = tmp_path / "ConcurrentAgent" / "conc_001.jsonl"
    lines = [json.loads(line) for line in sess_file.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(lines) == 26  # 1 header + 25 messages
    assert lines[0]["_type"] == "metadata"


@pytest.mark.asyncio
async def test_tool_calls_persistence_and_restore(tmp_path):
    """Verify FIX-58: tool_calls and tool_call_id are saved to session and restored in valid OpenAI format."""
    sess_dir = tmp_path / "BotTool"
    sess_dir.mkdir(parents=True)
    sess_file = sess_dir / "1720000000_cli.jsonl"

    records = [
        {"_type": "metadata", "session_id": "1720000000_cli", "agent": "BotTool", "created_at": "2026-10-24T00:00:00Z"},
        {"role": "user", "content": "Controlla il meteo"},
        {
            "role": "ai",
            "content": "",
            "reasoning": "Devo chiamare il tool meteo",
            "tool_calls": [
                {
                    "id": "call_meteo_1",
                    "type": "function",
                    "function": {"name": "get_weather", "arguments": "{\"city\": \"Roma\"}"}
                }
            ]
        },
        {"role": "tool", "name": "get_weather", "content": "Soleggiato 22°C", "tool_call_id": "call_meteo_1"},
        {"role": "ai", "content": "A Roma c'è il sole e 22°C."}
    ]
    with open(sess_file, "w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r) + "\n")

    agent_cfg = {"new_session_on_startup": False}
    mock_config = MagicMock()
    mock_config.get.return_value = "BotTool"
    mock_config.get_default.return_value = "BotTool"
    mock_config.get_dict.side_effect = lambda k: {"BotTool": agent_cfg} if k == "agents" else (agent_cfg if k == "agents.BotTool" else {})

    engine = CecioEngine(config=mock_config, client_id="cli", agent_name="BotTool", sessions_dir=tmp_path)
    assert engine.session_id == "1720000000_cli"
    assert len(engine.context_window) == 4

    # Assistant message with tool calls properly restored
    asst_msg = engine.context_window[1]
    assert asst_msg["role"] == "assistant"
    assert "tool_calls" in asst_msg
    assert asst_msg["tool_calls"][0]["id"] == "call_meteo_1"
    assert asst_msg["tool_calls"][0]["function"]["name"] == "get_weather"

    # Tool result message properly restored
    tool_msg = engine.context_window[2]
    assert tool_msg["role"] == "tool"
    assert tool_msg["name"] == "get_weather"
    assert tool_msg["content"] == "Soleggiato 22°C"
    assert tool_msg["tool_call_id"] == "call_meteo_1"


# ── 2. KV Cache Stability & ContextBuilder (FIX-47, FIX-48, FIX-49) ─────────────

@pytest.mark.asyncio
async def test_frozen_system_prompt_immutability():
    """Verify FIX-47: Frozen System Prompt guarantees 100% KV cache hits across turns."""
    mock_engine = MagicMock()
    mock_engine.current_agent = "CacheBot"
    mock_engine.session_id = "sess_frozen_001"
    mock_engine.agent_config = {"working_directory": "agents/CacheBot"}

    builder = ContextBuilder(mock_engine)
    mock_memory = MagicMock()
    mock_memory.read_agent_file.return_value = "Memoria fissa"

    prompt1 = await builder.build_system_prompt(mock_memory)
    assert builder._frozen_prompt is not None

    # Modify memory read result: frozen prompt must NOT change
    mock_memory.read_agent_file.return_value = "Memoria alterata mid-session"
    prompt2 = await builder.build_system_prompt(mock_memory)
    assert prompt2 == prompt1
    assert "Memoria alterata mid-session" not in prompt2

    # Invalidate on session roll or force_refresh
    builder.invalidate_frozen_prompt()
    prompt3 = await builder.build_system_prompt(mock_memory)
    assert "Memoria alterata mid-session" in prompt3


@pytest.mark.asyncio
async def test_ephemeral_agent_excludes_memory():
    """Verify FIX-48: Agents marked ephemeral: true automatically exclude memory.md."""
    mock_engine = MagicMock()
    mock_engine.current_agent = "EphemeralBot"
    mock_engine.session_id = "eph_001"
    mock_engine.agent_config = {
        "ephemeral": True,
        "working_directory": "agents/EphemeralBot",
    }

    builder = ContextBuilder(mock_engine)
    mock_memory = MagicMock()
    mock_memory.read_agent_file.return_value = "Segreto che non deve essere caricato"

    prompt = await builder.build_system_prompt(mock_memory)
    assert "memory.md" not in prompt
    assert "Segreto che non deve essere caricato" not in prompt
    mock_memory.read_agent_file.assert_not_called()


@pytest.mark.asyncio
async def test_system_prompt_guardrail_truncation():
    """Verify FIX-49: Guardrail check warns and defensively truncates system prompt > 20,000 tokens."""
    mock_engine = MagicMock()
    mock_engine.current_agent = "HugeBot"
    mock_engine.session_id = "huge_001"
    mock_engine.agent_config = {"working_directory": "agents/HugeBot"}

    builder = ContextBuilder(mock_engine)
    mock_memory = MagicMock()
    # Provide a huge memory file > 80,000 chars (> 20,000 tokens)
    mock_memory.read_agent_file.return_value = "A" * 100000

    prompt = await builder.build_system_prompt(mock_memory)
    assert len(prompt) <= 85000
    assert "[WARNING: System prompt truncated - exceeded 20,000 tokens limit]" in prompt


# ── 3. Fast Context Saturation Ladder ──────────────────────────────────────────

@pytest.mark.asyncio
async def test_fast_context_saturation_ladder_preserves_active_turn():
    """Verify Phase 1 Fast RAM Pruning at 75% saturation leaves active turn 100% untouched."""
    mock_engine = MagicMock()
    mock_engine.context_max_tokens = 1000  # Saturation threshold: 750 tokens
    mock_engine.agent_config = {"preserve_thinking_in_history": False}
    mock_engine.config.get_default.return_value = 25
    mock_engine._get_context_size_info.return_value = {"tokens": 800}

    # Past completed turn
    past_tool_huge = "R" * 500
    past_turn = [
        {"role": "user", "content": "Turno passato"},
        {"role": "assistant", "content": "<think>\nVecchi pensieri\n</think>\nRisposta passata"},
        {"role": "tool", "name": "read_file", "content": past_tool_huge, "tool_call_id": "c1"},
        {"role": "assistant", "content": "Fine turno passato"}
    ]

    # Current active turn
    active_tool_huge = "A" * 500
    active_turn = [
        {"role": "user", "content": "Turno attivo corrente"},
        {"role": "assistant", "content": "<think>\nPensiero attivo critico\n</think>\nEseguo azione", "tool_calls": [{"id": "c2", "name": "tool_act"}]},
        {"role": "tool", "name": "tool_act", "content": active_tool_huge, "tool_call_id": "c2"}
    ]

    mock_engine.context_window = past_turn + active_turn

    # Execute Phase 1 fast RAM pruning directly via engine method
    pruned = CecioEngine.fast_prune_past_turns(mock_engine)
    assert pruned is True

    # 1. Past turn assertions: thinking pruned, tool truncated to <= 200 chars
    past_asst_msg = mock_engine.context_window[1]
    assert "<think>" not in past_asst_msg["content"]
    assert "Risposta passata" in past_asst_msg["content"]

    past_tool_msg = mock_engine.context_window[2]
    assert len(past_tool_msg["content"]) <= 200
    assert "... [TRUNCATED] ..." in past_tool_msg["content"]

    # 2. CRITICAL RULE: Active turn messages MUST REMAIN 100% UNTOUCHED
    active_asst_msg = mock_engine.context_window[5]
    assert "<think>\nPensiero attivo critico\n</think>" in active_asst_msg["content"]

    active_tool_msg = mock_engine.context_window[6]
    assert active_tool_msg["content"] == active_tool_huge
    assert len(active_tool_msg["content"]) == 500


# ── 4. Thinking & Telegram Smart Chunking (FIX-54, FIX-55, FIX-56) ──────────────

def test_extract_thinking_variants():
    """Verify FIX-56: extract_thinking supports both <think> and <thought> tags."""
    # <think> tag
    clean1, think1 = extract_thinking("<think>\nRagionamento 1\n</think>\nRisposta 1")
    assert clean1 == "Risposta 1"
    assert think1 == "Ragionamento 1"

    # <thought> tag
    clean2, think2 = extract_thinking("<thought>\nRagionamento 2\n</thought>\nRisposta 2")
    assert clean2 == "Risposta 2"
    assert think2 == "Ragionamento 2"

    # Mixed tags and case-insensitivity
    clean3, think3 = extract_thinking("<THINK>CoT 1</THINK><thought>CoT 2</thought>Testo finale <done>")
    assert clean3 == "Testo finale"
    assert "CoT 1" in think3
    assert "CoT 2" in think3


def test_telegram_smart_chunking_semantic_split():
    """Verify FIX-55: Telegram Smart Chunking splits on paragraphs and preserves quotes and code blocks."""
    # 1. Split across paragraphs
    p1 = "Paragrafo 1. " + ("Testo lungo " * 150)
    p2 = "Paragrafo 2. " + ("Altro testo " * 150)
    text = f"{p1}\n\n{p2}"

    chunks = TelegramChannel.smart_chunk_text(text, max_chars=1200)
    assert len(chunks) >= 2
    for c in chunks:
        assert len(c) <= 1200

    # 2. Quote preservation across chunks
    quote_text = "> 💭 *Thinking...*\n" + "\n".join(f"> Riga citazione {i}" for i in range(100))
    q_chunks = TelegramChannel.smart_chunk_text(quote_text, max_chars=400)
    assert len(q_chunks) >= 2
    for c in q_chunks:
        assert len(c) <= 400
        # Check that continuation chunks maintain quote prefix
        lines = [l for l in c.splitlines() if l.strip()]
        assert all(l.startswith(">") for l in lines)

    # 3. Code block closing and reopening
    code_text = "```python\ndef test():\n" + "\n".join(f"    print('Line {i}')" for i in range(100)) + "\n```"
    code_chunks = TelegramChannel.smart_chunk_text(code_text, max_chars=400)
    assert len(code_chunks) >= 2
    for i, c in enumerate(code_chunks):
        assert len(c) <= 400
        if i == 0:
            assert c.endswith("```")
        elif i == len(code_chunks) - 1:
            assert c.startswith("```python")
            assert c.endswith("```")
        else:
            assert c.startswith("```python")
            assert c.endswith("```")


# ── 5. Post-Tool Directive & Laya Relevance Filter ─────────────────────────────

@pytest.mark.asyncio
async def test_post_tool_done_only_suppressed_without_laya():
    """Verify that assistant response of ONLY <DONE> after a tool is immediately suppressed with zero overhead."""
    mock_engine = MagicMock()
    mock_engine.context_window = []
    mock_engine.context_max_tokens = 4096
    mock_engine.agent_config = {"max_iterations": 5}
    mock_engine.model_config = {}
    mock_engine.config.get_default.return_value = 25
    mock_engine.config.get_dict.return_value = {
        "read_file": {"show_output_chars": -1}  # Output shown to user!
    }
    mock_engine._check_context_saturation = AsyncMock()
    mock_engine._append_session = AsyncMock()
    mock_engine._print = MagicMock()
    mock_engine._print_markdown = MagicMock()

    mock_builder = MagicMock()
    mock_builder.build_system_prompt = AsyncMock(return_value="SysPrompt")
    mock_engine._context_builder = mock_builder

    # Iteration 1: Calls tool read_file
    # Iteration 2: Assistant responds with ONLY <DONE>
    tool_call = {"id": "c1", "name": "read_file", "arguments": {"path": "test.txt"}}
    mock_llm = MagicMock()
    mock_llm.call_lmstudio = AsyncMock(side_effect=[
        ("", [tool_call], ""),
        ("<DONE>", [], "")
    ])
    mock_engine._llm_client = mock_llm

    mock_dispatcher = MagicMock()
    mock_tool_cfg = MagicMock()
    mock_tool_cfg.default_settings = {"show_output_chars": -1}
    mock_tool_cfg.name = "read_file"
    mock_tool_cfg.func = AsyncMock(return_value=ToolResult(success=True, output="Contenuto file mostrato"))
    mock_dispatcher.get_tool_config.return_value = mock_tool_cfg

    # Mock Laya: should NOT be called at all
    mock_reflex = MagicMock()
    mock_reflex.is_enabled.return_value = True
    mock_reflex.check_post_tool_relevance = AsyncMock()
    mock_engine.reflex_layer = mock_reflex

    reply_callback = AsyncMock()
    executor = EngineExecutor(mock_engine)
    await executor.process_input("Leggi il file", mock_dispatcher, MagicMock(), reply_callback=reply_callback)

    # Tool banner was sent, but assistant text (<DONE>) was completely suppressed without calling Laya
    mock_reflex.check_post_tool_relevance.assert_not_called()
    assert reply_callback.call_count == 1  # Only the tool banner 🔧
    assert "🔧" in reply_callback.call_args_list[0][0][0]


@pytest.mark.asyncio
async def test_post_tool_laya_classifies_superfluo_vs_utile():
    """Verify that assistant text before <DONE> is evaluated by Laya: superfluo is suppressed, utile is sent."""
    mock_engine = MagicMock()
    mock_engine.context_window = []
    mock_engine.context_max_tokens = 4096
    mock_engine.agent_config = {"max_iterations": 5}
    mock_engine.model_config = {}
    mock_engine.config.get_default.return_value = 25
    mock_engine.config.get_dict.return_value = {
        "finanza": {"show_output_chars": -1}
    }
    mock_engine._check_context_saturation = AsyncMock()
    mock_engine._append_session = AsyncMock()
    mock_engine._print = MagicMock()
    mock_engine._print_markdown = MagicMock()

    mock_builder = MagicMock()
    mock_builder.build_system_prompt = AsyncMock(return_value="SysPrompt")
    mock_engine._context_builder = mock_builder

    # Case A: Superfluous message -> Suppressed
    mock_llm = MagicMock()
    tool_call = {"id": "c1", "name": "finanza", "arguments": {}}
    mock_llm.call_lmstudio = AsyncMock(side_effect=[
        ("", [tool_call], ""),
        ("Ho eseguito la registrazione con successo! <DONE>", [], "")
    ])
    mock_engine._llm_client = mock_llm

    mock_dispatcher = MagicMock()
    mock_tool_cfg = MagicMock()
    mock_tool_cfg.default_settings = {"show_output_chars": -1}
    mock_tool_cfg.name = "finanza"
    mock_tool_cfg.func = AsyncMock(return_value=ToolResult(success=True, output="Transazione salvata: 50€"))
    mock_dispatcher.get_tool_config.return_value = mock_tool_cfg

    mock_reflex = MagicMock()
    mock_reflex.is_enabled.return_value = True
    mock_reflex.check_post_tool_relevance = AsyncMock(return_value="superfluo/ovvio")
    mock_engine.reflex_layer = mock_reflex

    reply_cb_a = AsyncMock()
    executor = EngineExecutor(mock_engine)
    await executor.process_input("Aggiungi spesa", mock_dispatcher, MagicMock(), reply_callback=reply_cb_a)

    mock_reflex.check_post_tool_relevance.assert_called_once()
    assert reply_cb_a.call_count == 1  # Only tool banner, superfluo was suppressed!

    # Case B: Useful observation -> Sent with <DONE> stripped
    mock_engine.context_window = []
    mock_llm.call_lmstudio = AsyncMock(side_effect=[
        ("", [tool_call], ""),
        ("Attenzione: il saldo residuo è sceso sotto i 100€! <DONE>", [], "")
    ])
    mock_reflex.check_post_tool_relevance = AsyncMock(return_value="utile")

    reply_cb_b = AsyncMock()
    executor = EngineExecutor(mock_engine)
    await executor.process_input("Aggiungi spesa", mock_dispatcher, MagicMock(), reply_callback=reply_cb_b)

    assert reply_cb_b.call_count == 2  # 1. tool banner, 2. assistant message!
    final_msg = reply_cb_b.call_args_list[1][0][0]
    assert "Attenzione: il saldo residuo è sceso sotto i 100€!" in final_msg
    assert "<DONE>" not in final_msg


# ── 6. LLMClient Payload Cleanup (FIX-50) ──────────────────────────────────────

def test_llm_client_openai_payload_clean():
    """Verify FIX-50: lmstudio and chat_template_kwargs are completely removed from payload."""
    mock_engine = MagicMock()
    mock_engine.session_id = "test_sess"
    mock_engine.current_agent = "CleanBot"
    mock_engine.agent_config = {}
    mock_engine.config.get.return_value = None

    client = LLMClient(mock_engine)
    p_cfg = {"base_url": "http://localhost:1234/v1", "name": "Local"}
    m_cfg = {"id": "clean-model", "temperature": 0.7}

    url, payload, headers, model_id, is_stream = client._build_payload_and_headers(
        messages=[{"role": "user", "content": "Hi"}],
        dispatcher=None,
        p_cfg=p_cfg,
        m_cfg=m_cfg,
        m_key="Local/clean-model"
    )

    assert "lmstudio" not in payload
    assert "chat_template_kwargs" not in payload
    assert payload["stream_options"] == {"include_usage": True}
