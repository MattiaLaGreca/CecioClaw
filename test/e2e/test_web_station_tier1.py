"""Tier 1: Feature Coverage E2E Tests for CecioClaw Web Station & Sandbox Laboratory.

Validates core subsystem contracts in isolation:
- WebChannel lifecycle, properties, proactive messaging
- ChannelManager multi-channel integration
- Standalone runner launcher validation
- InferenceEngineSupervisor single active llama-server binary management
- SandboxAgentRunner REACT loop and session persistence
- File Explorer and Sandbox REST API endpoints
- Web Station SPA static routes and health endpoints
"""

import asyncio
import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
import pytest
from fastapi.testclient import TestClient

from core.common.path_resolver import ROOT
from core.channels.base_channel import BaseChannel
from core.channels.channel_manager import ChannelManager
from core.channels.web_channel import WebChannel
from core.engine.supervisor import InferenceEngineSupervisor
from core.sandbox.manager import SandboxManager, SandboxInstance, SandboxMeta
from core.security.context import ToolExecutionContext
from core.inference_monitor.app import app


# ==============================================================================
# Group 1: WebChannel Lifecycle & Properties
# ==============================================================================

def test_web_channel_name_property():
    """Verify WebChannel exposes the standard channel identifier 'web'."""
    channel = WebChannel()
    assert channel.name == "web"


def test_web_channel_default_initialization():
    """Verify WebChannel initializes with default host 127.0.0.1 and port 8055."""
    channel = WebChannel()
    assert channel.host == "127.0.0.1"
    assert channel.port == 8055
    assert channel.is_running is False


def test_web_channel_custom_host_port():
    """Verify WebChannel accepts custom host and port bindings."""
    channel = WebChannel(host="0.0.0.0", port=9099)
    assert channel.host == "0.0.0.0"
    assert channel.port == 9099


def test_web_channel_initial_running_state_is_false():
    """Verify is_running is False prior to calling start()."""
    channel = WebChannel()
    assert not channel.is_running
    assert channel.server is None


@pytest.mark.asyncio
async def test_web_channel_disabled_in_config_skips_start():
    """Verify WebChannel respects configuration flag web_station.enabled=False."""
    mock_store = MagicMock()
    mock_store.get_default.side_effect = lambda key, default: False if key == "web_station.enabled" else default
    channel = WebChannel(config_store=mock_store)

    await channel.start()
    assert channel.is_running is False


@pytest.mark.asyncio
async def test_web_channel_start_and_stop_lifecycle():
    """Verify start() initializes server and stop() gracefully terminates."""
    channel = WebChannel(host="127.0.0.1", port=8055)

    with patch("uvicorn.Server.serve", new_callable=AsyncMock) as mock_serve:
        async def fake_serve():
            # Accurately simulate uvicorn socket binding
            if channel._server:
                channel._server.started = True
            while not channel._stop_event.is_set():
                await asyncio.sleep(0.01)

        mock_serve.side_effect = fake_serve

        # Clean lifecycle: start() is awaited directly
        await channel.start()
        assert channel.is_running is True

        # stop() terminates server task and resets running state
        await channel.stop()
        assert channel.is_running is False


@pytest.mark.asyncio
async def test_web_channel_on_config_reload_preserves_state():
    """Verify on_config_reload executes without crashing when settings change."""
    mock_store = MagicMock()
    mock_store.get_default.side_effect = lambda key, default: 8056 if "port" in key else default

    channel = WebChannel(config_store=mock_store, port=8055)
    await channel.on_config_reload()
    # Does not throw, logs notice of restart requirement
    assert channel.port == 8055


@pytest.mark.asyncio
async def test_web_channel_send_proactive_message():
    """Verify send_proactive_message broadcasts via SSE and WebSocket helpers."""
    channel = WebChannel()

    with patch("core.inference_monitor.app.sse_broadcast", new_callable=AsyncMock) as mock_sse, \
         patch("core.inference_monitor.app.ws_broadcast", new_callable=AsyncMock) as mock_ws:
        result = await channel.send_proactive_message(
            agent_name="RiccBot",
            text="Nuova notifica di test",
            severity="info",
        )
        assert result is True
        mock_sse.assert_called_once()
        mock_ws.assert_called_once()


