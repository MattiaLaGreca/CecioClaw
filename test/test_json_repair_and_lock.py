"""Test suite for M1.5: JSON Repair, Tool Arguments Normalization, and Turn Concurrency Lock."""

import asyncio
import json
import pytest
from unittest.mock import AsyncMock, MagicMock, patch

from core.common import normalize_tool_arguments, repair_json
from core.engine.engine_manager import CecioEngine
from core.engine.executor import EngineExecutor


# ==============================================================================
# 1. MARKDOWN FENCES & DELTA STREAMING ARTIFACTS
# ==============================================================================

def test_repair_markdown_fences():
    """Verify that JSON wrapped in markdown code fences is cleaned and parsed."""
    raw_json_fence = "```json\n{\"query\": \"python testing\"}\n```"
    repaired = repair_json(raw_json_fence)
    assert repaired == {"query": "python testing"}

    raw_plain_fence = "```\n{\"query\": \"cecioclaw\"}\n```"
    assert repair_json(raw_plain_fence) == {"query": "cecioclaw"}

    raw_inline = "```json {\"key\": \"value\"} ```"
    assert repair_json(raw_inline) == {"key": "value"}


def test_repair_delta_streaming_empty_prefix():
    """Verify that local LLM prefix artifacts like '{} {\"key\": ...}' are repaired."""
    raw_artifact = "{} {\"command\": \"balance\"}"
    assert repair_json(raw_artifact) == {"command": "balance"}


# ==============================================================================
# 2. SINGLE QUOTES, PYTHON CONSTANTS & TRAILING COMMAS
# ==============================================================================

def test_repair_single_quotes_and_python_literals():
    """Verify repair of Python dicts with single quotes and Python True/False/None."""
    raw = "{'active': True, 'count': None, 'flag': False}"
    res = repair_json(raw)
    assert res == {"active": True, "count": None, "flag": False}


def test_repair_trailing_commas():
    """Verify repair of trailing commas before closing braces and brackets."""
    raw_dict = '{"a": 1, "b": 2,}'
    assert repair_json(raw_dict) == {"a": 1, "b": 2}

    raw_list = '{"items": [1, 2, 3,], "status": "ok",}'
    assert repair_json(raw_list) == {"items": [1, 2, 3], "status": "ok"}

    raw_mixed = "{'active': True, 'count': None,}"
    assert repair_json(raw_mixed) == {"active": True, "count": None}


def test_repair_single_quotes_with_lowercase_json_constants():
    """Verify repair of single-quoted keys/values with JSON-standard lowercase true/false/null."""
    raw = "{'active': true, 'empty': null, 'flag': false,}"
    res = repair_json(raw)
    assert res == {"active": True, "empty": None, "flag": False}


# ==============================================================================
# 3. DOUBLE-ESCAPED AND STRINGIFIED JSON
# ==============================================================================

def test_repair_double_escaped_json():
    """Verify repair of double-escaped or stringified JSON payloads."""
    # "\"{\\\"query\\\": \\\"test\\\"}\""
    stringified = json.dumps(json.dumps({"query": "test"}))
    res = repair_json(stringified)
    assert res == {"query": "test"}

    single_encoded = json.dumps({"query": "deepseek"})
    res2 = repair_json(f'"{single_encoded}"')
    assert res2 == {"query": "deepseek"}


def test_repair_json_embedded_in_surrounding_text():
    """Verify extraction of JSON objects from surrounding conversational commentary."""
    raw = "Sure, here are the arguments: {\"action\": \"report\", \"year\": 2026}. Hope this helps!"
    res = repair_json(raw)
    assert res == {"action": "report", "year": 2026}


# ==============================================================================
# 4. TOOL ARGUMENTS NORMALIZATION & FREE-TEXT FALLBACK
# ==============================================================================

def test_normalize_tool_arguments_dict_and_none():
    """Verify normalize_tool_arguments preserves valid dicts and handles None or empty string."""
    assert normalize_tool_arguments(None) == {}
    assert normalize_tool_arguments("") == {}
    assert normalize_tool_arguments("   ") == {}
    assert normalize_tool_arguments({"already": "dict"}) == {"already": "dict"}


def test_normalize_tool_arguments_free_text_fallback():
    """Verify free text is neatly encapsulated into the appropriate tool dict."""
    # Web search heuristic
    res_search = normalize_tool_arguments("latest news on AI", tool_name="web_search")
    assert res_search == {"query": "latest news on AI"}

    # Finance/CLI heuristic
    res_cmd = normalize_tool_arguments("balance --detailed", tool_name="finanza")
    assert res_cmd == {"command": "balance --detailed"}

    # Explicit default_key
    res_custom = normalize_tool_arguments("custom input", default_key="text")
    assert res_custom == {"text": "custom input"}

    # Default fallback without tool_name
    res_generic = normalize_tool_arguments("plain text")
    assert "input" in res_generic or "command" in res_generic or "query" in res_generic
    assert list(res_generic.values())[0] == "plain text"


def test_normalize_tool_arguments_from_list_and_scalars():
    """Verify normalization of lists and scalar types."""
    assert normalize_tool_arguments(["balance", "2026"], tool_name="finanza") == {"command": "balance 2026"}
    assert normalize_tool_arguments(["apple", "pie"], tool_name="web_search") == {"query": "apple pie"}
    assert normalize_tool_arguments(42, default_key="count") == {"count": 42}


# ==============================================================================
# 5. RESILIENCE TO MULTIPLE TOOL CALLS WITH MIXED PAYLOADS
# ==============================================================================

