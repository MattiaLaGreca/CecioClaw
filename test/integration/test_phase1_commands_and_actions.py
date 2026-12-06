"""Tests for Phase 1 SystemCommands, per-channel command gating, and non-blocking InteractiveActions."""

import asyncio
import json
from unittest.mock import AsyncMock, MagicMock

import pytest

from core.channels import CLIChannel, EventRouter, TelegramChannel
from core.common import Paths
from core.common.actions import InteractiveAction, format_cli_actions_hint, normalize_actions
from core.config import ConfigStore
from core.dispatcher import ToolDispatcher
from core.engine import CecioEngine, CommandRouter
from core.memory import MemoryManager


@pytest.fixture
def phase1_workspace(tmp_path):
    """Create an isolated config + workspace fixture with multiple agents and models."""
    cfg_file = tmp_path / "config.yaml"
    tmpl_file = tmp_path / "config.template.yaml"
    tmpl_file.write_text("global:\n  default_agent: BradiBot\n  default_model: Local/Qwen\n", encoding="utf-8")
    cfg_content = """
global:
  default_agent: BradiBot
  default_model: Local/Qwen
  max_tokens: 4096
providers:
  Local:
    base_url: "http://127.0.0.1:1234/v1"
    models:
      Qwen:
        id: "qwen-9b"
        max_context_tokens: 8192
      DeepSeek:
        id: "deepseek-r1"
        max_context_tokens: 16384
        enable_thinking: true
agents:
  BradiBot:
    description: "Assistente principale"
    model: "Local/Qwen"
    working_dir: "agents/BradiBot"
    tools:
      leggi_file: {}
  RiccBot:
    description: "Assistente contabile"
    model: "Local/DeepSeek"
    working_dir: "agents/RiccBot"
    tools:
      cerca_memoria: {}
"""
    cfg_file.write_text(cfg_content, encoding="utf-8")
    (tmp_path / "agents" / "BradiBot").mkdir(parents=True, exist_ok=True)
    (tmp_path / "agents" / "RiccBot").mkdir(parents=True, exist_ok=True)
    store = ConfigStore(config_path=cfg_file, template_path=tmpl_file)
    return tmp_path, store


@pytest.mark.asyncio
async def test_channel_filtering_blocks_daemon_and_agent_commands(phase1_workspace):
    """Verify core CommandRouter is channel-agnostic and excludes CLI-only commands (/chiudi, /disconnetti, /agente)."""
    tmp_path, store = phase1_workspace
    engine = CecioEngine(config=store, client_id="cli", agent_name="BradiBot", sessions_dir=tmp_path / "sessions")
    router = CommandRouter(engine)

    cli_names = {c.name for c in router.get_system_commands(channel="cli")}
    tg_names = {c.name for c in router.get_system_commands(channel="telegram")}
    web_names = {c.name for c in router.get_system_commands(channel="web")}

    expected_core = {"ferma", "riprova", "riavvia", "modello", "nuova_sessione", "compatta", "riassumi", "consolida", "stato", "ragionamento", "strumenti", "ricarica", "aiuto"}
    assert cli_names == tg_names == web_names == expected_core
    for cli_only in ("chiudi", "disconnetti", "agente"):
        assert cli_only not in cli_names
        assert cli_only not in tg_names
        assert cli_only not in web_names

    replies = []

    async def capture(text, **kwargs):
        replies.append(text)

    await router.route("/chiudi", None, None, reply_callback=capture, channel="telegram")
    assert any("Comando o Tool non riconosciuto" in r for r in replies)

    replies.clear()
    await router.route("/disconnetti", None, None, reply_callback=capture, channel="web")
    assert any("Comando o Tool non riconosciuto" in r for r in replies)

    replies.clear()
    await router.route("/agente RiccBot", None, None, reply_callback=capture, channel="telegram")
    assert any("Comando o Tool non riconosciuto" in r for r in replies)
    assert engine.current_agent == "BradiBot"

    await engine.close()


