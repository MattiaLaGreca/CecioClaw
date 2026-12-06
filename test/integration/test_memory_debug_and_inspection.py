"""Tests for Memory Inspection, Diagnostics, and Transparent Debugging (/memory and /debug)."""

import asyncio
import pytest
from unittest.mock import AsyncMock, MagicMock
from pathlib import Path

from core.common import ValidationError
from core.dispatcher.base_tool import ToolResult
from core.dispatcher.dispatcher import ToolDispatcher
from core.memory import MemoryManager
from core.memory.memory_manager import MEMORY_TEMPLATE
from core.engine.engine_manager import CecioEngine
from core.engine.commands import CommandRouter


import json
import shutil
from core.common import Paths
from core.config import ConfigStore

@pytest.fixture
def temp_workspace(tmp_path):
    """Setup an isolated temporary workspace directory structure."""
    saved_root = Paths.root
    saved_sessions = Paths.sessions
    Paths.root = tmp_path
    Paths.sessions = tmp_path / "sessions"

    agent_dir = tmp_path / "agents" / "BradiBot"
    agent_dir.mkdir(parents=True, exist_ok=True)

    sess_dir = tmp_path / "sessions" / "BradiBot"
    sess_dir.mkdir(parents=True, exist_ok=True)

    shutil.copytree(saved_root / "tools", tmp_path / "tools", dirs_exist_ok=True)
    if (saved_root / "core" / "system_tools").exists():
        shutil.copytree(saved_root / "core" / "system_tools", tmp_path / "core" / "system_tools", dirs_exist_ok=True)

    config_data = {
        "global": {
            "default_agent": "BradiBot",
            "default_model": "LMStudio/Qwen3.6-35b-general"
        },
        "providers": {
            "LMStudio": {
                "base_url": "http://127.0.0.1:1234/v1/chat/completions",
                "models": {
                    "Qwen3.6-35b-general": {"id": "qwen3.6-35b"}
                }
            }
        },
        "agents": {
            "BradiBot": {
                "model": "LMStudio/Qwen3.6-35b-general",
                "working_dir": f"agents/BradiBot",
                "tools": {
                    "finanza": {},
                    "cerca_memoria": {}
                }
            }
        }
    }
    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text(json.dumps(config_data), encoding="utf-8")

    store = ConfigStore(config_path=cfg_file, template_path=Paths.config_template)

    yield tmp_path, store

    Paths.root = saved_root
    Paths.sessions = saved_sessions



def test_append_session_summary_error_protection(temp_workspace):
    """Verify append_session_summary rejects failed summaries and error messages."""
    tmp_path, store = temp_workspace
    mem_mgr = MemoryManager(store)
    agent = "BradiBot"

    # 1. Reject ToolResult with success=False
    failed_result = ToolResult(success=False, output="❌ File sessione non trovato", error="NotFound")
    with pytest.raises(ValidationError):
        mem_mgr.append_session_summary(agent, "sess_fail", failed_result)

    # 2. Reject string starting with ❌
    with pytest.raises(ValidationError):
        mem_mgr.append_session_summary(agent, "sess_fail2", "❌ Errore critico nel riassunto")

    # 3. Reject empty string
    with pytest.raises(ValidationError):
        mem_mgr.append_session_summary(agent, "sess_empty", "   ")

    # Verify memory.md did not get polluted
    closed = mem_mgr.get_closed_sessions(agent)
    assert not any("sess_fail" in s["session_id"] for s in closed)


