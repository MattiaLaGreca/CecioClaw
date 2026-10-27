"""Unit and integration tests for Milestone M4.3a: Core Scheduler & Timers."""

import asyncio
from datetime import datetime, timedelta
import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
import pytest

from core.scheduler import BackgroundScheduler, TimerEntry
from core.dispatcher import ToolDispatcher
from core.engine.commands import CommandRouter
from core.system_tools.timer.tool import TimerTool


# -----------------------------------------------------------------------------
# Fixtures
# -----------------------------------------------------------------------------

@pytest.fixture
def temp_timers_path(tmp_path: Path) -> Path:
    """Provide isolated timers.json path."""
    return tmp_path / "sessions" / "timers.json"


@pytest.fixture
def scheduler(temp_timers_path: Path) -> BackgroundScheduler:
    """Provide isolated scheduler instance."""
    sched = BackgroundScheduler(storage_path=temp_timers_path)
    return sched


# -----------------------------------------------------------------------------
# 1. Test Parsing Tempi Relativi e Assoluti
# -----------------------------------------------------------------------------

def test_parse_time_relative():
    """Verify parsing of relative intervals."""
    fixed_now = datetime(2026, 9, 12, 10, 0, 0).astimezone()

    # Seconds
    t1 = BackgroundScheduler.parse_time("in 10s", now=fixed_now)
    assert t1 == fixed_now + timedelta(seconds=10)

    t2 = BackgroundScheduler.parse_time("30 secondi", now=fixed_now)
    assert t2 == fixed_now + timedelta(seconds=30)

    # Minutes
    t3 = BackgroundScheduler.parse_time("in 5m", now=fixed_now)
    assert t3 == fixed_now + timedelta(minutes=5)

    t4 = BackgroundScheduler.parse_time("in 15 minuti", now=fixed_now)
    assert t4 == fixed_now + timedelta(minutes=15)

    t5 = BackgroundScheduler.parse_time("5m", now=fixed_now)
    assert t5 == fixed_now + timedelta(minutes=5)

    # Hours
    t6 = BackgroundScheduler.parse_time("in 2h", now=fixed_now)
    assert t6 == fixed_now + timedelta(hours=2)

    t7 = BackgroundScheduler.parse_time("in 1 ora", now=fixed_now)
    assert t7 == fixed_now + timedelta(hours=1)

    # Combined
    t8 = BackgroundScheduler.parse_time("in 1h 30m", now=fixed_now)
    assert t8 == fixed_now + timedelta(hours=1, minutes=30)

    # Days
    t9 = BackgroundScheduler.parse_time("in 1d", now=fixed_now)
    assert t9 == fixed_now + timedelta(days=1)

    t10 = BackgroundScheduler.parse_time("in 2 giorni", now=fixed_now)
    assert t10 == fixed_now + timedelta(days=2)


def test_parse_time_absolute():
    """Verify parsing of absolute time and dates."""
    fixed_now = datetime(2026, 9, 12, 10, 0, 0).astimezone()

    # Time later today
    t1 = BackgroundScheduler.parse_time("19:00", now=fixed_now)
    assert t1.date() == fixed_now.date()
    assert t1.hour == 19
    assert t1.minute == 0

    # Time earlier today should schedule for tomorrow
    t2 = BackgroundScheduler.parse_time("08:30", now=fixed_now)
    assert t2.date() == (fixed_now + timedelta(days=1)).date()
    assert t2.hour == 8
    assert t2.minute == 30

    # Explicit domani
    t3 = BackgroundScheduler.parse_time("domani 08:30", now=fixed_now)
    assert t3.date() == (fixed_now + timedelta(days=1)).date()
    assert t3.hour == 8
    assert t3.minute == 30

    t4 = BackgroundScheduler.parse_time("domani alle 15:45", now=fixed_now)
    assert t4.date() == (fixed_now + timedelta(days=1)).date()
    assert t4.hour == 15
    assert t4.minute == 45

    # ISO string
    t5 = BackgroundScheduler.parse_time("2026-09-15T21:00:00", now=fixed_now)
    assert t5.year == 2026
    assert t5.month == 9
    assert t5.day == 15
    assert t5.hour == 21

    # Invalid string raises ValueError
    with pytest.raises(ValueError):
        BackgroundScheduler.parse_time("qualche volta", now=fixed_now)