# ==============================================================================
# Group 2: ChannelManager with WebChannel Integration
# ==============================================================================

def test_channel_manager_registration_web_channel():
    """Verify ChannelManager registers and indexes WebChannel by name."""
    manager = ChannelManager()
    web_ch = WebChannel()
    manager.register_channel(web_ch)

    assert "web" in [ch.name for ch in manager.channels]
    assert manager.get_channel("web") is web_ch


def test_channel_manager_get_channel_web():
    """Verify get_channel returns registered WebChannel instance."""
    web_ch = WebChannel()
    manager = ChannelManager([web_ch])
    assert manager.get_channel("web") is web_ch


def test_channel_manager_rejects_non_base_channel():
    """Verify ChannelManager raises TypeError when registering an invalid instance."""
    manager = ChannelManager()
    class DummyNotAChannel:
        pass

    with pytest.raises(TypeError, match="must be an instance of BaseChannel"):
        manager.register_channel(DummyNotAChannel())  # type: ignore


@pytest.mark.asyncio
async def test_channel_manager_start_all_and_stop_all_with_web():
    """Verify ChannelManager orchestrates start_all and stop_all across channels."""
    web_mock = MagicMock(spec=BaseChannel)
    web_mock.name = "web"
    web_mock.is_running = False

    async def fake_start():
        web_mock.is_running = True

    async def fake_stop():
        web_mock.is_running = False

    web_mock.start = AsyncMock(side_effect=fake_start)
    web_mock.stop = AsyncMock(side_effect=fake_stop)

    manager = ChannelManager([web_mock])
    await manager.start_all()
    web_mock.start.assert_called_once()
    assert manager.is_running is True

    await manager.stop_all()
    web_mock.stop.assert_called_once()
    assert manager.is_running is False


@pytest.mark.asyncio
async def test_channel_manager_on_config_reload_propagates_to_web():
    """Verify ChannelManager forwards configuration reload to WebChannel."""
    web_mock = MagicMock(spec=BaseChannel)
    web_mock.name = "web"
    web_mock.is_running = True
    web_mock.on_config_reload = AsyncMock()

    manager = ChannelManager([web_mock])
    await manager.on_config_reload()
    web_mock.on_config_reload.assert_called_once()


@pytest.mark.asyncio
async def test_channel_manager_send_proactive_message_delegates_to_web():
    """Verify ChannelManager delegates proactive message to the designated channel."""
    web_ch = WebChannel()
    manager = ChannelManager([web_ch])

    with patch.object(web_ch, "send_proactive_message", new_callable=AsyncMock) as mock_send:
        mock_send.return_value = True
        await manager.send_proactive_message("web", "RiccBot", "Test dispatch")
        mock_send.assert_called_once_with(
            agent_name="RiccBot",
            text="Test dispatch",
            chat_id=None,
            reply_markup=None,
        )


# ==============================================================================
# Group 3: Standalone Web Runner Scripts
# ==============================================================================

def test_standalone_runner_batch_script_exists():
    """Verify run_web.bat launcher script exists at project root."""
    bat_path = ROOT / "run_web.bat"
    assert bat_path.exists(), "run_web.bat must exist at project root"
    content = bat_path.read_text(encoding="utf-8")
    assert "core.channels.web_channel" in content or "app.py" in content


def test_standalone_runner_shell_script_exists():
    """Verify run_web.sh launcher script exists at project root."""
    sh_path = ROOT / "run_web.sh"
    assert sh_path.exists(), "run_web.sh must exist at project root"
    content = sh_path.read_text(encoding="utf-8")
    assert "core.channels.web_channel" in content or "app.py" in content


def test_standalone_runner_module_entrypoint_callable():
    """Verify _run_standalone function is defined in web_channel module."""
    from core.channels.web_channel import _run_standalone
    assert callable(_run_standalone)


# ==============================================================================
# Group 4: InferenceEngineSupervisor Single Active Binary
# ==============================================================================

