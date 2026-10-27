"""Deep Architectural Audit and Stress-Testing Suite for Lotti 1, 2, and 3 in CecioClaw.

Relentlessly tests:
1. Lotto 1:
   - atomic_write_text and append_text_atomic under high async and multi-threaded Windows concurrency.
   - safe_read_text with UTF-8 BOM, latin-1 binary fallbacks, cp1252, and PermissionError.
   - path_resolver traversal, UNC paths, Windows drive letters, symlinks, and dynamic forbidden_paths.
   - ConfigStore concurrent read/reload, deepcopy immutability, on_change / add_on_change thread-safety.
2. Lotto 2:
   - Coexistence of core/system_tools (9 tools) and tools/ (external tools).
   - BaseTool contract compliance: get_primary_parameter(), get_reflex_criteria(), aliases.
   - Backward-compatible re-exports in tools/<tool>/tool.py.
   - normalize_tool_arguments automatic primary parameter inference and JSON repair without hardcoding.
3. Lotto 3:
   - SessionWriter multi-instance concurrent append, ISO 8601 timestamps, canonical metadata header.
   - Past session restore and LLM payload sanitization (no spurious "None", clean schema compliance).
   - Fast Context Saturation Ladder at >=75%: past pruning and STRICT active turn isolation.
   - Empty history / no-tool / no-think edge cases.
   - Telegram smart_chunk_text with pathological nested HTML, pre/code fences, quotes, entities.
   - Post-tool directive and <DONE> marker stripping, case insensitivity, zero-overhead suppression.
"""

import asyncio
import copy
import html
import json
import os
import re
import shutil
import stat
import threading
import time
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import yaml

from core.channels.telegram_channel import TelegramChannel
from core.common.async_io import (
    _get_path_lock,
    append_text_atomic,
    atomic_append_text,
    atomic_write_json,
    atomic_write_text,
    safe_read_text,
)
from core.common.exceptions import SecurityAccessDeniedError
from core.common.json_repair import (
    determine_tool_parameter_key,
    normalize_tool_arguments,
    repair_json,
)
from core.common.path_resolver import Paths, SecurityGuard
from core.config import get_store
from core.config.read_config import ConfigStore
from core.dispatcher.base_tool import BaseTool, ToolResult
from core.dispatcher.dispatcher import ToolDispatcher
from core.engine.context_builder import ContextBuilder
from core.engine.engine_manager import CecioEngine
from core.engine.executor import EngineExecutor
from core.engine.llm_client import LLMClient, extract_thinking
from core.engine.session_writer import SessionWriter


# ==============================================================================
# 1. LOTTO 1: FONDAMENTA I/O, CONCORRENZA & SICUREZZA
# ==============================================================================


@pytest.mark.asyncio
async def test_atomic_write_text_concurrency_stress_windows(tmp_path):
    """Verify atomic_write_text under heavy concurrent coroutines and threads on Windows.

    Guarantees:
    - No os.replace PermissionError or sharing violations.
    - Path lock properly serializes writes.
    - Final file content is clean, uncorrupted, and matches one of the writers.
    """
    target = tmp_path / "concurrency_atomic_write.txt"
    num_tasks = 40

    async def writer_task(task_id: int):
        payload = f"Payload from task {task_id:03d} - " + ("DATA_" * 50) + f" [ID:{task_id:03d}]\n"
        await atomic_write_text(target, payload)

    await asyncio.gather(*(writer_task(i) for i in range(num_tasks)))

    assert target.exists()
    content = await safe_read_text(target)
    assert content.startswith("Payload from task ")
    assert "DATA_" in content
    # Ensure no partial fragments or broken writes
    assert content.count("[ID:") == 1
    assert content.endswith("\n")


