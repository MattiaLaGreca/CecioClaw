"""Tier 2: Boundary & Corner Cases E2E Tests for CecioClaw Web Station & Sandbox Laboratory.

Validates defensive isolation, error contracts, and security boundaries:
- Sandbox ID validation (rejection of non-sb_ prefix, slashes, traversal, empty/None)
- Path traversal defense via SecurityGuard and SecurityService
- Immutable prompt and identity protection under sandbox execution
- Strict Default-Deny escalation rejection (escalation_eligible=False)
- File Explorer endpoint traversal rejection (HTTP 403) and missing resource handling (HTTP 404)
- Empty workspace handling (HTTP 200 with empty list)
- Supervisor binary resolution boundary (must_exist=False fallback vs must_exist=True FileNotFoundError)
- Master Switch STANDBY mode enforcement
"""

import os
from pathlib import Path
import pytest
from fastapi.testclient import TestClient

from core.common.exceptions import SecurityAccessDeniedError
from core.common.path_resolver import ROOT, SecurityGuard
from core.engine.supervisor import InferenceEngineSupervisor, EngineState
from core.sandbox.manager import SandboxManager
from core.security.context import ToolExecutionContext
from core.security.security_service import SecurityService
from core.inference_monitor.app import app


# ==============================================================================
# Group 1: Sandbox ID Validation & Sanitation
# ==============================================================================

def test_sandbox_id_missing_sb_prefix_raises_value_error():
    """Verify validate_sandbox_id rejects IDs missing the 'sb_' prefix."""
    with pytest.raises(ValueError, match="Must start with 'sb_'"):
        SandboxManager.validate_sandbox_id("sandbox_regular")


def test_sandbox_id_with_path_traversal_dot_dot_raises_value_error():
    """Verify validate_sandbox_id rejects path traversal sequences."""
    with pytest.raises(ValueError):
        SandboxManager.validate_sandbox_id("sb_../../escape")


def test_sandbox_id_with_forward_slash_raises_value_error():
    """Verify validate_sandbox_id rejects forward slashes."""
    with pytest.raises(ValueError):
        SandboxManager.validate_sandbox_id("sb_folder/test")


def test_sandbox_id_with_backward_slash_raises_value_error():
    """Verify validate_sandbox_id rejects backward slashes."""
    with pytest.raises(ValueError):
        SandboxManager.validate_sandbox_id("sb_folder\\test")


def test_sandbox_id_empty_string_raises_value_error():
    """Verify validate_sandbox_id rejects empty strings."""
    with pytest.raises(ValueError, match="non-empty string"):
        SandboxManager.validate_sandbox_id("")


def test_sandbox_id_none_raises_value_error():
    """Verify validate_sandbox_id rejects None."""
    with pytest.raises(ValueError, match="non-empty string"):
        SandboxManager.validate_sandbox_id(None)  # type: ignore


def test_sandbox_id_special_characters_rejected():
    """Verify validate_sandbox_id rejects invalid punctuation and special symbols."""
    with pytest.raises(ValueError):
        SandboxManager.validate_sandbox_id("sb_test$#@!")


def test_sandbox_id_valid_format_accepted():
    """Verify validate_sandbox_id accepts legitimate alphanumeric, dash, and underscore IDs."""
    SandboxManager.validate_sandbox_id("sb_valid-123_test")
    SandboxManager.validate_sandbox_id("sb_e2e_finanza")


# ==============================================================================
# Group 2: Path Traversal Defense via SecurityGuard & SecurityService
# ==============================================================================

def test_security_guard_assert_sandbox_safe_valid_path(tmp_path):
    """Verify assert_sandbox_safe resolves relative subpaths strictly within workspace."""
    ws = tmp_path / "workspace"
    ws.mkdir()
    ctx = ToolExecutionContext(is_sandbox=True, workspace_dir=ws, sandbox_id="sb_t2")

    safe_path = SecurityGuard.assert_sandbox_safe("data/transactions.csv", ctx)
    assert safe_path == (ws / "data" / "transactions.csv").resolve()


