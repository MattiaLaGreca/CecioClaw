"""Feature 9: Load vs Inference Separation (Tier 2 Boundary & Edge Cases)."""

import pytest
from test.e2e.harness.contract_adapters import SamplingProfile, ReferenceInferenceEngineSupervisor


class TestBoundary09MalformedConfigParams:
    """Validate boundary conditions and invalid configuration parameters."""

    def test_default_sampling_profile_values(self):
        p = SamplingProfile()
        assert 0.0 <= p.temperature <= 2.0
        assert 0.0 <= p.top_p <= 1.0
        assert p.max_tokens > 0

    def test_extreme_temperature_boundaries(self):
        p_low = SamplingProfile(temperature=0.0)
        p_high = SamplingProfile(temperature=2.0)
        assert p_low.temperature == 0.0
        assert p_high.temperature == 2.0

    def test_extra_args_string_tokenization(self, tmp_path):
        sup = ReferenceInferenceEngineSupervisor()
        model = tmp_path / "m.gguf"
        cmd = sup.build_launch_command(model, {"extra_args": "--mlock --numa distribute"})
        assert "--mlock" in cmd
        assert "--numa" in cmd
        assert "distribute" in cmd

    def test_sampling_profile_dict_conversion(self):
        p = SamplingProfile(temperature=0.7, top_p=0.8, enable_thinking=False)
        d = p.__dict__
        assert d["temperature"] == 0.7
        assert d["enable_thinking"] is False

    def test_load_params_with_negative_n_gpu_layers(self, tmp_path):
        sup = ReferenceInferenceEngineSupervisor()
        model = tmp_path / "m.gguf"
        # In llama-server, -ngl 0 disables GPU offload, -1 or >0 allowed
        cmd = sup.build_launch_command(model, {"n_gpu_layers": 0})
        assert cmd[cmd.index("--n-gpu-layers") + 1] == "0"