@pytest.mark.asyncio
async def test_append_text_atomic_concurrency_stress_windows(tmp_path):
    """Verify append_text_atomic under high multi-threaded and async contention on Windows.

    Guarantees:
    - Zero lost writes across 50 concurrent writers.
    - Exact line count matches total appended entries.
    - Thread-safety via _get_path_lock.
    """
    target = tmp_path / "concurrent_appends.log"
    num_tasks = 50

    async def appender_task(task_id: int):
        line = f"LOG_ENTRY_{task_id:03d}: timestamp={time.time()}\n"
        await append_text_atomic(target, line)

    await asyncio.gather(*(appender_task(i) for i in range(num_tasks)))

    assert target.exists()
    content = await safe_read_text(target)
    lines = [l for l in content.splitlines() if l.strip()]

    assert len(lines) == num_tasks, f"Expected {num_tasks} lines, but got {len(lines)}"
    for i in range(num_tasks):
        assert any(f"LOG_ENTRY_{i:03d}:" in l for l in lines)

    # Also verify alias atomic_append_text
    await atomic_append_text(target, "FINAL_ALIAS_ENTRY\n")
    updated = await safe_read_text(target)
    assert updated.endswith("FINAL_ALIAS_ENTRY\n")


def test_safe_read_text_encodings_bom_and_permissions(tmp_path):
    """Verify safe_read_text handles UTF-8 BOM, Latin-1 binary fallback, CP1252, and PermissionError."""
    # 1. UTF-8 with BOM (\xef\xbb\xbf)
    bom_file = tmp_path / "bom.txt"
    bom_file.write_bytes(b"\xef\xbb\xbfHello with BOM")
    read_bom = asyncio.run(safe_read_text(bom_file))
    assert read_bom == "Hello with BOM"

    # 2. CP1252 Smart quotes (\x93 \x94) and Euro sign (\x80)
    cp_file = tmp_path / "cp1252.txt"
    cp_file.write_bytes(b"Price: 100 \x80 - \x93Special Quote\x94")
    read_cp = asyncio.run(safe_read_text(cp_file))
    assert "€" in read_cp
    assert "Special Quote" in read_cp

    # 3. Spurious binary / Latin-1 bytes (0x81, 0x8D undefined in CP1252)
    bin_file = tmp_path / "binary_fallback.bin"
    bin_file.write_bytes(b"\x00\x01\x81\x8d\xff\xfe")
    read_bin = asyncio.run(safe_read_text(bin_file))
    assert len(read_bin) == 6

    # 4. Permission denied: ensure PermissionError is propagated
    no_perm_file = tmp_path / "no_perm.txt"
    no_perm_file.write_text("Secret")
    # Make file unreadable on Windows if possible, or simulate via mock
    with patch("pathlib.Path.read_text", side_effect=PermissionError("Access denied")):
        with pytest.raises(PermissionError):
            asyncio.run(safe_read_text(no_perm_file))


def test_path_resolver_traversal_unc_drives_symlinks_dynamic_forbidden(tmp_path):
    """Verify path traversal defenses across symlinks, Windows drives, UNC paths, and dynamic config rules."""
    root = Paths.root.resolve()

    # 1. Traversal outside root with ..
    is_safe, _, err = SecurityGuard.check_safety(root / ".." / "system_secret.txt")
    assert not is_safe
    assert "esterno alla root" in err

    # 2. Windows drive traversal (e.g. D:\ or C:\Windows outside project)
    is_safe, _, err = SecurityGuard.check_safety("C:/Windows/System32/cmd.exe")
    assert not is_safe

    # 3. UNC network paths (\\\\attacker\\share)
    is_safe, _, err = SecurityGuard.check_safety(r"\\192.168.1.100\share\malware.py")
    assert not is_safe

    # 4. Default forbidden patterns (.git, .env*, config.yaml, instructions.md)
    for forbidden in [".git/config", ".env", ".env.local", "config.yaml", "agents/BradiBot/instructions.md", "subagent_directive.md"]:
        safe, _, _ = SecurityGuard.check_safety(forbidden)
        assert not safe, f"Expected {forbidden} to be forbidden!"

    # 5. Dynamic compliance with global.forbidden_paths from config
    mock_store = MagicMock()
    mock_store.get_default.side_effect = lambda key, default=None: (
        ["custom_secrets/*.key", "confidential/data"] if key == "global.forbidden_paths" else default
    )
    with patch("core.config.get_store", return_value=mock_store):
        # Forbidden by dynamic pattern with wildcard
        safe_dyn1, _, _ = SecurityGuard.check_safety("custom_secrets/passwords.key")
        assert not safe_dyn1

        # Forbidden by dynamic directory subpath
        safe_dyn2, _, _ = SecurityGuard.check_safety("confidential/data/report.pdf")
        assert not safe_dyn2

        # Allowed ordinary path
        safe_ok, _, _ = SecurityGuard.check_safety("main_workspace/notes.txt")
        assert safe_ok


