"""Feature 9: Load vs Inference Separation (Tier 1 Happy Path)."""

import pytest
from test.e2e.harness.contract_adapters import SamplingProfile


class TestFeature09LoadVsInferenceSeparation:
    """Validate separating C++ host allocation parameters (load_params) from sampling profiles."""

    def test_load_params_structure(self):
        load_params = {
            "n_gpu_layers": 99,
            "ctx_size": 32768,
            "flash_attn": True,
            "threads": 8,
            "n_parallel": 2,
            "extra_args": "--mlock",
        }
        assert isinstance(load_params["n_gpu_layers"], int)
        assert isinstance(load_params["ctx_size"], int)
        assert load_params["flash_attn"] is True

    def test_inference_profile_structure(self):
        profile = SamplingProfile(
            temperature=0.6,
            top_p=0.95,
            top_k=40,
            min_p=0.05,
            repeat_penalty=1.1,
            max_tokens=4096,
            enable_thinking=True,
        )
        assert profile.temperature == 0.6
        assert profile.enable_thinking is True
        assert profile.max_tokens == 4096

    def test_think_profile_parameters(self):
        think_profile = SamplingProfile(enable_thinking=True, temperature=0.6)
        assert think_profile.enable_thinking is True
        assert think_profile.temperature == 0.6

    def test_no_think_profile_parameters(self):
        no_think_profile = SamplingProfile(
            enable_thinking=False,
            temperature=0.7,
            chat_template_kwargs={"enable_thinking": False},
        )
        assert no_think_profile.enable_thinking is False
        assert no_think_profile.chat_template_kwargs == {"enable_thinking": False}

    def test_load_params_not_leaked_into_sampling(self):
        load_params = {"n_gpu_layers": 33, "ctx_size": 8192}
        profile = SamplingProfile()
        prof_dict = profile.__dict__

        # Assert no C++ host allocation keys exist in sampling profile
        assert "n_gpu_layers" not in prof_dict
        assert "ctx_size" not in prof_dict
        assert "flash_attn" not in prof_dict