# -----------------------------------------------------------------------------
# 2. Test Schedulazione, Persistenza Atomica e Cancellazione
# -----------------------------------------------------------------------------

def test_schedule_and_atomic_persistence(scheduler: BackgroundScheduler, temp_timers_path: Path):
    """Verify saving to disk atomically and reloading from storage."""
    entry = scheduler.schedule_timer(
        quando="in 10m",
        messaggio="Pizza nel forno",
        agente="BradiBot",
        canale="telegram",
        chat_id="12345",
    )

    assert entry.id.startswith("tm_")
    assert entry.messaggio == "Pizza nel forno"
    assert entry.status == "pending"
    assert temp_timers_path.exists()

    # Check valid JSON on disk
    raw = json.loads(temp_timers_path.read_text(encoding="utf-8"))
    assert len(raw) == 1
    assert raw[0]["id"] == entry.id
    assert raw[0]["messaggio"] == "Pizza nel forno"

    # Reload in a new scheduler instance
    sched2 = BackgroundScheduler(storage_path=temp_timers_path)
    sched2._load_timers()
    assert len(sched2.timers) == 1
    loaded = sched2.get_timer(entry.id)
    assert loaded is not None
    assert loaded.messaggio == "Pizza nel forno"
    assert loaded.chat_id == "12345"


def test_cancel_timer(scheduler: BackgroundScheduler, temp_timers_path: Path):
    """Verify cancelling a timer deletes it from memory and disk."""
    t1 = scheduler.schedule_timer("in 5m", "Test 1")
    t2 = scheduler.schedule_timer("in 10m", "Test 2")
    assert len(scheduler.get_active_timers()) == 2

    # Cancel t1
    success = scheduler.cancel_timer(t1.id)
    assert success is True
    assert scheduler.get_timer(t1.id) is None
    assert len(scheduler.get_active_timers()) == 1

    # Verify disk
    raw = json.loads(temp_timers_path.read_text(encoding="utf-8"))
    assert len(raw) == 1
    assert raw[0]["id"] == t2.id

    # Non-existent ID returns False
    assert scheduler.cancel_timer("non_existent") is False


# -----------------------------------------------------------------------------
# 3. Test Esecuzione Deterministica a Zero LLM Calls
# -----------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_deterministic_execution_zero_token(scheduler: BackgroundScheduler):
    """Verify proactive message dispatch at trigger time without LLM calls."""
    mock_channel_mgr = MagicMock()
    mock_channel_mgr.send_proactive_message = AsyncMock()
    scheduler.set_channel_manager(mock_channel_mgr)

    # Schedule a timer due right now (or 1s in the past)
    entry = scheduler.schedule_timer("in 1s", "Sfornare torta", canale="telegram", chat_id="999")
    # Manually set due_at in the past
    past_due = (datetime.now().astimezone() - timedelta(seconds=2)).isoformat()
    entry.due_at = past_due
    scheduler._save_timers()

    # Trigger one tick iteration directly
    now = datetime.now().astimezone()
    for t in list(scheduler.timers.values()):
        if t.status == "pending" and datetime.fromisoformat(t.due_at) <= now:
            await scheduler._dispatch_timer(t)
            t.status = "completed"

    mock_channel_mgr.send_proactive_message.assert_awaited_once()
    kwargs = mock_channel_mgr.send_proactive_message.await_args.kwargs
    assert kwargs["channel_name"] == "telegram"
    assert "Sfornare torta" in kwargs["text"]
    assert kwargs["chat_id"] == "999"
    assert kwargs["reply_markup"] is not None  # Has inline buttons

    assert entry.status == "completed"