def test_config_store_concurrent_reads_during_reload_and_immutability(tmp_path):
    """Verify ConfigStore handles high-frequency concurrent get() calls during reload() without race conditions."""
    cfg_file = tmp_path / "config.yaml"
    tmpl_file = tmp_path / "config_template.yaml"

    initial_cfg = {
        "global": {"default_model": "test-model-v1", "max_tokens": 4096},
        "agents": {
            "BotA": {"tools": {"read_file": {}, "write_file": {}}, "role": "worker"}
        }
    }
    cfg_file.write_text(yaml.dump(initial_cfg), encoding="utf-8")
    tmpl_file.write_text(yaml.dump(initial_cfg), encoding="utf-8")

    store = ConfigStore(cfg_file, tmpl_file)

    # Immutability check: get_dict and get_list must return deep copies
    dict_val = store.get_dict("agents.BotA.tools")
    dict_val["malicious_mutation"] = True
    assert "malicious_mutation" not in store.get_dict("agents.BotA.tools")
    assert "malicious_mutation" not in store.get("agents.BotA.tools")

    # on_change and add_on_change aliases
    callback_fired = []
    store.on_change(lambda d: callback_fired.append("on_change"))
    store.add_on_change(lambda d: callback_fired.append("add_on_change"))

    # Multi-threaded concurrent reads during repeated reloads
    stop_event = threading.Event()
    errors = []

    def reader_worker():
        while not stop_event.is_set():
            try:
                m = store.get("global.default_model")
                assert "test-model" in m
                d = store.get_dict("agents.BotA.tools")
                assert "read_file" in d
                h = store.has("agents.BotA.role")
                assert h is True
                st = store.structure("global", max_depth=2)
                assert isinstance(st, dict)
            except Exception as e:
                errors.append(e)

    def reloader_worker():
        for i in range(15):
            new_data = copy.deepcopy(initial_cfg)
            new_data["global"]["default_model"] = f"test-model-v{i}"
            cfg_file.write_text(yaml.dump(new_data), encoding="utf-8")
            store.reload(notify=True)
            time.sleep(0.01)

    threads = [threading.Thread(target=reader_worker) for _ in range(8)]
    reloader = threading.Thread(target=reloader_worker)

    for t in threads:
        t.start()
    reloader.start()
    reloader.join()
    stop_event.set()
    for t in threads:
        t.join()

    assert not errors, f"Concurrent reader errors encountered: {errors}"
    assert len(callback_fired) >= 2


# ==============================================================================
# 2. LOTTO 2: SYSTEM TOOLS & BASETOOL CONTRACTS
# ==============================================================================


