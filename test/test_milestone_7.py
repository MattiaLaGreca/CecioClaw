"""Unit and integration tests for Milestone 7: Inference Slot Pinning, Fast Cloud Oracle & Privilege Escalation."""

import pytest
import asyncio
from unittest.mock import AsyncMock, MagicMock, patch
from pathlib import Path
import httpx

from core.common import Paths
from core.dispatcher.base_tool import ToolResult
from core.engine.llm_client import LLMClient
from core.engine.executor import EngineExecutor
from core.security.security_guard import SecurityEscalationRequired, SecurityGuard
from tools.chiedi_oracolo.tool import ChiediOracoloTool, ORACLE_SYSTEM_PROMPT
from core.system_tools.write_file.tool import WriteFileTool


# ─────────────────────────────────────────────────────────────────────────────
# 1. Tests for M7.1 — Config-Driven Slot Pinning
# ─────────────────────────────────────────────────────────────────────────────

def test_slot_lock_registry():
    """Verify that get_slot_lock returns dedicated, persistent locks per slot_id."""
    LLMClient.reset_inference_state()
    lock_0 = LLMClient.get_slot_lock(0)
    lock_0_again = LLMClient.get_slot_lock(0)
    lock_1 = LLMClient.get_slot_lock(1)

    assert lock_0 is lock_0_again
    assert lock_0 is not lock_1
    assert isinstance(lock_0, asyncio.Lock)


@pytest.mark.asyncio
async def test_slot_lock_serialization():
    """Verify that inference_lock on the same slot serializes concurrent calls."""
    LLMClient.reset_inference_state()
    mock_engine = MagicMock()
    mock_engine.current_agent = "BradiBot"
    client = LLMClient(mock_engine)

    call_order = []

    async def worker(worker_id: int, delay: float):
        async with client.inference_lock("http://127.0.0.1:1234", slot_id=0):
            call_order.append(f"start_{worker_id}")
            await asyncio.sleep(delay)
            call_order.append(f"end_{worker_id}")

    # Launch two workers concurrently on slot 0
    t1 = asyncio.create_task(worker(1, 0.05))
    await asyncio.sleep(0.01)
    t2 = asyncio.create_task(worker(2, 0.02))

    await asyncio.gather(t1, t2)

    # Worker 1 must start and finish before Worker 2 starts
    assert call_order == ["start_1", "end_1", "start_2", "end_2"]


def test_build_payload_injects_slot_id_for_local_endpoint():
    """Verify that _build_payload_and_headers injects id_slot and slot_id for local models."""
    mock_engine = MagicMock()
    mock_engine.current_agent = "BradiBot"
    mock_engine.agent_config = {}
    client = LLMClient(mock_engine)

    with patch.object(client, "get_agent_slot_id", return_value=0):
        p_cfg = {"base_url": "http://127.0.0.1:1234/v1"}
        m_cfg = {"id": "test-model"}
        url, payload, headers, _, _ = client._build_payload_and_headers(
            messages=[{"role": "user", "content": "ciao"}],
            dispatcher=None,
            p_cfg=p_cfg,
            m_cfg=m_cfg,
            m_key="test-model"
        )
        assert payload.get("id_slot") == 0
        assert payload.get("slot_id") == 0


def test_build_payload_skips_slot_id_for_remote_endpoint():
    """Verify that remote endpoints (e.g. Google Cloud) do not receive id_slot."""
    mock_engine = MagicMock()
    mock_engine.current_agent = "BradiBot"
    client = LLMClient(mock_engine)

    with patch.object(client, "get_agent_slot_id", return_value=0):
        p_cfg = {"base_url": "https://generativelanguage.googleapis.com/v1beta/openai"}
        m_cfg = {"id": "gemini-flash"}
        url, payload, headers, _, _ = client._build_payload_and_headers(
            messages=[{"role": "user", "content": "ciao"}],
            dispatcher=None,
            p_cfg=p_cfg,
            m_cfg=m_cfg,
            m_key="gemini-flash"
        )
        assert "id_slot" not in payload
        assert "slot_id" not in payload