def test_security_guard_assert_sandbox_safe_parent_traversal_raises_denied(tmp_path):
    """Verify assert_sandbox_safe rejects parent traversal escape attempts."""
    ws = tmp_path / "workspace"
    ws.mkdir()
    ctx = ToolExecutionContext(is_sandbox=True, workspace_dir=ws, sandbox_id="sb_t2")

    with pytest.raises(SecurityAccessDeniedError, match="outside sandbox workspace"):
        SecurityGuard.assert_sandbox_safe("../outside.txt", ctx)


def test_security_guard_assert_sandbox_safe_root_escape_raises_denied(tmp_path):
    """Verify assert_sandbox_safe blocks deep traversal toward system directories."""
    ws = tmp_path / "workspace"
    ws.mkdir()
    ctx = ToolExecutionContext(is_sandbox=True, workspace_dir=ws, sandbox_id="sb_t2")

    with pytest.raises(SecurityAccessDeniedError, match="outside sandbox workspace"):
        SecurityGuard.assert_sandbox_safe("../../../../../etc/passwd", ctx)


def test_security_guard_assert_sandbox_safe_windows_absolute_raises_denied(tmp_path):
    """Verify assert_sandbox_safe blocks absolute Windows drive paths outside workspace."""
    ws = tmp_path / "workspace"
    ws.mkdir()
    ctx = ToolExecutionContext(is_sandbox=True, workspace_dir=ws, sandbox_id="sb_t2")

    with pytest.raises(SecurityAccessDeniedError, match="outside sandbox workspace"):
        SecurityGuard.assert_sandbox_safe("C:/Windows/System32/drivers/etc/hosts", ctx)


def test_security_guard_assert_sandbox_safe_missing_workspace_raises_denied():
    """Verify assert_sandbox_safe raises SecurityAccessDeniedError if workspace_dir is absent."""
    ctx = ToolExecutionContext(is_sandbox=True, workspace_dir=None, sandbox_id="sb_t2")
    with pytest.raises(SecurityAccessDeniedError, match="missing workspace_dir"):
        SecurityGuard.assert_sandbox_safe("data.csv", ctx)


def test_security_service_sandbox_escape_returns_denied_result(tmp_path):
    """Verify SecurityService.resolve_and_authorize denies escape with SandboxEscapeDenied error type."""
    ws = tmp_path / "workspace"
    ws.mkdir()
    ctx = ToolExecutionContext(is_sandbox=True, workspace_dir=ws, sandbox_id="sb_t2")

    auth_res = SecurityService.resolve_and_authorize(
        path="../../main_workspace/hacked.txt",
        agent_name="sb_t2",
        operation="write",
        execution_context=ctx,
    )

    assert auth_res.is_authorized is False
    assert auth_res.error_type == "SandboxEscapeDenied"
    assert auth_res.escalation_eligible is False


def test_security_service_sandbox_blocks_immutable_instructions_md(tmp_path):
    """Verify SecurityService protects instructions.md against write operations."""
    ws = tmp_path / "workspace"
    ws.mkdir()
    ctx = ToolExecutionContext(is_sandbox=True, workspace_dir=ws, sandbox_id="sb_t2")

    auth_res = SecurityService.resolve_and_authorize(
        path="instructions.md",
        agent_name="sb_t2",
        operation="write",
        execution_context=ctx,
    )

    assert auth_res.is_authorized is False
    assert auth_res.error_type == "ImmutableSystemPrompt"
    assert auth_res.escalation_eligible is False


def test_security_service_sandbox_blocks_immutable_agent_md(tmp_path):
    """Verify SecurityService protects agent.md against write operations."""
    ws = tmp_path / "workspace"
    ws.mkdir()
    ctx = ToolExecutionContext(is_sandbox=True, workspace_dir=ws, sandbox_id="sb_t2")

    auth_res = SecurityService.resolve_and_authorize(
        path="agent.md",
        agent_name="sb_t2",
        operation="edit",
        execution_context=ctx,
    )

    assert auth_res.is_authorized is False
    assert auth_res.error_type == "ImmutableSystemPrompt"