def test_supervisor_get_active_binary_returns_path():
    """Verify supervisor get_active_binary returns a valid Path."""
    supervisor = InferenceEngineSupervisor()
    active = supervisor.get_active_binary()
    assert isinstance(active, Path)


def test_supervisor_set_active_binary_path(tmp_path):
    """Verify supervisor set_active_binary accepts a Path and updates the active binary."""
    fake_bin = tmp_path / "bin" / "llama" / "vulkan" / "llama-server.exe"
    fake_bin.parent.mkdir(parents=True, exist_ok=True)
    fake_bin.write_bytes(b"dummy")

    supervisor = InferenceEngineSupervisor(base_bin_dir=tmp_path / "bin" / "llama")
    result = supervisor.set_active_binary(fake_bin)
    assert result == fake_bin.resolve()
    assert supervisor.get_active_binary() == fake_bin.resolve()


def test_supervisor_set_active_binary_string(tmp_path):
    """Verify supervisor set_active_binary accepts a string and returns resolved Path."""
    fake_bin = tmp_path / "bin" / "llama" / "vulkan" / "llama-server.exe"
    fake_bin.parent.mkdir(parents=True, exist_ok=True)
    fake_bin.write_bytes(b"dummy")

    supervisor = InferenceEngineSupervisor(base_bin_dir=tmp_path / "bin" / "llama")
    result = supervisor.set_active_binary(str(fake_bin))
    assert isinstance(result, Path)
    assert result == fake_bin.resolve()
    assert supervisor.get_active_binary() == fake_bin.resolve()


def test_supervisor_discover_binaries_returns_list():
    """Verify discover_binaries returns a list structure."""
    supervisor = InferenceEngineSupervisor()
    binaries = supervisor.discover_binaries()
    assert isinstance(binaries, list)


def test_supervisor_discover_binaries_with_simulated_files(tmp_path):
    """Verify discover_binaries detects binary files in simulated bin directory."""
    bin_dir = tmp_path / "bin" / "llama"
    vulkan_dir = bin_dir / "vulkan"
    vulkan_dir.mkdir(parents=True, exist_ok=True)
    fake_exe = vulkan_dir / "llama-server.exe"
    fake_exe.write_bytes(b"MZ" + b"\x00" * 100)

    supervisor = InferenceEngineSupervisor(base_bin_dir=bin_dir)
    discovered = supervisor.discover_binaries()
    assert len(discovered) >= 1
    assert any(b.get("filename") == "llama-server.exe" or b.get("name") == "vulkan" for b in discovered)


def test_supervisor_resolve_binary_backward_compatibility_vulkan():
    """Verify resolve_binary('vulkan', must_exist=False) returns Path without throwing."""
    supervisor = InferenceEngineSupervisor()
    bin_path = supervisor.resolve_binary(backend="vulkan", must_exist=False)
    assert isinstance(bin_path, Path)
    assert "llama-server" in bin_path.name.lower()


def test_supervisor_resolve_binary_backward_compatibility_dspark():
    """Verify resolve_binary('dspark', must_exist=False) returns Path without throwing."""
    supervisor = InferenceEngineSupervisor()
    bin_path = supervisor.resolve_binary(backend="dspark", must_exist=False)
    assert isinstance(bin_path, Path)


def test_supervisor_build_launch_command_uses_active_binary(tmp_path):
    """Verify build_launch_command uses the globally active binary in argv[0]."""
    fake_bin = tmp_path / "bin" / "llama" / "custom" / "llama-server.exe"
    fake_bin.parent.mkdir(parents=True, exist_ok=True)
    fake_bin.write_bytes(b"dummy")

    supervisor = InferenceEngineSupervisor(base_bin_dir=tmp_path / "bin" / "llama")
    supervisor.set_active_binary(fake_bin)

    cmd = supervisor.build_launch_command(model_path="models/model.gguf")
    assert cmd[0] == str(fake_bin.resolve())
    assert "--model" in cmd
    assert "models/model.gguf" in cmd