@pytest.mark.asyncio
async def test_chiudi_invokes_shutdown_callback_and_disconnetti_leaves_daemon(phase1_workspace, monkeypatch):
    """Verify CLIChannel owns /chiudi (shutdown_callback) and /disconnetti (client-only exit)."""
    tmp_path, store = phase1_workspace
    monkeypatch.setattr(Paths, "root", tmp_path)
    monkeypatch.setattr(Paths, "sessions", tmp_path / "sessions")

    shutdown_called = False

    async def fake_shutdown():
        nonlocal shutdown_called
        shutdown_called = True

    orig_cb = CommandRouter.shutdown_callback
    CommandRouter.shutdown_callback = fake_shutdown
    try:
        # 1. Interactive /disconnetti exits only CLI without invoking shutdown_callback
        mock_eng = MagicMock(spec=CecioEngine)
        mock_eng.current_agent = "BradiBot"
        mock_eng.startup_tasks = AsyncMock()
        mock_eng.close = AsyncMock()
        exit_called = False

        def on_exit():
            nonlocal exit_called
            exit_called = True

        inputs_disc = iter(["/disconnetti"])
        cli_disc = CLIChannel(
            engine=mock_eng,
            input_func=lambda _: next(inputs_disc),
            on_exit_callback=on_exit,
            print_banner=False,
        )
        await cli_disc.start()
        assert exit_called is True
        assert shutdown_called is False

        # 2. Interactive /chiudi invokes CommandRouter.shutdown_callback
        inputs_close = iter(["/chiudi"])
        cli_close = CLIChannel(engine=mock_eng, input_func=lambda _: next(inputs_close), print_banner=False)
        await cli_close.start()
        assert shutdown_called is True

        # 3. IPC /disconnetti returns disconnected while /chiudi triggers shutdown_callback
        shutdown_called = False
        router = EventRouter(config_store=store, sessions_dir=tmp_path / "sessions")
        ipc_cli = CLIChannel(
            config_store=store,
            event_router=router,
            enable_ipc=True,
            headless=True,
            print_banner=False,
        )
        await ipc_cli.start()
        r1, w1 = await asyncio.open_connection("127.0.0.1", ipc_cli.ipc_port)
        w1.write(b'{"action": "input", "text": "/disconnetti"}\n')
        await w1.drain()
        disc_resp = json.loads((await asyncio.wait_for(r1.readline(), timeout=2.0)).decode("utf-8"))
        assert disc_resp["type"] == "disconnected"
        assert shutdown_called is False
        w1.close()
        await w1.wait_closed()

        r2, w2 = await asyncio.open_connection("127.0.0.1", ipc_cli.ipc_port)
        w2.write(b'{"action": "input", "text": "/chiudi"}\n')
        await w2.drain()
        lines = []
        while True:
            msg = json.loads((await asyncio.wait_for(r2.readline(), timeout=2.0)).decode("utf-8"))
            lines.append(msg)
            if msg.get("type") == "done":
                break
        assert shutdown_called is True
        assert any("Spegnimento" in m.get("content", "") for m in lines if m.get("type") == "reply")
        w2.close()
        await w2.wait_closed()
        await ipc_cli.stop()
        await router.close()
    finally:
        CommandRouter.shutdown_callback = orig_cb


@pytest.mark.asyncio
async def test_agente_list_actions_validation_and_switch(phase1_workspace):
    """Verify CLIChannel handles /agente: lists InteractiveActions, validates names, and switches focus without mutating engines."""
    tmp_path, store = phase1_workspace
    router = EventRouter(config_store=store, sessions_dir=tmp_path / "sessions")
    bradi = router.get_engine("BradiBot")
    cli = CLIChannel(config_store=store, event_router=router, print_banner=False)

    captured = []

    async def capture(text, **kwargs):
        captured.append((text, kwargs.get("actions")))

    # 1. No args -> InteractiveAction list
    res_list = await cli._handle_cli_local_command(
        "/agente",
        current_agent=cli.active_agent,
        set_agent=cli.set_active_agent,
        reply_callback=capture,
    )
    assert res_list == "handled"
    assert len(captured) == 1
    text, actions = captured[0]
    assert "BradiBot" in text and "RiccBot" in text
    norm = normalize_actions(actions)
    assert [a.command for a in norm] == ["/agente BradiBot", "/agente RiccBot"]

    # 2. Invalid agent name -> rejected safely
    captured.clear()
    res_bad = await cli._handle_cli_local_command(
        "/agente AgenteInesistente",
        current_agent=cli.active_agent,
        set_agent=cli.set_active_agent,
        reply_callback=capture,
    )
    assert res_bad == "handled"
    assert "non trovato" in captured[0][0]
    assert cli.active_agent == "BradiBot"
    assert bradi.current_agent == "BradiBot"

    # 3. Valid switch -> moves CLIChannel focus to RiccBot without mutating BradiBot engine
    captured.clear()
    res_ok = await cli._handle_cli_local_command(
        "/agente RiccBot",
        current_agent=cli.active_agent,
        set_agent=cli.set_active_agent,
        reply_callback=capture,
    )
    assert res_ok == "handled"
    assert cli.active_agent == "RiccBot"
    assert "RiccBot" in captured[0][0]
    assert "deepseek-r1" in captured[0][0]
    assert "16384" in captured[0][0]
    assert bradi.current_agent == "BradiBot"

    await router.close()


