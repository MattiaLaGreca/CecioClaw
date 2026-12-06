"""Tests for Step 5 (SandboxAgentRunner via EngineExecutor) & Step 6 (EventRouter channel unification)."""

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from core.channels.cli.cli_channel import CLIChannel
from core.channels.event_router import EventRouter
from core.channels.telegram.telegram_channel import TelegramChannel
from core.config import ConfigStore
from core.dispatcher.base_tool import ToolResult
from core.dispatcher.dispatcher import ToolDispatcher
from core.engine import CecioEngine
from core.engine.concurrency import AgentConcurrencyQueue
from core.providers.base import ProviderResponse
from core.sandbox.manager import SandboxInstance, SandboxMeta
from core.sandbox.runner import SandboxAgentRunner
from core.security.context import ToolExecutionContext


def _make_sandbox(tmp_path: Path, sandbox_id: str = "sb_unified_test", tools=None, tools_config=None) -> SandboxInstance:
    root_dir = tmp_path / sandbox_id
    ws_dir = root_dir / "workspace"
    sess_dir = root_dir / "sessions"
    ws_dir.mkdir(parents=True, exist_ok=True)
    sess_dir.mkdir(parents=True, exist_ok=True)
    bb = root_dir / "blackboard.md"
    bb.write_text("# Sandbox Blackboard\n", encoding="utf-8")
    meta_path = root_dir / "meta.json"
    meta = SandboxMeta(
        sandbox_id=sandbox_id,
        cloned_from="BradiBot",
        created_at="2026-12-03T00:00:00Z",
        system_prompt="Sei in sandbox.",
        parameters={"temperature": 0.2},
        tools=list(tools or []),
        agent_profile={
            "name": f"BradiBot_{sandbox_id}",
            "cloned_from": "BradiBot",
            "model_key": "LMStudio/default",
            "tools": list(tools or []),
            "tools_config": dict(tools_config or {}),
        },
    )
    return SandboxInstance(
        sandbox_id=sandbox_id,
        root_dir=root_dir,
        workspace_dir=ws_dir,
        sessions_dir=sess_dir,
        blackboard_path=bb,
        meta_path=meta_path,
        meta=meta,
    )