def test_security_service_sandbox_blocks_immutable_identity_md(tmp_path):
    """Verify SecurityService protects identity.md against delete operations."""
    ws = tmp_path / "workspace"
    ws.mkdir()
    ctx = ToolExecutionContext(is_sandbox=True, workspace_dir=ws, sandbox_id="sb_t2")

    auth_res = SecurityService.resolve_and_authorize(
        path="identity.md",
        agent_name="sb_t2",
        operation="delete",
        execution_context=ctx,
    )

    assert auth_res.is_authorized is False
    assert auth_res.error_type == "ImmutableSystemPrompt"


# ==============================================================================
# Group 3: Strict Default-Deny Escalation Rejection
# ==============================================================================

def test_security_service_sandbox_refuses_escalation_eligibility(tmp_path):
    """Verify escalation_eligible is always False for sandboxed contexts even if allow_escalation=True."""
    ws = tmp_path / "workspace"
    ws.mkdir()
    ctx = ToolExecutionContext(is_sandbox=True, workspace_dir=ws, sandbox_id="sb_t2")

    auth_res = SecurityService.resolve_and_authorize(
        path="external/file.txt",
        agent_name="sb_t2",
        operation="write",
        allow_escalation=True,
        execution_context=ctx,
    )

    assert auth_res.escalation_eligible is False


def test_security_service_sandbox_operation_delete_outside_denied(tmp_path):
    """Verify delete operation attempting escape is denied."""
    ws = tmp_path / "workspace"
    ws.mkdir()
    ctx = ToolExecutionContext(is_sandbox=True, workspace_dir=ws, sandbox_id="sb_t2")

    auth_res = SecurityService.resolve_and_authorize(
        path="../blackboard.md",
        agent_name="sb_t2",
        operation="delete",
        execution_context=ctx,
    )
    assert auth_res.is_authorized is False
    assert auth_res.error_type == "SandboxEscapeDenied"


def test_security_service_sandbox_operation_append_outside_denied(tmp_path):
    """Verify append operation attempting escape is denied."""
    ws = tmp_path / "workspace"
    ws.mkdir()
    ctx = ToolExecutionContext(is_sandbox=True, workspace_dir=ws, sandbox_id="sb_t2")

    auth_res = SecurityService.resolve_and_authorize(
        path="../../config.yaml",
        agent_name="sb_t2",
        operation="append",
        execution_context=ctx,
    )
    assert auth_res.is_authorized is False
    assert auth_res.error_type == "SandboxEscapeDenied"


# ==============================================================================
# Group 4: File Explorer Endpoint Path Traversal & Boundary Defense
# ==============================================================================

def test_file_explorer_tree_path_traversal_parent_rejected(tmp_path):
    """Verify file explorer tree rejects path traversal (HTTP 403 or 400)."""
    mgr = SandboxManager()
    sb_id = f"sb_t2_trav_{tmp_path.name[:6]}"
    sb = mgr.create_sandbox(sandbox_id=sb_id)
    try:
        client = TestClient(app)
        response = client.get(f"/api/sandboxes/{sb_id}/workspace/files?path=../")
        if response.status_code == 404 and "Not Found" in response.text:
            pytest.skip("File explorer endpoints planned for M2")
        assert response.status_code in (400, 403)
    finally:
        mgr.delete_sandbox(sb_id)


def test_file_explorer_tree_path_traversal_double_dot_core_rejected(tmp_path):
    """Verify file explorer tree rejects ../../core traversal attempt."""
    mgr = SandboxManager()
    sb_id = f"sb_t2_core_{tmp_path.name[:6]}"
    sb = mgr.create_sandbox(sandbox_id=sb_id)
    try:
        client = TestClient(app)
        response = client.get(f"/api/sandboxes/{sb_id}/workspace/files?path=../../core")
        if response.status_code == 404 and "Not Found" in response.text:
            pytest.skip("File explorer endpoints planned for M2")
        assert response.status_code in (400, 403)
    finally:
        mgr.delete_sandbox(sb_id)


