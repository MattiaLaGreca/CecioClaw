"""Tier 4: Cold Start to Query Real-World Scenario."""

import pytest
from test.e2e.harness.contract_adapters import (
    ReferenceInferenceEngineSupervisor,
    ReferenceLocalLlamaProvider,
    SamplingProfile,
    EngineState,
)
from test.e2e.harness.dom_validator import DOMValidator


class TestScenarioColdStartToQuery:
    """End-to-End Scenario: Cold Start -> On-Demand Boot -> Turn Inference -> Unified Chat."""

    @pytest.mark.asyncio
    async def test_full_cold_start_to_query_workflow(self, tmp_path):
        # 1. Start from completely cold state (engine stopped, no resident model in VRAM)
        sup = ReferenceInferenceEngineSupervisor(port=8080)
        assert sup.state == EngineState.STOPPED
        assert sup.pid is None

        # 2. Incoming agent request triggers on-demand startup
        provider = ReferenceLocalLlamaProvider(sup)
        profile = SamplingProfile(enable_thinking=True, temperature=0.6, max_tokens=2048)

        messages = [
            {"role": "system", "content": "Sei un assistente AI."},
            {"role": "user", "content": "Calcola la traiettoria orbitale."},
        ]

        # 3. Complete inference turn
        resp = await provider.complete(messages, profile=profile)

        # 4. Verify supervisor is now ACTIVE with assigned PID and clean job object
        assert sup.state == EngineState.ACTIVE
        assert sup.pid is not None
        assert sup.job_object_assigned is True

        # 5. Verify system banner and CoT reasoning tags are present
        assert len(resp.system_banners) == 1
        assert "Motore locale avviato su richiesta" in resp.system_banners[0]
        assert resp.thinking is not None
        assert resp.thinking_tokens > 0

        # 6. Render in Unified Chat DOM format and validate DOM structure
        rendered_html = f"""
        <div class="chat-msg chat-msg--assistant" data-msg-id="msg_scenario_01">
            <blockquote class="chat-banner chat-banner--info">
                {resp.system_banners[0]}
            </blockquote>
            <details class="think-accordion" open="false">
                <summary class="think-summary">
                    <span class="think-icon">▼</span>
                    <span>Pensato per {resp.thinking_duration_s} secondi ({resp.thinking_tokens} token)</span>
                </summary>
                <div class="think-body">{resp.thinking}</div>
            </details>
            <div class="chat-content">{resp.content}</div>
            <div class="chat-footer">
                <span class="perf-metric">⚡ 24.5 tok/s</span>
                <span class="perf-metric">⏱️ TTFT: 110ms</span>
                <span class="perf-badge perf-badge--stop">stop</span>
            </div>
        </div>
        """
        dom_val = DOMValidator.validate_chat_message_html(rendered_html)
        assert dom_val["has_base_container"] is True
        assert dom_val["has_banner"] is True
        assert dom_val["has_think_accordion"] is True
        assert dom_val["think_duration_token_pattern"] is True
        assert dom_val["has_chat_content"] is True
        assert dom_val["has_chat_footer"] is True

        # 7. Clean termination at end of session
        await sup.stop()
        assert sup.state == EngineState.STOPPED
        assert sup.pid is None