def test_get_memory_status(temp_workspace):
    """Verify get_memory_status extracts structured stats and disk file counts."""
    tmp_path, store = temp_workspace
    mem_mgr = MemoryManager(store)
    agent = "RiccBot"

    agent_dir = tmp_path / "agents" / agent
    agent_dir.mkdir(parents=True, exist_ok=True)
    (agent_dir / "memory.md").write_text(
        "# Memoria Agenti\n\n"
        "## Generale\n\n"
        "- Tariffa Greta 20 euro\n"
        "- Saldo iniziale 500 euro\n\n"
        "## Lezioni Apprese\n\n"
        "- Interpretare date relative\n\n"
        "## Sessioni Chiuse (non promosse a memoria principale)\n\n"
        "### Session 1001\n"
        "- Tool Eseguiti: `finanza` (2)\n",
        encoding="utf-8"
    )

    sess_dir = tmp_path / "sessions" / agent
    sess_dir.mkdir(parents=True, exist_ok=True)
    (sess_dir / "1001.summary.md").write_text("Summary 1001", encoding="utf-8")
    (sess_dir / "1001.jsonl.summarized").write_text("{}", encoding="utf-8")
    (sess_dir / "1002.jsonl").write_text("{}", encoding="utf-8")

    status = mem_mgr.get_memory_status(agent)
    assert status["agent_name"] == agent
    assert status["exists"] is True
    assert status["general_count"] == 2
    assert "Tariffa Greta 20 euro" in status["general_items"][0]
    assert status["lessons_count"] == 1
    assert status["closed_sessions_count"] == 1
    assert status["archived_summaries_count"] == 1
    assert status["archived_logs_count"] == 1
    assert status["pending_sessions_count"] == 1
    assert "1002" in status["pending_sessions"]


@pytest.mark.asyncio
async def test_cmd_memory_status_and_subcommands(temp_workspace):
    """Verify /stato memoria, cerca_memoria tool, and /consolida commands."""
    tmp_path, store = temp_workspace
    agent = "BradiBot"

    engine = CecioEngine(config=store, client_id="cli", agent_name=agent)
    router = CommandRouter(engine)
    mem_mgr = MemoryManager(store)

    dispatcher = ToolDispatcher()
    await dispatcher.load_tools()

    replies = []
    async def mock_reply(text: str, **kwargs):
        replies.append(text)

    # 1. /stato memoria (status default)
    await router.route("/stato memoria", dispatcher, mem_mgr, reply_callback=mock_reply)
    assert len(replies) == 1
    assert "STATO MEMORIA" in replies[0]
    assert "Sezione Generale" in replies[0]
    assert "Rolling Buffer" in replies[0]

    # 2. cerca_memoria tool (replaces old /memory recall)
    cerca_cfg = dispatcher.get_tool_config("cerca_memoria")
    assert cerca_cfg is not None
    res_search = await cerca_cfg.tool_instance.execute({"query": "pizza"}, agent_name=agent)
    assert res_search.success is True
    assert "pizza" in res_search.output.lower() or "nessun riscontro" in res_search.output.lower()

    # 3. /consolida (replaces old /memory consolidate)
    replies.clear()
    await router.route("/consolida", dispatcher, mem_mgr, reply_callback=mock_reply)
    assert len(replies) >= 1
    assert any("consolidat" in r.lower() or "nessuna sessione" in r.lower() for r in replies)

    await engine.close()


@pytest.mark.asyncio
async def test_cmd_debug_inspection(temp_workspace):
    """Verify /stato command outputs and subcommands (/stato debug, /stato contesto, /stato memoria)."""
    tmp_path, store = temp_workspace
    agent = "BradiBot"

    engine = CecioEngine(config=store, client_id="cli", agent_name=agent)
    router = CommandRouter(engine)
    mem_mgr = MemoryManager(store)

    dispatcher = ToolDispatcher()
    await dispatcher.load_tools()

    replies = []
    async def mock_reply(text: str, **kwargs):
        replies.append(text)

    # 1. /stato debug (general diagnostic status)
    await router.route("/stato debug", dispatcher, mem_mgr, reply_callback=mock_reply)
    assert len(replies) == 1
    assert "DIAGNOSTICA & DEBUG CECIOCLAW" in replies[0]
    assert "Finestra Contesto" in replies[0]
    assert "Reflex Layer" in replies[0]

    # 2. /stato contesto
    replies.clear()
    await router.route("/stato contesto", dispatcher, mem_mgr, reply_callback=mock_reply)
    assert len(replies) == 1
    assert "CONTESTO" in replies[0].upper() or "SNAPSHOT" in replies[0].upper()

    # 3. /stato memoria
    replies.clear()
    await router.route("/stato memoria", dispatcher, mem_mgr, reply_callback=mock_reply)
    assert len(replies) == 1
    assert "STATO MEMORIA" in replies[0]

    await engine.close()


