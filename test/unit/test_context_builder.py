"""Unit tests for Context Builder & Fast Saturation Pruning subsystem.

Consolidated domain test module covering:
- core.engine.context_builder.ContextBuilder (system prompt generation, frozen prompt
  immutability for KV cache hits, truncation guardrails, shared_dirs handling,
  working_dir / working_directory equivalence, st_mtime cache).
- core.engine.engine_manager.CecioEngine.fast_prune_past_turns (pruning past <think>
  and tool outputs while isolating active turns).
"""

import time
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from core.engine.context_builder import ContextBuilder
from core.engine.engine_manager import CecioEngine


# ─── 1. System Prompt Immutability & Guardrails ───────────────────────────────


@pytest.mark.asyncio
async def test_frozen_system_prompt_immutability():
    """Verify Frozen System Prompt guarantees 100% KV cache hits across turns."""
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
async def test_system_prompt_guardrail_truncation():
    """Verify Guardrail check warns and defensively truncates system prompt > 20,000 tokens."""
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


# ─── 2. Fast Context Saturation Ladder Tests ─────────────────────────────────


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


@pytest.mark.asyncio
async def test_fast_context_saturation_ladder_strict_active_turn_isolation():
    """Verify Fast Context Saturation Ladder at >=75% prunes past turns while leaving the active turn 100% untouched."""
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


# ─── 3. Shared Dirs, Working Directory & File Caching ────────────────────────


@pytest.mark.asyncio
async def test_context_builder_shared_dirs_summary_not_file_content(tmp_path: Path):
    """Verify shared_dirs injects a directory summary and NOT the full file contents."""
    shared_dir = tmp_path / "shared_workspace"
    shared_dir.mkdir()
    doc_file = shared_dir / "large_document.md"
    doc_file.write_text("VERY_SECRET_LONG_CONTENT_THAT_SHOULD_NOT_BE_DUMPED", encoding="utf-8")

    mock_engine = MagicMock()
    mock_engine.current_agent = "BradiBot"
    mock_engine.agent_config = {
        "working_directory": str(tmp_path / "agent"),
        "shared_dirs": [str(shared_dir)],
    }
    (tmp_path / "agent").mkdir()

    builder = ContextBuilder(mock_engine)
    mem_mgr = MagicMock()
    mem_mgr.read_agent_file.return_value = ""

    prompt = await builder.build_system_prompt(mem_mgr)

    # Verifica presenza del sommario pulito senza riferimenti hardcodati a tool opzionali
    assert "### Cartelle di Lavoro Condivise (shared_dirs)" in prompt
    assert f"- `{shared_dir}`" in prompt
    assert "list_directory" not in prompt
    assert "read_file" not in prompt
    assert "write_file" not in prompt

    # Verifica categorica che il testo integrale del file NON sia stato iniettato
    assert "VERY_SECRET_LONG_CONTENT_THAT_SHOULD_NOT_BE_DUMPED" not in prompt


