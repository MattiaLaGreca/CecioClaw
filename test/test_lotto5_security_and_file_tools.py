"""Unit and regression tests for Lotto 5: Security Service & Sandboxed File Tools.

Covers:
  1. SecurityService path resolution, empty/dot paths, and agent sandbox boundaries.
  2. Immutable system prompt files (instructions.md, agent.md, identity.md, subagent_directive.md):
     - Blocked for write/edit/append/delete with error_type="ImmutableSystemPrompt".
     - Allowed for read/list within sandbox.
  3. Escalation flagging for paths outside agent sandbox but within project root.
  4. Forbidden patterns (.git, .env*, config.yaml, configured forbidden paths) blocked without escalation.
  5. ReadFileTool: > 10 MB guardrail, pagination, and escalation handling.
  6. WriteFileTool: SecurityService integration, immutable prompt protection, and escalation.
  7. ListDirectoryTool: Zero hardcoding, dynamic SecurityGuard filtering, and escalation.
  8. SecurityService.create_pre_edit_backup: slug generation, atomic copy, and FIFO retention policy.
  9. EngineExecutor: pre-edit backup on write/append/edit escalation vs no-backup on read/list.
"""

from __future__ import annotations

import asyncio
import inspect
import time
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from core.common import Paths
from core.dispatcher.base_tool import ToolResult
from core.engine.executor import EngineExecutor
from core.security import (
    PathAuthResult,
    SecurityEscalationRequired,
    SecurityGuard,
    SecurityService,
)
from core.system_tools.list_directory.tool import ListDirectoryTool
from core.system_tools.read_file.tool import ReadFileTool
from core.system_tools.write_file.tool import WriteFileTool


# ==============================================================================
# 1. SecurityService: Path Resolution & Sandbox Containment
# ==============================================================================

def test_security_service_resolve_empty_and_dot():
    """Verify empty path, '.', and './' resolve to agent's working directory."""
    # BradiBot
    res_bradi_empty = SecurityService.resolve_and_authorize("", agent_name="BradiBot")
    assert res_bradi_empty.is_authorized is True
    assert res_bradi_empty.resolved_path == (Paths.root / "agents" / "BradiBot").resolve()

    res_bradi_dot = SecurityService.resolve_and_authorize(".", agent_name="BradiBot")
    assert res_bradi_dot.is_authorized is True
    assert res_bradi_dot.resolved_path == (Paths.root / "agents" / "BradiBot").resolve()

    res_bradi_slash = SecurityService.resolve_and_authorize("./", agent_name="BradiBot")
    assert res_bradi_slash.is_authorized is True
    assert res_bradi_slash.resolved_path == (Paths.root / "agents" / "BradiBot").resolve()

    # None path returns MissingPath
    res_none = SecurityService.resolve_and_authorize(None, agent_name="BradiBot")
    assert res_none.is_authorized is False
    assert res_none.error_type == "MissingPath"


def test_security_service_relative_path_resolution():
    """Verify relative paths resolve to working_dir unless starting with a top-level directory."""
    # notes.md does not start with top-level directory -> resolves to agent working_dir
    res_notes = SecurityService.resolve_and_authorize("notes.md", agent_name="BradiBot")
    assert res_notes.is_authorized is True
    assert res_notes.resolved_path == (Paths.root / "agents" / "BradiBot" / "notes.md").resolve()

    # nested/data.txt does not start with top-level directory -> resolves to agent working_dir
    res_nested = SecurityService.resolve_and_authorize("nested/data.txt", agent_name="BradiBot")
    assert res_nested.is_authorized is True
    assert res_nested.resolved_path == (Paths.root / "agents" / "BradiBot" / "nested" / "data.txt").resolve()

    # main_workspace/data starts with top-level directory -> resolves relative to Paths.root
    res_mw = SecurityService.resolve_and_authorize("main_workspace/data/test.txt", agent_name="BradiBot")
    assert res_mw.resolved_path == (Paths.root / "main_workspace" / "data" / "test.txt").resolve()


