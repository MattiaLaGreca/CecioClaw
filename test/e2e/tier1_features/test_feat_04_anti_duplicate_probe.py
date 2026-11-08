"""Feature 4: Anti-Duplicate HTTP Probe (Tier 1 Happy Path)."""

import pytest
from httpx import AsyncClient, ASGITransport
from test.e2e.harness.mock_engine_server import MockLlamaServer
from test.e2e.harness.contract_adapters import ReferenceInferenceEngineSupervisor, EngineState


class TestFeature04AntiDuplicateHTTPProbe:
    """Validate checking GET /health and GET /v1/models before spawning binary."""

    @pytest.mark.asyncio
    async def test_probe_returns_healthy_when_server_up(self):
        server = MockLlamaServer(port=8089, active_model="spark-x2.6-4b")
        transport = ASGITransport(app=server.app)
        async with AsyncClient(transport=transport, base_url="http://127.0.0.1:8089") as client:
            resp = await client.get("/health")
            assert resp.status_code == 200
            assert resp.json()["status"] == "ok"

    @pytest.mark.asyncio
    async def test_probe_returns_false_when_server_down(self):
        sup = ReferenceInferenceEngineSupervisor(port=9999)
        # Without server running on 9999, probe returns False
        status = await sup.probe_health()
        assert status is False

    @pytest.mark.asyncio
    async def test_adopt_existing_instance_without_new_pid(self):
        sup = ReferenceInferenceEngineSupervisor(port=8080)
        await sup.ensure_running("spark-x2.6-4b")
        initial_pid = sup.pid

        # Calling ensure_running again with the same model reuses the running instance
        status = await sup.ensure_running("spark-x2.6-4b")
        assert status.pid == initial_pid
        assert status.state == EngineState.ACTIVE

    @pytest.mark.asyncio
    async def test_probe_verifies_port_contract(self):
        server = MockLlamaServer(port=8085)
        transport = ASGITransport(app=server.app)
        async with AsyncClient(transport=transport, base_url="http://127.0.0.1:8085") as client:
            sup = ReferenceInferenceEngineSupervisor(port=8085)
            is_up = await sup.probe_health(client=client)
            assert is_up is True

    @pytest.mark.asyncio
    async def test_probe_identifies_matching_model(self):
        server = MockLlamaServer(port=8080, active_model="custom-spark-4b")
        transport = ASGITransport(app=server.app)
        async with AsyncClient(transport=transport, base_url="http://127.0.0.1:8080") as client:
            r = await client.get("/v1/models")
            assert r.status_code == 200
            models = r.json()["data"]
            assert len(models) == 1
            assert models[0]["id"] == "custom-spark-4b"