@pytest.mark.asyncio
async def test_modello_list_actions_validation_and_runtime_switch(phase1_workspace):
    """Verify /modello lists configured provider models as actions and switches model cleanly in RAM."""
    tmp_path, store = phase1_workspace
    engine = CecioEngine(config=store, client_id="cli", agent_name="BradiBot", sessions_dir=tmp_path / "sessions")
    router = CommandRouter(engine)

    captured = []

    async def capture(text, **kwargs):
        captured.append((text, kwargs.get("actions")))

    # 1. No args -> list models + InteractiveAction choices
    await router.route("/modello", None, None, reply_callback=capture, channel="cli")
    text, actions = captured[0]
    assert "Local/Qwen" in text
    assert "Local/DeepSeek" in text
    cmds = [a.command for a in normalize_actions(actions)]
    assert "/modello Local/Qwen" in cmds
    assert "/modello Local/DeepSeek" in cmds

    # 2. Invalid model -> error message, current model untouched
    captured.clear()
    await router.route("/modello Provider/Inesistente", None, None, reply_callback=capture, channel="cli")
    assert "non trovato" in captured[0][0]
    assert engine.model_key == "Local/Qwen"

    # 3. Valid model switch
    captured.clear()
    await router.route("/modello Local/DeepSeek", None, None, reply_callback=capture, channel="cli")
    assert engine.model_key == "Local/DeepSeek"
    assert engine.model_config.get("id") == "deepseek-r1"
    assert engine.context_max_tokens == 16384
    assert "Local/DeepSeek" in captured[0][0]

    await engine.close()