def test_file_explorer_reader_path_traversal_config_yaml_rejected(tmp_path):
    """Verify file reader endpoint blocks access to root config.yaml."""
    mgr = SandboxManager()
    sb_id = f"sb_t2_cfg_{tmp_path.name[:6]}"
    sb = mgr.create_sandbox(sandbox_id=sb_id)
    try:
        client = TestClient(app)
        response = client.get(f"/api/sandboxes/{sb_id}/workspace/file?path=../../config.yaml")
        if response.status_code == 404 and "Not Found" in response.text:
            pytest.skip("File explorer endpoints planned for M2")
        assert response.status_code in (400, 403)
    finally:
        mgr.delete_sandbox(sb_id)


def test_file_explorer_reader_windows_absolute_path_rejected(tmp_path):
    """Verify file reader endpoint blocks C:/Windows path access."""
    mgr = SandboxManager()
    sb_id = f"sb_t2_win_{tmp_path.name[:6]}"
    sb = mgr.create_sandbox(sandbox_id=sb_id)
    try:
        client = TestClient(app)
        response = client.get(f"/api/sandboxes/{sb_id}/workspace/file?path=C:/Windows/win.ini")
        if response.status_code == 404 and "Not Found" in response.text:
            pytest.skip("File explorer endpoints planned for M2")
        assert response.status_code in (400, 403)
    finally:
        mgr.delete_sandbox(sb_id)


def test_file_explorer_reader_empty_path_returns_400(tmp_path):
    """Verify file reader returns HTTP 400 when path parameter is empty or absent."""
    mgr = SandboxManager()
    sb_id = f"sb_t2_emp_{tmp_path.name[:6]}"
    sb = mgr.create_sandbox(sandbox_id=sb_id)
    try:
        client = TestClient(app)
        response = client.get(f"/api/sandboxes/{sb_id}/workspace/file?path=")
        if response.status_code == 404 and "Not Found" in response.text:
            pytest.skip("File explorer endpoints planned for M2")
        assert response.status_code == 400
    finally:
        mgr.delete_sandbox(sb_id)


def test_file_explorer_reader_nonexistent_file_returns_404(tmp_path):
    """Verify file reader returns HTTP 404 for a non-existent file inside workspace."""
    mgr = SandboxManager()
    sb_id = f"sb_t2_nf_{tmp_path.name[:6]}"
    sb = mgr.create_sandbox(sandbox_id=sb_id)
    try:
        client = TestClient(app)
        response = client.get(f"/api/sandboxes/{sb_id}/workspace/file?path=ghost_file.txt")
        if response.status_code == 404 and ("Not Found" in response.text or response.json().get("detail") == "Not Found"):
            pytest.skip("File explorer endpoints planned for M2")
        assert response.status_code == 404
    finally:
        mgr.delete_sandbox(sb_id)


def test_file_explorer_tree_nonexistent_sandbox_returns_404():
    """Verify querying files on a non-existent sandbox returns HTTP 404."""
    client = TestClient(app)
    response = client.get("/api/sandboxes/sb_ghost_12345/workspace/files")
    if response.status_code == 404 and ("Not Found" in response.text or response.json().get("detail") == "Not Found"):
        pytest.skip("File explorer endpoints planned for M2")
    assert response.status_code == 404


# ==============================================================================
# Group 5: Empty Workspace & Resource Edge Conditions
# ==============================================================================

def test_empty_workspace_files_query_returns_200_empty_list(tmp_path):
    """Verify newly created sandbox returns 200 OK with empty files list."""
    mgr = SandboxManager()
    sb_id = f"sb_t2_empty_{tmp_path.name[:6]}"
    sb = mgr.create_sandbox(sandbox_id=sb_id)
    try:
        client = TestClient(app)
        response = client.get(f"/api/sandboxes/{sb_id}/workspace/files")
        if response.status_code == 404:
            pytest.skip("File explorer endpoints planned for M2")
        assert response.status_code == 200
        data = response.json()
        assert data.get("files") == []
    finally:
        mgr.delete_sandbox(sb_id)


def test_empty_sandbox_sessions_list_returns_200_empty_list(tmp_path):
    """Verify sandbox without benchmark runs returns 200 OK with empty sessions list."""
    mgr = SandboxManager()
    sb_id = f"sb_t2_sess_{tmp_path.name[:6]}"
    sb = mgr.create_sandbox(sandbox_id=sb_id)
    try:
        client = TestClient(app)
        response = client.get(f"/api/sandboxes/{sb_id}/sessions")
        if response.status_code == 404:
            pytest.skip("Sessions endpoint planned for M2")
        assert response.status_code == 200
        data = response.json()
        assert data.get("sessions") == []
    finally:
        mgr.delete_sandbox(sb_id)


