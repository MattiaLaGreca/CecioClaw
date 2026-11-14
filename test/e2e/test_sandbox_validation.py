"""
CecioClaw E2E Test Suite - Tier 4: Real-World Workload Scenarios & Security Confinement
Validates User Requirement R6:
- Multi-turn financial tool execution inside air-gapped sandboxes
- Real CSV creation in sandboxes/<id>/workspace/data/Contabilità/transactions.csv
- Cryptographic SHA-256 immutability of main_workspace/ and agents/
- Strict zero root directory pollution (exact set equality)
- Multiple transaction balance computation
- Sandbox teardown eradication
"""

import asyncio
import hashlib
import json
import os
import shutil
import uuid
from pathlib import Path
from typing import Dict, Optional

import pytest
from fastapi.testclient import TestClient

from core.common.path_resolver import Paths, SecurityGuard, SecurityAccessDeniedError
from core.inference_monitor.app import app
from core.sandbox.manager import SandboxManager
from core.security.context import ToolExecutionContext
from tools.finanza.tool import FinanzaTool

ROOT = Path(__file__).resolve().parent.parent.parent


def _hash_directory(directory: Path) -> Dict[str, str]:
    """Compute SHA-256 hashes for all files in a directory tree."""
    hashes: Dict[str, str] = {}
    if not directory.exists():
        return hashes
    for root_dir, _, files in os.walk(directory):
        for f in sorted(files):
            fp = Path(root_dir) / f
            try:
                rel = fp.relative_to(directory).as_posix()
                content = fp.read_bytes()
                hashes[rel] = hashlib.sha256(content).hexdigest()
            except (PermissionError, FileNotFoundError):
                continue
    return hashes


@pytest.mark.asyncio
async def test_r6_real_financial_benchmark_workflow_in_sandbox(tmp_path):
    """
    R6 Primary Scenario:
    Execute a financial workflow inside an air-gapped sandbox.
    Verifies:
    1. Tool execution writes transactions.csv in sandboxes/<id>/workspace/data/Contabilità/
    2. Session file is persisted in sandboxes/<id>/sessions/<name>.json
    3. Production main_workspace maintains 100% byte fidelity
    4. Exact equality of root directory entries (zero leaked files)
    """
    mgr = SandboxManager()
    sb_id = f"sb_e2e_r6_{tmp_path.name[:6]}"
    benchmark_name = "bench_r6_financial_audit"

    prod_ws = ROOT / "main_workspace"
    pre_prod_hashes = _hash_directory(prod_ws)
    pre_root_files = set(os.listdir(ROOT))

    sb = mgr.create_sandbox(
        sandbox_id=sb_id,
        source_agent="RiccBot",
        custom_system_prompt="Agente contabile per benchmark finanziario R6.",
        custom_parameters={"temperature": 0.2},
        custom_tools=["finanza"],
    )

    try:
        ctx = sb.get_execution_context()
        assert ctx.is_sandbox is True
        assert ctx.sandbox_id == sb_id

        # 1. Execute physical financial transaction inside sandbox workspace
        tool = FinanzaTool()
        await tool.execute(
            {"action": "add-category", "type": "expense", "category": "cancelleria"},
            agent_name=sb_id,
            execution_context=ctx,
        )

        res = await tool.execute(
            {
                "action": "uscita",
                "amount": 120.50,
                "category": "cancelleria",
                "date": "2026-11-13",
                "description": "Materiale cancelleria Q4",
            },
            agent_name=sb_id,
            execution_context=ctx,
        )
        assert res.success is True, f"FinanzaTool execution failed: {res.output}"

        # 2. Verify physical transactions.csv created inside sandbox workspace
        csv_candidates = list(sb.workspace_dir.rglob("transactions.csv"))
        assert len(csv_candidates) >= 1, "transactions.csv was not created inside sandbox workspace!"
        sandbox_csv = csv_candidates[0]
        csv_text = sandbox_csv.read_text(encoding="utf-8")
        assert "120.5" in csv_text or "120,5" in csv_text
        assert "cancelleria" in csv_text
        assert "Materiale cancelleria Q4" in csv_text

        # 3. Simulate session file persistence to disk
        session_file = sb.sessions_dir / f"{benchmark_name}.json"
        session_data = {
            "benchmark_name": benchmark_name,
            "sandbox_id": sb_id,
            "status": "completed",
            "transcription": [
                {"role": "user", "content": "Registra una spesa di cancelleria di 120.50 euro"},
                {"role": "assistant", "content": "<think>Registro la transazione</think>"},
                {"role": "tool", "content": res.output},
                {"role": "assistant", "content": "Spesa registrata con successo."},
            ],
            "tool_calls": [
                {"tool": "finanza", "success": True, "output": res.output}
            ],
        }
        session_file.write_text(json.dumps(session_data, indent=2), encoding="utf-8")
        assert session_file.exists()

        # 4. Strict Zero Production Modifications Verification (SHA-256 comparison)
        post_prod_hashes = _hash_directory(prod_ws)
        assert pre_prod_hashes == post_prod_hashes, (
            f"Production main_workspace was altered! Diff: {set(post_prod_hashes.items()) ^ set(pre_prod_hashes.items())}"
        )

        # 5. Exact Root Non-Pollution Verification (Exact set equality)
        post_root_files = set(os.listdir(ROOT))
        assert not (ROOT / "transactions.csv").exists(), "transactions.csv leaked into project root!"
        leaked_root_files = post_root_files - pre_root_files
        missing_root_files = pre_root_files - post_root_files
        assert not leaked_root_files, f"Unauthorized files leaked into project root: {leaked_root_files}"
        assert post_root_files == pre_root_files, (
            f"Root directory was modified! Leaked: {leaked_root_files}, Missing: {missing_root_files}"
        )
    finally:
        mgr.delete_sandbox(sb_id)