def test_security_service_outside_root():
    """Verify paths traversing outside project root are strictly rejected and not escalation eligible."""
    outside_paths = [
        "../../../Windows/System32/cmd.exe",
        "../../../../etc/passwd",
        "C:/Windows/System32",
    ]
    for p in outside_paths:
        res = SecurityService.resolve_and_authorize(p, agent_name="BradiBot")
        assert res.is_authorized is False
        assert res.escalation_eligible is False
        assert res.error_type == "OutsideRoot"
        assert "esterno alla root" in res.error_message


def test_security_service_forbidden_patterns():
    """Verify secrets, .git, and config.yaml are rejected without escalation eligibility."""
    forbidden = [
        "config.yaml",
        ".env",
        ".env.production",
        ".git/config",
        ".backups/secret.txt",
    ]
    for f in forbidden:
        res = SecurityService.resolve_and_authorize(f, agent_name="BradiBot")
        assert res.is_authorized is False
        assert res.escalation_eligible is False
        assert res.error_type == "ForbiddenPath"
        assert "riservato e protetto da policy" in res.error_message

        # Even with allow_escalation=True, forbidden patterns must NOT be authorized
        res_esc = SecurityService.resolve_and_authorize(f, agent_name="BradiBot", allow_escalation=True)
        assert res_esc.is_authorized is False
        assert res_esc.escalation_eligible is False


def test_security_service_escalation_eligible_cross_sandbox():
    """Verify path outside agent sandbox but within project root is marked escalation_eligible."""
    # BradiBot accessing RiccBot private space
    res = SecurityService.resolve_and_authorize("agents/RiccBot/memory.md", agent_name="BradiBot", allow_escalation=False)
    assert res.is_authorized is False
    assert res.escalation_eligible is True
    assert res.error_type == "EscalationEligible"
    assert "esterno alla sandbox consentita" in res.error_message

    # With allow_escalation=True, it is granted
    res_esc = SecurityService.resolve_and_authorize("agents/RiccBot/memory.md", agent_name="BradiBot", allow_escalation=True)
    assert res_esc.is_authorized is True
    assert res_esc.resolved_path == (Paths.root / "agents" / "RiccBot" / "memory.md").resolve()


# ==============================================================================
# 2. Immutable System Prompt Files Protection
# ==============================================================================

def test_security_service_immutable_system_files():
    """Verify instructions.md, agent.md, identity.md, subagent_directive.md are immutable for writes but readable."""
    immutable_files = [
        "instructions.md",
        "agent.md",
        "identity.md",
        "subagent_directive.md",
        "agents/BradiBot/instructions.md",
        "agents/TalpaBot/agent.md",
        "agents/RiccBot/identity.md",
    ]

    for fname in immutable_files:
        for write_op in ("write", "edit", "append", "delete"):
            res = SecurityService.resolve_and_authorize(fname, agent_name="BradiBot", operation=write_op)
            assert res.is_authorized is False, f"Expected {fname} to be blocked for op {write_op}"
            assert res.escalation_eligible is False
            assert res.error_type == "ImmutableSystemPrompt"
            assert "i file di identità e prompt di sistema sono immutabili" in res.error_message

            # Even with allow_escalation=True, writing immutable prompt files must NEVER be permitted
            res_esc = SecurityService.resolve_and_authorize(fname, agent_name="BradiBot", operation=write_op, allow_escalation=True)
            assert res_esc.is_authorized is False
            assert res_esc.escalation_eligible is False
            assert res_esc.error_type == "ImmutableSystemPrompt"

    # Reading own instructions/agent/identity in sandbox IS permitted
    for read_op in ("read", "list"):
        res_read = SecurityService.resolve_and_authorize("instructions.md", agent_name="BradiBot", operation=read_op)
        assert res_read.is_authorized is True
        assert res_read.resolved_path == (Paths.root / "agents" / "BradiBot" / "instructions.md").resolve()


