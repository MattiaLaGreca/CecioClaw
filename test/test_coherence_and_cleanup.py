"""Tests for Milestone M5.1 — Coherence Audit, Operational Reliability & Telegram Debug Channel.

Covers:
1. Canonical shared_dirs resolution in ContextBuilder and removal of mutation shim in CecioEngine
2. Resilient import in tools/finanza/tool.py without sys.path mutation
3. SessionWriter and CecioEngine base_dir/sessions_dir isolation (zero pollution in sessions/)
4. TelegramChannel immediate start and non-blocking background startup tasks
5. Telegram debug_chat_id configuration and system notifications (startup, progress, completion)
6. Telegram interactive buttons RBAC enforcement and post-restart orphaned button handling
"""

import asyncio
import json
import sys
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from telegram.constants import ParseMode

from core.channels.telegram_channel import TelegramChannel
from core.common import Paths
from core.config import ConfigStore
from core.engine import CecioEngine
from core.engine.context_builder import ContextBuilder
from core.engine.session_writer import SessionWriter


# =====================================================================
# 1. Canonical shared_dirs Resolution Tests
# =====================================================================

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


# =====================================================================
# 2. Resilient Import in tools/finanza/tool.py
# =====================================================================

def test_finanza_import_does_not_mutate_sys_path():
    """Verify importing tools.finanza.tool does not insert finanza directory into sys.path."""
    finanza_dir = str(Paths.root / "tools" / "finanza")
    # Clean up sys.path if present from previous runs
    sys.path = [p for p in sys.path if Path(p) != Path(finanza_dir)]

    from tools.finanza.tool import FinanzaTool, FinanceTracker
    assert FinanzaTool is not None
    assert FinanceTracker is not None

    # sys.path must NOT contain the finanza subfolder
    assert finanza_dir not in sys.path
    assert not any(Path(p) == Path(finanza_dir) for p in sys.path)


# =====================================================================
# 3. SessionWriter & CecioEngine Isolation Tests
# =====================================================================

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


# =====================================================================
# 4. Immediate Telegram Start & Background Tasks
# =====================================================================

@pytest.mark.asyncio
async def test_telegram_immediate_start_and_background_startup_tasks():
    """Verify TelegramChannel starts polling immediately and runs startup_tasks in background."""
    agent_cfg = {
        "telegram_token": "TEST_TOKEN_123",
        "telegram_allowed_users": ["12345"],
        "summarize_sessions_on_startup": True,
        "working_directory": "agents/BradiBot",
    }
    mock_store = MagicMock(spec=ConfigStore)
    mock_store.get_dict.side_effect = lambda k: {"BradiBot": agent_cfg} if k == "agents" else (agent_cfg if k == "agents.BradiBot" else {})
    mock_store.get.return_value = None

    mock_disp = MagicMock()
    mock_mem = MagicMock()
    tg_channel = TelegramChannel(config_store=mock_store, dispatcher=mock_disp, memory_mgr=mock_mem)

    startup_started = asyncio.Event()
    startup_finished = asyncio.Event()

    async def mock_startup(disp, mem):
        startup_started.set()
        await asyncio.sleep(0.05)
        startup_finished.set()
        return 2

    mock_app = MagicMock()
    mock_app.initialize = AsyncMock()
    mock_app.start = AsyncMock()
    mock_app.updater.start_polling = AsyncMock()
    mock_app.updater.stop = AsyncMock()
    mock_app.stop = AsyncMock()
    mock_app.shutdown = AsyncMock()
    mock_app.bot.set_my_commands = AsyncMock()

    with patch("telegram.ext.ApplicationBuilder.build", return_value=mock_app):
        with patch.object(CecioEngine, "startup_tasks", side_effect=mock_startup):
            await tg_channel.start()

            # Verify polling started immediately
            mock_app.start.assert_called_once()
            mock_app.updater.start_polling.assert_called_once()
            assert tg_channel.is_running is True

            # Verify background task is registered
            assert len(tg_channel._background_tasks) >= 1

            # Await startup background task completion
            await asyncio.wait_for(startup_finished.wait(), timeout=1.0)
            assert "BradiBot" in tg_channel._startup_completed_agents

            await tg_channel.stop()
            assert tg_channel.is_running is False
            assert len(tg_channel._background_tasks) == 0


# =====================================================================
# 5. Telegram Debug Channel & System Notifications
# =====================================================================