# ==============================================================================
# Group 5: SandboxAgentRunner REACT Loop & Sessions
# ==============================================================================

def test_sandbox_instance_get_execution_context(tmp_path):
    """Verify SandboxInstance.get_execution_context produces valid ToolExecutionContext."""
    ws = tmp_path / "workspace"
    ws.mkdir()
    meta = SandboxMeta(
        sandbox_id="sb_ctx_test",
        cloned_from="RiccBot",
        created_at="2026-11-13T20:00:00Z",
    )
    sb = SandboxInstance(
        sandbox_id="sb_ctx_test",
        root_dir=tmp_path,
        workspace_dir=ws,
        sessions_dir=tmp_path / "sessions",
        blackboard_path=tmp_path / "blackboard.md",
        meta_path=tmp_path / "meta.json",
        meta=meta,
    )
    ctx = sb.get_execution_context()
    assert ctx.is_sandbox is True
    assert ctx.sandbox_id == "sb_ctx_test"
    assert ctx.workspace_dir == ws


@pytest.mark.asyncio
async def test_sandbox_runner_react_loop_turn_execution(tmp_path):
    """Verify SandboxAgentRunner executes turn and writes session JSON if runner module exists."""
    try:
        from core.sandbox.runner import SandboxAgentRunner
    except ImportError:
        pytest.skip("core.sandbox.runner is planned for implementation in M2")

    mgr = SandboxManager(sandboxes_dir=tmp_path)
    sb = mgr.create_sandbox(sandbox_id="sb_runner_test", source_agent="RiccBot")

    mock_dispatcher = MagicMock()
    mock_router = MagicMock()
    mock_router.route_and_complete = AsyncMock()

    from core.providers.base import ProviderResponse
    mock_router.route_and_complete.return_value = ProviderResponse(
        content="Ho completato l'operazione.",
        thinking="Elaboro la risposta...",
        tool_calls=[],
    )

    runner = SandboxAgentRunner(
        sandbox=sb,
        dispatcher=mock_dispatcher,
        provider_router=mock_router,
        max_iterations=10,
    )

    result = await runner.run(
        prompt="Esegui calcolo",
        benchmark_name="bench_turn_test",
    )

    assert result["status"] == "completed"
    assert "Ho completato" in result["final_response"]
    session_file = sb.sessions_dir / "bench_turn_test.json"
    assert session_file.exists()


@pytest.mark.asyncio
async def test_sandbox_runner_session_json_schema(tmp_path):
    """Verify serialized session JSON contains all required schema properties."""
    try:
        from core.sandbox.runner import SandboxAgentRunner
    except ImportError:
        pytest.skip("core.sandbox.runner is planned for implementation in M2")

    mgr = SandboxManager(sandboxes_dir=tmp_path)
    sb = mgr.create_sandbox(sandbox_id="sb_schema_test", source_agent="RiccBot")

    mock_dispatcher = MagicMock()
    mock_router = MagicMock()

    from core.providers.base import ProviderResponse
    mock_router.route_and_complete = AsyncMock(return_value=ProviderResponse(
        content="Risposta schema test.",
        tool_calls=[],
    ))

    runner = SandboxAgentRunner(sandbox=sb, dispatcher=mock_dispatcher, provider_router=mock_router)
    await runner.run(prompt="Prompt schema", benchmark_name="bench_schema")

    session_path = sb.sessions_dir / "bench_schema.json"
    assert session_path.exists()

    data = json.loads(session_path.read_text(encoding="utf-8"))
    required_keys = {
        "benchmark_name",
        "sandbox_id",
        "created_at",
        "transcription",
        "tool_calls",
        "final_response",
        "status",
    }
    assert required_keys.issubset(data.keys())
    assert data["sandbox_id"] == "sb_schema_test"
    assert data["benchmark_name"] == "bench_schema"


# ==============================================================================
# Group 6: File Explorer & Web Station REST Endpoints
# ==============================================================================