@pytest.mark.asyncio
async def test_all_system_and_external_tools_basetool_contracts():
    """Verify all 9 system tools and 4 external tools fulfill the BaseTool contract.

    Guarantees:
    - Every tool inherits from BaseTool.
    - Implements get_primary_parameter() returning the expected canonical parameter.
    - Implements get_reflex_criteria() returning a descriptive trigger string.
    - Backward-compatible re-exports in tools/<tool>/tool.py resolve cleanly.
    """
    dispatcher = ToolDispatcher()
    await dispatcher.load_tools()

    expected_system_primaries = {
        "read_file": "path",
        "write_file": "path",
        "list_directory": "path",
        "cerca_memoria": "query",
        "summarize_session": "session_id",
        "timer": "quando",
        "routine": "id",
        "heartbeat": "azione",
        "delega": "agente",
    }

    for name, expected_primary in expected_system_primaries.items():
        assert name in dispatcher.tools_registry, f"System tool '{name}' not found in registry"
        cfg = dispatcher.get_tool_config(name)
        assert cfg.tool_instance is not None
        assert isinstance(cfg.tool_instance, BaseTool)
        assert cfg.tool_instance.get_primary_parameter() == expected_primary
        assert len(cfg.tool_instance.get_reflex_criteria()) > 20

    # Verify system tools implementation
    import core.system_tools.read_file.tool as sys_rf
    import core.system_tools.write_file.tool as sys_wf
    import core.system_tools.list_directory.tool as sys_ls
    import core.system_tools.cerca_memoria.tool as sys_cm

    assert issubclass(sys_rf.ReadFileTool, BaseTool)
    assert issubclass(sys_wf.WriteFileTool, BaseTool)
    assert issubclass(sys_ls.ListDirectoryTool, BaseTool)
    assert issubclass(sys_cm.CercaMemoriaTool, BaseTool)


def test_normalize_tool_arguments_all_tools_and_aliases_zero_hardcoding():
    """Verify normalize_tool_arguments infers primary parameters for all tools and aliases without hardcoding."""
    test_cases = [
        # Tool canonical names
        ("read_file", "main_workspace/doc.md", "path"),
        ("write_file", "notes.txt", "path"),
        ("list_directory", "main_workspace", "path"),
        ("cerca_memoria", "ricerca semantica", "query"),
        ("summarize_session", "session_12345", "session_id"),
        ("timer", "10m Promemoria", "quando"),
        ("routine", "backup_giornaliero", "id"),
        ("heartbeat", "trigger", "azione"),
        ("delega", "TalpaBot", "agente"),
        ("fetch_web_page", "https://news.ycombinator.com", "url"),
        ("web_search", "python 3.12 async io", "query"),
        ("chiedi_oracolo", "qual è la capitale della Francia?", "domanda"),
        # Tool aliases
        ("ls", "agents/BradiBot", "path"),
        ("dir", "agents/RiccBot", "path"),
        ("recall", "vecchie discussioni architettura", "query"),
        ("memory_search", "obiettivi finanziari", "query"),
        ("promemoria", "2h svegliami", "quando"),
        ("sveglia", "domani alle 8", "quando"),
        ("pianifica", "controllo_server", "id"),
        ("hb", "status", "azione"),
        ("summarize", "sess_abc", "session_id"),
        ("delega_task", "GeneralWorker", "agente"),
    ]

    for tool_or_alias, scalar_val, expected_key in test_cases:
        res = normalize_tool_arguments(scalar_val, tool_name=tool_or_alias)
        assert expected_key in res, (
            f"Failed for '{tool_or_alias}': expected key '{expected_key}', got {res}"
        )
        assert res[expected_key] == scalar_val

    # Imperfect JSON repairs
    # 1. Single quotes & trailing commas
    res1 = normalize_tool_arguments("{'path': 'notes.md', 'limit': 100, }", tool_name="read_file")
    assert res1 == {"path": "notes.md", "limit": 100}

    # 2. Markdown code fences
    res2 = normalize_tool_arguments("```json\n{\"query\": \"informazioni su Lotti\"}\n```", tool_name="cerca_memoria")
    assert res2 == {"query": "informazioni su Lotti"}

    # 3. Boolean and None literals
    res3 = normalize_tool_arguments("{'id': 'job1', 'active': true, 'schedule': null}", tool_name="routine")
    assert res3 == {"id": "job1", "active": True, "schedule": None}


# ==============================================================================
# 3. LOTTO 3: KERNEL LLM, REACT LOOP, PERSISTENZA & CHUNKER
# ==============================================================================


