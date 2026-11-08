"""Feature 10: Modular Provider Subsystem (Tier 2 Boundary & Edge Cases)."""

import pytest
from test.e2e.harness.contract_adapters import (
    ProviderResponse,
    ReferenceLocalLlamaProvider,
    ReferenceInferenceEngineSupervisor,
)


class TestBoundary10ProviderExceptions:
    """Validate exception handling and error normalization in Providers."""

    def test_provider_response_empty_tool_calls(self):
        resp = ProviderResponse(content="Test", tool_calls=[])
        assert resp.tool_calls == []

    def test_provider_response_with_malformed_tool_call(self):
        resp = ProviderResponse(
            content="Tool call",
            tool_calls=[{"name": "test_tool", "arguments": "corrupted_non_json"}],
        )
        assert len(resp.tool_calls) == 1
        assert resp.tool_calls[0]["arguments"] == "corrupted_non_json"

    def test_provider_response_none_thinking(self):
        resp = ProviderResponse(content="Direct answer", thinking=None)
        rendered = resp.to_rendered_text()
        assert "<think>" not in rendered
        assert rendered == "Direct answer"

    @pytest.mark.asyncio
    async def test_provider_handles_empty_user_message(self):
        sup = ReferenceInferenceEngineSupervisor()
        provider = ReferenceLocalLlamaProvider(sup)
        resp = await provider.complete([{"role": "user", "content": ""}])
        assert isinstance(resp, ProviderResponse)

    def test_provider_response_usage_defaults_to_dict(self):
        resp = ProviderResponse(content="Ans")
        assert isinstance(resp.usage, dict)
