"""Pytest fixtures for CecioClaw E2E Test Suite."""

import os
import sys
import shutil
import tempfile
from pathlib import Path
import pytest
from starlette.testclient import TestClient

_THIS_DIR = Path(__file__).resolve().parent
_TEST_DIR = _THIS_DIR.parent
_ROOT_DIR = _TEST_DIR.parent
for p in (str(_TEST_DIR), str(_ROOT_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

try:
    import test as _std_test
    import e2e as _e2e
    _std_test.e2e = _e2e
    sys.modules["test.e2e"] = _e2e
except Exception:
    pass

from core.common.path_resolver import ROOT
from core.inference_monitor.app import app
from test.e2e.harness.contract_adapters import (

    ToolExecutionContext,
    SandboxSecurityGuard,
    ReferenceInferenceEngineSupervisor,
    get_supervisor_class,
)
from test.e2e.harness.mock_gguf import create_mock_gguf


@pytest.fixture(scope="session")
def web_station_client():
    """TestClient instance configured for CecioClaw Web Station on port 8055."""
    with TestClient(app, base_url="http://127.0.0.1:8055") as client:
        yield client


@pytest.fixture
def temp_models_dir(tmp_path):
    """Temporary models/ directory populated with synthetic GGUFs."""
    m_dir = tmp_path / "models"
    m_dir.mkdir(parents=True, exist_ok=True)

    # Seed with standard test GGUF models
    create_mock_gguf(
        m_dir / "spark-x2.6-4b.gguf",
        architecture="spark2_5",
        quantization="Q4_K_M",
        block_count=33,
        expert_count=0,
    )
    create_mock_gguf(
        m_dir / "qwen-35b-moe.gguf",
        architecture="qwen35MoE",
        quantization="Q4_K_M",
        block_count=48,
        expert_count=64,
    )
    return m_dir


@pytest.fixture
def temp_sandbox_fixture(tmp_path):
    """Temporary sandbox testbed with meta, workspace, sessions, and blackboard."""
    sb_id = "sb_test_e2e_01"
    sb_root = tmp_path / "sandboxes" / sb_id
    sb_root.mkdir(parents=True, exist_ok=True)

    ws = sb_root / "workspace"
    ws.mkdir(parents=True, exist_ok=True)

    sessions = sb_root / "sessions"
    sessions.mkdir(parents=True, exist_ok=True)

    blackboard = sb_root / "blackboard.md"
    blackboard.write_text("# Sandbox Blackboard\nIsolated content.\n", encoding="utf-8")

    meta = sb_root / "meta.json"
    meta.write_text('{"sandbox_id": "sb_test_e2e_01", "cloned_from": "RiccBot"}', encoding="utf-8")

    ctx = ToolExecutionContext(
        is_sandbox=True,
        sandbox_id=sb_id,
        workspace_dir=ws,
        agent_id="RiccBot",
    )
    return {
        "sandbox_id": sb_id,
        "root": sb_root,
        "workspace": ws,
        "sessions": sessions,
        "blackboard": blackboard,
        "meta": meta,
        "context": ctx,
    }


@pytest.fixture
def supervisor_instance(temp_models_dir):
    """Supervisor instance wired to temporary models directory."""
    cls = get_supervisor_class()
    return cls(port=8080, models_dir=temp_models_dir)