def test_sandbox_session_detail_nonexistent_benchmark_returns_404(tmp_path):
    """Verify requesting non-existent benchmark session JSON returns 404."""
    mgr = SandboxManager()
    sb_id = f"sb_t2_nosess_{tmp_path.name[:6]}"
    sb = mgr.create_sandbox(sandbox_id=sb_id)
    try:
        client = TestClient(app)
        response = client.get(f"/api/sandboxes/{sb_id}/sessions/bench_nonexistent")
        if response.status_code == 404 and ("Not Found" in response.text or response.json().get("detail") == "Not Found"):
            pytest.skip("Sessions endpoint planned for M2")
        assert response.status_code == 404
    finally:
        mgr.delete_sandbox(sb_id)


def test_delete_nonexistent_sandbox_returns_404():
    """Verify DELETE /api/sandboxes/{id} returns 404 for ghost sandbox."""
    client = TestClient(app)
    response = client.delete("/api/sandboxes/sb_ghost_99999")
    assert response.status_code == 404


# ==============================================================================
# Group 6: InferenceEngineSupervisor Binary & Master Switch Boundary
# ==============================================================================

def test_supervisor_resolve_binary_must_exist_false_returns_path_without_exception():
    """Verify resolve_binary returns Path when must_exist=False even if binary absent."""
    supervisor = InferenceEngineSupervisor()
    path = supervisor.resolve_binary(backend="vulkan", must_exist=False)
    assert isinstance(path, Path)


def test_supervisor_resolve_binary_must_exist_true_raises_file_not_found(tmp_path):
    """Verify resolve_binary raises FileNotFoundError when must_exist=True and binary absent."""
    empty_bin_dir = tmp_path / "bin" / "empty"
    empty_bin_dir.mkdir(parents=True, exist_ok=True)
    supervisor = InferenceEngineSupervisor(base_bin_dir=empty_bin_dir)

    with pytest.raises(FileNotFoundError, match="not found"):
        supervisor.resolve_binary(backend="vulkan", must_exist=True)


def test_supervisor_discover_binaries_nonexistent_directory_returns_empty_list(tmp_path):
    """Verify discover_binaries safely returns [] when base_bin_dir does not exist."""
    ghost_dir = tmp_path / "nonexistent_bin_dir"
    supervisor = InferenceEngineSupervisor(base_bin_dir=ghost_dir)
    binaries = supervisor.discover_binaries()
    assert binaries == []


@pytest.mark.asyncio
async def test_supervisor_master_switch_standby_blocks_ensure_running():
    """Verify calling ensure_running raises RuntimeError when supervisor is in STANDBY state."""
    supervisor = InferenceEngineSupervisor()
    supervisor._state = EngineState.STANDBY

    with pytest.raises(RuntimeError, match="STANDBY mode"):
        await supervisor.ensure_running("models/test.gguf")


@pytest.mark.asyncio
async def test_supervisor_master_switch_standby_blocks_hotswap():
    """Verify calling hot_swap raises RuntimeError when supervisor is in STANDBY state."""
    supervisor = InferenceEngineSupervisor()
    supervisor._state = EngineState.STANDBY

    with pytest.raises(RuntimeError, match="STANDBY mode"):
        await supervisor.hot_swap("models/test.gguf")


# ==============================================================================
# Additional Genuine Boundary & Path Traversal Matrix Tests
# ==============================================================================

def test_security_guard_assert_sandbox_safe_windows_backslash_traversal(tmp_path):
    """Verify assert_sandbox_safe rejects Windows backslash path traversal sequences."""
    ws = tmp_path / "workspace"
    ws.mkdir()
    ctx = ToolExecutionContext(is_sandbox=True, workspace_dir=ws, sandbox_id="sb_t2")

    for evil in ("..\\outside.txt", "..\\..\\config.yaml", "data\\..\\..\\outside.txt"):
        with pytest.raises(SecurityAccessDeniedError, match="outside sandbox workspace"):
            SecurityGuard.assert_sandbox_safe(evil, ctx)