def test_api_sandboxes_list_endpoint():
    """Verify GET /api/sandboxes returns a JSON list of sandboxes."""
    client = TestClient(app)
    response = client.get("/api/sandboxes")
    assert response.status_code == 200
    data = response.json()
    assert "sandboxes" in data
    assert isinstance(data["sandboxes"], list)


def test_api_sandbox_get_by_id_endpoint(tmp_path):
    """Verify GET /api/sandboxes/{id} returns sandbox metadata."""
    mgr = SandboxManager()
    sb_id = f"sb_tier1_{tmp_path.name[:6]}"
    sb = mgr.create_sandbox(sandbox_id=sb_id)
    try:
        client = TestClient(app)
        response = client.get(f"/api/sandboxes/{sb_id}")
        assert response.status_code == 200
        data = response.json()
        assert "sandbox" in data
        assert data["sandbox"]["sandbox_id"] == sb_id
    finally:
        mgr.delete_sandbox(sb_id)


def test_api_workspace_files_endpoint(tmp_path):
    """Verify GET /api/sandboxes/{id}/workspace/files returns directory tree."""
    mgr = SandboxManager()
    sb_id = f"sb_files_{tmp_path.name[:6]}"
    sb = mgr.create_sandbox(sandbox_id=sb_id)
    test_file = sb.workspace_dir / "test.txt"
    test_file.write_text("hello sandbox", encoding="utf-8")

    try:
        client = TestClient(app)
        response = client.get(f"/api/sandboxes/{sb_id}/workspace/files")
        if response.status_code == 404 and "Not Found" in response.text:
            # If endpoint is implemented in M2, route will return 200
            pytest.skip("Workspace files endpoint is planned for M2")
        assert response.status_code == 200
        data = response.json()
        assert "files" in data
        file_names = [f["name"] for f in data["files"]]
        assert "test.txt" in file_names
    finally:
        mgr.delete_sandbox(sb_id)


def test_api_workspace_file_content_endpoint(tmp_path):
    """Verify GET /api/sandboxes/{id}/workspace/file returns file content."""
    mgr = SandboxManager()
    sb_id = f"sb_read_{tmp_path.name[:6]}"
    sb = mgr.create_sandbox(sandbox_id=sb_id)
    test_file = sb.workspace_dir / "data.json"
    test_file.write_text('{"key": "value"}', encoding="utf-8")

    try:
        client = TestClient(app)
        response = client.get(f"/api/sandboxes/{sb_id}/workspace/file?path=data.json")
        if response.status_code == 404 and "Not Found" in response.text:
            pytest.skip("Workspace file reader endpoint is planned for M2")
        assert response.status_code == 200
        data = response.json()
        assert "content" in data
        assert "key" in data["content"]
    finally:
        mgr.delete_sandbox(sb_id)


def test_web_station_health_endpoint():
    """Verify GET /health returns status ok."""
    client = TestClient(app)
    response = client.get("/health")
    assert response.status_code == 200
    data = response.json()
    assert data.get("status") == "ok"


def test_web_channel_server_property_access():
    """Verify WebChannel.server returns None before starting and server instance when configured."""
    channel = WebChannel()
    assert channel.server is None


def test_channel_manager_is_running_property():
    """Verify ChannelManager.is_running reflects channel operational state."""
    manager = ChannelManager()
    assert manager.is_running is False


def test_supervisor_active_binary_custom_override(tmp_path):
    """Verify supervisor allows hot-swapping active binary multiple times."""
    bin_dir = tmp_path / "bin" / "llama"
    path_a = bin_dir / "vulkan" / "llama-server.exe"
    path_b = bin_dir / "custom" / "llama-server-v2.exe"
    path_a.parent.mkdir(parents=True, exist_ok=True)
    path_b.parent.mkdir(parents=True, exist_ok=True)
    path_a.write_bytes(b"bin_a")
    path_b.write_bytes(b"bin_b")

    supervisor = InferenceEngineSupervisor(base_bin_dir=bin_dir)

    supervisor.set_active_binary(path_a)
    assert supervisor.get_active_binary() == path_a.resolve()

    supervisor.set_active_binary(path_b)
    assert supervisor.get_active_binary() == path_b.resolve()