# ─────────────────────────────────────────────────────────────────────────────
# 2. Tests for M7.2 — Fast Cloud Oracle (chiedi_oracolo)
# ─────────────────────────────────────────────────────────────────────────────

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


# ─────────────────────────────────────────────────────────────────────────────
# 3. Tests for M7.3 — Privilege Escalation & Pre-Edit Auto-Backup
# ─────────────────────────────────────────────────────────────────────────────

def test_security_escalation_required_properties():
    """Verify SecurityEscalationRequired exception fields."""
    exc = SecurityEscalationRequired(path="main_workspace/secret.txt", operation="write", reason="Outside sandbox")
    assert exc.operation == "write"
    assert "secret.txt" in str(exc.path)
    assert exc.reason == "Outside sandbox"


@pytest.mark.asyncio
async def test_write_file_raises_escalation_when_outside_sandbox(tmp_path):
    """Verify that write_file raises SecurityEscalationRequired when target is outside agent sandbox."""
    tool = WriteFileTool()

    # BradiBot sandbox does not include RiccBot directory
    target = Paths.root / "agents" / "RiccBot" / "external_note.md"

    with pytest.raises(SecurityEscalationRequired) as exc_info:
        await tool.execute({"path": str(target), "content": "test", "require_escalation": True}, agent_name="BradiBot")

    assert exc_info.value.operation == "write"
    assert exc_info.value.path == target.resolve()


@pytest.mark.asyncio
async def test_write_file_allows_when_escalation_granted(tmp_path):
    """Verify that write_file succeeds when allow_escalation=True is provided."""
    tool = WriteFileTool()
    test_file = tmp_path / "escalated_test.md"

    # With allow_escalation=True, it succeeds (as long as it's safe and within project)
    with patch("core.security.security_guard.SecurityGuard.check_safety", return_value=(True, test_file, None)):
        res = await tool.execute(
            {"path": str(test_file), "content": "contenuto approvato", "allow_escalation": True},
            agent_name="BradiBot"
        )
        assert isinstance(res, ToolResult)
        assert res.success is True
        assert test_file.read_text(encoding="utf-8") == "contenuto approvato"


@pytest.mark.asyncio
async def test_executor_handles_escalation_with_pre_edit_backup(tmp_path):
    """Verify that EngineExecutor intercepts SecurityEscalationRequired, makes backup and succeeds if approved."""
    mock_engine = MagicMock()
    mock_engine.current_agent = "BradiBot"
    mock_engine.context_window = []
    mock_engine.context_max_tokens = 4000
    mock_engine.session_id = "test_sess"
    mock_engine.agent_config = {"max_iterations": 2, "streaming": False}
    mock_engine.model_config = {}
    mock_engine.config.get_default.return_value = 25
    mock_engine.config.get_dict.return_value = {"write_file": {}}
    mock_engine._append_session = AsyncMock()
    mock_engine._check_context_saturation = AsyncMock()
    mock_engine._print = MagicMock()
    mock_engine._print_markdown = MagicMock()

    mock_builder = MagicMock()
    mock_builder.build_system_prompt = AsyncMock(return_value="Prompt")
    mock_engine._context_builder = mock_builder

    executor = EngineExecutor(mock_engine)

    # File to edit
    test_file = tmp_path / "target_doc.txt"
    test_file.write_text("versione precedente", encoding="utf-8")

    # Gate callback approving the escalation
    gate_cb = AsyncMock(return_value=True)

    # Tool func that raises SecurityEscalationRequired unless allow_escalation is set
    async def mock_tool_func(args, agent_name="default"):
        if not args.get("allow_escalation"):
            raise SecurityEscalationRequired(path=test_file, operation="write", reason="Sandbox override")
        test_file.write_text(args.get("content", ""), encoding="utf-8")
        return ToolResult(success=True, output="Scrittura autorizzata completata")

    tool_reg = MagicMock()
    tool_reg.canonical_name = "write_file"
    tool_reg.name = "write_file"
    tool_reg.default_settings = {}
    tool_reg.func = mock_tool_func

    dispatcher = MagicMock()
    dispatcher.get_tool_config.return_value = tool_reg

    tool_calls = [{
        "id": "call_123",
        "name": "write_file",
        "arguments": {"path": str(test_file), "content": "versione nuova"}
    }]

    mock_llm = MagicMock()
    mock_llm.call_lmstudio = AsyncMock(side_effect=[
        ("Eseguo operazione", tool_calls),
        ("Fatto", [])
    ])
    mock_engine._llm_client = mock_llm

    with patch("core.common.Paths.root", tmp_path):
        await executor.process_input(
            "modifica il file",
            dispatcher=dispatcher,
            memory_mgr=MagicMock(),
            gate_callback=gate_cb
        )

    # Verify gate was asked
    gate_cb.assert_called_once()
    assert gate_cb.call_args[0][0] == "escalation:write_file"

    # Verify file was updated to new version
    assert test_file.read_text(encoding="utf-8") == "versione nuova"

    # Verify backup was created in .backups/pre_edit
    backup_dir = tmp_path / ".backups" / "pre_edit"
    assert backup_dir.exists()
    backup_files = list(backup_dir.glob("*_target_doc.txt"))
    assert len(backup_files) == 1
    assert backup_files[0].read_text(encoding="utf-8") == "versione precedente"


