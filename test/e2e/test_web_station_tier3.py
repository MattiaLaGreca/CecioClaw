"""
CecioClaw E2E Test Suite - Tier 3: Cross-Feature Interactions & Pipelines
Validates end-to-end integration across subsystems:
1. REST API Sandbox Lifecycle & Execution Context Boundary
2. Supervisor Master Switch & API Telemetry Coordination
3. ChannelManager Multi-Channel Lifecycle, Reload & Broadcast
4. Binary Discovery, Dynamic Swap & CLI Command Generation
5. Sandbox Metadata Persistence & SecurityService Authorization
6. Concurrent Air-Gapped Sandboxes Mutual Isolation
7. M2 Contract Tests (Explicit Skips)
"""

import asyncio
import os
import uuid
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient

from core.channels.base_channel import BaseChannel
from core.channels.channel_manager import ChannelManager
from core.channels.web_channel import WebChannel
from core.common.path_resolver import Paths, SecurityGuard, SecurityAccessDeniedError
from core.engine.supervisor import InferenceEngineSupervisor, EngineState
from core.inference_monitor.app import app, engine_supervisor
from core.sandbox.manager import SandboxManager
from core.security.context import ToolExecutionContext
from core.security.security_service import SecurityService
from tools.finanza.tool import FinanzaTool

ROOT = Path(__file__).resolve().parent.parent.parent


def test_interaction_api_sandbox_lifecycle_and_execution_context():
    """Verify REST API sandbox lifecycle integrates with SandboxManager and enforces SecurityGuard boundary."""
    client = TestClient(app)
    sb_id = f"sb_t3_api_life_{uuid.uuid4().hex[:6]}"

    # 1. Create sandbox via REST API
    create_payload = {
        "sandbox_id": sb_id,
        "source_agent": "RiccBot",
        "custom_system_prompt": "Prompt interattivo API test.",
        "custom_parameters": {"temperature": 0.5},
        "custom_tools": ["finanza"],
    }
    create_resp = client.post("/api/sandboxes/create", json=create_payload)
    assert create_resp.status_code == 200
    created_data = create_resp.json()
    assert created_data["status"] == "ok"
    assert created_data["sandbox"]["sandbox_id"] == sb_id

    try:
        # 2. Verify sandbox inspectable via GET /api/sandboxes/{id}
        get_resp = client.get(f"/api/sandboxes/{sb_id}")
        assert get_resp.status_code == 200
        assert get_resp.json()["sandbox"]["system_prompt"] == "Prompt interattivo API test."

        # 3. Retrieve live instance from SandboxManager
        mgr = SandboxManager()
        sb_inst = mgr.get_sandbox(sb_id)
        assert sb_inst is not None

        # 4. Verify execution context enforcement with SecurityGuard
        ctx = sb_inst.get_execution_context()
        assert ctx.is_sandbox is True
        safe_path = SecurityGuard.assert_sandbox_safe("data/transactions.csv", ctx)
        assert safe_path == (sb_inst.workspace_dir / "data" / "transactions.csv").resolve()

        with pytest.raises(SecurityAccessDeniedError):
            SecurityGuard.assert_sandbox_safe("../../main_workspace/secret.txt", ctx)

        # 5. Delete sandbox via REST API
        del_resp = client.delete(f"/api/sandboxes/{sb_id}")
        assert del_resp.status_code == 200
        assert del_resp.json()["status"] == "ok"

        # 6. Verify complete deletion on disk and API 404
        assert mgr.get_sandbox(sb_id) is None
        assert not (mgr.sandboxes_dir / sb_id).exists()
        assert client.get(f"/api/sandboxes/{sb_id}").status_code == 404
    finally:
        SandboxManager().delete_sandbox(sb_id)


@pytest.mark.asyncio
async def test_interaction_supervisor_master_switch_and_api_coordination():
    """Verify Master Switch toggle on FastAPI endpoint coordinates with InferenceEngineSupervisor state."""
    client = TestClient(app)

    # 1. Query baseline engine status
    status_resp = client.get("/api/engine/status")
    assert status_resp.status_code == 200
    initial_status = status_resp.json()
    assert "state" in initial_status

    # 2. Toggle master switch to STANDBY via POST /api/engine/master_switch
    sw_resp = client.post("/api/engine/master_switch", json={"enabled": False})
    assert sw_resp.status_code == 200
    assert sw_resp.json()["status"] == "ok"
    assert sw_resp.json()["state"] == "STANDBY"

    # 3. Verify supervisor reflects STANDBY
    assert engine_supervisor.state == EngineState.STANDBY

    # 4. Verify STANDBY mode blocks engine launch
    with pytest.raises(RuntimeError, match="STANDBY mode"):
        await engine_supervisor.ensure_running("models/test.gguf")

    # 5. Toggle master switch back to ACTIVE
    sw_active = client.post("/api/engine/master_switch", json={"enabled": True})
    assert sw_active.status_code == 200
    assert sw_active.json()["status"] == "ok"
    assert sw_active.json()["state"] == "ACTIVE"
    assert engine_supervisor.state == EngineState.ACTIVE

    # 6. Query /api/engine/binaries and verify consistency
    bin_resp = client.get("/api/engine/binaries")
    assert bin_resp.status_code == 200
    assert "active_binary" in bin_resp.json()