@pytest.mark.asyncio
async def test_sandbox_runner_uses_executor_normalization_whitelist_and_no_output(tmp_path):
    """SandboxAgentRunner runs on EngineExecutor: repairs JSON args, enforces whitelist, and strips <no_output>."""
    sb = _make_sandbox(tmp_path, tools=["sandbox_echo"])
    dispatcher = ToolDispatcher(config=None)
    seen_contexts = []
    seen_args = []

    async def echo_tool(args: dict, execution_context=None, agent_name=None):
        seen_contexts.append(execution_context)
        seen_args.append(dict(args))
        return ToolResult(success=True, output=f"echo:{args.get('path')}")

    await dispatcher.register_tool(
        name="sandbox_echo",
        func=echo_tool,
        description="Echo path",
        parameters={"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
    )

    async def secret_tool(args: dict, execution_context=None):
        raise AssertionError("Disallowed tool must never execute in sandbox")

    await dispatcher.register_tool(
        name="secret_prod_tool",
        func=secret_tool,
        description="Not allowed in sandbox",
        parameters={"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]},
    )

    router = MagicMock()
    turn = 0

    async def fake_complete(**kwargs):
        nonlocal turn
        turn += 1
        if turn == 1:
            return ProviderResponse(
                content="",
                thinking="Controllo i file",
                tool_calls=[
                    {
                        "id": "tc_1",
                        "name": "sandbox_echo",
                        # Malformed JSON repaired via normalize_tool_arguments
                        "arguments": "{'path': 'notes.md',}",
                    },
                    {
                        "id": "tc_2",
                        "name": "secret_prod_tool",
                        "arguments": '{"query": "leak"}',
                    },
                ],
            )
        return ProviderResponse(
            content="Fatto <no_output>",
            thinking="Pulito",
            tool_calls=[],
        )

    router.route_and_complete = AsyncMock(side_effect=fake_complete)

    runner = SandboxAgentRunner(sandbox=sb, dispatcher=dispatcher, provider_router=router)
    result = await runner.run(prompt="Esegui test sandbox", benchmark_name="bench_unified")

    assert seen_args == [{"path": "notes.md"}]
    assert len(seen_contexts) == 1
    assert isinstance(seen_contexts[0], ToolExecutionContext)
    assert seen_contexts[0].is_sandbox is True
    assert seen_contexts[0].sandbox_id == "sb_unified_test"
    assert seen_contexts[0].workspace_dir == sb.workspace_dir.resolve()

    assert result["iterations"] == 2
    assert result["final_response"] == "Fatto"
    assert result["success"] is False
    assert result["status"] == "failed"
    assert len(result["tool_calls"]) == 2
    assert result["tool_calls"][0]["success"] is True
    assert result["tool_calls"][0]["output"] == "echo:notes.md"
    assert result["tool_calls"][1]["success"] is False
    assert "not allowed" in result["tool_calls"][1]["output"].lower()


@pytest.mark.asyncio
async def test_sandbox_runner_enforces_gate_and_surfaces_tool_error(tmp_path):
    """EngineExecutor gates work in sandbox and ToolResult.error populates empty output."""
    sb = _make_sandbox(
        tmp_path,
        sandbox_id="sb_gate_test",
        tools=["gated_tool"],
        tools_config={"gated_tool": {"gate_before_use": True}},
    )
    dispatcher = ToolDispatcher(config=None)
    executed = 0

    async def gated_func(args: dict, execution_context=None):
        nonlocal executed
        executed += 1
        return ToolResult(success=False, output="", error="boom inside sandbox")

    await dispatcher.register_tool(
        name="gated_tool",
        func=gated_func,
        description="Gated test tool",
        parameters={"type": "object", "properties": {"x": {"type": "string"}}, "required": ["x"]},
    )

    async def make_router():
        router = MagicMock()
        step = 0

        async def fake_complete(**kwargs):
            nonlocal step
            step += 1
            if step == 1:
                return ProviderResponse(
                    content="",
                    tool_calls=[{"id": "g1", "name": "gated_tool", "arguments": {"x": "1"}}],
                )
            return ProviderResponse(content="Fine turno", tool_calls=[])

        router.route_and_complete = AsyncMock(side_effect=fake_complete)
        return router

    # 1. Without gate_callback -> default deny (never falls back to blocking CLI input)
    runner_denied = SandboxAgentRunner(
        sandbox=sb,
        dispatcher=dispatcher,
        provider_router=await make_router(),
    )
    res_denied = await runner_denied.run(prompt="Prova gate negato", benchmark_name="bench_denied")
    assert executed == 0
    assert res_denied["success"] is False
    assert "denied" in res_denied["tool_calls"][0]["output"].lower()

    # 2. With gate_callback approving -> executes and propagates ToolResult(output="", error=...)
    gate_cb = AsyncMock(return_value=True)
    runner_approved = SandboxAgentRunner(
        sandbox=sb,
        dispatcher=dispatcher,
        provider_router=await make_router(),
        gate_callback=gate_cb,
    )
    res_approved = await runner_approved.run(prompt="Prova gate approvato", benchmark_name="bench_approved")
    gate_cb.assert_awaited_once_with("gated_tool", {"x": "1"})
    assert executed == 1
    assert res_approved["success"] is False
    assert "boom inside sandbox" in res_approved["tool_calls"][0]["output"]


@pytest.mark.asyncio
async def test_sandbox_runner_not_blocked_by_production_agent_queue(tmp_path):
    """Sandbox execution runs concurrently even while the source production agent holds its queue lock."""
    AgentConcurrencyQueue.reset()
    sb = _make_sandbox(tmp_path, sandbox_id="sb_parallel_test")
    dispatcher = ToolDispatcher(config=None)
    router = MagicMock()
    router.route_and_complete = AsyncMock(
        return_value=ProviderResponse(content="Sandbox libera", tool_calls=[])
    )

    runner = SandboxAgentRunner(sandbox=sb, dispatcher=dispatcher, provider_router=router)

    # Hold BradiBot's production AgentConcurrencyQueue lock on the outside
    try:
        async with AgentConcurrencyQueue.acquire("BradiBot"):
            res = await asyncio.wait_for(
                runner.run(prompt="Ciao sandbox", benchmark_name="bench_parallel"),
                timeout=1.0,
            )
    finally:
        AgentConcurrencyQueue.reset()

    assert res["status"] == "completed"
    assert res["final_response"] == "Sandbox libera"


@pytest.mark.asyncio
async def test_channels_route_exclusively_through_event_router(tmp_path):
    """TelegramChannel and CLIChannel always dispatch via EventRouter without legacy fallback maps."""
    mock_store = MagicMock(spec=ConfigStore)
    mock_store.get_dict.side_effect = lambda key: (
        {"telegram_allowed_users": ["12345"], "telegram_allowed_chats": ["99999"]}
        if key == "agents.BradiBot"
        else {}
    )
    mock_store.get_default.side_effect = lambda key, default=None: (
        "BradiBot" if key == "global.default_agent" else default
    )

    # 1. TelegramChannel has no legacy _shared_engines_by_agent fallback and dispatches via EventRouter
    tg = TelegramChannel(config_store=mock_store)
    assert not hasattr(tg, "_shared_engines_by_agent")
    assert isinstance(tg._event_router, EventRouter)

    shared_engine = MagicMock(spec=CecioEngine)
    shared_engine.current_agent = "BradiBot"
    shared_engine.process_input = AsyncMock()
    shared_engine.close = AsyncMock()
    tg._event_router.register_engine("BradiBot", shared_engine)

    msg_handler, _ = tg._create_handlers("BradiBot", {})
    update = MagicMock()
    update.effective_message.text = "Ciao via EventRouter"
    update.effective_message.chat.id = 99999
    update.effective_message.chat.type = "private"
    update.effective_message.reply_text = AsyncMock()
    update.effective_user.id = 12345
    update.effective_user.username = "tester"
    context = MagicMock()
    context.bot.username = "bradi_bot"

    await msg_handler(update, context)
    shared_engine.process_input.assert_awaited_once()
    assert shared_engine.process_input.call_args[0][0] == "Ciao via EventRouter"
    assert shared_engine.process_input.call_args.kwargs.get("channel") == "telegram"

    await tg.stop()

    # 2. CLIChannel initializes an EventRouter and dispatches through it
    cli_engine = MagicMock(spec=CecioEngine)
    cli_engine.current_agent = "BradiBot"
    cli_engine.startup_tasks = AsyncMock()
    cli_engine.process_input = AsyncMock()
    cli_engine.close = AsyncMock()

    inputs = iter(["Messaggio CLI", "/disconnetti"])
    cli = CLIChannel(
        config_store=mock_store,
        engine=cli_engine,
        input_func=lambda _: next(inputs),
        print_banner=False,
    )
    assert isinstance(cli._event_router, EventRouter)
    await cli.start()
    cli_engine.process_input.assert_awaited_once()
    assert cli_engine.process_input.call_args[0][0] == "Messaggio CLI"
    assert cli_engine.process_input.call_args.kwargs.get("channel") == "cli"
    await cli.stop()
    cli_engine.close.assert_awaited_once()


@pytest.mark.asyncio
async def test_openai_compatible_provider_model_resolution_and_thinking():
    """Verify OpenAICompatibleProvider resolves config model keys, keeps endpoint clean, and extracts thinking."""
    from core.providers.openai import OpenAICompatibleProvider

    prov = OpenAICompatibleProvider(
        base_url="http://127.0.0.1:1234/v1/chat/completions",
        models={"Qwen3.6-35b-general": {"id": "qwen3.6-35b-a3b"}},
        api_key=None,
    )
    assert prov.endpoint_url == "http://127.0.0.1:1234/v1/chat/completions"
    assert prov._resolve_model_id("LMStudio/Qwen3.6-35b-general") == "qwen3.6-35b-a3b"
    assert prov._resolve_model_id("qwen3.6-35b-a3b") == "qwen3.6-35b-a3b"

    captured = {}

    async def fake_post(url, payload, headers):
        captured["url"] = url
        captured["payload"] = payload
        captured["headers"] = headers
        return {
            "choices": [{
                "message": {
                    "content": "<think>analisi</think>\nRisposta ok",
                    "tool_calls": [],
                }
            }],
            "usage": {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8},
        }

    prov._post_http = fake_post
    resp = await prov.complete(
        messages=[{"role": "user", "content": "ciao"}],
        model_key="LMStudio/Qwen3.6-35b-general",
    )
    assert captured["url"] == "http://127.0.0.1:1234/v1/chat/completions"
    assert captured["payload"]["model"] == "qwen3.6-35b-a3b"
    assert "Authorization" not in captured["headers"]
    assert resp.content == "Risposta ok"
    assert resp.thinking == "analisi"


def test_web_app_syncs_config_providers_and_resolves_sandbox_model(tmp_path, monkeypatch):
    """Verify Web Station registers config.yaml providers and resolves bare/UI models away from missing llama-server."""
    from core.channels.web import app as web_app

    fake_store = MagicMock()
    fake_store.get_dict.side_effect = lambda key: (
        {
            "LMStudio": {
                "type": "openai_compatible",
                "base_url": "http://127.0.0.1:1234/v1/chat/completions",
                "models": {"Qwen3.6-35b-general": {"id": "qwen3.6-35b-a3b"}},
            }
        }
        if key == "providers"
        else {}
    )
    fake_store.get_default.side_effect = lambda key, default=None: (
        "LMStudio/Qwen3.6-35b-general" if key == "global.default_model" else default
    )

    monkeypatch.setattr(web_app, "get_store", lambda: fake_store)

    web_app._sync_config_providers_to_router()
    assert web_app.provider_router.get_provider("LMStudio/Qwen3.6-35b-general") is not None

    sb = _make_sandbox(tmp_path, sandbox_id="sb_web_resolve")
    sb.meta.agent_profile["model_key"] = "LMStudio/Qwen3.6-35b-general"

    assert web_app._resolve_sandbox_model_key("qwen3.6-35b-a3b", sb) == "LMStudio/Qwen3.6-35b-general"
    assert web_app._resolve_sandbox_model_key("spark-x2.6-4b", sb) == "LMStudio/Qwen3.6-35b-general"
    assert web_app._resolve_sandbox_model_key("detecting...", sb) == "LMStudio/Qwen3.6-35b-general"