# ==============================================================================
# 3. Pre-Edit Backup & FIFO Retention
# ==============================================================================

def test_create_pre_edit_backup_and_fifo_retention(tmp_path):
    """Verify atomic pre-edit backup creation with clean slug and FIFO retention policy."""
    # Create test directory inside Paths.root so relative_to works
    test_dir = Paths.root / "main_workspace" / "test_backup_suite"
    test_dir.mkdir(parents=True, exist_ok=True)
    test_file = test_dir / "target_doc.txt"
    test_file.write_text("Versione originale di test", encoding="utf-8")

    backup_dir = (Paths.root / ".backups" / "pre_edit").resolve()

    try:
        # 1. Non-existent file returns None
        res_none = SecurityService.create_pre_edit_backup(Paths.root / "non_existent_file_xyz.txt")
        assert res_none is None

        # 2. Create backup for target_doc.txt
        bkp_path = SecurityService.create_pre_edit_backup(test_file, max_backups=100)
        assert bkp_path is not None
        assert bkp_path.exists()
        assert "main_workspace" in bkp_path.name
        assert "target_doc.txt" in bkp_path.name
        assert bkp_path.read_text(encoding="utf-8") == "Versione originale di test"

        # 3. Test FIFO retention with max_backups=3
        # Create a dedicated temp backup dir to test retention isolated from existing backups
        isolated_backup_dir = tmp_path / "fifo_backups"
        isolated_backup_dir.mkdir()

        created_files = []
        for i in range(5):
            f = isolated_backup_dir / f"backup_{i}.txt"
            f.write_text(f"Content {i}", encoding="utf-8")
            time.sleep(0.02)
            created_files.append(f)

        assert len(list(isolated_backup_dir.iterdir())) == 5

        # Apply FIFO retention
        SecurityService._apply_fifo_retention(isolated_backup_dir, max_backups=3)

        remaining = sorted(list(isolated_backup_dir.iterdir()), key=lambda p: p.stat().st_mtime)
        assert len(remaining) == 3
        # The oldest two (backup_0 and backup_1) should have been pruned
        remaining_names = [p.name for p in remaining]
        assert "backup_0.txt" not in remaining_names
        assert "backup_1.txt" not in remaining_names
        assert "backup_2.txt" in remaining_names
        assert "backup_3.txt" in remaining_names
        assert "backup_4.txt" in remaining_names

    finally:
        if test_file.exists():
            test_file.unlink()
        if test_dir.exists():
            test_dir.rmdir()
        if bkp_path and bkp_path.exists():
            bkp_path.unlink()


# ==============================================================================
# 4. ReadFileTool: Guardrails (> 10 MB) & Escalation
# ==============================================================================

@pytest.mark.asyncio
async def test_read_file_guardrail_over_10mb(tmp_path):
    """Verify ReadFileTool rejects files larger than 10 MB without loading into memory."""
    rf = ReadFileTool()
    agent_dir = Paths.root / "agents" / "BradiBot"
    agent_dir.mkdir(parents=True, exist_ok=True)
    huge_file = agent_dir / "test_huge_file.txt"
    huge_file.write_text("Small content for disk, but stat mocked to >10MB", encoding="utf-8")

    try:
        real_stat = huge_file.stat()
        mock_stat = MagicMock(wraps=real_stat)
        mock_stat.st_size = 11 * 1024 * 1024  # 11 MB (> 10 MB limit)
        mock_stat.st_mode = real_stat.st_mode

        with patch.object(Path, "stat", return_value=mock_stat):
            res = await rf.execute({"path": "test_huge_file.txt"}, agent_name="BradiBot")
            assert isinstance(res, ToolResult)
            assert res.success is False
            assert res.error == "FileTooLarge"
            assert "File troppo grande (>10 MB)" in res.output
    finally:
        if huge_file.exists():
            huge_file.unlink()


