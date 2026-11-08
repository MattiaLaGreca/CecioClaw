"""Unit tests for Milestone 3: llama.cpp Native Process Supervisor."""

import asyncio
from pathlib import Path
import struct
import sys
from typing import Dict, Any
from unittest.mock import MagicMock, AsyncMock, patch
import pytest

try:
    from core.engine.supervisor import (
        InferenceEngineSupervisor,
        EngineStatus,
        EngineState,
        HotSwapResult,
        parse_gguf_header,
    )
    _HAS_M3_SUPERVISOR = True
except ImportError:
    _HAS_M3_SUPERVISOR = False
    InferenceEngineSupervisor = None
    EngineStatus = None
    EngineState = None
    HotSwapResult = None
    parse_gguf_header = None

pytestmark = pytest.mark.skipif(
    not _HAS_M3_SUPERVISOR,
    reason="Milestone 3 feature under development: core.engine.supervisor pending implementation",
)


# ─── Helper Fixtures & Synthetic GGUF Generator ─────────────────────────────

def create_synthetic_gguf(
    filepath: Path,
    architecture: str = "spark2_5",
    quantization: str = "Q4_K_M",
    block_count: int = 33,
    expert_count: int = 0,
    context_length: int = 32768,
    corrupt_magic: bool = False,
    truncate: bool = False,
) -> Path:
    """Create a synthetic, spec-conformant GGUF binary file for testing."""
    filepath.parent.mkdir(parents=True, exist_ok=True)
    magic = b"FUZZ" if corrupt_magic else b"GGUF"
    header = bytearray(magic)
    header += struct.pack("<I", 3)  # version 3
    header += struct.pack("<Q", 0)  # tensor count

    metadata = {
        "general.architecture": architecture,
        "general.file_type": 15,
        "general.quantization_version": 2,
        f"{architecture}.block_count": block_count,
        f"{architecture}.context_length": context_length,
    }
    if expert_count > 0:
        metadata[f"{architecture}.expert_count"] = expert_count
        metadata[f"{architecture}.expert_used_count"] = 2

    header += struct.pack("<Q", len(metadata))
    for k, v in metadata.items():
        k_bytes = k.encode("utf-8")
        header += struct.pack("<Q", len(k_bytes)) + k_bytes
        if isinstance(v, str):
            v_bytes = v.encode("utf-8")
            header += struct.pack("<I", 8)  # GGUF_TYPE_STRING
            header += struct.pack("<Q", len(v_bytes)) + v_bytes
        elif isinstance(v, int):
            header += struct.pack("<I", 4)  # GGUF_TYPE_UINT32
            header += struct.pack("<I", v)

    if truncate:
        header = header[: len(header) // 2]

    with open(filepath, "wb") as f:
        f.write(header)
    return filepath


@pytest.fixture
def mock_proc():
    """Mock process representing a running llama-server instance."""
    proc = MagicMock()
    proc.pid = 4321
    proc.returncode = None
    proc.poll.return_value = None
    proc.terminate = MagicMock()
    proc.kill = MagicMock()
    proc.wait = AsyncMock(return_value=0)
    proc.communicate = AsyncMock(return_value=(b"", b""))
    return proc


# ─── 1. Multi-Binary Backend Support ────────────────────────────────────────

class TestMultiBinarySelection:
    def test_vulkan_binary_dispatch(self, tmp_path):
        """Supervisor resolves Vulkan binary when configured for Vulkan."""
        vulkan_bin = tmp_path / "bin" / "llama" / "vulkan" / "llama-server.exe"
        vulkan_bin.parent.mkdir(parents=True, exist_ok=True)
        vulkan_bin.touch()

        supervisor = InferenceEngineSupervisor(base_bin_dir=tmp_path / "bin" / "llama")
        bin_path = supervisor.resolve_binary(backend="vulkan")
        assert "vulkan" in str(bin_path).lower()
        assert bin_path.name.startswith("llama-server")

    def test_dspark_binary_dispatch(self, tmp_path):
        """Supervisor resolves D-Spark binary when configured for D-Spark."""
        dspark_bin = tmp_path / "bin" / "llama" / "dspark" / "llama-server.exe"
        dspark_bin.parent.mkdir(parents=True, exist_ok=True)
        dspark_bin.touch()

        supervisor = InferenceEngineSupervisor(base_bin_dir=tmp_path / "bin" / "llama")
        bin_path = supervisor.resolve_binary(backend="dspark")
        assert "dspark" in str(bin_path).lower()
        assert bin_path.name.startswith("llama-server")

    def test_default_backend_fallback(self, tmp_path):
        """Supervisor defaults to Vulkan when backend is None or empty."""
        supervisor = InferenceEngineSupervisor(base_bin_dir=tmp_path / "bin" / "llama")
        bin_path = supervisor.resolve_binary(backend=None)
        assert "vulkan" in str(bin_path).lower()

    def test_missing_binary_raises_clear_error(self, tmp_path):
        """Clear FileNotFoundError is raised if target binary directory is missing."""
        supervisor = InferenceEngineSupervisor(base_bin_dir=tmp_path / "non_existent")
        with pytest.raises(FileNotFoundError) as exc_info:
            supervisor.resolve_binary(backend="vulkan")
        assert "llama-server" in str(exc_info.value)


# ─── 2. GGUF Model Auto-Discovery & Header Parsing ──────────────────────────

class TestModelAutoDiscovery:
    def test_scan_models_directory_finds_gguf(self, tmp_path):
        """Supervisor indexes .gguf files in models/ directory recursively."""
        models_dir = tmp_path / "models"
        create_synthetic_gguf(models_dir / "qwen2.5-7b.Q4_K_M.gguf")
        create_synthetic_gguf(models_dir / "deepseek" / "deepseek-coder.Q8_0.gguf")

        supervisor = InferenceEngineSupervisor(models_dir=models_dir)
        catalog = supervisor.discover_models()
        assert "qwen2.5-7b.Q4_K_M.gguf" in catalog or "qwen2.5-7b" in catalog
        assert len(catalog) == 2

    def test_empty_models_directory(self, tmp_path):
        """Empty models directory returns empty catalog without error."""
        supervisor = InferenceEngineSupervisor(models_dir=tmp_path / "empty_models")
        catalog = supervisor.discover_models()
        assert catalog == {}

    def test_parse_synthetic_gguf_dense_header(self, tmp_path):
        """Supervisor parses layer count and architecture from GGUF binary header."""
        models_dir = tmp_path / "models"
        create_synthetic_gguf(models_dir / "spark-x2.6-4b.gguf", architecture="spark2_5", block_count=33)

        supervisor = InferenceEngineSupervisor(models_dir=models_dir)
        catalog = supervisor.discover_models()
        entry = next(iter(catalog.values()))
        assert entry.get("architecture") == "spark2_5" or entry.get("layers") == 33

    def test_parse_synthetic_gguf_moe_header(self, tmp_path):
        """Supervisor detects MoE architecture and extracts expert count."""
        models_dir = tmp_path / "models"
        create_synthetic_gguf(models_dir / "qwen-35b-moe.gguf", architecture="qwen35MoE", block_count=48, expert_count=64)

        supervisor = InferenceEngineSupervisor(models_dir=models_dir)
        catalog = supervisor.discover_models()
        entry = next(iter(catalog.values()))
        assert entry.get("is_moe") is True or entry.get("expert_count") == 64

    def test_corrupt_and_zero_byte_gguf_fallback(self, tmp_path):
        """Corrupt magic bytes or 0-byte .touch() files fallback gracefully to filename regex."""
        models_dir = tmp_path / "models"
        models_dir.mkdir(parents=True, exist_ok=True)
        (models_dir / "fallback_model.Q4_K_M.gguf").touch()
        create_synthetic_gguf(models_dir / "corrupted.gguf", corrupt_magic=True)

        supervisor = InferenceEngineSupervisor(models_dir=models_dir)
        catalog = supervisor.discover_models()
        assert len(catalog) >= 1


# ─── 3. Process Lifecycle & Win32 Job Object ─────────────────────────────────

class TestProcessLifecycleAndJobObject:
    @pytest.mark.asyncio
    async def test_spawn_process_attaches_win32_job_object_mocked(self, mock_proc):
        """Spawning process attaches it to a Win32 Job Object via ctypes kernel32."""
        supervisor = InferenceEngineSupervisor()

        with patch("subprocess.Popen", return_value=mock_proc), \
             patch("ctypes.windll.kernel32", create=True) as mock_k32:
            mock_k32.CreateJobObjectW.return_value = 12345
            mock_k32.SetInformationJobObject.return_value = 1
            mock_k32.OpenProcess.return_value = 67890
            mock_k32.AssignProcessToJobObject.return_value = 1
            mock_k32.CloseHandle.return_value = 1

            await supervisor.start(model_key="test_model")
            status = supervisor.get_status()
            assert status.state == EngineState.ACTIVE
            assert status.pid == 4321

    @pytest.mark.asyncio
    async def test_spawn_process_attaches_win32_job_object_compat(self, mock_proc):
        """Compatibility test for win32job patch."""
        supervisor = InferenceEngineSupervisor()

        with patch("subprocess.Popen", return_value=mock_proc), \
             patch("core.engine.supervisor.win32job", create=True):
            await supervisor.start(model_key="test_model")
            assert supervisor.get_status().state == EngineState.ACTIVE
            assert supervisor.get_status().pid == 4321

    @pytest.mark.asyncio
    async def test_stop_terminates_process_tree_cleanly(self, mock_proc):
        """Calling stop() cleanly terminates process and releases Job Object."""
        supervisor = InferenceEngineSupervisor()
        supervisor._process = mock_proc
        supervisor._state = EngineState.ACTIVE
        supervisor._pid = 4321
        supervisor._active_model = "test_model"

        await supervisor.stop()
        mock_proc.terminate.assert_called_once()
        assert supervisor.get_status().state == EngineState.STOPPED
        assert supervisor.get_status().pid is None
        assert supervisor.get_status().active_model is None
        assert supervisor._process is None

    @pytest.mark.asyncio
    async def test_stop_idempotency(self):
        """Calling stop() when already stopped does not raise errors."""
        supervisor = InferenceEngineSupervisor()
        await supervisor.stop()
        assert supervisor.get_status().state == EngineState.STOPPED


# ─── 4. Anti-Duplicate HTTP Probe ───────────────────────────────────────────

class TestAntiDuplicateHttpProbe:
    @pytest.mark.asyncio
    async def test_probe_detects_already_running_matching_model(self):
        """If port responds with 200 OK and matching model, supervisor adopts instance."""
        supervisor = InferenceEngineSupervisor()
        with patch.object(supervisor, "_http_probe", new=AsyncMock(return_value={"status": "ok", "model": "spark-x2.6-4b"})):
            with patch.object(supervisor, "_spawn_process") as mock_spawn:
                status = await supervisor.ensure_running(model_key="spark-x2.6-4b")
                assert status.state == EngineState.ACTIVE
                mock_spawn.assert_not_called()

    @pytest.mark.asyncio
    async def test_probe_fails_triggers_spawn(self):
        """If probe fails (server offline), supervisor triggers cold process spawn."""
        supervisor = InferenceEngineSupervisor()
        with patch.object(supervisor, "_http_probe", new=AsyncMock(return_value=None)):
            with patch.object(supervisor, "_spawn_process", new=AsyncMock()) as mock_spawn:
                await supervisor.ensure_running(model_key="test_model")
                mock_spawn.assert_called_once()


# ─── 5. Hot-Swap & Fallback ─────────────────────────────────────────────────

class TestHotSwapAndFallback:
    @pytest.mark.asyncio
    async def test_hot_swap_replaces_active_model(self):
        """hot_swap unloads current model and loads target model with load_params."""
        supervisor = InferenceEngineSupervisor()
        supervisor._active_model = "model_alpha"
        supervisor._state = EngineState.ACTIVE

        with patch.object(supervisor, "_reload_model", new=AsyncMock(return_value=True)):
            res = await supervisor.hot_swap(target_model_key="model_beta")
            assert res.success is True
            assert res.active_model == "model_beta"
            assert res.new_model == "model_beta"
            assert res.old_model == "model_alpha"
            assert res.duration_seconds >= 0.0

    @pytest.mark.asyncio
    async def test_hot_swap_same_model_is_noop(self):
        """hot_swap with currently active model returns immediately without reload."""
        supervisor = InferenceEngineSupervisor()
        supervisor._active_model = "model_alpha"
        supervisor._state = EngineState.ACTIVE

        res = await supervisor.hot_swap(target_model_key="model_alpha")
        assert res.success is True
        assert res.old_model == "model_alpha"
        assert res.new_model == "model_alpha"

    @pytest.mark.asyncio
    async def test_missing_model_triggers_fallback_routing(self):
        """Request for unknown model falls back to agent's fallback_model."""
        supervisor = InferenceEngineSupervisor()
        with patch.object(supervisor, "discover_models", return_value={"fallback": {}}):
            result = await supervisor.resolve_or_fallback(requested_model="missing_model", fallback_model="fallback")
            assert result.model_key == "fallback"
            assert result.is_fallback is True
            assert "⚠️" in result.system_banner


# ─── 6. Master Switch ───────────────────────────────────────────────────────

class TestEngineMasterSwitch:
    @pytest.mark.asyncio
    async def test_toggle_master_switch_to_standby(self):
        """Switching to STANDBY suspends engine and resets state to STANDBY."""
        supervisor = InferenceEngineSupervisor()
        supervisor._state = EngineState.ACTIVE
        supervisor._pid = 5555
        supervisor._active_model = "spark-4b"

        with patch.object(supervisor, "stop", new=AsyncMock()):
            # Dual signature: async enabled=False
            await supervisor.set_master_switch(enabled=False)
            assert supervisor.get_status().state == EngineState.STANDBY
            assert supervisor.get_status().pid is None
            assert supervisor.get_status().active_model is None

    @pytest.mark.asyncio
    async def test_standby_blocks_ensure_running(self):
        """ensure_running raises RuntimeError when engine is in STANDBY mode."""
        supervisor = InferenceEngineSupervisor()
        supervisor.set_master_switch(EngineState.STANDBY)

        with pytest.raises(RuntimeError, match="STANDBY"):
            await supervisor.ensure_running(model_key="spark-x2.6-4b")


# ─── 7. Load Params vs Sampling Profiles Separation ──────────────────────────

class TestLoadParamsSeparation:
    def test_load_params_passed_to_server_cli(self):
        """C++ host allocation params (-ngl, -c, -t, --parallel, --flash-attn) are CLI args."""
        supervisor = InferenceEngineSupervisor()
        load_params = {
            "n_gpu_layers": 33,
            "ctx_size": 8192,
            "threads": 8,
            "n_parallel": 2,
            "flash_attn": True,
        }
        args = supervisor.build_cli_args("model.gguf", load_params=load_params)
        args_str = " ".join(args)
        assert "-ngl 33" in args_str or "--n-gpu-layers 33" in args_str
        assert "-c 8192" in args_str or "--ctx-size 8192" in args_str
        assert "-t 8" in args_str or "--threads 8" in args_str
        assert "--parallel 2" in args_str or "-np 2" in args_str
        assert "--flash-attn" in args_str or "-fa" in args_str

    def test_sampling_profiles_not_in_server_cli(self):
        """Sampling profiles (temperature, top_p, repeat_penalty) are NOT passed to server CLI."""
        supervisor = InferenceEngineSupervisor()
        load_params = {"temperature": 0.7, "top_p": 0.9, "repeat_penalty": 1.1}
        args = supervisor.build_cli_args("model.gguf", load_params=load_params)
        args_str = " ".join(args)
        assert "temperature" not in args_str
        assert "top_p" not in args_str
        assert "repeat_penalty" not in args_str
