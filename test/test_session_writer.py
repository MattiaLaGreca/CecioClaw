"""Unit tests for Session Persistence & JSONL History subsystem.

Consolidated domain test module covering:
- core.engine.session_writer.SessionWriter (metadata header, ISO 8601 timestamps,
  concurrent appends, JSONL-only format, custom base_dir).
- core.engine.engine_manager.CecioEngine session restore (tool_calls, reasoning retention,
  sanitization of literal 'None' strings, session directory isolation).
"""

import asyncio
from datetime import datetime, timezone
import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from core.common.path_resolver import Paths
from core.engine.engine_manager import CecioEngine
from core.engine.llm_client import LLMClient
from core.engine.session_writer import SessionWriter


# ─── 1. Metadata Header & Format Integrity ───────────────────────────────────


@pytest.mark.asyncio
async def test_session_writer_metadata_header_and_iso_timestamp(tmp_path):
    """Verify canonical metadata header and ISO 8601 timestamps."""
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

    # Header check
    header = lines[0]
    assert header["_type"] == "metadata"
    assert header["session_id"] == "sess_123"
    assert header["agent"] == "TestAgent"
    assert header["parent_agent"] == "ParentAgent"
    assert header["parent_session_id"] == "parent_sess_001"
    assert "created_at" in header
    datetime.fromisoformat(header["created_at"])  # Must be valid ISO 8601

    # Timestamp check on appended entries
    assert lines[1]["role"] == "user"
    assert lines[1]["content"] == "Ciao"
    assert "timestamp" in lines[1]
    datetime.fromisoformat(lines[1]["timestamp"])

    assert lines[2]["role"] == "ai"
    assert lines[2]["content"] == "Salve!"
    assert "timestamp" in lines[2]
    datetime.fromisoformat(lines[2]["timestamp"])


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


def test_session_writer_custom_base_dir(tmp_path):
    """Verify SessionWriter writes strictly to custom base_dir and never touches sessions/."""
    writer = SessionWriter("TestBot", "test_sess_001", base_dir=tmp_path)
    writer.append({"role": "user", "content": "Isolated message"})

    expected_jsonl = tmp_path / "TestBot" / "test_sess_001.jsonl"
    expected_md = tmp_path / "TestBot" / "test_sess_001.md"
    assert expected_jsonl.exists()
    assert not expected_md.exists()

    prod_jsonl = Paths.sessions / "TestBot" / "test_sess_001.jsonl"
    assert not prod_jsonl.exists()


@pytest.mark.asyncio
async def test_session_writer_jsonl_only_no_md(tmp_path):
    """Verify SessionWriter writes strictly to .jsonl and NEVER produces a .md file."""
    writer = SessionWriter("TestAgent", "session_m55", base_dir=tmp_path)

    # Sync append
    writer.append({"role": "user", "content": "Messaggio sincrono"})

    # Async append
    await writer.append_async({"role": "ai", "content": "Risposta asincrona"})

    sess_dir = tmp_path / "TestAgent"
    jsonl_file = sess_dir / "session_m55.jsonl"
    md_file = sess_dir / "session_m55.md"

    # .jsonl must exist and contain both entries
    assert jsonl_file.exists()
    all_raw_lines = [json.loads(line) for line in jsonl_file.read_text(encoding="utf-8").strip().split("\n")]
    assert all_raw_lines[0].get("_type") == "metadata"
    assert all_raw_lines[0].get("session_id") == "session_m55"
    lines = [json.loads(line) for line in jsonl_file.read_text(encoding="utf-8").strip().split("\n")]
    lines = [l for l in lines if l.get("_type") != "metadata"]
    assert len(lines) == 2
    assert lines[0]["content"] == "Messaggio sincrono"
    assert lines[1]["content"] == "Risposta asincrona"

    # .md must NOT exist
    assert not md_file.exists()


# ─── 2. Concurrency & Multi-Instance Tests ───────────────────────────────────


@pytest.mark.asyncio
async def test_session_writer_concurrent_appends(tmp_path):
    """Verify asyncio.Lock protects concurrent writes without file corruption."""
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
async def test_session_writer_multi_instance_concurrency_and_iso_integrity(tmp_path):
    """Verify multiple SessionWriter instances appending concurrently to the same session log."""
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


# ─── 3. Session Restore & Payload Sanitization Tests ─────────────────────────


@pytest.mark.asyncio
async def test_tool_calls_persistence_and_restore(tmp_path):
    """Verify tool_calls and tool_call_id are saved to session and restored in valid OpenAI format."""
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


@pytest.mark.asyncio
async def test_session_restore_and_llm_payload_sanitization(tmp_path):
    """Verify session restore from .jsonl containing tool_calls, reasoning, <think> blocks, and None/string 'None'."""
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

    # Now verify payload generated by LLMClient for upstream providers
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
        extra_keys = set(m.keys()) - allowed_message_keys
        assert not extra_keys, f"Found illegal keys in outgoing payload message: {extra_keys}"
        assert m.get("content") != "None"
        if m["role"] == "assistant" and m.get("tool_calls"):
            assert m["content"] is None or isinstance(m["content"], str)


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


@pytest.mark.asyncio
async def test_engine_sessions_dir_isolation_and_startup_filtering(tmp_path):
    """Verify CecioEngine uses sessions_dir, filters test_/tmp_ files, and handles rename race conditions."""
    engine = CecioEngine(sessions_dir=tmp_path)
    assert engine._sessions_dir == tmp_path

    # Verify session append uses tmp_path
    await engine._append_session({"role": "user", "content": "engine isolated msg"})
    agent_dir = tmp_path / engine.current_agent
    assert (agent_dir / f"{engine.session_id}.jsonl").exists()
    assert not (Paths.sessions / engine.current_agent / f"{engine.session_id}.jsonl").exists()

    # Create dummy session files for startup_tasks
    (agent_dir / "test_dummy.jsonl").write_text("{}", encoding="utf-8")
    (agent_dir / "tmp_dummy.jsonl").write_text("{}", encoding="utf-8")
    normal_sess = agent_dir / "old_prod_sess.jsonl"
    normal_sess.write_text('{"role": "user", "content": "hi"}\n{"role": "assistant", "content": "ok"}\n', encoding="utf-8")

    # Enable summarize_sessions_on_startup
    engine.agent_config["summarize_sessions_on_startup"] = True

    mock_dispatcher = MagicMock()
    mock_tool = MagicMock()
    mock_tool.func = AsyncMock(return_value="Summary of old session")
    mock_dispatcher.get_tool_config.return_value = mock_tool

    mock_memory = MagicMock()
    mock_memory.append_session_summary = MagicMock()

    count = await engine.startup_tasks(mock_dispatcher, mock_memory)
    assert count == 1

    # Verify test_ and tmp_ files were ignored and not renamed
    assert (agent_dir / "test_dummy.jsonl").exists()
    assert (agent_dir / "tmp_dummy.jsonl").exists()
    assert not (agent_dir / "test_dummy.jsonl.summarized").exists()
    assert not (agent_dir / "tmp_dummy.jsonl.summarized").exists()

    # Normal session was renamed to .summarized
    assert not normal_sess.exists()
    assert (agent_dir / "old_prod_sess.jsonl.summarized").exists()

    await engine.close()