@pytest.mark.asyncio
async def test_compatta_ragionamento_and_ricarica(phase1_workspace):
    """Verify /compatta trims RAM context, /ragionamento sets override, and /ricarica reloads config & tools."""
    tmp_path, store = phase1_workspace
    engine = CecioEngine(config=store, client_id="cli", agent_name="BradiBot", sessions_dir=tmp_path / "sessions")
    router = CommandRouter(engine)

    replies = []

    async def capture(text, **kwargs):
        replies.append(text)

    # 1. /compatta on empty context
    await router.route("/compatta", None, None, reply_callback=capture, channel="cli")
    assert "Nessun blocco" in replies[0]

    # Populate context with past turn containing <think> and long tool output + current turn
    engine.context_window = [
        {"role": "user", "content": "Turno 1"},
        {"role": "assistant", "content": "<think>" + ("ragionamento " * 40) + "</think>\nRisposta 1"},
        {"role": "tool", "name": "leggi_file", "content": "X" * 500, "tool_call_id": "t1"},
        {"role": "user", "content": "Turno corrente"},
        {"role": "assistant", "content": "<think>non tagliare il corrente</think>\nRisposta corrente"},
    ]
    replies.clear()
    await router.route("/compatta", None, None, reply_callback=capture, channel="cli")
    assert "Pre-compattazione RAM completata" in replies[0]
    assert "<think>" not in engine.context_window[1]["content"]
    assert len(engine.context_window[2]["content"]) <= 100
    assert "<think>non tagliare il corrente</think>" in engine.context_window[4]["content"]

    # 2. /ragionamento on / off / auto / toggle / invalid
    replies.clear()
    await router.route("/ragionamento on", None, None, reply_callback=capture, channel="cli")
    assert engine.show_thinking_override is True
    await router.route("/ragionamento off", None, None, reply_callback=capture, channel="cli")
    assert engine.show_thinking_override is False
    await router.route("/ragionamento auto", None, None, reply_callback=capture, channel="cli")
    assert engine.show_thinking_override is None
    await router.route("/ragionamento bogus", None, None, reply_callback=capture, channel="cli")
    assert "Uso:" in replies[-1]

    # 2b. /strumenti on / off / toggle / invalid
    assert engine.show_tools is False
    replies.clear()
    await router.route("/strumenti on", None, None, reply_callback=capture, channel="cli")
    assert engine.show_tools is True
    assert "on" in replies[-1]
    await router.route("/strumenti off", None, None, reply_callback=capture, channel="cli")
    assert engine.show_tools is False
    await router.route("/strumenti", None, None, reply_callback=capture, channel="cli")
    assert engine.show_tools is True
    await router.route("/strumenti", None, None, reply_callback=capture, channel="cli")
    assert engine.show_tools is False
    await router.route("/strumenti bogus", None, None, reply_callback=capture, channel="cli")
    assert "Uso:" in replies[-1]

    # 2c. Preferences persist across engine restarts for the same agent
    await router.route("/ragionamento off", None, None, reply_callback=capture, channel="cli")
    await router.route("/strumenti on", None, None, reply_callback=capture, channel="cli")
    pref_file = tmp_path / "sessions" / "BradiBot" / "preferences.json"
    assert pref_file.exists()
    await engine.close()

    reloaded_engine = CecioEngine(config=store, client_id="telegram", agent_name="BradiBot", sessions_dir=tmp_path / "sessions")
    assert reloaded_engine.show_thinking_override is False
    assert reloaded_engine.show_tools is True
    await reloaded_engine.close()

    engine = CecioEngine(config=store, client_id="cli", agent_name="BradiBot", sessions_dir=tmp_path / "sessions")
    router = CommandRouter(engine)

    # 3. /ricarica reloads config & dispatcher tools
    mock_dispatcher = MagicMock(spec=ToolDispatcher)
    mock_dispatcher.reload_tools = AsyncMock()
    mock_dispatcher.tools_registry = {"leggi_file": MagicMock()}
    with pytest.MonkeyPatch.context() as mp:
        reload_spy = MagicMock()
        mp.setattr(engine.config, "reload", reload_spy)
        replies.clear()
        await router.route("/ricarica", mock_dispatcher, None, reply_callback=capture, channel="cli")
        reload_spy.assert_called_once()
        mock_dispatcher.reload_tools.assert_awaited_once()
        assert "1 tool registrati" in replies[0]

    await engine.close()


@pytest.mark.asyncio
async def test_nonblocking_interactive_actions_cli_and_telegram(phase1_workspace):
    """Verify non-blocking InteractiveActions resolve in CLI and Telegram without expiring."""
    tmp_path, store = phase1_workspace
    actions = [
        InteractiveAction(id="snooze_5", label="Posticipa 5m", command="/promemoria action=snooze timer_id=t1 minutes=5", row=0),
        InteractiveAction(id="done_1", label="Fatto", command="/promemoria action=cancel timer_id=t1", row=0),
    ]
    hint = format_cli_actions_hint(actions)
    assert "[1] Posticipa 5m" in hint
    assert "[2] Fatto" in hint

    # CLI numeric shortcut resolution
    mock_eng = MagicMock(spec=CecioEngine)
    mock_eng._last_actions = []
    cli = CLIChannel(engine=mock_eng, print_banner=False)
    cli._pending_actions = actions
    assert cli._resolve_pending_action("1") == "/promemoria action=snooze timer_id=t1 minutes=5"
    assert cli._resolve_pending_action("2") == "/promemoria action=cancel timer_id=t1"
    assert cli._resolve_pending_action("9") == "9"
    assert cli._resolve_pending_action("testo normale") == "testo normale"

    # Telegram markup builder & callback dispatch without timeout expiration
    tg = TelegramChannel(config_store=store)
    markup = tg.build_markup_from_actions(actions)
    assert markup is not None
    buttons = [btn for row in markup.inline_keyboard for btn in row]
    cb_snooze = buttons[0].callback_data
    cb_done = buttons[1].callback_data
    assert cb_snooze.startswith("act_")
    assert cb_done.startswith("act_")
    assert tg._registered_actions[cb_snooze] == "/promemoria action=snooze timer_id=t1 minutes=5"
    assert tg._registered_actions[cb_done] == "/promemoria action=cancel timer_id=t1"

    # Simulate user clicking the non-blocking button anytime
    shared_eng = MagicMock(spec=CecioEngine)
    shared_eng.process_input = AsyncMock()
    tg._event_router.register_engine("BradiBot", shared_eng)
    _, btn_handler = tg._create_handlers("BradiBot", {})

    query_update = MagicMock()
    query_update.callback_query.data = cb_snooze
    query_update.callback_query.answer = AsyncMock()
    query_update.callback_query.message.reply_text = AsyncMock()

    await btn_handler(query_update, MagicMock())
    # Wait one tick for tracked task execution
    await tg._task_tracker.wait_all(timeout=1.0) if hasattr(tg._task_tracker, "wait_all") else None
    import asyncio
    await asyncio.sleep(0.05)

    shared_eng.process_input.assert_awaited_once()
    assert shared_eng.process_input.call_args[0][0] == "/promemoria action=snooze timer_id=t1 minutes=5"