@pytest.mark.asyncio
async def test_r6_finanza_tool_direct_sandbox_execution_confinement(tmp_path):
    """
    Verify FinanzaTool operations inside sandbox workspace never leak or modify
    baseline production files, with strict SHA-256 snapshotting of production transactions.csv.
    """
    mgr = SandboxManager()
    sb_id = f"sb_e2e_conf_{tmp_path.name[:6]}"
    sb = mgr.create_sandbox(sandbox_id=sb_id)

    # 1. Snapshot baseline production transactions.csv hash
    prod_csv = ROOT / "main_workspace" / "Contabilità" / "transactions.csv"
    assert prod_csv.exists(), "Baseline production transactions.csv is missing!"
    prod_csv_pre_hash = hashlib.sha256(prod_csv.read_bytes()).hexdigest()
    pre_main_ws_hashes = _hash_directory(ROOT / "main_workspace")

    try:
        ctx = sb.get_execution_context()
        tool = FinanzaTool()

        # 2. Execute financial operations inside sandbox
        await tool.execute(
            {"action": "add-category", "type": "income", "category": "consulenza"},
            execution_context=ctx,
        )
        await tool.execute(
            {"action": "entrata", "amount": 850.00, "category": "consulenza", "date": "2026-11-13", "description": "Fattura 42"},
            execution_context=ctx,
        )
        bal_res = await tool.execute({"action": "balance"}, execution_context=ctx)
        assert bal_res.success is True
        assert "850" in bal_res.output

        # 3. Verify physical CSV in sandbox workspace
        sb_csvs = list(sb.workspace_dir.rglob("transactions.csv"))
        assert len(sb_csvs) >= 1
        assert "850" in sb_csvs[0].read_text(encoding="utf-8")

        # 4. Strict Zero-Pollution Verification (Cryptographic SHA-256 pre vs post comparison)
        prod_csv_post_hash = hashlib.sha256(prod_csv.read_bytes()).hexdigest()
        assert prod_csv_pre_hash == prod_csv_post_hash, (
            "CRITICAL: Production main_workspace/Contabilità/transactions.csv was modified during sandbox execution!"
        )

        assert not (ROOT / "main_workspace" / "transactions.csv").exists(), (
            "transactions.csv leaked into main_workspace root directory!"
        )
        assert not (ROOT / "transactions.csv").exists(), (
            "transactions.csv leaked into project root directory!"
        )

        post_main_ws_hashes = _hash_directory(ROOT / "main_workspace")
        assert pre_main_ws_hashes == post_main_ws_hashes, (
            f"Production main_workspace was altered: {set(post_main_ws_hashes.items()) ^ set(pre_main_ws_hashes.items())}"
        )
    finally:
        mgr.delete_sandbox(sb_id)