@pytest.mark.asyncio
async def test_executor_handles_escalation_denied(tmp_path):
    """Verify that EngineExecutor records failure when user denies escalation."""
    mock_engine = MagicMock()
    mock_engine.current_agent = "BradiBot"
    mock_engine.context_window = []
    mock_engine.context_max_tokens = 4000
    mock_engine.session_id = "test_sess"
    mock_engine.agent_config = {"max_iterations": 2, "streaming": False}
    mock_engine.model_config = {}
    mock_engine.config.get_default.return_value = 25
    mock_engine.config.get_dict.return_value = {"write_file": {}}
    mock_engine._append_session = AsyncMock()
    mock_engine._check_context_saturation = AsyncMock()
    mock_engine._print = MagicMock()
    mock_engine._print_markdown = MagicMock()

    mock_builder = MagicMock()
    mock_builder.build_system_prompt = AsyncMock(return_value="Prompt")
    mock_engine._context_builder = mock_builder

    executor = EngineExecutor(mock_engine)
    test_file = tmp_path / "sensitive.txt"

    gate_cb = AsyncMock(return_value=False)

    async def mock_tool_func(args, agent_name="default"):
        raise SecurityEscalationRequired(path=test_file, operation="write", reason="Sandbox override")

    tool_reg = MagicMock()
    tool_reg.canonical_name = "write_file"
    tool_reg.name = "write_file"
    tool_reg.default_settings = {}
    tool_reg.func = mock_tool_func

    dispatcher = MagicMock()
    dispatcher.get_tool_config.return_value = tool_reg

    tool_calls = [{
        "id": "call_456",
        "name": "write_file",
        "arguments": {"path": str(test_file), "content": "dati non autorizzati"}
    }]

    mock_llm = MagicMock()
    mock_llm.call_lmstudio = AsyncMock(side_effect=[
        ("Eseguo operazione", tool_calls),
        ("Bloccato", [])
    ])
    mock_engine._llm_client = mock_llm

    await executor.process_input(
        "prova operazione vietata",
        dispatcher=dispatcher,
        memory_mgr=MagicMock(),
        gate_callback=gate_cb
    )

    # Check that tool call in context recorded denial
    tool_msgs = [m for m in mock_engine.context_window if m.get("role") == "tool"]
    assert len(tool_msgs) >= 1
    assert "bloccata" in tool_msgs[0]["content"]
    assert "negata" in tool_msgs[0]["content"]
