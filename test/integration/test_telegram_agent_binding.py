import pytest
import asyncio
from unittest.mock import MagicMock

from core.config import ConfigStore
from core.engine import CecioEngine
from core.engine.commands import CommandRouter

def test_telegram_engine_agent_binding_on_refresh():
    """Verify that a Telegram engine bound to RiccBot stays on RiccBot during refresh_config."""
    # Mock config data
    raw_config = {
        "global": {"default_agent": "Bradibot", "log_level": "INFO"},
        "agents": {
            "RiccBot": {"model": "mock/model"},
            "Bradibot": {"model": "mock/model"}
        },
        "providers": {
            "mock": {"models": {"model": {"id": "mock-model", "max_context_tokens": 4096}}}
        }
    }
    
    mock_store = MagicMock(spec=ConfigStore)
    mock_store.get.side_effect = lambda key, default=None: (
        raw_config["global"]["default_agent"] if key == "global.default_agent" else default
    )
    mock_store.get_default.side_effect = lambda key, default=None: (
        raw_config["global"]["default_agent"] if key == "global.default_agent" else default
    )
    mock_store.get_dict.side_effect = lambda key: (
        raw_config["agents"] if key == "agents" else
        raw_config["agents"].get(key.split(".")[1]) if key.startswith("agents.") else
        raw_config["providers"].get(key.split(".")[1]) if key.startswith("providers.") else None
    )

    # Initialize Telegram engine for RiccBot
    tg_engine = CecioEngine(config=mock_store, client_id="tg_12345", agent_name="RiccBot")
    assert tg_engine.current_agent == "RiccBot"
    assert tg_engine.fixed_agent == "RiccBot"

    # Now refresh_config when global.default_agent is Bradibot
    changed = tg_engine.refresh_config()
    
    # It must NOT change to Bradibot, it MUST stay RiccBot
    assert changed is False
    assert tg_engine.current_agent == "RiccBot"

@pytest.mark.asyncio
async def test_cmd_agent_blocked_on_telegram():
    """Verify /agente command is not exposed or executable in core CommandRouter (e.g. on Telegram)."""
    mock_store = MagicMock(spec=ConfigStore)
    mock_store.get_default.return_value = "RiccBot"
    mock_store.get_dict.side_effect = lambda key: (
        {"RiccBot": {"model": "mock/model"}} if key == "agents" else
        {"model": "mock/model"} if key.startswith("agents.") else {}
    )

    tg_engine = CecioEngine(config=mock_store, client_id="tg_12345", agent_name="RiccBot")
    router = CommandRouter(tg_engine)

    received_output = []
    async def reply_cb(text, **kwargs):
        received_output.append(text)

    await router.route("/agente Bradibot", None, None, reply_callback=reply_cb)
    
    assert len(received_output) == 1
    assert "Comando o Tool non riconosciuto" in received_output[0]
    assert tg_engine.current_agent == "RiccBot"