class MockAuxChannel(BaseChannel):
    """Auxiliary channel implementing BaseChannel for multi-channel lifecycle testing."""
    def __init__(self, name: str = "aux"):
        self._name = name
        self._is_running = False
        self.reloaded = False

    @property
    def name(self) -> str:
        return self._name

    @property
    def is_running(self) -> bool:
        return self._is_running

    async def start(self) -> None:
        self._is_running = True

    async def stop(self) -> None:
        self._is_running = False

    async def on_config_reload(self) -> None:
        self.reloaded = True


@pytest.mark.asyncio
async def test_interaction_channel_manager_multi_channel_lifecycle_and_reload():
    """Verify ChannelManager coordinates lifecycle, config reload, and proactive broadcast across WebChannel and registered channels."""
    manager = ChannelManager()
    web = WebChannel(host="127.0.0.1", port=8099)
    aux = MockAuxChannel(name="aux_channel")

    manager.register_channel(web)
    manager.register_channel(aux)

    with patch("uvicorn.Server.serve", new_callable=AsyncMock) as mock_serve:
        async def fake_serve():
            if web._server:
                web._server.started = True
            while not web._stop_event.is_set():
                await asyncio.sleep(0.01)

        mock_serve.side_effect = fake_serve

        # 1. Start all channels
        await manager.start_all()
        assert manager.is_running is True
        assert web.is_running is True
        assert aux.is_running is True

        # 2. Propagate configuration reload across all registered channels
        await manager.on_config_reload()
        assert web.is_running is True
        assert aux.reloaded is True

        # 3. Broadcast proactive message through web channel
        with patch("core.inference_monitor.app.sse_broadcast", new_callable=AsyncMock) as mock_sse, \
             patch("core.inference_monitor.app.ws_broadcast", new_callable=AsyncMock) as mock_ws:
            await manager.send_proactive_message(
                channel_name="web",
                agent_name="RiccBot",
                text="Aggiornamento broadcast di test",
                severity="info",
            )
            assert mock_sse.called or mock_ws.called

        # 4. Stop all channels
        await manager.stop_all()
        assert manager.is_running is False
        assert web.is_running is False
        assert aux.is_running is False


def test_interaction_binary_discovery_swap_and_command_generation(tmp_path):
    """Verify Supervisor binary discovery, active binary hot-swap, and multi-model CLI generation."""
    bin_dir = tmp_path / "bin"
    (bin_dir / "vulkan").mkdir(parents=True, exist_ok=True)
    (bin_dir / "cuda").mkdir(parents=True, exist_ok=True)

    b1 = bin_dir / "vulkan" / "llama-server.exe"
    b2 = bin_dir / "cuda" / "llama-server.exe"
    b1.write_bytes(b"\x4d\x5a" + b"vulkan_bin")
    b2.write_bytes(b"\x4d\x5a" + b"cuda_bin")

    supervisor = InferenceEngineSupervisor(port=8001, base_bin_dir=bin_dir)

    # 1. Discover binaries
    discovered = supervisor.discover_binaries()
    assert len(discovered) >= 2
    paths = [d["path"] for d in discovered]
    assert str(b1.resolve()) in paths
    assert str(b2.resolve()) in paths

    # 2. Hot-swap active binary to b2
    supervisor.set_active_binary(b2)
    assert supervisor.get_active_binary() == b2.resolve()

    # 3. Generate launch command for standard model
    model_path = tmp_path / "test_model.gguf"
    model_path.write_text("fake_model", encoding="utf-8")
    cmd = supervisor.build_launch_command(model_path=model_path)
    assert cmd[0] == str(b2.resolve())
    assert "--port" in cmd
    assert "8001" in cmd

    # 4. Generate launch command for MoE model: single active binary applied globally (R5)
    moe_model = tmp_path / "DeepSeek-R1-Distill-Qwen-14B.gguf"
    moe_model.write_text("fake_moe", encoding="utf-8")
    moe_cmd = supervisor.build_launch_command(model_path=moe_model)
    assert moe_cmd[0] == str(b2.resolve())