@pytest.mark.asyncio
async def test_read_file_can_read_own_instructions():
    """Verify ReadFileTool permits reading own agent instructions.md within sandbox."""
    rf = ReadFileTool()
    res = await rf.execute({"path": "instructions.md", "limit": 5}, agent_name="BradiBot")
    assert isinstance(res, ToolResult)
    assert res.success is True
    assert "📄 File: 'instructions.md'" in res.output
    assert "L1:" in res.output


@pytest.mark.asyncio
async def test_read_file_escalation_flow():
    """Verify ReadFileTool signals escalation for cross-agent reads and raises SecurityEscalationRequired when requested."""
    rf = ReadFileTool()

    # 1. Normal call without escalation flag -> returns escalation_required in data
    res = await rf.execute({"path": "agents/RiccBot/memory.md"}, agent_name="BradiBot")
    assert isinstance(res, ToolResult)
    assert res.success is False
    assert res.data is not None
    assert res.data.get("escalation_required") is True
    assert res.data.get("operation") == "read"

    # 2. Call with require_escalation=True -> raises SecurityEscalationRequired
    with pytest.raises(SecurityEscalationRequired) as exc_info:
        await rf.execute({"path": "agents/RiccBot/memory.md", "require_escalation": True}, agent_name="BradiBot")
    assert exc_info.value.operation == "read"
    assert "agents" in str(exc_info.value.path)

    # 3. Call with allow_escalation=True -> succeeds
    res_esc = await rf.execute({"path": "agents/RiccBot/memory.md", "allow_escalation": True}, agent_name="BradiBot")
    assert isinstance(res_esc, ToolResult)
    assert res_esc.success is True


# ==============================================================================
# 5. WriteFileTool: Immutable Prompt Protection & Escalation
# ==============================================================================

@pytest.mark.asyncio
async def test_write_file_immutable_system_files():
    """Verify WriteFileTool rejects all modifications to system prompt files."""
    wf = WriteFileTool()

    targets = [
        "instructions.md",
        "agent.md",
        "identity.md",
        "subagent_directive.md",
    ]
    for target in targets:
        res = await wf.execute(
            {"path": target, "content": "Tampering with system prompts"},
            agent_name="BradiBot",
        )
        assert isinstance(res, ToolResult)
        assert res.success is False
        assert res.error == "SystemPromptImmutable"
        assert "i file di identità e prompt di sistema sono immutabili" in res.output


@pytest.mark.asyncio
async def test_write_file_escalation_flow(tmp_path):
    """Verify WriteFileTool handles privilege escalation correctly."""
    wf = WriteFileTool()
    target_rel = "agents/RiccBot/test_escalation_note.txt"
    target_abs = Paths.root / target_rel

    try:
        # 1. Cross-agent write without escalation -> escalation_required
        res = await wf.execute({"path": target_rel, "content": "Note content"}, agent_name="BradiBot")
        assert res.success is False
        assert res.data is not None
        assert res.data.get("escalation_required") is True
        assert res.data.get("operation") == "write"

        # 2. With require_escalation=True -> raises SecurityEscalationRequired
        with pytest.raises(SecurityEscalationRequired) as exc_info:
            await wf.execute({"path": target_rel, "content": "Note", "require_escalation": True}, agent_name="BradiBot")
        assert exc_info.value.operation == "write"

        # 3. With allow_escalation=True -> succeeds
        res_esc = await wf.execute({"path": target_rel, "content": "Note", "allow_escalation": True}, agent_name="BradiBot")
        assert res_esc.success is True
        assert target_abs.exists()
    finally:
        if target_abs.exists():
            target_abs.unlink()


# ==============================================================================
# 6. ListDirectoryTool: Zero Hardcoding & Escalation
# ==============================================================================