@pytest.mark.asyncio
async def test_riprova_retries_last_message(phase1_workspace):
    """Verify /riprova retries the last user message cleanly across channels."""
    from core.common import InferenceError

    tmp_path, store = phase1_workspace
    engine = CecioEngine(config=store, client_id="tg_BradiBot", agent_name="BradiBot", sessions_dir=tmp_path / "sessions")
    router = engine._router

    for ch in ("cli", "telegram", "web"):
        names = {c.name for c in router.get_system_commands(channel=ch)}
        assert "riprova" in names

    # 1. Empty session has nothing to retry
    empty_replies = []

    async def capture(text, **kwargs):
        empty_replies.append((text, kwargs.get("actions")))

    await engine.process_input("/riprova", None, None, reply_callback=capture, channel="telegram")
    assert any("Nessun messaggio recente da riprovare" in t for t, _ in empty_replies)

    # 2. Failed turn notifies reply_callback with /riprova hint & retry_last action
    call_count = 0

    async def flaky_llm(messages, dispatcher, suppress_output=False, reply_callback=None):
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            raise InferenceError("Model not loaded")
        return ("Risposta ok", None, "")

    engine._llm_client.call_lmstudio = flaky_llm

    gate_sentinel = AsyncMock(return_value=True)
    turn_replies = []

    async def capture_turn(text, **kwargs):
        turn_replies.append((text, kwargs.get("actions")))

    await engine.process_input("Ciao modello!", None, None, reply_callback=capture_turn, gate_callback=gate_sentinel, channel="telegram")
    assert any("Model not loaded" in t and "/riprova" in t for t, _ in turn_replies)
    retry_actions = [a for _, acts in turn_replies if acts for a in acts]
    assert any(a.get("id") == "retry_last" and a.get("command") == "/riprova" for a in retry_actions)
    assert len([m for m in engine.context_window if m.get("role") == "user"]) == 1

    # 3. Retry via /riprova reuses last user message without duplicating it in context_window
    retry_replies = []

    async def capture_retry(text, **kwargs):
        retry_replies.append((text, kwargs.get("actions")))

    orig_exec_process = engine._executor.process_input
    recorded_gate_callbacks = []

    async def spy_exec_process(raw_text, dispatcher, memory_mgr, reply_callback=None, gate_callback=None):
        recorded_gate_callbacks.append(gate_callback)
        return await orig_exec_process(raw_text, dispatcher, memory_mgr, reply_callback=reply_callback, gate_callback=gate_callback)

    engine._executor.process_input = spy_exec_process
    try:
        await engine.process_input("/riprova", None, None, reply_callback=capture_retry, gate_callback=gate_sentinel, channel="telegram")
    finally:
        engine._executor.process_input = orig_exec_process

    assert call_count == 2
    assert recorded_gate_callbacks == [gate_sentinel]
    assert any("Riprovo l'ultimo messaggio" in t and "Ciao modello!" in t for t, _ in retry_replies)
    user_msgs = [m for m in engine.context_window if m.get("role") == "user"]
    assistant_msgs = [m for m in engine.context_window if m.get("role") == "assistant"]
    assert len(user_msgs) == 1
    assert user_msgs[0]["content"] == "Ciao modello!"
    assert len(assistant_msgs) == 1
    assert assistant_msgs[0]["content"] == "Risposta ok"

    # 4. After /nuova_sessione, /riprova finds no recent message
    after_reset_replies = []

    async def capture_reset(text, **kwargs):
        after_reset_replies.append(text)

    await engine.process_input("/nuova_sessione", None, None, reply_callback=capture_reset, channel="telegram")
    after_reset_replies.clear()
    await engine.process_input("/riprova", None, None, reply_callback=capture_reset, channel="telegram")
    assert any("Nessun messaggio recente da riprovare" in t for t in after_reset_replies)

    await engine.close()