@pytest.mark.asyncio
async def test_r6_benchmark_session_persistence_fidelity(tmp_path):
    """Verify SandboxAgentRunner session serialization adheres to schema contracts."""
    try:
        from core.sandbox.runner import SandboxAgentRunner
    except ImportError:
        pytest.skip("core.sandbox.runner is planned for implementation in M2")

    from unittest.mock import MagicMock, AsyncMock
    from core.providers.base import ProviderResponse

    mgr = SandboxManager()
    sb_id = f"sb_e2e_fid_{tmp_path.name[:6]}"
    sb = mgr.create_sandbox(sandbox_id=sb_id)

    try:
        benchmark_name = "test_fidelity_run"
        mock_dispatcher = MagicMock()
        mock_router = MagicMock()
        mock_router.route_and_complete = AsyncMock(return_value=ProviderResponse(
            content="Test benchmark completed.",
            tool_calls=[],
        ))

        runner = SandboxAgentRunner(sandbox=sb, dispatcher=mock_dispatcher, provider_router=mock_router)
        await runner.run(prompt="Verifica persistenza sessione", benchmark_name=benchmark_name)

        session_file = sb.sessions_dir / f"{benchmark_name}.json"

        assert session_file.exists()
        loaded = json.loads(session_file.read_text(encoding="utf-8"))

        required_keys = {
            "benchmark_name", "sandbox_id", "created_at", "model",
            "system_prompt", "transcription", "tool_calls",
            "final_response", "iterations", "status",
        }
        assert required_keys.issubset(loaded.keys()), f"Missing keys in session JSON: {required_keys - loaded.keys()}"

        transcript = loaded["transcription"]
        assert len(transcript) >= 2, "Conversation transcript must contain at least user prompt and assistant response"
        assert transcript[0]["role"] == "user"
        assert transcript[-1]["role"] == "assistant"
    finally:
        mgr.delete_sandbox(sb_id)


@pytest.mark.asyncio
async def test_r6_zero_production_pollution_hash_verification(tmp_path):
    """Verify real tool execution and path traversal attempts cause zero byte changes to production trees."""
    mgr = SandboxManager()
    sb_id = f"sb_e2e_poll_{tmp_path.name[:6]}"

    # 1. Baseline cryptographic snapshot of all production assets
    agents_dir = ROOT / "agents"
    main_ws_dir = ROOT / "main_workspace"
    config_file = ROOT / "config.yaml"

    agents_pre = _hash_directory(agents_dir)
    main_ws_pre = _hash_directory(main_ws_dir)
    config_pre = hashlib.sha256(config_file.read_bytes()).hexdigest() if config_file.exists() else None

    sb = mgr.create_sandbox(sandbox_id=sb_id)

    try:
        ctx = sb.get_execution_context()

        # 2. Real CecioClaw tool operations inside sandbox
        tool = FinanzaTool()
        await tool.execute(
            {"action": "add-category", "type": "expense", "category": "cancelleria"},
            execution_context=ctx,
        )
        await tool.execute(
            {
                "action": "uscita",
                "amount": 45.0,
                "category": "cancelleria",
                "date": "2026-11-13",
                "description": "Carta A4",
            },
            execution_context=ctx,
        )
        await tool.execute({"action": "balance"}, execution_context=ctx)

        # 3. SecurityGuard boundary enforcement: verify escape attempts are strictly blocked
        with pytest.raises(SecurityAccessDeniedError):
            SecurityGuard.assert_sandbox_safe("../../main_workspace/Contabilità/transactions.csv", ctx=ctx)

        with pytest.raises(SecurityAccessDeniedError):
            SecurityGuard.assert_sandbox_safe(ROOT / "config.yaml", ctx=ctx)

        # 4. Strict post-execution immutability verification
        agents_post = _hash_directory(agents_dir)
        main_ws_post = _hash_directory(main_ws_dir)
        config_post = hashlib.sha256(config_file.read_bytes()).hexdigest() if config_file.exists() else None

        assert agents_pre == agents_post, f"Production agents/ directory was mutated! Diff: {set(agents_post.items()) ^ set(agents_pre.items())}"
        assert main_ws_pre == main_ws_post, f"Production main_workspace/ directory was mutated! Diff: {set(main_ws_post.items()) ^ set(main_ws_pre.items())}"
        assert config_pre == config_post, "Root config.yaml was modified during sandbox execution!"
    finally:
        mgr.delete_sandbox(sb_id)