def test_interaction_sandbox_metadata_and_security_service_authorization(tmp_path):
    """Verify sandbox profile cloning persists in meta.json and enforces SecurityService policies."""
    mgr = SandboxManager()
    sb_id = f"sb_t3_sec_{tmp_path.name[:6]}"
    sb = mgr.create_sandbox(
        sandbox_id=sb_id,
        source_agent="RiccBot",
        custom_system_prompt="Prompt per test sicurezza integrata.",
        custom_parameters={"temperature": 0.3},
        custom_tools=["finanza"],
    )

    try:
        # 1. Verify meta.json was written to disk and can be reloaded
        meta_file = sb.root_dir / "meta.json"
        assert meta_file.exists()
        reloaded = mgr.get_sandbox(sb_id)
        assert reloaded is not None
        assert reloaded.meta.system_prompt == "Prompt per test sicurezza integrata."
        assert reloaded.meta.parameters.get("temperature") == 0.3
        assert reloaded.meta.tools == ["finanza"]

        # 2. Obtain execution context
        ctx = reloaded.get_execution_context()
        assert ctx.is_sandbox is True
        assert ctx.sandbox_id == sb_id

        # 3. Test SecurityService authorization within sandbox
        auth_ok = SecurityService.resolve_and_authorize(
            path="data/Contabilità/transactions.csv",
            agent_name=sb_id,
            operation="write",
            execution_context=ctx,
        )
        assert auth_ok.is_authorized is True
        assert auth_ok.resolved_path == (sb.workspace_dir / "data" / "Contabilità" / "transactions.csv").resolve()

        # 4. Test SecurityService blocks parent traversal
        auth_deny = SecurityService.resolve_and_authorize(
            path="../../main_workspace/transactions.csv",
            agent_name=sb_id,
            operation="write",
            execution_context=ctx,
        )
        assert auth_deny.is_authorized is False
        assert auth_deny.error_type == "SandboxEscapeDenied"

        # 5. Test SecurityService blocks immutable system prompt
        auth_imm = SecurityService.resolve_and_authorize(
            path="instructions.md",
            agent_name=sb_id,
            operation="write",
            execution_context=ctx,
        )
        assert auth_imm.is_authorized is False
        assert auth_imm.error_type == "ImmutableSystemPrompt"
    finally:
        mgr.delete_sandbox(sb_id)


def test_interaction_concurrent_sandboxes_mutual_isolation(tmp_path):
    """Verify two concurrent sandboxes maintain strict mutual isolation and produce zero root pollution."""
    mgr = SandboxManager()
    sb1_id = f"sb_t3_iso1_{tmp_path.name[:5]}"
    sb2_id = f"sb_t3_iso2_{tmp_path.name[:5]}"

    sb1 = mgr.create_sandbox(sandbox_id=sb1_id)
    sb2 = mgr.create_sandbox(sandbox_id=sb2_id)

    pre_root_files = set(os.listdir(ROOT))

    try:
        ctx1 = sb1.get_execution_context()
        ctx2 = sb2.get_execution_context()

        # 1. Write confidential files in each sandbox
        file1 = sb1.workspace_dir / "secret_alpha.txt"
        file2 = sb2.workspace_dir / "secret_beta.txt"
        file1.write_text("ALPHA_SECRET_PAYLOAD", encoding="utf-8")
        file2.write_text("BETA_SECRET_PAYLOAD", encoding="utf-8")

        # 2. Authorize sb1 accessing its own file
        auth1_own = SecurityService.resolve_and_authorize(
            path="secret_alpha.txt",
            agent_name=sb1_id,
            operation="read",
            execution_context=ctx1,
        )
        assert auth1_own.is_authorized is True
        assert auth1_own.resolved_path == file1.resolve()

        # 3. Authorize sb1 attempting to access sb2's file -> denied
        auth1_cross = SecurityService.resolve_and_authorize(
            path=str(file2.resolve()),
            agent_name=sb1_id,
            operation="read",
            execution_context=ctx1,
        )
        assert auth1_cross.is_authorized is False
        assert auth1_cross.error_type == "SandboxEscapeDenied"

        # 4. Authorize sb2 attempting to access sb1's file -> denied
        auth2_cross = SecurityService.resolve_and_authorize(
            path=str(file1.resolve()),
            agent_name=sb2_id,
            operation="read",
            execution_context=ctx2,
        )
        assert auth2_cross.is_authorized is False
        assert auth2_cross.error_type == "SandboxEscapeDenied"

        # 5. Verify root directory immutability
        post_root_files = set(os.listdir(ROOT))
        assert post_root_files == pre_root_files
    finally:
        mgr.delete_sandbox(sb1_id)
        mgr.delete_sandbox(sb2_id)


# ==============================================================================
# M2 Contract Tests (Explicit Skips for Unmounted Routes)
# ==============================================================================

def test_contract_m2_file_explorer_pipeline():
    """M2 Contract: File explorer workspace files and reader APIs."""
    client = TestClient(app)
    resp = client.get("/api/sandboxes/sb_contract/workspace/files")
    if resp.status_code == 404:
        pytest.skip("Workspace file explorer endpoints planned for M2")
    assert resp.status_code == 200


def test_contract_m2_sessions_api():
    """M2 Contract: Sandbox session listing and retrieval APIs."""
    client = TestClient(app)
    resp = client.get("/api/sandboxes/sb_contract/sessions")
    if resp.status_code == 404:
        pytest.skip("Sessions list and detail endpoints planned for M2")
    assert resp.status_code == 200


def test_contract_m2_sandbox_config_api():
    """M2 Contract: Sandbox dynamic config update endpoint."""
    client = TestClient(app)
    resp = client.post("/api/sandboxes/sb_contract/config", json={})
    if resp.status_code == 404:
        pytest.skip("Sandbox config endpoint planned for M2")
    assert resp.status_code == 200