@pytest.mark.asyncio
async def test_strumenti_tool_chain_output(phase1_workspace, monkeypatch):
    """Verify /strumenti displays one minimal message per tool when output is not already shown."""
    from core.dispatcher.base_tool import ToolResult

    tmp_path, store = phase1_workspace
    engine = CecioEngine(config=store, client_id="cli", agent_name="BradiBot", sessions_dir=tmp_path / "sessions")

    orig_get_dict = engine.config.get_dict

    def fake_get_dict(path):
        if path == "agents.BradiBot.tools":
            return {"tool_a": {}, "tool_b": {}, "tool_vis": {"show_output_chars": 50}, "tool_fail": {}}
        return orig_get_dict(path)

    monkeypatch.setattr(engine.config, "get_dict", fake_get_dict)

    async def run_tool_a(args, **kwargs):
        return ToolResult(success=True, output="SECRET_DETAIL_A")

    async def run_tool_b(args, **kwargs):
        return ToolResult(success=True, output="SECRET_DETAIL_B")

    async def run_tool_vis(args, **kwargs):
        return ToolResult(success=True, output="VISIBLE_OUT")

    async def run_tool_fail(args, **kwargs):
        return ToolResult(success=False, output="BOOM_ERR")

    tool_map = {
        "tool_a": MagicMock(name="tool_a", default_settings={}, tool_instance=None, parameters=None, func=run_tool_a),
        "tool_b": MagicMock(name="tool_b", default_settings={}, tool_instance=None, parameters=None, func=run_tool_b),
        "tool_vis": MagicMock(name="tool_vis", default_settings={}, tool_instance=None, parameters=None, func=run_tool_vis),
        "tool_fail": MagicMock(name="tool_fail", default_settings={}, tool_instance=None, parameters=None, func=run_tool_fail),
    }
    for k, v in tool_map.items():
        v.name = k

    mock_dispatcher = MagicMock(spec=ToolDispatcher)
    mock_dispatcher.get_tools_schema.return_value = []
    mock_dispatcher.get_tool_config.side_effect = lambda name: tool_map.get(name)

    step = 0

    async def fake_llm(messages, dispatcher, suppress_output=False, reply_callback=None):
        nonlocal step
        step += 1
        if step == 1:
            return ("", [{"id": "c1", "name": "tool_a", "arguments": {"secret_arg": "val1"}}], "")
        if step == 2:
            return ("", [{"id": "c2", "name": "tool_b", "arguments": {"secret_arg": "val2"}}], "")
        return ("Risposta finale.", None, "")

    engine._llm_client.call_lmstudio = fake_llm

    # 1. With show_tools = True and multi-step tools: one minimal message per tool, then final answer
    await engine.process_input("/strumenti on", mock_dispatcher, None, channel="cli")
    assert engine.show_tools is True

    replies_on = []

    async def capture_on(text, **kwargs):
        replies_on.append(text)

    await engine.process_input("Esegui i tool", mock_dispatcher, None, reply_callback=capture_on, channel="cli")
    assert replies_on == ["🔧 `tool_a`", "🔧 `tool_b`", "Risposta finale."]
    assert all("SECRET_DETAIL" not in r and "secret_arg" not in r for r in replies_on)

    # 1b. Tool with visible output or error does NOT emit duplicate minimal message
    step_vis = 0

    async def fake_llm_vis(messages, dispatcher, suppress_output=False, reply_callback=None):
        nonlocal step_vis
        step_vis += 1
        if step_vis == 1:
            return ("", [{"id": "cv", "name": "tool_vis", "arguments": {}}], "")
        if step_vis == 2:
            return ("", [{"id": "cf", "name": "tool_fail", "arguments": {}}], "")
        return ("Fatto.", None, "")

    engine._llm_client.call_lmstudio = fake_llm_vis
    replies_vis = []

    async def capture_vis(text, **kwargs):
        replies_vis.append(text)

    await engine.process_input("Esegui visibile e fail", mock_dispatcher, None, reply_callback=capture_vis, channel="cli")
    assert replies_vis == [
        "🔧 **[Tool: `tool_vis`]**\nVISIBLE_OUT",
        "❌ **[Errore Tool: `tool_fail`]**\nBOOM_ERR",
        "Fatto.",
    ]

    # 2. With show_tools = False: no minimal tool messages shown
    engine._llm_client.call_lmstudio = fake_llm
    await engine.process_input("/strumenti off", mock_dispatcher, None, channel="cli")
    assert engine.show_tools is False

    step = 0
    replies_off = []

    async def capture_off(text, **kwargs):
        replies_off.append(text)

    await engine.process_input("Esegui di nuovo", mock_dispatcher, None, reply_callback=capture_off, channel="cli")
    assert replies_off == ["Risposta finale."]
    assert not any("🔧" in r for r in replies_off)

    # 3. With show_tools = True and NO tool calls: no tool message shown
    await engine.process_input("/strumenti on", mock_dispatcher, None, channel="cli")

    async def fake_llm_no_tools(messages, dispatcher, suppress_output=False, reply_callback=None):
        return ("Risposta diretta.", None, "")

    engine._llm_client.call_lmstudio = fake_llm_no_tools
    replies_no_tools = []

    async def capture_no_tools(text, **kwargs):
        replies_no_tools.append(text)

    await engine.process_input("Solo testo", mock_dispatcher, None, reply_callback=capture_no_tools, channel="cli")
    assert replies_no_tools == ["Risposta diretta."]

    await engine.close()