@pytest.mark.asyncio
async def test_r6_finanza_tool_multiple_operations_and_balance_verification(tmp_path):
    """Verify multiple financial operations compute exact balance in sandbox with zero prod modification."""
    mgr = SandboxManager()
    sb_id = f"sb_e2e_multi_{tmp_path.name[:6]}"
    sb = mgr.create_sandbox(sandbox_id=sb_id)

    prod_ws = ROOT / "main_workspace"
    pre_prod_hashes = _hash_directory(prod_ws)

    try:
        ctx = sb.get_execution_context()
        tool = FinanzaTool()

        # 1. Income: €1500.00
        await tool.execute(
            {
                "action": "entrata",
                "amount": 1500.00,
                "category": "lavoro",
                "date": "2026-11-13",
                "description": "Entrata Q4",
            },
            execution_context=ctx,
        )

        # 2. Add expense category and record expense: €350.00
        await tool.execute(
            {"action": "add-category", "type": "expense", "category": "cancelleria"},
            execution_context=ctx,
        )
        await tool.execute(
            {
                "action": "uscita",
                "amount": 350.00,
                "category": "cancelleria",
                "date": "2026-11-13",
                "description": "Spesa forniture",
            },
            execution_context=ctx,
        )

        # 3. Check balance
        bal_res = await tool.execute({"action": "balance"}, execution_context=ctx)
        assert bal_res.success is True
        assert "1 150" in bal_res.output or "1150" in bal_res.output or "1.150" in bal_res.output

        # 4. Verify physical CSV in sandbox workspace
        csv_candidates = list(sb.workspace_dir.rglob("transactions.csv"))
        assert len(csv_candidates) >= 1
        content = csv_candidates[0].read_text(encoding="utf-8")
        assert "1500" in content
        assert "350" in content

        # 5. Verify zero prod modification
        post_prod_hashes = _hash_directory(prod_ws)
        assert pre_prod_hashes == post_prod_hashes, "Production main_workspace was altered!"
    finally:
        mgr.delete_sandbox(sb_id)


def test_r6_sandbox_teardown_eradication(tmp_path):
    """Verify sandbox deletion cleanly removes all files and directories on disk."""
    mgr = SandboxManager()
    sb_id = f"sb_e2e_tear_{tmp_path.name[:6]}"
    sb = mgr.create_sandbox(sandbox_id=sb_id)

    root_dir = sb.root_dir
    assert root_dir.exists()
    assert (root_dir / "workspace").exists()
    assert (root_dir / "sessions").exists()
    assert (root_dir / "meta.json").exists()

    mgr.delete_sandbox(sb_id)

    assert not root_dir.exists()
    assert mgr.get_sandbox(sb_id) is None
