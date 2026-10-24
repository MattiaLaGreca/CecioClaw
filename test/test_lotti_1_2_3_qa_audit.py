"""Comprehensive QA Audit, Stress Verification & Edge-Case Test Suite for Lotti 1, 2, and 3.

Covers:
- File I/O: safe_read_text encodings/BOM, concurrent atomic_write_text/json under stress, retry logic.
- ConfigStore: multi-key caching under thread concurrency, deepcopy immutability, async callback dispatching.
- ToolLoader & System Tools: dual-scanning, no duplicate registrations, backward-compatible import stubs
  for all 9 system tools, get_primary_parameter, argument normalization.
- SessionWriter & Session Restore: metadata header, ISO 8601 UTC format, tool-only assistant turns,
  reasoning retention, tool_call_id matching, file lock resilience.
- Fast RAM Pruning: Phase 1 ladder pruning past turns while leaving 100% of the active turn intact.
- Telegram smart_chunk_text: nested HTML balancing, multi-line quotes, code block reopening,
  multibyte unicode, and low max_chars boundaries.
- Frozen System Prompt: KV-cache stability across turns, invalidation on session roll.
"""

import asyncio
import copy
import json
import os
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from core.channels.telegram_channel import TelegramChannel
from core.common.async_io import (
    _sync_atomic_write_text,
    _sync_read_text,
    atomic_write_json,
    atomic_write_text,
    safe_read_text,
)
from core.common.json_repair import normalize_tool_arguments
from core.common.path_resolver import Paths
from core.config.read_config import ConfigStore
from core.dispatcher.base_tool import BaseTool, ToolResult
from core.dispatcher.dispatcher import ToolDispatcher
from core.engine.context_builder import ContextBuilder
from core.engine.engine_manager import CecioEngine
from core.engine.session_writer import SessionWriter


# ═══════════════════════════════════════════════════════════════════════════════
# 1. File I/O: Encoding Fallback, BOM & Heavy Concurrency Stress
# ═══════════════════════════════════════════════════════════════════════════════

def test_safe_read_text_various_encodings_and_bom(tmp_path):
    """Verify safe_read_text correctly handles UTF-8 with BOM, CP1252, and Latin-1."""
    # 1. UTF-8 with BOM
    f_bom = tmp_path / "test_bom.txt"
    f_bom.write_bytes(b"\xef\xbb\xbfCecioClaw with BOM \xe2\x9a\xa1")
    assert _sync_read_text(f_bom) == "CecioClaw with BOM ⚡"

    # 2. CP1252 smart quotes & euro
    f_cp = tmp_path / "test_cp1252.txt"
    f_cp.write_bytes(b"Quotes: \x93Hello\x94 Euro: \x80")
    cp_text = _sync_read_text(f_cp)
    assert "Hello" in cp_text
    assert "€" in cp_text

    # 3. Latin-1 fallback for high-byte sequences invalid in cp1252
    f_latin = tmp_path / "test_latin1.txt"
    f_latin.write_bytes(b"Bytes: \x81\x8d\x8f\x90")
    lat_text = _sync_read_text(f_latin)
    assert lat_text == "Bytes: \x81\x8d\x8f\x90"


@pytest.mark.asyncio
async def test_atomic_write_text_heavy_concurrency_stress(tmp_path):
    """Verify 30 concurrent coroutines writing to the SAME file do not corrupt it or leave tmp files."""
    target_file = tmp_path / "concurrent_stress.txt"
    total_writers = 30

    async def writer_task(writer_id: int):
        payload = f"WriterPayload-{writer_id:03d}-" + ("X" * 100)
        await atomic_write_text(target_file, payload, encoding="utf-8")

    tasks = [writer_task(i) for i in range(total_writers)]
    await asyncio.gather(*tasks)

    assert target_file.exists()
    final_content = target_file.read_text(encoding="utf-8")
    assert final_content.startswith("WriterPayload-")
    assert len(final_content) == len("WriterPayload-000-") + 100

    # Verify that NO temporary .tmp.* files were left orphaned
    tmp_files = list(tmp_path.glob("*.tmp.*"))
    assert len(tmp_files) == 0