@pytest.mark.asyncio
async def test_max_token_limit_warning_emitted(phase1_workspace):
    """Verify executor notifies user when finish_reason is 'length' or 'max_tokens', and stays silent for 'stop'."""
    tmp_path, store = phase1_workspace
    engine = CecioEngine(config=store, client_id="cli", agent_name="BradiBot", sessions_dir=tmp_path / "sessions")
    mock_dispatcher = MagicMock(spec=ToolDispatcher)
    mock_dispatcher.get_tools_schema.return_value = []

    # 1. Partial text + finish_reason == "length"
    async def fake_llm_partial_length(messages, dispatcher, suppress_output=False, reply_callback=None):
        engine.last_finish_reason = "length"
        return ("Risposta troncata", None, "")

    engine._llm_client.call_lmstudio = fake_llm_partial_length
    replies = []

    async def capture(text, **kwargs):
        replies.append(text)

    await engine.process_input("Scrivi un poema", mock_dispatcher, None, reply_callback=capture, channel="cli")
    assert len(replies) == 1
    assert "Risposta troncata" in replies[0]
    assert "Limite massimo di token raggiunto" in replies[0]

    # 2. Empty visible response (e.g. cut inside <think>) + finish_reason == "max_tokens"
    async def fake_llm_empty_length(messages, dispatcher, suppress_output=False, reply_callback=None):
        engine.last_finish_reason = "max_tokens"
        return ("", None, "Ragionamento interrotto")

    engine._llm_client.call_lmstudio = fake_llm_empty_length
    engine.show_thinking_override = False
    replies.clear()
    await engine.process_input("Pensa troppo", mock_dispatcher, None, reply_callback=capture, channel="cli")
    assert len(replies) == 1
    assert "Limite massimo di token raggiunto" in replies[0]

    # 3. Normal finish_reason == "stop": no warning
    async def fake_llm_stop(messages, dispatcher, suppress_output=False, reply_callback=None):
        engine.last_finish_reason = "stop"
        return ("Risposta completa.", None, "")

    engine._llm_client.call_lmstudio = fake_llm_stop
    replies.clear()
    await engine.process_input("Ciao", mock_dispatcher, None, reply_callback=capture, channel="cli")
    assert replies == ["Risposta completa."]

    await engine.close()