# -----------------------------------------------------------------------------
# 4. Test Snooze Matematico a Costo Zero
# -----------------------------------------------------------------------------

def test_mathematical_snooze(scheduler: BackgroundScheduler, temp_timers_path: Path):
    """Verify snooze updates timestamp mathematically without LLM calls."""
    entry = scheduler.schedule_timer("in 5m", "Snooze test")
    original_due = datetime.fromisoformat(entry.due_at)

    # Snooze +15m
    snoozed = scheduler.snooze_timer(entry.id, 15)
    assert snoozed is not None
    new_due = datetime.fromisoformat(snoozed.due_at)
    # The new due time should be approximately now + 15m
    now = datetime.now().astimezone()
    diff = (new_due - now).total_seconds()
    assert 890 <= diff <= 910  # within 15 minutes (900s)

    # Verify persisted to disk
    raw = json.loads(temp_timers_path.read_text(encoding="utf-8"))
    assert raw[0]["due_at"] == snoozed.due_at
    assert raw[0]["status"] == "pending"


# -----------------------------------------------------------------------------
# 5. Test Catch-up Policy al Boot (Misfire Recovery)
# -----------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_catch_up_policy_on_boot(scheduler: BackgroundScheduler):
    """Verify expired pending timers while offline are caught up on start()."""
    mock_channel_mgr = MagicMock()
    mock_channel_mgr.send_proactive_message = AsyncMock()
    scheduler.set_channel_manager(mock_channel_mgr)

    # Create expired timer 2 hours ago
    expired_time = (datetime.now().astimezone() - timedelta(hours=2))
    expired_entry = TimerEntry(
        id="tm_offline",
        due_at=expired_time.isoformat(),
        created_at=(expired_time - timedelta(hours=1)).isoformat(),
        messaggio="Controllo offline",
        agente="BradiBot",
        canale="telegram",
        status="pending",
    )
    scheduler.timers[expired_entry.id] = expired_entry
    scheduler._save_timers()

    # Start scheduler (triggers catch-up)
    await scheduler.start()
    try:
        mock_channel_mgr.send_proactive_message.assert_awaited_once()
        kwargs = mock_channel_mgr.send_proactive_message.await_args.kwargs
        assert "[Promemoria scaduto alle" in kwargs["text"]
        assert "mentre il sistema era offline" in kwargs["text"]
        assert "Controllo offline" in kwargs["text"]
        assert scheduler.get_timer("tm_offline").status == "completed"
    finally:
        await scheduler.stop()


# -----------------------------------------------------------------------------
# 6. Test Comando /timer in CommandRouter
# -----------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_command_timer(scheduler: BackgroundScheduler):
    """Verify /timer, /timer cancel, and /timer in <tempo> <messaggio>."""
    mock_engine = MagicMock()
    mock_engine.client_id = "cli"
    mock_engine.current_agent = "BradiBot"

    router = CommandRouter(mock_engine)
    CommandRouter.scheduler = scheduler

    dispatcher = MagicMock()
    memory_mgr = MagicMock()

    # 1. /timer on empty list
    replies = []
    async def mock_reply(text, reply_markup=None):
        replies.append(text)

    await router.route("/timer", dispatcher, memory_mgr, reply_callback=mock_reply)
    assert any("Nessun promemoria attivo" in r for r in replies)

    # 2. /timer in 10m controllare la pasta
    replies.clear()
    await router.route("/timer in 10m controllare la pasta", dispatcher, memory_mgr, reply_callback=mock_reply)
    assert any("Promemoria impostato" in r for r in replies)
    assert len(scheduler.get_active_timers()) == 1
    timer = scheduler.get_active_timers()[0]
    assert timer.messaggio == "controllare la pasta"

    # 3. /timer (shows active timer)
    replies.clear()
    await router.route("/timer", dispatcher, memory_mgr, reply_callback=mock_reply)
    assert any(timer.id in r for r in replies)
    assert any("controllare la pasta" in r for r in replies)

    # 4. /timer cancel <id>
    replies.clear()
    await router.route(f"/timer cancel {timer.id}", dispatcher, memory_mgr, reply_callback=mock_reply)
    assert any("annullato con successo" in r for r in replies)
    assert len(scheduler.get_active_timers()) == 0