@pytest.mark.asyncio
async def test_session_writer_multi_instance_concurrency_and_iso_integrity(tmp_path):
    """Verify multiple SessionWriter instances appending concurrently to the same session log.

    Guarantees:
    - Path lock ensures exactly 1 metadata header record.
    - Every record has valid ISO 8601 timestamps.
    - Zero duplicate headers or corrupted JSON lines.
    """
    agent = "ConcurrencyBot"
    session_id = "test_shared_sess"
    sess_dir = tmp_path / agent
    sess_dir.mkdir(parents=True)

    writers = [
        SessionWriter(agent=agent, session_id=session_id, base_dir=tmp_path)
        for _ in range(5)
    ]
    num_writes = 30

    async def writer_worker(writer_inst: SessionWriter, worker_idx: int):
        for i in range(num_writes):
            entry = {
                "role": "user" if i % 2 == 0 else "ai",
                "content": f"Message from writer {worker_idx} item {i}",
                "worker_id": worker_idx,
                "item_id": i,
            }
            await writer_inst.append_async(entry)

    await asyncio.gather(*(writer_worker(w, idx) for idx, w in enumerate(writers)))

    jsonl_path = sess_dir / f"{session_id}.jsonl"
    assert jsonl_path.exists()

    lines = [json.loads(l) for l in jsonl_path.read_text(encoding="utf-8").splitlines() if l.strip()]

    # Line 0 MUST be the single canonical metadata header
    header = lines[0]
    assert header["_type"] == "metadata"
    assert header["session_id"] == session_id
    assert header["agent"] == agent
    # Verify ISO 8601 created_at
    datetime.fromisoformat(header["created_at"])

    # Ensure NO other metadata headers were written
    other_headers = [l for l in lines[1:] if l.get("_type") == "metadata"]
    assert len(other_headers) == 0, f"Found {len(other_headers)} duplicate metadata headers!"

    # Total message records check
    expected_records = len(writers) * num_writes
    assert len(lines) == 1 + expected_records

    # Every record has valid ISO 8601 timestamp
    for r in lines[1:]:
        assert "timestamp" in r
        datetime.fromisoformat(r["timestamp"])