def test_debug_chat_id_resolution():
    """Verify get_debug_chat_id resolves from channel config, global config, and agent config."""
    # 1. Channel level
    mock_store1 = MagicMock(spec=ConfigStore)
    mock_store1.get_default.side_effect = lambda k, d=None: "-100200300" if k == "channels.telegram.debug_chat_id" else d
    mock_store1.get.side_effect = lambda k: "-100200300" if k == "channels.telegram.debug_chat_id" else None
    mock_store1.get_dict.return_value = {}
    tg1 = TelegramChannel(config_store=mock_store1)
    assert tg1.get_debug_chat_id() == "-100200300"

    # 2. Global level
    mock_store2 = MagicMock(spec=ConfigStore)
    mock_store2.get_default.side_effect = lambda k, d=None: "-100999" if k == "global.debug_chat_id" else d
    mock_store2.get.side_effect = lambda k: "-100999" if k == "global.debug_chat_id" else None
    mock_store2.get_dict.return_value = {}
    tg2 = TelegramChannel(config_store=mock_store2)
    assert tg2.get_debug_chat_id() == "-100999"

    # 3. Agent level
    mock_store3 = MagicMock(spec=ConfigStore)
    mock_store3.get_default.return_value = None
    mock_store3.get.return_value = None
    mock_store3.get_dict.return_value = {
        "BradiBot": {"debug_chat_id": "-100888"}
    }
    tg3 = TelegramChannel(config_store=mock_store3)
    assert tg3.get_debug_chat_id() == "-100888"

    # 4. Explicit parameter
    tg4 = TelegramChannel(debug_chat_id="-100777")
    assert tg4.get_debug_chat_id() == "-100777"


@pytest.mark.asyncio
async def test_send_debug_notification_success_and_resilience():
    """Verify send_debug_notification sends message via primary bot and gracefully handles failures."""
    tg = TelegramChannel(debug_chat_id="-100555")

    # No apps active -> returns False
    res_no_app = await tg.send_debug_notification("Test msg")
    assert res_no_app is False

    mock_app = MagicMock()
    mock_app.bot.send_message = AsyncMock()
    tg._telegram_apps.append(mock_app)

    # Success
    res_success = await tg.send_debug_notification("🚀 System test online")
    assert res_success is True
    mock_app.bot.send_message.assert_called_once_with(
        chat_id="-100555",
        text="🚀 System test online",
        parse_mode=ParseMode.HTML,
    )

    # Network error resilience
    mock_app.bot.send_message.side_effect = Exception("Telegram API error")
    res_fail = await tg.send_debug_notification("Another test")
    assert res_fail is False


@pytest.mark.asyncio
async def test_debug_notifications_lifecycle_flow():
    """Verify 🚀 startup, ⏳ progress, and ✅ completion notifications are sent to debug_chat_id."""
    sent_notifications = []

    agent_cfg = {
        "telegram_token": "TEST_TOKEN_DEBUG",
        "telegram_allowed_users": ["12345"],
        "summarize_sessions_on_startup": True,
        "debug_chat_id": "-100123",
        "working_directory": "agents/BradiBot",
    }
    mock_store = MagicMock(spec=ConfigStore)
    mock_store.get_dict.side_effect = lambda k: {"BradiBot": agent_cfg} if k == "agents" else (agent_cfg if k == "agents.BradiBot" else {})
    mock_store.get.return_value = None

    mock_disp = MagicMock()
    mock_mem = MagicMock()
    tg_channel = TelegramChannel(config_store=mock_store, dispatcher=mock_disp, memory_mgr=mock_mem)

    mock_app = MagicMock()
    mock_app.initialize = AsyncMock()
    mock_app.start = AsyncMock()
    mock_app.updater.start_polling = AsyncMock()
    mock_app.updater.stop = AsyncMock()
    mock_app.stop = AsyncMock()
    mock_app.shutdown = AsyncMock()
    mock_app.bot.set_my_commands = AsyncMock()

    async def mock_send_message(**kwargs):
        sent_notifications.append(kwargs["text"])

    mock_app.bot.send_message = AsyncMock(side_effect=mock_send_message)

    async def mock_startup(disp, mem):
        await asyncio.sleep(0.01)
        return 3

    with patch("telegram.ext.ApplicationBuilder.build", return_value=mock_app):
        with patch.object(CecioEngine, "startup_tasks", side_effect=mock_startup):
            tg_channel._dispatcher = MagicMock()
            tg_channel._memory_mgr = MagicMock()
            await tg_channel.start()

            # Wait for background startup tasks to complete
            await asyncio.sleep(0.05)
            await tg_channel.stop()

    assert any("🚀 <b>CecioClaw Online</b>" in n for n in sent_notifications)
    assert any("⏳ <b>Avvio riassunto sessioni pregresse</b>" in n for n in sent_notifications)
    assert any("✅ <b>Riassunto sessioni completato</b>" in n and "3" in n for n in sent_notifications)


