"""Feature 1: Multi-Binary Engine Support (Tier 2 Boundary & Edge Cases)."""

import pytest
from test.e2e.harness.contract_adapters import ReferenceInferenceEngineSupervisor, ROOT


class TestBoundary01MultiBinary:
    """Validate boundary conditions and invalid inputs for Multi-Binary Support."""

    def test_invalid_backend_name_falls_back_to_vulkan(self):
        sup = ReferenceInferenceEngineSupervisor()
        bin_path = sup.resolve_binary("invalid_cuda_backend")
        assert "vulkan" in bin_path.parts

    def test_empty_backend_string_falls_back_to_vulkan(self):
        sup = ReferenceInferenceEngineSupervisor()
        bin_path = sup.resolve_binary("")
        assert "vulkan" in bin_path.parts

    def test_case_insensitive_backend_resolution(self):
        sup = ReferenceInferenceEngineSupervisor()
        assert "dspark" in sup.resolve_binary("DSPARK").parts
        assert "dspark" in sup.resolve_binary("DSpark").parts
        assert "vulkan" in sup.resolve_binary("VULKAN").parts

    def test_binary_paths_resolve_under_project_root(self):
        sup = ReferenceInferenceEngineSupervisor()
        vulkan_bin = sup.resolve_binary("vulkan")
        dspark_bin = sup.resolve_binary("dspark")
        assert vulkan_bin.is_relative_to(ROOT)
        assert dspark_bin.is_relative_to(ROOT)

    def test_build_launch_command_with_empty_load_params(self, tmp_path):
        sup = ReferenceInferenceEngineSupervisor()
        model = tmp_path / "model.gguf"
        cmd = sup.build_launch_command(model, load_params={}, backend="vulkan")
        assert "--model" in cmd
        assert "--port" in cmd
        assert "--n-gpu-layers" in cmd