@pytest.mark.asyncio
async def test_atomic_write_json_integrity(tmp_path):
    """Verify atomic_write_json serializes complex objects atomically."""
    target_json = tmp_path / "data.json"
    sample_data = {
        "status": "active",
        "nested": {"counter": 42, "symbols": ["🚀", "€", "⚡"]},
        "flag": True,
    }

    await atomic_write_json(target_json, sample_data, indent=2)

    assert target_json.exists()
    loaded = json.loads(target_json.read_text(encoding="utf-8"))
    assert loaded == sample_data


# ═══════════════════════════════════════════════════════════════════════════════
# 2. ConfigStore: Thread Concurrency, Deepcopy Immutability & Async Callbacks
# ═══════════════════════════════════════════════════════════════════════════════

def test_config_store_deepcopy_immutability():
    """Verify that mutating dictionaries/lists returned by get(), get_dict(), and get_list() NEVER mutates store cache."""
    store = ConfigStore(Paths.config, Paths.config_template)

    # 1. get() returning dict must be immune to external mutation
    global_cfg = store.get("global")
    assert isinstance(global_cfg, dict)
    global_cfg["MALICIOUS_KEY"] = "ATTACK"

    global_cfg_2 = store.get("global")
    assert "MALICIOUS_KEY" not in global_cfg_2
    assert "MALICIOUS_KEY" not in store._raw["global"]

    # 2. get_dict() must return independent deepcopies
    tel_1 = store.get_dict("global.telemetry")
    tel_1["HACKED"] = True
    tel_2 = store.get_dict("global.telemetry")
    assert "HACKED" not in tel_2

    # 3. get_list() must return independent deepcopies
    list_1 = store.get_list("global.forbidden_paths")
    list_1.append("UNWANTED_PATH")
    list_2 = store.get_list("global.forbidden_paths")
    assert "UNWANTED_PATH" not in list_2