# =====================================================================
# 6. Telegram RBAC & Orphaned Buttons Tests
# =====================================================================

@pytest.mark.asyncio
async def test_button_callback_orphaned_or_expired_button():
    """Verify clicking an expired or orphaned button shows alert and edits message without error."""
    mock_store = MagicMock(spec=ConfigStore)
    mock_store.get_dict.return_value = {"telegram_allowed_users": ["12345"]}
    tg = TelegramChannel(config_store=mock_store)

    _, btn_handler = tg._create_handlers("BradiBot", {})

    query_update = MagicMock()
    query_update.callback_query.data = "gate_approve_unknown99"
    query_update.callback_query.answer = AsyncMock()
    query_update.callback_query.edit_message_text = AsyncMock()

    await btn_handler(query_update, MagicMock())

    query_update.callback_query.answer.assert_called_once_with(
        "⚠️ Richiesta scaduta o non più valida.", show_alert=True
    )
    query_update.callback_query.edit_message_text.assert_called_once()
    assert "Richiesta scaduta o annullata dal riavvio" in query_update.callback_query.edit_message_text.call_args[0][0]


@pytest.mark.asyncio
async def test_button_callback_rbac_unauthorized_user_blocked():
    """Verify unauthorized user clicking an approval button is blocked with native alert."""
    mock_store = MagicMock(spec=ConfigStore)
    mock_store.get_dict.return_value = {
        "telegram_allowed_users": ["12345"],  # User 12345 is allowed/admin
    }
    tg = TelegramChannel(config_store=mock_store)

    # Setup pending approval requested by user 12345
    loop = asyncio.get_running_loop()
    future = loop.create_future()
    approval_id = "testappr1"
    tg.pending_approvals[approval_id] = future
    tg._pending_approval_meta[approval_id] = {
        "tool_name": "delete_file",
        "chat_id": "99999",
        "user_id": "12345",
        "timestamp": 123456789.0,
    }

    _, btn_handler = tg._create_handlers("BradiBot", {})

    # Attacker 77777 clicks the button
    attacker_update = MagicMock()
    attacker_update.callback_query.data = f"gate_approve_{approval_id}"
    attacker_update.callback_query.from_user.id = 77777
    attacker_update.callback_query.from_user.username = "intruder"
    attacker_update.callback_query.answer = AsyncMock()
    attacker_update.callback_query.edit_message_text = AsyncMock()

    await btn_handler(attacker_update, MagicMock())

    attacker_update.callback_query.answer.assert_called_once_with(
        "⛔ Non sei autorizzato ad interagire con questa richiesta.", show_alert=True
    )
    attacker_update.callback_query.edit_message_text.assert_not_called()
    assert not future.done()

    # Now authorized user 12345 clicks the button
    auth_update = MagicMock()
    auth_update.callback_query.data = f"gate_approve_{approval_id}"
    auth_update.callback_query.from_user.id = 12345
    auth_update.callback_query.from_user.username = "owner"
    auth_update.callback_query.answer = AsyncMock()
    auth_update.callback_query.edit_message_text = AsyncMock()

    await btn_handler(auth_update, MagicMock())

    assert future.done()
    assert future.result() is True
    auth_update.callback_query.answer.assert_called_once_with()
    auth_update.callback_query.edit_message_text.assert_called_once()
    assert "approvato dall'utente" in auth_update.callback_query.edit_message_text.call_args[0][0]


# =====================================================================
# 7. Integration: All Tools Loaded & Real ConfigStore Resilience
# =====================================================================

@pytest.mark.asyncio
async def test_dispatcher_dynamic_loading_all_12_tools_including_finanza():
    """Verify tool_loader dynamically loads all 12 tools without circular import errors."""
    from core.dispatcher.dispatcher import ToolDispatcher
    d = ToolDispatcher()
    await d.load_tools()

    expected_tools = [
        "cerca_memoria", "delega", "fetch_web_page", "finanza", "heartbeat",
        "list_directory", "read_file", "routine", "summarize_session",
        "timer", "web_search", "write_file"
    ]
    for tool_name in expected_tools:
        assert tool_name in d.tools_registry, f"Tool '{tool_name}' missing from tools_registry"
    assert len(d.tools_registry) >= 12


def test_debug_chat_id_real_config_store_no_fatal_exception():
    """Verify get_debug_chat_id with real ConfigStore never raises ConfigKeyError even if keys are absent."""
    real_store = ConfigStore(Paths.config, Paths.config_template)
    tg = TelegramChannel(config_store=real_store)
    # Must return None or configured value without raising ConfigKeyError
    chat_id = tg.get_debug_chat_id()
    assert chat_id is None or isinstance(chat_id, str)

