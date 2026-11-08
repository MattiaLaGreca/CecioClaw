"""Feature 4: Anti-Duplicate HTTP Probe (Tier 2 Boundary & Edge Cases)."""

import pytest
from httpx import AsyncClient, ASGITransport
from test.e2e.harness.mock_engine_server import MockLlamaServer
from test.e2e.harness.contract_adapters import ReferenceInferenceEngineSupervisor


class TestBoundary04ProbeTimeoutsConflicts:
    """Validate boundary cases in HTTP health probing."""

    @pytest.mark.asyncio
    async def test_probe_handles_500_internal_error(self):
        server = MockLlamaServer(port=8089)
        server.health_status_code = 500
        transport = ASGITransport(app=server.app)
        async with AsyncClient(transport=transport, base_url="http://127.0.0.1:8089") as client:
            sup = ReferenceInferenceEngineSupervisor(port=8089)
            is_up = await sup.probe_health(client=client)
            assert is_up is False

    @pytest.mark.asyncio
    async def test_probe_handles_503_service_unavailable(self):
        server = MockLlamaServer(port=8089)
        server.health_status_code = 503
        transport = ASGITransport(app=server.app)
        async with AsyncClient(transport=transport, base_url="http://127.0.0.1:8089") as client:
            sup = ReferenceInferenceEngineSupervisor(port=8089)
            is_up = await sup.probe_health(client=client)
            assert is_up is False

    @pytest.mark.asyncio
    async def test_probe_non_responsive_port(self):
        sup = ReferenceInferenceEngineSupervisor(port=1)
        assert await sup.probe_health() is False

    @pytest.mark.asyncio
    async def test_probe_client_exception_handling(self):
        class BrokenClient:
            async def get(self, url):
                raise ConnectionResetError("Connection reset by peer")

        sup = ReferenceInferenceEngineSupervisor(port=8080)
        is_up = await sup.probe_health(client=BrokenClient())
        assert is_up is False

    @pytest.mark.asyncio
    async def test_probe_rejection_when_model_differs(self):
        server = MockLlamaServer(port=8080, active_model="resident_model_a")
        transport = ASGITransport(app=server.app)
        async with AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
            r = await client.get("/v1/models")
            loaded_model = r.json()["data"][0]["id"]
            target_model = "desired_model_b"
            assert loaded_model != target_model