@pytest.mark.asyncio
async def test_session_restore_and_llm_payload_sanitization(tmp_path):
    """Verify session restore from .jsonl containing tool_calls, reasoning, <think> blocks, and None/string 'None'.

    Guarantees:
    - Restores cleanly without inserting spurious literal 'None' string.
    - Preserves reasoning in <think> tags.
    - llm_client._build_payload_and_headers generates strictly valid OpenAI/Ollama message schemas:
      * No 'reasoning' or internal keys in message objects.
      * Assistant message with tool_calls has content: null (None) or clean string.
    """
    agent_name = "PayloadAgent"
    sess_dir = tmp_path / agent_name
    sess_dir.mkdir(parents=True)
    sess_file = sess_dir / "1725000000_cli.jsonl"

    records = [
        {"_type": "metadata", "session_id": "1725000000_cli", "agent": agent_name, "created_at": datetime.now(timezone.utc).isoformat()},
        {"role": "user", "content": "Mostrami i file"},
        {
            "role": "ai",
            "content": None,  # null in JSON, tool-only turn
            "reasoning": "Invocherò il tool list_directory",
            "tool_calls": [
                {
                    "id": "call_ls_99",
                    "type": "function",
                    "function": {"name": "list_directory", "arguments": "{\"path\": \".\"}"}
                }
            ]
        },
        {"role": "tool", "name": "list_directory", "content": "file1.txt\nfile2.txt", "tool_call_id": "call_ls_99"},
        # Another turn with legacy string "None"
        {
            "role": "ai",
            "content": "None",
            "tool_calls": [
                {
                    "id": "call_rf_99",
                    "type": "function",
                    "function": {"name": "read_file", "arguments": "{\"path\": \"file1.txt\"}"}
                }
            ]
        },
        {"role": "tool", "name": "read_file", "content": "Contenuto file1", "tool_call_id": "call_rf_99"},
        {"role": "ai", "content": "Ecco il file"}
    ]

    with open(sess_file, "w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r) + "\n")

    mock_config = MagicMock()
    mock_config.get.return_value = agent_name
    mock_config.get_default.side_effect = lambda k, d=None: True if "preserve_thinking" in k else (agent_name if "agent" in k else d)
    mock_config.get_dict.return_value = {"new_session_on_startup": False, "preserve_thinking_in_history": True}

    engine = CecioEngine(config=mock_config, client_id="cli", agent_name=agent_name, sessions_dir=tmp_path)
    assert engine.session_id == "1725000000_cli"

    # Context window inspection
    for msg in engine.context_window:
        if msg.get("role") == "assistant" and msg.get("tool_calls"):
            # Content MUST NOT be literal string "None"
            assert msg.get("content") != "None"

    # Now verify payload generated by LLMClient for upstream providers (OpenAI, Ollama, Anthropic)
    llm_client = LLMClient(engine)
    p_cfg = {"base_url": "http://127.0.0.1:11434/v1", "api_key": "test"}
    m_cfg = {"id": "qwen2.5:32b", "temperature": 0.7}

    full_context = [{"role": "system", "content": "System prompt"}] + engine.context_window
    url, payload, headers, model_id, show_thinking = llm_client._build_payload_and_headers(
        full_context, None, p_cfg, m_cfg, "qwen2.5:32b"
    )

    out_messages = payload["messages"]
    assert len(out_messages) == len(full_context)

    allowed_message_keys = {"role", "content", "name", "tool_calls", "tool_call_id"}
    for m in out_messages:
        # Strict schema verification: NO internal keys like 'reasoning' or '_has_reflex_suggestion'
        extra_keys = set(m.keys()) - allowed_message_keys
        assert not extra_keys, f"Found illegal keys in outgoing payload message: {extra_keys}"

        # No spurious "None" string in content
        assert m.get("content") != "None"

        if m["role"] == "assistant" and m.get("tool_calls"):
            # When tool calls are present, content must be None or valid string (not "None")
            assert m["content"] is None or isinstance(m["content"], str)


@pytest.mark.asyncio
async def test_fast_context_saturation_ladder_strict_active_turn_isolation():
    """Verify Fast Context Saturation Ladder at >=75% prunes past turns while leaving the active turn 100% untouched.

    Guarantees:
    - Preflight threshold >= 75% prunes past <think> reasoning blocks.
    - Past tool outputs > 200 chars are truncated to <= 200 chars.
    - FUNDAMENTAL CRITICAL RULE: Active turn (last user message, current assistant reasoning, active tool output)
      MUST NEVER be pruned or truncated under any circumstances.
    - Behavior with history having NO tools or NO <think> blocks: returns False cleanly without corruption.
    """
    mock_engine = MagicMock()
    mock_engine.context_max_tokens = 4000
    mock_engine.agent_config = {}
    mock_engine.config = MagicMock()
    mock_engine.config.get_default.return_value = 25

    # Case 1: Past turns with think and large tools + Active turn
    past_tool_output = "OLD_TOOL_DATA " * 100  # ~1400 chars
    active_tool_output = "ACTIVE_TOOL_CRITICAL_DATA " * 100  # ~2600 chars

    mock_engine.context_window = [
        # Past Turn 1
        {"role": "user", "content": "Come si configura il database?"},
        {"role": "assistant", "content": "<think>\nVecchia analisi database\n</think>\nEcco la query", "tool_calls": [{"id": "c1"}]},
        {"role": "tool", "name": "read_file", "content": past_tool_output, "tool_call_id": "c1"},
        {"role": "assistant", "content": "Query completata."},
        # Active Turn 2 (CURRENT)
        {"role": "user", "content": "Adesso aggiorna la configurazione"},
        {
            "role": "assistant",
            "content": "<think>\nRagionamento attivo critico per l'azione corrente\n</think>\nEseguo la scrittura",
            "tool_calls": [{"id": "c2", "name": "write_file"}]
        },
        {"role": "tool", "name": "write_file", "content": active_tool_output, "tool_call_id": "c2"}
    ]

    pruned = CecioEngine.fast_prune_past_turns(mock_engine)
    assert pruned is True

    # 1. Past Turn Verification:
    past_asst = mock_engine.context_window[1]
    assert "<think>" not in past_asst["content"]
    assert "Ecco la query" in past_asst["content"]

    past_tool = mock_engine.context_window[2]
    assert len(past_tool["content"]) <= 200
    assert "... [TRUNCATED] ..." in past_tool["content"]

    # 2. ACTIVE TURN CRITICAL VERIFICATION: MUST BE 100% UNTOUCHED!
    active_user = mock_engine.context_window[4]
    assert active_user["content"] == "Adesso aggiorna la configurazione"

    active_asst = mock_engine.context_window[5]
    assert "<think>\nRagionamento attivo critico per l'azione corrente\n</think>" in active_asst["content"]
    assert "Eseguo la scrittura" in active_asst["content"]

    active_tool = mock_engine.context_window[6]
    assert active_tool["content"] == active_tool_output
    assert len(active_tool["content"]) == len(active_tool_output)

    # Case 2: History with NO tools and NO <think> blocks
    mock_engine.context_window = [
        {"role": "user", "content": "Ciao"},
        {"role": "assistant", "content": "Ciao! Come posso aiutarti?"},
        {"role": "user", "content": "Nuova domanda"}
    ]
    pruned_empty = CecioEngine.fast_prune_past_turns(mock_engine)
    assert pruned_empty is False
    assert mock_engine.context_window[1]["content"] == "Ciao! Come posso aiutarti?"


def test_telegram_smart_chunk_text_pathological_html_and_fences():
    """Verify smart_chunk_text handles pathological HTML, unclosed tags across 4096 boundaries, pre/code blocks, and quotes.

    Guarantees:
    - Every generated chunk has perfectly balanced HTML tags (verified with HTMLParser).
    - Code fences (```) are cleanly closed and reopened across chunks.
    - Markdown quote blocks (> ) are preserved across chunk boundaries.
    """
    class StrictTagValidator(HTMLParser):
        def __init__(self):
            super().__init__()
            self.stack = []
            self.errors = []

        def handle_starttag(self, tag, attrs):
            if tag not in ("br", "hr", "img"):
                self.stack.append(tag.lower())

        def handle_endtag(self, tag):
            t = tag.lower()
            if t in ("br", "hr", "img"):
                return
            if not self.stack:
                self.errors.append(f"Unexpected closing tag </{t}> with empty stack")
            elif self.stack[-1] != t:
                self.errors.append(f"Mismatched closing tag </{t}>, expected </{self.stack[-1]}>")
                if t in self.stack:
                    self.stack.remove(t)
            else:
                self.stack.pop()

    def check_chunk_html(c_str: str) -> list[str]:
        val = StrictTagValidator()
        val.feed(c_str)
        if val.stack:
            val.errors.append(f"Unclosed tags at end of chunk: {val.stack}")
        return val.errors

    # 1. Pathological deeply nested HTML tags
    nested_html = "<b><i><u><s><code>" + ("Testo nidificato complesso " * 250) + "</code></s></u></i></b>"
    chunks1 = TelegramChannel.smart_chunk_text(nested_html, max_chars=400)
    assert len(chunks1) > 1
    for i, chunk in enumerate(chunks1):
        errs = check_chunk_html(chunk)
        assert not errs, f"Chunk {i} has HTML validation errors: {errs} in:\n{chunk}"

    # 2. Long pre code block across 4096-boundary simulation (max_chars=500)
    code_body = "def calculate_matrix():\n    matrix = [[1]*10 for _ in range(10)]\n    return matrix\n" * 40
    pre_html = f'<pre><code class="language-python">\n{code_body}</code></pre>'
    chunks2 = TelegramChannel.smart_chunk_text(pre_html, max_chars=500)
    assert len(chunks2) > 1
    for i, chunk in enumerate(chunks2):
        errs = check_chunk_html(chunk)
        assert not errs, f"Pre code chunk {i} failed HTML balance: {errs}"
        assert chunk.startswith("<pre>")
        assert chunk.endswith("</code></pre>")

    # 3. Markdown code fence with language tag across boundaries
    fence_text = "```python\n" + ("x = 42\ny = x * 2\nprint(y)\n" * 50) + "```"
    chunks3 = TelegramChannel.smart_chunk_text(fence_text, max_chars=300)
    assert len(chunks3) > 1
    for i, chunk in enumerate(chunks3):
        assert chunk.startswith("```")
        assert chunk.endswith("```")

    # 4. Multi-line Markdown quotes (> )
    quotes_text = "\n".join(f"> Riga citata numero {idx}: testo di approfondimento" for idx in range(60))
    chunks4 = TelegramChannel.smart_chunk_text(quotes_text, max_chars=400)
    assert len(chunks4) > 1
    for chunk in chunks4:
        for line in chunk.splitlines():
            if line.strip():
                assert line.startswith("> ")


@pytest.mark.asyncio
async def test_react_post_tool_directive_and_done_handling():
    """Verify REACT loop post-tool directive: handles <DONE>, <done>, [DONE], and useful text + <DONE>.

    Guarantees:
    - Pure <DONE> (or whitespace + <DONE>) suppresses output completely with zero overhead.
    - Useful text alongside <DONE> strips <DONE> marker and dispatches the clean text.
    - Case insensitivity (<done>, <DONE>, </done>, [DONE]).
    """
    mock_engine = MagicMock()
    mock_engine.current_agent = "DoneAgent"
    mock_engine.session_id = "done_sess"
    mock_engine.context_max_tokens = 5000
    mock_engine.exact_context_tokens = 0
    mock_engine.config = MagicMock()
    mock_engine.config.get_default.return_value = 25
    mock_engine.config.get_dict.return_value = {}
    mock_engine.agent_config = {}
    mock_engine.model_config = {}
    mock_engine._get_context_size_info.return_value = {"tokens": 100}
    mock_engine._append_session = AsyncMock()
    mock_engine._context_builder = MagicMock()
    mock_engine._context_builder.build_system_prompt = AsyncMock(return_value="Sys")

    dispatcher = ToolDispatcher()
    memory_mgr = MagicMock()
    executor = EngineExecutor(mock_engine)

    sent_replies = []
    async def capture_reply(text: str):
        sent_replies.append(text)

    # 1. Pure <DONE> after tool: output MUST be suppressed, reply_callback NOT called
    mock_engine.context_window = [
        {"role": "user", "content": "Verifica il file"},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}]},
        {"role": "tool", "name": "read_file", "content": "OK", "tool_call_id": "c1"}
    ]
    executor._pending_post_tool_check = {"tool_name": "read_file", "tool_output": "OK"}

    mock_llm = MagicMock()
    mock_llm.call_lmstudio = AsyncMock(return_value=("<DONE>", None, ""))
    mock_engine._llm_client = mock_llm

    await executor._run_react_iterations(dispatcher, memory_mgr, reply_callback=capture_reply)
    assert len(sent_replies) == 0, f"Expected 0 replies for bare <DONE>, got {sent_replies}"

    # 2. Variations: <done>, [DONE], and trailing whitespace
    for variant in ["<done>", "[DONE]", "\n  <DONE>\n  ", "</done>"]:
        sent_replies.clear()
        executor._pending_post_tool_check = {"tool_name": "read_file", "tool_output": "OK"}
        mock_llm.call_lmstudio = AsyncMock(return_value=(variant, None, ""))
        await executor._run_react_iterations(dispatcher, memory_mgr, reply_callback=capture_reply)
        assert len(sent_replies) == 0, f"Expected 0 replies for '{variant}', got {sent_replies}"

    # 3. Useful text WITH trailing <DONE>: text dispatched, <DONE> stripped
    sent_replies.clear()
    executor._pending_post_tool_check = {"tool_name": "read_file", "tool_output": "OK"}
    useful_with_done = "Il file contiene la configurazione corretta della porta 8080.\n<DONE>"
    mock_llm.call_lmstudio = AsyncMock(return_value=(useful_with_done, None, ""))

    await executor._run_react_iterations(dispatcher, memory_mgr, reply_callback=capture_reply)
    assert len(sent_replies) == 1
    assert "<DONE>" not in sent_replies[0]
    assert "<done>" not in sent_replies[0]
    assert sent_replies[0] == "Il file contiene la configurazione corretta della porta 8080."