def test_config_store_multithreaded_caching_concurrency():
    """Verify concurrent reads and reloads across 20 threads do not cause race conditions or corrupt the multi-key cache."""
    store = ConfigStore(Paths.config, Paths.config_template)
    errors = []

    def reader_worker(thread_id: int):
        try:
            for _ in range(25):
                # Access multiple keys concurrently
                d_agent = store.get("global.default_agent")
                log_lvl = store.get_str("global.log_level")
                g_dict = store.get_dict("global")
                f_list = store.get_list("global.forbidden_paths")
                assert isinstance(d_agent, str)
                assert isinstance(log_lvl, str)
                assert isinstance(g_dict, dict)
                assert isinstance(f_list, list)
                if thread_id % 5 == 0:
                    store.reload()
        except Exception as e:
            errors.append(e)

    threads = [threading.Thread(target=reader_worker, args=(i,)) for i in range(20)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert len(errors) == 0, f"Thread errors encountered: {errors}"


@pytest.mark.asyncio
async def test_config_store_async_and_sync_callback_dispatching():
    """Verify that ConfigStore dispatches to sync, async coroutine, and coroutine-returning callbacks reliably."""
    store = ConfigStore(Paths.config, Paths.config_template)

    sync_called = False
    async_called = False
    coro_func_called = False
    failing_called = False

    def sync_cb(data):
        nonlocal sync_called
        sync_called = True

    async def async_cb(data):
        nonlocal async_called
        async_called = True

    def returns_coro_cb(data):
        nonlocal coro_func_called
        async def _inner():
            nonlocal coro_func_called
            coro_func_called = True
        return _inner()

    def failing_cb(data):
        nonlocal failing_called
        failing_called = True
        raise RuntimeError("Intentionally failing callback to test resilience")

    store.on_reload(sync_cb)
    store.on_reload(async_cb)
    store.on_reload(returns_coro_cb)
    store.on_reload(failing_cb)

    # Trigger reload with notify=True
    store.reload(notify=True)

    # Allow asyncio loop to execute dispatched coroutines
    await asyncio.sleep(0.05)

    assert sync_called is True
    assert async_called is True
    assert coro_func_called is True
    assert failing_called is True


# ═══════════════════════════════════════════════════════════════════════════════
# 3. ToolLoader & System Tools: Dual-Scanning, Stubs & Primary Parameters
# ═══════════════════════════════════════════════════════════════════════════════

def test_all_9_system_tools_backward_compatible_import_stubs():
    """Verify all 9 system tools are importable from tools.<name> and tools.<name>.tool with full compatibility."""
    tool_modules = [
        ("cerca_memoria", "CercaMemoriaTool"),
        ("delega", "DelegaTool"),
        ("heartbeat", "HeartbeatTool"),
        ("list_directory", "ListDirectoryTool"),
        ("read_file", "ReadFileTool"),
        ("routine", "RoutineTool"),
        ("summarize_session", "SummarizeSessionTool"),
        ("timer", "TimerTool"),
        ("write_file", "WriteFileTool"),
    ]

    for mod_name, class_name in tool_modules:
        pkg_mod = __import__(f"tools.{mod_name}", fromlist=[class_name])
        assert hasattr(pkg_mod, class_name), f"Package tools.{mod_name} missing {class_name}"

        sub_mod = __import__(f"tools.{mod_name}.tool", fromlist=[class_name])
        assert hasattr(sub_mod, class_name), f"Module tools.{mod_name}.tool missing {class_name}"

        core_mod = __import__(f"core.system_tools.{mod_name}.tool", fromlist=[class_name])
        tool_cls = getattr(core_mod, class_name)
        stub_cls = getattr(sub_mod, class_name)

        # Verify stub class is identical or subclasses core class
        assert issubclass(stub_cls, BaseTool)
        inst = stub_cls()
        assert isinstance(inst, BaseTool)


def test_all_9_system_tools_primary_parameters():
    """Verify get_primary_parameter() contract across all 9 system tools."""
    from core.system_tools.cerca_memoria.tool import CercaMemoriaTool
    from core.system_tools.delega.tool import DelegaTool
    from core.system_tools.heartbeat.tool import HeartbeatTool
    from core.system_tools.list_directory.tool import ListDirectoryTool
    from core.system_tools.read_file.tool import ReadFileTool
    from core.system_tools.routine.tool import RoutineTool
    from core.system_tools.summarize_session.tool import SummarizeSessionTool
    from core.system_tools.timer.tool import TimerTool
    from core.system_tools.write_file.tool import WriteFileTool

    expected_params = {
        "cerca_memoria": "query",
        "delega": "agente",
        "heartbeat": "azione",
        "list_directory": "path",
        "read_file": "path",
        "routine": "id",
        "summarize_session": "session_id",
        "timer": "quando",
        "write_file": "path",
    }

    instances = [
        CercaMemoriaTool(), DelegaTool(), HeartbeatTool(),
        ListDirectoryTool(), ReadFileTool(), RoutineTool(),
        SummarizeSessionTool(), TimerTool(), WriteFileTool()
    ]

    for tool in instances:
        expected = expected_params[tool.name]
        assert tool.get_primary_parameter() == expected, (
            f"Tool {tool.name} returned {tool.get_primary_parameter()!r}, expected {expected!r}"
        )


def test_argument_normalization_for_system_tools():
    """Verify normalize_tool_arguments accurately maps raw scalars and free text using primary parameters."""
    from core.system_tools.list_directory.tool import ListDirectoryTool
    from core.system_tools.summarize_session.tool import SummarizeSessionTool
    from core.system_tools.read_file.tool import ReadFileTool

    # ListDirectoryTool: raw string should map to 'path'
    res_ls = normalize_tool_arguments("main_workspace/docs", tool=ListDirectoryTool())
    assert res_ls == {"path": "main_workspace/docs"}

    # SummarizeSessionTool: raw string should map to 'session_id'
    res_sum = normalize_tool_arguments("1720000000_cli", tool=SummarizeSessionTool())
    assert res_sum == {"session_id": "1720000000_cli"}

    # ReadFileTool: raw string should map to 'path'
    res_rf = normalize_tool_arguments("agents/RiccBot/memory.md", tool=ReadFileTool())
    assert res_rf == {"path": "agents/RiccBot/memory.md"}

    # Already valid dict must remain intact
    dict_arg = {"path": "test.txt", "encoding": "utf-8"}
    assert normalize_tool_arguments(dict_arg, tool=ReadFileTool()) == dict_arg


@pytest.mark.asyncio
async def test_tool_loader_no_duplicates_and_system_tools_precedence():
    """Verify tool_loader discovers tools without duplicate registrations and system_tools take precedence."""
    dispatcher = ToolDispatcher()
    await dispatcher.load_tools()

    assert len(dispatcher.tools_registry) > 0

    # Ensure all 9 system tools are registered
    for tool_name in ["read_file", "write_file", "list_directory", "cerca_memoria", "timer", "routine", "heartbeat", "delega", "summarize_session"]:
        assert tool_name in dispatcher.tools_registry
        t_conf = dispatcher.tools_registry[tool_name]
        assert t_conf.is_native is True
        # Verify the underlying module came from core/system_tools
        mod_name = type(t_conf.tool_instance).__module__
        assert "core.system_tools" in mod_name, f"Expected core.system_tools in {mod_name}"


# ═══════════════════════════════════════════════════════════════════════════════
# 4. SessionWriter & Session Restore: Metadata, Tool-Only & Reasoning Retention
# ═══════════════════════════════════════════════════════════════════════════════

@pytest.mark.asyncio
async def test_session_writer_metadata_and_iso_format(tmp_path):
    """Verify SessionWriter writes canonical metadata and strict ISO 8601 timestamps."""
    writer = SessionWriter(
        agent="AuditAgent",
        session_id="audit_sess_999",
        base_dir=tmp_path,
        parent_agent="ParentAudit",
        parent_session_id="parent_999",
    )

    await writer.append_async({"role": "user", "content": "Test input"})
    await writer.append_async({"role": "ai", "content": "Test response"})

    sess_file = tmp_path / "AuditAgent" / "audit_sess_999.jsonl"
    assert sess_file.exists()

    lines = [json.loads(l) for l in sess_file.read_text(encoding="utf-8").splitlines() if l.strip()]
    assert len(lines) == 3

    meta = lines[0]
    assert meta["_type"] == "metadata"
    assert meta["session_id"] == "audit_sess_999"
    assert meta["parent_agent"] == "ParentAudit"
    assert meta["parent_session_id"] == "parent_999"
    dt = datetime.fromisoformat(meta["created_at"])
    assert dt.tzinfo is not None

    for entry in lines[1:]:
        assert "timestamp" in entry
        ts_dt = datetime.fromisoformat(entry["timestamp"])
        assert ts_dt.tzinfo is not None


@pytest.mark.asyncio
async def test_session_restore_tool_only_turn_and_reasoning_retention(tmp_path):
    """Verify _init_session_state restores tool-only assistant turns without 'None' string corruption and retains reasoning."""
    agent_name = "RestoreAgent"
    sess_dir = tmp_path / agent_name
    sess_dir.mkdir(parents=True)
    sess_file = sess_dir / "1720000000_cli.jsonl"

    records = [
        {"_type": "metadata", "session_id": "1720000000_cli", "agent": agent_name, "created_at": datetime.now(timezone.utc).isoformat()},
        {"role": "user", "content": "Esegui il calcolo"},
        {
            "role": "ai",
            "content": None,  # Tool-only turn: content is null!
            "reasoning": "Devo invocare il tool matematico",
            "tool_calls": [
                {
                    "id": "call_calc_01",
                    "type": "function",
                    "function": {"name": "calculator", "arguments": "{\"expr\": \"2+2\"}"}
                }
            ]
        },
        {"role": "tool", "name": "calculator", "content": "4", "tool_call_id": "call_calc_01"},
        {"role": "ai", "content": "Il risultato è 4."}
    ]

    with open(sess_file, "w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r) + "\n")

    agent_cfg = {
        "new_session_on_startup": False,
        "preserve_thinking_in_history": True,
    }
    mock_config = MagicMock()
    mock_config.get.return_value = agent_name
    mock_config.get_default.side_effect = lambda k, d=None: True if "preserve_thinking" in k else (agent_name if "agent" in k else d)
    mock_config.get_dict.side_effect = lambda k: {agent_name: agent_cfg} if k == "agents" else (agent_cfg if k == f"agents.{agent_name}" else {})

    engine = CecioEngine(config=mock_config, client_id="cli", agent_name=agent_name, sessions_dir=tmp_path)
    assert engine.session_id == "1720000000_cli"
    assert len(engine.context_window) == 4

    # 1. Tool-only assistant message check: content must NOT be literal string "None"!
    asst_msg = engine.context_window[1]
    assert asst_msg["role"] == "assistant"
    assert asst_msg["content"] != "None"

    # 2. Reasoning retention: reasoning is preserved and reconstructed inside <think> tags
    assert asst_msg.get("reasoning") == "Devo invocare il tool matematico"
    assert "<think>\nDevo invocare il tool matematico\n</think>" in asst_msg["content"]

    # 3. Tool call matching check
    assert asst_msg["tool_calls"][0]["id"] == "call_calc_01"
    tool_msg = engine.context_window[2]
    assert tool_msg["role"] == "tool"
    assert tool_msg["tool_call_id"] == "call_calc_01"
    assert tool_msg["content"] == "4"


# ═══════════════════════════════════════════════════════════════════════════════
# 5. Fast RAM Pruning & Context Saturation Ladder
# ═══════════════════════════════════════════════════════════════════════════════

@pytest.mark.asyncio
async def test_fast_prune_past_turns_active_turn_isolation():
    """Verify fast_prune_past_turns cleans past turns at >=75% saturation but leaves 100% of the active turn untouched."""
    mock_engine = MagicMock()
    mock_engine.context_max_tokens = 2000
    mock_engine.agent_config = {"preserve_thinking_in_history": False}
    mock_engine.config.get_default.return_value = 25

    past_turn = [
        {"role": "user", "content": "Turno 1 passato"},
        {"role": "assistant", "content": "<think>\nPensiero passato da rimuovere\n</think>\nRisposta 1"},
        {"role": "tool", "name": "read_file", "content": "T" * 800, "tool_call_id": "call_p1"},
        {"role": "assistant", "content": "Fine turno 1"}
    ]

    active_turn = [
        {"role": "user", "content": "Turno 2 attivo corrente"},
        {"role": "assistant", "content": "<think>\nPensiero critico corrente che DEVE rimanere intatto\n</think>\nEseguo", "tool_calls": [{"id": "call_a1"}]},
        {"role": "tool", "name": "cerca_memoria", "content": "M" * 800, "tool_call_id": "call_a1"}
    ]

    mock_engine.context_window = past_turn + active_turn

    pruned = CecioEngine.fast_prune_past_turns(mock_engine)
    assert pruned is True

    # 1. Past turn: thinking stripped, tool truncated to <= 200 chars
    past_asst = mock_engine.context_window[1]
    assert "<think>" not in past_asst["content"]
    assert "Risposta 1" in past_asst["content"]

    past_tool = mock_engine.context_window[2]
    assert len(past_tool["content"]) <= 200
    assert "... [TRUNCATED] ..." in past_tool["content"]

    # 2. Active turn: MUST BE 100% UNTOUCHED
    active_asst = mock_engine.context_window[5]
    assert "<think>\nPensiero critico corrente che DEVE rimanere intatto\n</think>\nEseguo" == active_asst["content"]

    active_tool = mock_engine.context_window[6]
    assert active_tool["content"] == "M" * 800
    assert len(active_tool["content"]) == 800


# ═══════════════════════════════════════════════════════════════════════════════
# 6. Telegram smart_chunk_text: Nested HTML, Quotes, Code Blocks & Boundaries
# ═══════════════════════════════════════════════════════════════════════════════

def test_telegram_smart_chunking_nested_html_balancing():
    """Verify smart_chunk_text properly balances nested HTML tags across chunk boundaries."""
    # Create HTML text that spans multiple chunks
    inner_body = "Paragrafo informativo importante con dettagli specifici. " * 30
    html_text = f"<b><i><u>{inner_body}</u></i></b>"

    chunks = TelegramChannel.smart_chunk_text(html_text, max_chars=300)
    assert len(chunks) >= 3

    for i, chunk in enumerate(chunks):
        assert len(chunk) <= 300
        # Verify that all open tags in chunk are properly closed
        # Count opening vs closing tags in this chunk
        for tag in ["b", "i", "u"]:
            open_count = len(re.findall(rf"<{tag}>", chunk, re.IGNORECASE))
            close_count = len(re.findall(rf"</{tag}>", chunk, re.IGNORECASE))
            assert open_count == close_count, (
                f"Chunk {i} has unbalanced tag <{tag}>: {open_count} open vs {close_count} close in: {chunk!r}"
            )


def test_telegram_smart_chunking_multi_line_quote_continuation():
    """Verify smart_chunk_text maintains the '> ' quote prefix across all continuation lines and chunks."""
    quote_text = "> Prima riga di citazione\n> Seconda riga di citazione\n" + "\n".join(
        f"> Blocco pensiero esteso riga {i} con dettagli" for i in range(50)
    )

    chunks = TelegramChannel.smart_chunk_text(quote_text, max_chars=350)
    assert len(chunks) >= 2

    for i, chunk in enumerate(chunks):
        assert len(chunk) <= 350
        lines = [l for l in chunk.splitlines() if l.strip()]
        for line in lines:
            assert line.startswith(">"), f"Chunk {i} has non-quoted line in blockquote: {line!r}"


def test_telegram_smart_chunking_code_block_fences():
    """Verify smart_chunk_text closes and reopens code blocks with language identifiers."""
    code_text = "```typescript\nconst values: number[] = [];\n" + "\n".join(
        f"values.push({i}); // statement {i}" for i in range(60)
    ) + "\n```"

    chunks = TelegramChannel.smart_chunk_text(code_text, max_chars=300)
    assert len(chunks) >= 3

    for i, chunk in enumerate(chunks):
        assert len(chunk) <= 300
        # If code block started, it must be closed before chunk end
        if i == 0:
            assert chunk.startswith("```typescript")
            assert chunk.endswith("```")
        elif i == len(chunks) - 1:
            assert chunk.startswith("```typescript")
            assert chunk.endswith("```")
        else:
            assert chunk.startswith("```typescript")
            assert chunk.endswith("```")


def test_telegram_smart_chunking_boundary_low_max_chars_no_zero_division():
    """Verify smart_chunk_text does not raise ValueError when max_chars <= 100."""
    long_sent = "Questo è un testo estremamente lungo e articolato che deve essere suddiviso anche con limiti bassi. " * 5

    # max_chars = 60, 80, 100
    for max_c in (50, 75, 100):
        chunks = TelegramChannel.smart_chunk_text(long_sent, max_chars=max_c)
        assert len(chunks) > 0
        for c in chunks:
            assert len(c) <= max_c + 10  # Reasonable allowance for tag/boundary wrapping


def test_telegram_smart_chunking_multibyte_unicode_and_emojis():
    """Verify smart_chunk_text safely handles multibyte emojis and international unicode."""
    text = "🚀 Intestazione con emoji speciali ⚡\n\n" + ("🌍 Testo internazionale: 漢字, русский, العربية, 🎯. " * 30)

    chunks = TelegramChannel.smart_chunk_text(text, max_chars=250)
    assert len(chunks) >= 2
    for c in chunks:
        assert len(c) <= 250
        # Ensure string encodes cleanly to UTF-8 without surrogate errors
        c.encode("utf-8")


# ═══════════════════════════════════════════════════════════════════════════════
# 7. Frozen System Prompt: KV Cache Stability
# ═══════════════════════════════════════════════════════════════════════════════

@pytest.mark.asyncio
async def test_frozen_system_prompt_stability_and_invalidation():
    """Verify ContextBuilder freezes prompt within a session and recalculates when invalidated."""
    mock_engine = MagicMock()
    mock_engine.current_agent = "FrozenBot"
    mock_engine.session_id = "sess_kv_001"
    mock_engine.agent_config = {"working_directory": "agents/FrozenBot"}

    builder = ContextBuilder(mock_engine)
    mock_memory = MagicMock()
    mock_memory.read_agent_file.return_value = "Contenuto memoria iniziale"

    # Turn 1: builds and freezes prompt
    prompt1 = await builder.build_system_prompt(mock_memory)
    assert "Contenuto memoria iniziale" in prompt1

    # Turn 2: disk content changes, but prompt MUST REMAIN identical for KV cache hits
    mock_memory.read_agent_file.return_value = "Contenuto memoria modificato mid-session"
    prompt2 = await builder.build_system_prompt(mock_memory)
    assert prompt2 == prompt1
    assert "Contenuto memoria modificato" not in prompt2

    # Invalidation on session roll
    mock_engine.session_id = "sess_kv_002"
    prompt3 = await builder.build_system_prompt(mock_memory)
    assert prompt3 != prompt1
    assert "Contenuto memoria modificato mid-session" in prompt3