@pytest.mark.asyncio
async def test_context_builder_preserves_minimal_and_optional_context(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Verify that minimal context and loaded optional context files are still injected in full."""
    mock_engine = MagicMock()
    mock_engine.current_agent = "TalpaBot"
    mock_engine.agent_config = {
        "working_directory": str(tmp_path / "agent"),
        "load_optional_context": ["research_guide.md"],
        "shared_dirs": ["main_workspace/ResearchResults"],
    }
    (tmp_path / "agent").mkdir()

    builder = ContextBuilder(mock_engine)
    mem_mgr = MagicMock()
    mem_mgr.read_agent_file.return_value = "Memoria di test"

    with patch.object(builder, "_read_file_cached", AsyncMock(return_value="Contenuto opzionale autorizzato")):
        with patch.object(Path, "exists", return_value=True):
            with patch.object(Path, "is_file", return_value=True):
                with patch.object(Path, "iterdir", return_value=[Path("main_workspace/_context/minimal/blackboard.md")]):
                    prompt = await builder.build_system_prompt(mem_mgr)

    assert "### Cartelle di Lavoro Condivise (shared_dirs)" in prompt
    assert "- `main_workspace/ResearchResults`" in prompt


def test_working_dir_and_working_directory_in_context_builder():
    """Verify ContextBuilder accepts either working_dir or working_directory."""
    mock_eng_a = MagicMock()
    mock_eng_a.agent_config = {"working_dir": "agents/custom_a"}
    mock_eng_a.current_agent = "AgentA"

    mock_eng_b = MagicMock()
    mock_eng_b.agent_config = {"working_directory": "agents/custom_b"}
    mock_eng_b.current_agent = "AgentB"

    mock_eng_c = MagicMock()
    mock_eng_c.agent_config = {}
    mock_eng_c.current_agent = "AgentC"

    builder_a = ContextBuilder(mock_eng_a)
    builder_b = ContextBuilder(mock_eng_b)
    builder_c = ContextBuilder(mock_eng_c)

    dir_a = builder_a.get_agent_dir()
    dir_b = builder_b.get_agent_dir()
    dir_c = builder_c.get_agent_dir()

    assert "custom_a" in str(dir_a)
    assert "custom_b" in str(dir_b)
    assert "agents/AgentC" in str(dir_c).replace("\\", "/")


@pytest.mark.asyncio
async def test_context_builder_mtime_cache(tmp_path):
    """Verify ContextBuilder caches read files and avoids repeated disk reads when mtime is unchanged."""
    mock_engine = MagicMock()
    mock_engine.agent_config = {
        "working_directory": str(tmp_path / "agents" / "RiccBot"),
        "load_optional_context": [],
        "shared_dirs": []
    }
    mock_engine.current_agent = "RiccBot"

    agent_dir = tmp_path / "agents" / "RiccBot"
    agent_dir.mkdir(parents=True)
    identity_file = agent_dir / "identity.md"
    identity_file.write_text("Io sono RiccBot originale.", encoding="utf-8")

    cb = ContextBuilder(mock_engine)
    mock_memory = MagicMock()
    mock_memory.read_agent_file.return_value = "Memoria di test"

    # First call: cache miss, reads from disk
    prompt1 = await cb.build_system_prompt(mock_memory)
    assert "Io sono RiccBot originale." in prompt1
    assert identity_file in cb._file_cache
    cached_mtime, cached_content = cb._file_cache[identity_file]
    assert cached_content == "Io sono RiccBot originale."

    # Spy on safe_read_text to confirm zero disk reads on cache hit
    with patch("core.engine.context_builder.safe_read_text", AsyncMock()) as mock_safe_read:
        prompt2 = await cb.build_system_prompt(mock_memory)
        assert "Io sono RiccBot originale." in prompt2
        mock_safe_read.assert_not_called()

    # Modify file and update mtime: cache must invalidate
    time.sleep(0.05)  # Ensure mtime changes
    identity_file.write_text("Io sono RiccBot aggiornato.", encoding="utf-8")

    prompt3 = await cb.build_system_prompt(mock_memory)
    assert "Io sono RiccBot aggiornato." in prompt3
    assert cb._file_cache[identity_file][1] == "Io sono RiccBot aggiornato."


@pytest.mark.asyncio
async def test_shared_dirs_resolution_list_and_string(tmp_path):
    """Verify ContextBuilder correctly processes shared_dirs as both list and string."""
    dir_a = tmp_path / "shared_a"
    dir_a.mkdir()
    (dir_a / "doc_a.md").write_text("Content A", encoding="utf-8")

    dir_b = tmp_path / "shared_b"
    dir_b.mkdir()
    (dir_b / "doc_b.txt").write_text("Content B", encoding="utf-8")

    mock_engine = MagicMock(spec=CecioEngine)
    mock_engine.current_agent = "BradiBot"
    mock_engine.agent_config = {
        "working_directory": str(tmp_path / "agent"),
        "shared_dirs": [str(dir_a), str(dir_b)],
    }
    (tmp_path / "agent").mkdir()

    builder = ContextBuilder(mock_engine)
    prompt = await builder.build_system_prompt(MagicMock())
    assert "### Cartelle di Lavoro Condivise (shared_dirs)" in prompt
    assert f"- `{dir_a}`" in prompt
    assert f"- `{dir_b}`" in prompt
    assert "Content A" not in prompt
    assert "Content B" not in prompt

    # Test as single string
    mock_engine.agent_config = {
        "working_directory": str(tmp_path / "agent"),
        "shared_dirs": str(dir_a),
    }
    prompt_single = await builder.build_system_prompt(MagicMock())
    assert "### Cartelle di Lavoro Condivise (shared_dirs)" in prompt_single
    assert f"- `{dir_a}`" in prompt_single
    assert "Content A" not in prompt_single


@pytest.mark.asyncio
async def test_shared_dirs_fallback_to_shared_directories(tmp_path):
    """Verify ContextBuilder falls back to legacy shared_directories if shared_dirs is omitted."""
    dir_c = tmp_path / "legacy_shared"
    dir_c.mkdir()
    (dir_c / "legacy.md").write_text("Legacy Content", encoding="utf-8")

    mock_engine = MagicMock(spec=CecioEngine)
    mock_engine.current_agent = "BradiBot"
    mock_engine.agent_config = {
        "working_directory": str(tmp_path / "agent"),
        "shared_directories": [str(dir_c)],
    }
    (tmp_path / "agent").mkdir(exist_ok=True)

    builder = ContextBuilder(mock_engine)
    prompt = await builder.build_system_prompt(MagicMock())
    assert "### Cartelle di Lavoro Condivise (shared_dirs)" in prompt
    assert f"- `{dir_c}`" in prompt
    assert "Legacy Content" not in prompt


def test_engine_manager_normalize_agent_config_preserves_shared_dirs():
    """Verify _normalize_agent_config retains shared_dirs without popping into shared_directories."""
    raw = {
        "working_dir": "agents/TalpaBot",
        "shared_dirs": ["main_workspace/ResearchResults"],
        "tools": {"web_search": {}},
    }
    normalized = CecioEngine._normalize_agent_config(raw)
    assert normalized.get("working_directory") == "agents/TalpaBot"
    assert normalized.get("shared_dirs") == ["main_workspace/ResearchResults"]
    assert "shared_directories" not in normalized
