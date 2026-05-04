import pytest
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

@pytest.fixture()
def mock_engine():
    """Engine mock per i test degli strumenti."""
    engine = MagicMock()
    engine.config = MagicMock()
    return engine

@pytest.fixture()
def tmp_agents_dir(tmp_path):
    """Cartella agents temporanea per i test."""
    agents_dir = tmp_path / "agents"
    agents_dir.mkdir()
    return agents_dir

@pytest.fixture()
def valid_config(tmp_path):
    """Crea un file config.yaml valido con schema completo."""
    config_file = tmp_path / "config.yaml"
    config_file.write_text("""
global:
  default_agent: BradiBot
  default_model: lm_studio/lm_studio_default

providers:
  lm_studio:
    type: openai_compatible
    base_url: http://127.0.0.1:1234/v1/chat/completions
    api_key: ""
    models:
      lm_studio_default:
        id: qwen2.5-7b
        temperature: 0.7
        max_tokens: 4096
        max_context_tokens: 100000
        top_p: 1.0
        top_k: 0
        min_p: 0.0
        presence_penalty: 0.0
        repetition_penalty: 1.0
        enable_thinking: false

agents:
  BradiBot:
    model: lm_studio/lm_studio_default
    context_dir: agents/BradiBot/context
    working_dir: agents/BradiBot/workspace
    shared_dirs: []
    load_shared_context: true
    telegram_token: ""
    streaming: true
    new_session_on_startup: false
    tools:
      - name: web_search
""")
    return config_file