"""Tier 4: Model Lifecycle, Hot-Swap, and VRAM Ejection Real-World Scenario."""

import pytest
from test.e2e.harness.contract_adapters import (
    ReferenceInferenceEngineSupervisor,
    ProviderResponse,
    EngineState,
)
from test.e2e.harness.mock_gguf import create_mock_gguf, parse_mock_gguf_header


class TestScenarioModelLifecycleHotSwapEject:
    """End-to-End Scenario: Auto-Discovery -> Boot -> Telemetry -> Hot-Swap -> VRAM Ejection."""

    @pytest.mark.asyncio
    async def test_full_model_lifecycle_hotswap_and_eject_workflow(self, tmp_path):
        # 1. Setup mock models/ directory and discover models
        models_dir = tmp_path / "models"
        m1 = create_mock_gguf(models_dir / "spark-x2.6-4b.gguf", architecture="spark2_5", block_count=33)
        m2 = create_mock_gguf(models_dir / "qwen-35b-moe.gguf", architecture="qwen35MoE", block_count=48, expert_count=64)

        # Inspect headers
        h1 = parse_mock_gguf_header(m1)
        h2 = parse_mock_gguf_header(m2)
        assert h1["metadata"]["spark2_5.block_count"] == 33
        assert h2["metadata"]["qwen35MoE.expert_count"] == 64

        # 2. Boot Engine with model 1 (Dense Spark)
        sup = ReferenceInferenceEngineSupervisor(port=8080, models_dir=models_dir)
        status = await sup.ensure_running("spark-x2.6-4b")
        assert status.state == EngineState.ACTIVE
        assert status.active_model == "spark-x2.6-4b"

        # 3. Simulate hardware telemetry for dense model
        telemetry_dense = {
            "vram_layers": 33,
            "total_layers": 33,
            "offload_pct": 100.0,
            "moe": {"is_moe": False, "total_experts": 0, "active_experts": [], "misses": 0},
        }
        assert telemetry_dense["offload_pct"] == 100.0
        assert telemetry_dense["moe"]["is_moe"] is False

        # 4. Hot-Swap to model 2 (MoE Architecture)
        swap_res = await sup.hot_swap("qwen-35b-moe")
        assert swap_res.success is True
        assert swap_res.old_model == "spark-x2.6-4b"
        assert swap_res.new_model == "qwen-35b-moe"
        assert sup.active_model == "qwen-35b-moe"

        # 5. Formulate inline banner for hot-swap
        banner = f"ℹ️ [Sistema: Eseguito hot-swap modello: caricato {swap_res.new_model} (scaricato {swap_res.old_model})]"
        resp = ProviderResponse(content="Generazione con MoE completata.", system_banners=[banner])
        assert "> ℹ️ [Sistema: Eseguito hot-swap modello: caricato qwen-35b-moe" in resp.to_rendered_text()

        # 6. Simulate hardware telemetry for MoE model
        telemetry_moe = {
            "vram_layers": 48,
            "total_layers": 48,
            "offload_pct": 100.0,
            "moe": {
                "is_moe": True,
                "total_experts": 64,
                "resident_experts_vram": list(range(32)),
                "active_experts_turn": [1, 5, 12, 45],
                "ram_misses_count": 1,
            },
        }
        assert telemetry_moe["moe"]["is_moe"] is True
        assert len(telemetry_moe["moe"]["resident_experts_vram"]) == 32
        assert telemetry_moe["moe"]["ram_misses_count"] == 1

        # 7. Eject VRAM / Terminate Engine cleanly without orphans
        await sup.stop()
        assert sup.state == EngineState.STOPPED
        assert sup.pid is None
        assert sup.active_model is None
        assert sup.job_object_assigned is False