# -----------------------------------------------------------------------------
# 7. Test Tool timer per gli Agenti
# -----------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_agent_timer_tool(scheduler: BackgroundScheduler):
    """Verify TimerTool execution and argument parsing."""
    tool = TimerTool()
    assert tool.name == "timer"
    assert "promemoria" in tool.aliases
    assert "sveglia" in tool.aliases

    # CLI Arg parsing
    parsed = tool.parse_cli_args("in 15m comprare il pane")
    assert parsed["quando"] == "in 15m"
    assert parsed["messaggio"] == "comprare il pane"

    parsed_abs = tool.parse_cli_args("19:30 cena con amici")
    assert parsed_abs["quando"] == "19:30"
    assert parsed_abs["messaggio"] == "cena con amici"

    # Tool execution
    res = await tool.execute(
        {"quando": "in 20m", "messaggio": "Stendere i panni", "canale": "cli"},
        agent_name="BradiBot",
    )
    assert "✅ Promemoria impostato con successo!" in res
    assert "Stendere i panni" in res

    timers = scheduler.get_active_timers(agente="BradiBot")
    assert len(timers) == 1
    assert timers[0].messaggio == "Stendere i panni"
    assert timers[0].canale == "cli"


# -----------------------------------------------------------------------------
# 8. Test Telegram Channel Proactive and Inline Callbacks
# -----------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_telegram_proactive_and_callbacks(scheduler: BackgroundScheduler):
    """Verify TelegramChannel proactive sending and timer snooze/done callbacks."""
    from core.channels.telegram_channel import TelegramChannel

    mock_app = MagicMock()
    mock_app.bot = MagicMock()
    mock_app.bot.send_message = AsyncMock()

    tg_channel = TelegramChannel(config_store=MagicMock())
    tg_channel._telegram_apps.append(mock_app)
    tg_channel._telegram_apps_dict["BradiBot"] = mock_app
    tg_channel.set_scheduler(scheduler)

    # Test send_proactive_message
    await tg_channel.send_proactive_message(
        agent_name="BradiBot",
        text="⏰ <b>Promemoria:</b> Test Telegram",
        chat_id="123456",
    )
    mock_app.bot.send_message.assert_awaited_once()
    call_kwargs = mock_app.bot.send_message.await_args.kwargs
    assert call_kwargs["chat_id"] == "123456"
    assert "Test Telegram" in call_kwargs["text"]

    # Test callback snooze handler
    timer = scheduler.schedule_timer("in 5m", "Callback test")
    _, btn_handler = tg_channel._create_handlers("BradiBot", {})

    mock_query = MagicMock()
    mock_query.data = f"timer_snooze_{timer.id}_15"
    mock_query.answer = AsyncMock()
    mock_query.edit_message_text = AsyncMock()

    mock_update = MagicMock()
    mock_update.callback_query = mock_query

    await btn_handler(mock_update, MagicMock())
    mock_query.answer.assert_awaited_once()
    mock_query.edit_message_text.assert_awaited_once()
    edit_kwargs = mock_query.edit_message_text.await_args
    assert "posticipato di 15m" in edit_kwargs[0][0]

    # Test callback done handler
    mock_query.edit_message_text.reset_mock()
    mock_query.data = f"timer_done_{timer.id}"
    await btn_handler(mock_update, MagicMock())
    mock_query.edit_message_text.assert_awaited_once()
    edit_kwargs = mock_query.edit_message_text.await_args
    assert "completato" in edit_kwargs[0][0]
    assert scheduler.get_timer(timer.id) is None
