"""Unit tests for Cloud Oracle Tool (chiedi_oracolo).

Consolidated domain test module covering:
- tools.chiedi_oracolo.tool.ChiediOracoloTool (argument validation, HTTP mock execution,
  system prompt injection, timeout and structured ToolResult handling).
"""

from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest

from core.dispatcher.base_tool import ToolResult
from tools.chiedi_oracolo.tool import ORACLE_SYSTEM_PROMPT, ChiediOracoloTool


@pytest.mark.asyncio
async def test_chiedi_oracolo_missing_domanda():
    """Verify that calling chiedi_oracolo without 'domanda' returns a failure ToolResult."""
    tool = ChiediOracoloTool()
    res = await tool.execute({})
    assert isinstance(res, ToolResult)
    assert res.success is False
    assert res.error == "MissingArgument"


@pytest.mark.asyncio
async def test_chiedi_oracolo_success_mock():
    """Verify successful cloud oracle execution with mocked HTTP response."""
    tool = ChiediOracoloTool(timeout_seconds=5.0)

    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "choices": [{"message": {"content": "2 + 2 = 4"}}],
        "usage": {"total_tokens": 15}
    }

    mock_client = AsyncMock()
    mock_client.__aenter__.return_value = mock_client
    mock_client.post.return_value = mock_resp

    with patch("httpx.AsyncClient", return_value=mock_client):
        with patch.object(tool, "_get_cloud_provider_config", return_value={
            "name": "Google",
            "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
            "api_key": "fake_key",
            "models": {"Gemini": {"id": "gemini-3.1-flash-lite-preview"}}
        }):
            res = await tool.execute({"domanda": "Quanto fa 2 + 2?", "formato": "json"})
            assert isinstance(res, ToolResult)
            assert res.success is True
            assert res.output == "2 + 2 = 4"

            # Check sent payload
            mock_client.post.assert_called_once()
            call_kwargs = mock_client.post.call_args[1]
            payload = call_kwargs["json"]
            assert payload["messages"][0]["content"] == ORACLE_SYSTEM_PROMPT
            assert "FORMATO RICHIESTO" in payload["messages"][1]["content"]


@pytest.mark.asyncio
async def test_chiedi_oracolo_timeout():
    """Verify that a timeout returns a structured ToolResult with OracleTimeout."""
    tool = ChiediOracoloTool(timeout_seconds=0.1)

    mock_client = AsyncMock()
    mock_client.__aenter__.return_value = mock_client
    mock_client.post.side_effect = httpx.TimeoutException("Timed out")

    with patch("httpx.AsyncClient", return_value=mock_client):
        with patch.object(tool, "_get_cloud_provider_config", return_value={
            "name": "Google",
            "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
            "api_key": "fake_key"
        }):
            res = await tool.execute({"domanda": "Calcolo pesante"})
            assert isinstance(res, ToolResult)
            assert res.success is False
            assert res.error == "OracleTimeout"
            assert "tempo limite" in res.output