@pytest.mark.asyncio
async def test_out_of_band_commands_during_active_react_turn(phase1_workspace):
    """Verify safe commands (allow_during_turn=True) execute immediately during an active ReAct turn, while mutating commands stay queued."""
    import asyncio

    tmp_path, store = phase1_workspace
    engine = CecioEngine(config=store, client_id="web", agent_name="BradiBot", sessions_dir=tmp_path / "sessions")
    mock_dispatcher = MagicMock(spec=ToolDispatcher)
    mock_dispatcher.get_tools_schema.return_value = []

    turn_started = asyncio.Event()
    release_turn = asyncio.Event()
    execution_order = []

    async def slow_react_llm(messages, dispatcher, suppress_output=False, reply_callback=None):
        turn_started.set()
        try:
            await asyncio.wait_for(release_turn.wait(), timeout=5.0)
        except asyncio.CancelledError:
            execution_order.append("turn_cancelled")
            raise
        execution_order.append("turn_finished")
        return ("Fatto", None, "")

    engine._llm_client.call_lmstudio = slow_react_llm

    turn_replies = []
    oob_replies = []
    queued_replies = []

    async def cap_turn(text, **kwargs):
        turn_replies.append(text)

    async def cap_oob(text, **kwargs):
        oob_replies.append(text)

    async def cap_queued(text, **kwargs):
        queued_replies.append(text)

    turn_task = asyncio.create_task(
        engine.process_input("Esegui un task lungo", mock_dispatcher, None, reply_callback=cap_turn, channel="web")
    )
    await asyncio.wait_for(turn_started.wait(), timeout=2.0)

    # 1. Safe out-of-band commands must complete immediately while the turn is still blocked
    await asyncio.wait_for(
        engine.process_input("/stato", mock_dispatcher, None, reply_callback=cap_oob, channel="telegram"),
        timeout=1.0,
    )
    await asyncio.wait_for(
        engine.process_input("/aiuto", mock_dispatcher, None, reply_callback=cap_oob, channel="web"),
        timeout=1.0,
    )
    await asyncio.wait_for(
        engine.process_input("/ragionamento off", mock_dispatcher, None, reply_callback=cap_oob, channel="cli"),
        timeout=1.0,
    )
    await asyncio.wait_for(
        engine.process_input("/strumenti on", mock_dispatcher, None, reply_callback=cap_oob, channel="web"),
        timeout=1.0,
    )

    assert len(oob_replies) == 4
    assert "BradiBot" in oob_replies[0]
    assert "COMANDI DI SISTEMA" in oob_replies[1]
    assert engine.show_thinking_override is False
    assert engine.show_tools is True
    assert not turn_task.done()

    # 2. Mutating command (/compatta) must wait behind the active turn lock
    queued_task = asyncio.create_task(
        engine.process_input("/compatta", mock_dispatcher, None, reply_callback=cap_queued, channel="web")
    )
    await asyncio.sleep(0.05)
    assert not queued_task.done()

    # Release the slow turn -> queued /compatta should now complete after it
    release_turn.set()
    await asyncio.wait_for(turn_task, timeout=2.0)
    await asyncio.wait_for(queued_task, timeout=2.0)
    assert execution_order == ["turn_finished"]
    assert len(queued_replies) == 1

    # 3. /ferma routed through process_input (e.g. Web Station) also runs out-of-band and aborts an active turn
    turn_started.clear()
    release_turn.clear()
    execution_order.clear()
    oob_replies.clear()

    turn_task_2 = asyncio.create_task(
        engine.process_input("Altro task lungo", mock_dispatcher, None, reply_callback=cap_turn, channel="web")
    )
    await asyncio.wait_for(turn_started.wait(), timeout=2.0)

    await asyncio.wait_for(
        engine.process_input("/ferma", mock_dispatcher, None, reply_callback=cap_oob, channel="web"),
        timeout=1.0,
    )
    assert "Elaborazione interrotta" in oob_replies[0]
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(turn_task_2, timeout=2.0)
    assert "turn_cancelled" in execution_order

    await engine.close()