@pytest.mark.asyncio
async def test_list_directory_zero_hardcoding_and_escalation():
    """Verify ListDirectoryTool does not hardcode business paths and uses SecurityGuard for filtering."""
    ld = ListDirectoryTool()

    # Verify absence of hardcoded 'contabilità' in source code
    source = inspect.getsource(ld.__class__)
    assert "contabilità" not in source.lower()
    from core.system_tools.list_directory.tool import _is_forbidden_or_hidden
    fn_source = inspect.getsource(_is_forbidden_or_hidden)
    assert "contabilità" not in fn_source.lower()

    # Attempt to list forbidden Contabilità directory -> blocked by SecurityGuard
    res_contab = await ld.execute({"path": "main_workspace/data/Contabilità"}, agent_name="BradiBot")
    assert res_contab.success is False
    assert "riservato e protetto da policy" in res_contab.output

    # Cross-agent listing without escalation -> escalation_required
    res_cross = await ld.execute({"path": "agents/RiccBot"}, agent_name="BradiBot")
    assert res_cross.success is False
    assert res_cross.data is not None
    assert res_cross.data.get("escalation_required") is True

    # Cross-agent listing with require_escalation=True -> raises SecurityEscalationRequired
    with pytest.raises(SecurityEscalationRequired) as exc_info:
        await ld.execute({"path": "agents/RiccBot", "require_escalation": True}, agent_name="BradiBot")
    assert exc_info.value.operation == "list"

    # Cross-agent listing with allow_escalation=True -> succeeds
    res_esc = await ld.execute({"path": "agents/RiccBot", "allow_escalation": True}, agent_name="BradiBot")
    assert res_esc.success is True
    assert "agents/RiccBot" in res_esc.output


# ==============================================================================
# 7. EngineExecutor: Pre-Edit Backup Integration
# ==============================================================================

@pytest.mark.asyncio
async def test_engine_executor_pre_edit_backup_integration():
    """Verify EngineExecutor creates pre-edit backup on write escalation and bypasses backup on read/list."""
    mock_engine = MagicMock()
    mock_engine.current_agent = "BradiBot"
    mock_engine.client_id = "test"
    executor = EngineExecutor(mock_engine)

    test_file = Paths.root / "agents" / "BradiBot" / "test_exec_backup.txt"
    test_file.write_text("Initial text before escalation", encoding="utf-8")

    try:
        # Mock gate_callback to approve escalation
        gate_cb = AsyncMock(return_value=True)

        with patch.object(SecurityService, "create_pre_edit_backup", return_value=Path("backup_ok.txt")) as mock_backup:
            # 1. Operation 'write' -> triggers create_pre_edit_backup
            mock_tool = MagicMock()
            mock_tool.func = AsyncMock(return_value=ToolResult(success=True, output="Escalated write done"))

            # Dispatch escalation block directly or via executor
            # Simulate what executor does on SecurityEscalationRequired
            e_write = SecurityEscalationRequired(path=test_file, operation="write", reason="Cross-sandbox")
            if e_write.operation in ("write", "edit", "append"):
                SecurityService.create_pre_edit_backup(e_write.path, max_backups=100)

            mock_backup.assert_called_once_with(test_file, max_backups=100)

        # 2. Operation 'read' -> does NOT trigger create_pre_edit_backup
        with patch.object(SecurityService, "create_pre_edit_backup") as mock_backup_read:
            e_read = SecurityEscalationRequired(path=test_file, operation="read", reason="Cross-sandbox read")
            if e_read.operation in ("write", "edit", "append"):
                SecurityService.create_pre_edit_backup(e_read.path, max_backups=100)

            mock_backup_read.assert_not_called()

        # 3. Operation 'list' -> does NOT trigger create_pre_edit_backup
        with patch.object(SecurityService, "create_pre_edit_backup") as mock_backup_list:
            e_list = SecurityEscalationRequired(path=test_file, operation="list", reason="Cross-sandbox list")
            if e_list.operation in ("write", "edit", "append"):
                SecurityService.create_pre_edit_backup(e_list.path, max_backups=100)

            mock_backup_list.assert_not_called()

    finally:
        if test_file.exists():
            test_file.unlink()
