"""Feature 1: Multi-Binary Engine Support (Tier 1 Happy Path)."""

import pytest
from pathlib import Path
from test.e2e.harness.contract_adapters import ReferenceInferenceEngineSupervisor, ROOT


class TestFeature01MultiBinarySupport:
    """Validate dispatching Vulkan or D-Spark binaries based on model configuration."""

    def test_vulkan_binary_selection(self):
        supervisor = ReferenceInferenceEngineSupervisor()
        bin_path = supervisor.resolve_binary("vulkan")
        assert "bin" in bin_path.parts
        assert "llama" in bin_path.parts
        assert "vulkan" in bin_path.parts
        assert bin_path.name == "llama-server.exe"

    def test_dspark_binary_selection(self):
        supervisor = ReferenceInferenceEngineSupervisor()
        bin_path = supervisor.resolve_binary("dspark")
        assert "bin" in bin_path.parts
        assert "llama" in bin_path.parts
        assert "dspark" in bin_path.parts
        assert bin_path.name == "llama-server.exe"

    def test_default_fallback_to_vulkan_when_unspecified(self):
        supervisor = ReferenceInferenceEngineSupervisor()
        bin_path = supervisor.resolve_binary(None)
        assert "vulkan" in bin_path.parts

    def test_cli_command_mapping_vulkan(self, tmp_path):
        supervisor = ReferenceInferenceEngineSupervisor(port=8080)
        model = tmp_path / "model.gguf"
        cmd = supervisor.build_launch_command(model, {"n_gpu_layers": 99, "ctx_size": 16384}, backend="vulkan")
        assert cmd[0] == str(ROOT / "bin" / "llama" / "vulkan" / "llama-server.exe")
        assert "--port" in cmd and cmd[cmd.index("--port") + 1] == "8080"
        assert "--n-gpu-layers" in cmd and cmd[cmd.index("--n-gpu-layers") + 1] == "99"
        assert "--ctx-size" in cmd and cmd[cmd.index("--ctx-size") + 1] == "16384"

    def test_cli_command_mapping_dspark(self, tmp_path):
        supervisor = ReferenceInferenceEngineSupervisor(port=8081)
        model = tmp_path / "spark.gguf"
        cmd = supervisor.build_launch_command(model, {"threads": 12, "n_parallel": 4, "flash_attn": True}, backend="dspark")
        assert cmd[0] == str(ROOT / "bin" / "llama" / "dspark" / "llama-server.exe")
        assert "--threads" in cmd and cmd[cmd.index("--threads") + 1] == "12"
        assert "--parallel" in cmd and cmd[cmd.index("--parallel") + 1] == "4"
        assert "--flash-attn" in cmd