@pytest.mark.asyncio
async def test_cerca_memoria_skips_raw_when_summary_exists(temp_workspace):
    """Verify cerca_memoria prefers summary.md and skips raw jsonl if summary already exists."""
    from core.system_tools.cerca_memoria.tool import CercaMemoriaTool
    tmp_path, store = temp_workspace
    agent = "BradiBot"

    sess_dir = tmp_path / "sessions" / agent
    sess_dir.mkdir(parents=True, exist_ok=True)

    # Session 2001 has BOTH summary and raw jsonl
    (sess_dir / "2001.summary.md").write_text("Sintesi distillata: configurato backup server NAS", encoding="utf-8")
    (sess_dir / "2001.jsonl.summarized").write_text(
        json.dumps({"role": "user", "content": "configurato backup server NAS raw noisy text"}) + "\n",
        encoding="utf-8"
    )

    tool = CercaMemoriaTool()
    res = await tool.execute({"query": "backup NAS"}, agent_name=agent)

    # Must find the summary, NOT the raw log
    assert "2001" in res
    assert "Riassunto Sessione" in res
    assert "Log Sessione" not in res


def test_context_inspector_protects_last_context_from_mocks(tmp_path, monkeypatch):
    """Verify ContextInspector does not overwrite production last_context.md with mock/test runs."""
    from core.common import Paths, LoggerManager
    from core.engine.context_inspector import ContextInspector

    monkeypatch.setattr(Paths, "logs", tmp_path / "logs")

    # 1. Real production turn
    ContextInspector.dump_turn_context(
        session_id="1790532503_tg_559542722",
        agent_name="RiccBot",
        iteration=0,
        model_name="test_model",
        system_prompt="### System\nProd system prompt",
        context_window=[{"role": "user", "content": "Prod user message"}],
        tools_schema=[],
    )

    run_dir = LoggerManager.get_run_dir(Paths.logs)
    last_file = run_dir / "last_context.md"
    assert last_file.exists()
    prod_content = last_file.read_text(encoding="utf-8")
    assert "Prod user message" in prod_content

    # 2. Mock test turn (MagicMock or test_ prefix)
    ContextInspector.dump_turn_context(
        session_id="<MagicMock name='mock_session' id='12345'>",
        agent_name="TestAgent",
        iteration=0,
        model_name="test_model",
        system_prompt="### System\nMock system prompt",
        context_window=[{"role": "user", "content": "Mock pytest data"}],
        tools_schema=[],
    )

    # last_context.md should still contain PROD content, not mock content!
    current_content = last_file.read_text(encoding="utf-8")
    assert "Mock pytest data" not in current_content
    assert "Prod user message" in current_content


def test_working_dir_and_working_directory_in_memory_manager(tmp_path):
    """Verify MemoryManager resolves paths using either working_dir or working_directory."""
    dir_a = tmp_path / "custom_a"
    dir_b = tmp_path / "custom_b"
    dir_a.mkdir()
    dir_b.mkdir()

    mock_config = MagicMock()
    mock_config.get_dict.side_effect = lambda key: {
        "agents.AgentA": {"working_dir": str(dir_a)},
        "agents.AgentB": {"working_directory": str(dir_b)},
    }.get(key, {})

    mgr = MemoryManager(config=mock_config)
    path_a = mgr._agent_path("AgentA")
    path_b = mgr._agent_path("AgentB")

    assert path_a == dir_a
    assert path_b == dir_b


@pytest.mark.asyncio
async def test_memory_manager_async_locks(tmp_path):
    """Verify MemoryManager append_to_memory_async and consolidate_memory_async operate safely under lock."""
    agent_dir = tmp_path / "agents" / "LockAgent"
    agent_dir.mkdir(parents=True)
    memory_file = agent_dir / "memory.md"
    memory_file.write_text(MEMORY_TEMPLATE, encoding="utf-8")

    mock_config = MagicMock()
    mock_config.get_dict.return_value = {"working_dir": str(agent_dir)}

    mgr = MemoryManager(config=mock_config)

    async def append_worker(idx):
        await mgr.append_to_memory_async("LockAgent", f"Entry {idx}\n")

    await asyncio.gather(*(append_worker(i) for i in range(5)))

    content = memory_file.read_text(encoding="utf-8")
    for i in range(5):
        assert f"Entry {i}" in content