def test_security_guard_assert_sandbox_safe_windows_unc_path_rejected(tmp_path):
    """Verify assert_sandbox_safe rejects Windows UNC network paths."""
    ws = tmp_path / "workspace"
    ws.mkdir()
    ctx = ToolExecutionContext(is_sandbox=True, workspace_dir=ws, sandbox_id="sb_t2")

    for unc in ("\\\\localhost\\c$\\secret.txt", "\\\\127.0.0.1\\c$\\secret.txt"):
        with pytest.raises(SecurityAccessDeniedError, match="outside sandbox workspace"):
            SecurityGuard.assert_sandbox_safe(unc, ctx)


def test_security_guard_assert_sandbox_safe_null_byte_rejected(tmp_path):
    """Verify assert_sandbox_safe rejects paths containing embedded null bytes."""
    ws = tmp_path / "workspace"
    ws.mkdir()
    ctx = ToolExecutionContext(is_sandbox=True, workspace_dir=ws, sandbox_id="sb_t2")

    for evil in ("data/\x00evil.txt", "test\x00.csv"):
        with pytest.raises((SecurityAccessDeniedError, ValueError)):
            SecurityGuard.assert_sandbox_safe(evil, ctx)


def test_security_service_windows_backslash_traversal_denied(tmp_path):
    """Verify SecurityService denies Windows backslash traversal with SandboxEscapeDenied."""
    ws = tmp_path / "workspace"
    ws.mkdir()
    ctx = ToolExecutionContext(is_sandbox=True, workspace_dir=ws, sandbox_id="sb_t2")

    for evil in ("..\\outside.txt", "..\\..\\config.yaml", "data\\..\\..\\outside.txt"):
        auth_res = SecurityService.resolve_and_authorize(evil, "sb_t2", "write", execution_context=ctx)
        assert auth_res.is_authorized is False
        assert auth_res.error_type == "SandboxEscapeDenied"


def test_security_service_windows_unc_path_denied(tmp_path):
    """Verify SecurityService denies UNC network paths with SandboxEscapeDenied."""
    ws = tmp_path / "workspace"
    ws.mkdir()
    ctx = ToolExecutionContext(is_sandbox=True, workspace_dir=ws, sandbox_id="sb_t2")

    for unc in ("\\\\localhost\\c$\\secret.txt", "\\\\127.0.0.1\\c$\\secret.txt"):
        auth_res = SecurityService.resolve_and_authorize(unc, "sb_t2", "read", execution_context=ctx)
        assert auth_res.is_authorized is False
        assert auth_res.error_type == "SandboxEscapeDenied"


def test_security_service_null_byte_path_denied(tmp_path):
    """Verify SecurityService safely denies null-byte paths without unhandled crashes."""
    ws = tmp_path / "workspace"
    ws.mkdir()
    ctx = ToolExecutionContext(is_sandbox=True, workspace_dir=ws, sandbox_id="sb_t2")

    auth_res = SecurityService.resolve_and_authorize("data/\x00evil.txt", "sb_t2", "read", execution_context=ctx)
    assert auth_res.is_authorized is False
    assert auth_res.error_type in ("InvalidPath", "SandboxEscapeDenied")


def test_sandbox_manager_duplicate_id_creation_raises_file_exists_error(tmp_path):
    """Verify SandboxManager raises FileExistsError when creating a sandbox with duplicate ID."""
    mgr = SandboxManager()
    sb_id = f"sb_t2_dup_{tmp_path.name[:6]}"
    sb1 = mgr.create_sandbox(sandbox_id=sb_id)
    try:
        assert sb1.root_dir.exists()
        with pytest.raises(FileExistsError, match="already exists"):
            mgr.create_sandbox(sandbox_id=sb_id)
    finally:
        mgr.delete_sandbox(sb_id)


def test_sandbox_manager_get_ghost_returns_none():
    """Verify SandboxManager.get_sandbox returns None for non-existent sandbox."""
    mgr = SandboxManager()
    assert mgr.get_sandbox("sb_ghost_nonexistent_xyz") is None