@pytest.mark.asyncio
async def test_multiple_tool_calls_mixed_payload_resilience():
    """Verify that if one tool call has corrupt arguments, other tool calls in the same turn execute."""
    mock_engine = MagicMock()
    mock_engine.context_window = []
    mock_engine.context_max_tokens = 4096
    mock_engine.current_agent = "RiccBot"
    mock_engine.config.get_dict.return_value = {
        "finanza": {"keep_to_context": True}
    }
    mock_engine.config.get_default.return_value = 25
    mock_engine._append_session = AsyncMock()
    mock_engine._print = MagicMock()
    mock_engine._print_markdown = MagicMock()
    mock_engine._get_context_size_info.return_value = {"tokens": 100}
    mock_engine._check_context_saturation = AsyncMock(return_value=False)

    mock_builder = MagicMock()
    mock_builder.build_system_prompt = AsyncMock(return_value="System Prompt")
    mock_engine._context_builder = mock_builder

    # 2 tool calls in turn 1: Call 1 valid, Call 2 with invalid/unrepairable structure that raises on mock
    tool_calls_turn1 = [
        {
            "id": "call_1",
            "name": "finanza",
            "arguments": "```json\n{'action': 'balance'}\n```",  # Needs repair
        },
        {
            "id": "call_2",
            "name": "finanza",
            "arguments": {"corrupt": True},
        },
    ]

    mock_llm = MagicMock()
    mock_llm.call_lmstudio = AsyncMock(side_effect=[
        ("Eseguo i due comandi...", tool_calls_turn1),
        ("Fatto!", []),
    ])
    mock_engine._llm_client = mock_llm

    executed_calls = []

    async def mock_finance_tool(args):
        if args.get("corrupt"):
            raise ValueError("Corrupted payload rejected")
        executed_calls.append(args)
        return f"OK: {args.get('action')}"

    mock_dispatcher = MagicMock()
    mock_dispatcher.command_aliases = {}
    mock_tool_cfg = MagicMock()
    mock_tool_cfg.func = mock_finance_tool
    mock_tool_cfg.default_settings = {}
    mock_dispatcher.get_tool_config.return_value = mock_tool_cfg

    executor = EngineExecutor(mock_engine)
    await executor.process_input("Analizza bilancio", mock_dispatcher, MagicMock())

    # Call 1 should have succeeded with normalized arguments
    assert len(executed_calls) == 1
    assert executed_calls[0] == {"action": "balance"}

    # Context window should contain tool results for both calls (success for call_1, error for call_2)
    tool_msgs = [m for m in mock_engine.context_window if m.get("role") == "tool"]
    assert len(tool_msgs) == 2
    assert "OK: balance" in tool_msgs[0]["content"]
    assert "Error" in tool_msgs[1]["content"] or "rejected" in tool_msgs[1]["content"]


# ==============================================================================
# 6. TURN CONCURRENCY LOCK (REACT CYCLE VS ASYNC CONFIG REFRESH)
# ==============================================================================

@pytest.mark.asyncio
async def test_turn_concurrency_lock_blocks_hot_reload():
    """Verify that async_refresh_config waits for an active process_input turn to release _turn_lock."""
    mock_config = MagicMock()
    mock_config.get.return_value = "RiccBot"
    mock_config.get_default.return_value = "RiccBot"
    mock_config.get_dict.side_effect = lambda path: {
        "agents": {"RiccBot": {"model": "mock_model"}, "Bradibot": {"model": "mock_model"}},
        "agents.RiccBot": {"model": "mock_model"},
        "agents.Bradibot": {"model": "mock_model"},
        "providers.": {},
    }.get(path, {})

    with patch("core.engine.engine_manager.SessionWriter"):
        engine = CecioEngine(config=mock_config, client_id="cli", agent_name="RiccBot")

    # Assert _turn_lock is properly initialized
    assert isinstance(engine._turn_lock, asyncio.Lock)
    assert not engine._turn_lock.locked()

    events = []

    # Mock _executor.process_input to simulate a long-running REACT cycle
    async def slow_executor_process(*args, **kwargs):
        events.append("turn_started")
        assert engine._turn_lock.locked(), "Turn lock must be held during process_input"
        await asyncio.sleep(0.15)
        events.append("turn_finished")

    engine._executor.process_input = AsyncMock(side_effect=slow_executor_process)

    # Launch process_input in the background
    turn_task = asyncio.create_task(
        engine.process_input("hello", MagicMock(), MagicMock())
    )

    # Allow task to start and acquire lock
    await asyncio.sleep(0.02)
    assert engine._turn_lock.locked()

    # Now attempt async_refresh_config concurrently
    async def concurrent_refresh():
        events.append("refresh_requested")
        await engine.async_refresh_config()
        events.append("refresh_completed")

    refresh_task = asyncio.create_task(concurrent_refresh())

    # Wait for both tasks to finish
    await asyncio.gather(turn_task, refresh_task)

    # Verify event ordering: refresh_completed must happen AFTER turn_finished
    assert "turn_started" in events
    assert "turn_finished" in events
    assert "refresh_requested" in events
    assert "refresh_completed" in events

    turn_finish_idx = events.index("turn_finished")
    refresh_finish_idx = events.index("refresh_completed")
    assert refresh_finish_idx > turn_finish_idx, "Hot-reload must wait for turn completion before completing"
    assert not engine._turn_lock.locked(), "Turn lock must be unlocked after all operations"


# ==============================================================================
# 7. CONSOLIDATED ARGUMENT NORMALIZATION TESTS
# ==============================================================================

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

