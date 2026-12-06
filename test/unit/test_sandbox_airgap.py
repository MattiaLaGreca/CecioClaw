"""Unit tests for Milestone 2: Hermetic Air-Gapped Sandbox & Default-Deny Boundary."""

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch
import pytest

from core.common.exceptions import SecurityAccessDeniedError, ValidationError
from core.common.paths import Paths
from core.security.security_guard import SecurityGuard

from core.security.context import ToolExecutionContext
from core.system_tools.esplora_cartella.tool import EsploraCartellaTool as ListDirectoryTool
from core.system_tools.leggi_file.tool import LeggiFileTool as ReadFileTool
from core.system_tools.scrivi_file.tool import ScriviFileTool as WriteFileTool


# ─── 1. ToolExecutionContext Tests ──────────────────────────────────────────

class TestToolExecutionContext:
    def test_default_production_context(self):
        """Default context should not be in sandbox mode."""
        ctx = ToolExecutionContext()
        assert ctx.is_sandbox is False
        assert ctx.sandbox_id is None
        assert ctx.workspace_dir is None

    def test_sandbox_context_initialization(self, tmp_path):
        """Sandbox context correctly encapsulates sandbox_id and workspace directory."""
        workspace = tmp_path / "sandboxes" / "sbx_test_01" / "workspace"
        workspace.mkdir(parents=True)
        ctx = ToolExecutionContext(
            is_sandbox=True,
            sandbox_id="sbx_test_01",
            workspace_dir=workspace,
            agent_id="test_agent"
        )
        assert ctx.is_sandbox is True
        assert ctx.sandbox_id == "sbx_test_01"
        assert ctx.workspace_dir == workspace.resolve()


# ─── 2. Default-Deny Sandbox Boundary Tests ─────────────────────────────────

class TestSecurityGuardSandboxBoundary:
    def test_safe_path_inside_sandbox_workspace(self, tmp_path):
        """Files inside the sandbox workspace directory must resolve successfully."""
        workspace = tmp_path / "sandboxes" / "sbx_01" / "workspace"
        workspace.mkdir(parents=True)
        ctx = ToolExecutionContext(is_sandbox=True, sandbox_id="sbx_01", workspace_dir=workspace)

        target = workspace / "data" / "input.csv"
        target.parent.mkdir()
        target.touch()

        resolved = SecurityGuard.assert_sandbox_safe(target, ctx)
        assert resolved == target.resolve()

    def test_relative_path_traversal_blocked(self, tmp_path):
        """Relative path traversal ('../../') attempting to escape sandbox is blocked."""
        workspace = tmp_path / "sandboxes" / "sbx_01" / "workspace"
        workspace.mkdir(parents=True)
        ctx = ToolExecutionContext(is_sandbox=True, sandbox_id="sbx_01", workspace_dir=workspace)

        escapes = [
            workspace / ".." / "meta.json",
            workspace / ".." / ".." / "agents",
            workspace / ".." / ".." / "config.yaml",
            "../../Windows/System32",
        ]
        for escape in escapes:
            with pytest.raises(SecurityAccessDeniedError) as exc_info:
                SecurityGuard.assert_sandbox_safe(escape, ctx)
            assert "outside sandbox workspace" in str(exc_info.value).lower() or "accesso negato" in str(exc_info.value).lower()

    def test_absolute_external_path_blocked(self, tmp_path):
        """Absolute external system or repository paths are blocked by default."""
        workspace = tmp_path / "sandboxes" / "sbx_01" / "workspace"
        workspace.mkdir(parents=True)
        ctx = ToolExecutionContext(is_sandbox=True, sandbox_id="sbx_01", workspace_dir=workspace)

        external_paths = [
            Path("C:/Windows/System32/cmd.exe"),
            Paths.root / "config.yaml",
            Paths.root / "agents" / "BradiBot" / "memory.md",
        ]
        for ep in external_paths:
            with pytest.raises(SecurityAccessDeniedError):
                SecurityGuard.assert_sandbox_safe(ep, ctx)

    def test_symlink_escape_blocked(self, tmp_path):
        """Symlink located inside workspace but pointing outside is resolved and rejected."""
        workspace = tmp_path / "sandboxes" / "sbx_01" / "workspace"
        workspace.mkdir(parents=True)
        outside_file = tmp_path / "secret.txt"
        outside_file.write_text("secret")

        symlink = workspace / "link_to_outside"
        try:
            symlink.symlink_to(outside_file)
        except (OSError, NotImplementedError):
            pytest.skip("Symlink creation not supported in current environment/permissions")

        ctx = ToolExecutionContext(is_sandbox=True, sandbox_id="sbx_01", workspace_dir=workspace)
        with pytest.raises(SecurityAccessDeniedError):
            SecurityGuard.assert_sandbox_safe(symlink, ctx)


# ─── 3. Production Memory & Blackboard Immutability ─────────────────────────

class TestProductionStateImmutability:
    def test_production_memory_read_and_write_strictly_forbidden(self, tmp_path):
        """Sandbox operations cannot touch agents/*/memory.md."""
        workspace = tmp_path / "sandboxes" / "sbx_01" / "workspace"
        workspace.mkdir(parents=True)
        ctx = ToolExecutionContext(is_sandbox=True, sandbox_id="sbx_01", workspace_dir=workspace)

        memory_path = Paths.root / "agents" / "BradiBot" / "memory.md"
        with pytest.raises(SecurityAccessDeniedError):
            SecurityGuard.assert_sandbox_safe(memory_path, ctx)

    def test_production_blackboard_strictly_forbidden(self, tmp_path):
        """Sandbox operations cannot touch main_workspace/_context/minimal/blackboard.md."""
        workspace = tmp_path / "sandboxes" / "sbx_01" / "workspace"
        workspace.mkdir(parents=True)
        ctx = ToolExecutionContext(is_sandbox=True, sandbox_id="sbx_01", workspace_dir=workspace)

        bb_path = Paths.root / "main_workspace" / "_context" / "minimal" / "blackboard.md"
        with pytest.raises(SecurityAccessDeniedError):
            SecurityGuard.assert_sandbox_safe(bb_path, ctx)


# ─── 4. Tool Execution Context Interception ─────────────────────────────────

class TestToolInterceptionUnderSandbox:
    @pytest.mark.asyncio
    async def test_read_file_tool_confined_to_workspace(self, tmp_path):
        """ReadFileTool rejects any path outside workspace."""
        workspace = tmp_path / "sandboxes" / "sbx_01" / "workspace"
        workspace.mkdir(parents=True)
        (workspace / "sample.txt").write_text("sandbox content")

        tool = ReadFileTool()
        ctx = ToolExecutionContext(is_sandbox=True, sandbox_id="sbx_01", workspace_dir=workspace)

        # Permitted access
        result = await tool.execute({"path": "sample.txt"}, execution_context=ctx)
        assert "sandbox content" in result

        # Blocked access
        result_blocked = await tool.execute({"path": "../../config.yaml"}, execution_context=ctx)
        assert "negato" in result_blocked.lower() or "denied" in result_blocked.lower()

    @pytest.mark.asyncio
    async def test_write_file_tool_confined_to_workspace(self, tmp_path):
        """WriteFileTool writes only inside sandbox workspace."""
        workspace = tmp_path / "sandboxes" / "sbx_01" / "workspace"
        workspace.mkdir(parents=True)
        tool = WriteFileTool()
        ctx = ToolExecutionContext(is_sandbox=True, sandbox_id="sbx_01", workspace_dir=workspace)

        await tool.execute({"path": "test.txt", "content": "hello"}, execution_context=ctx)
        assert (workspace / "test.txt").read_text() == "hello"

        blocked = await tool.execute({"path": "../external.txt", "content": "leak"}, execution_context=ctx)
        assert "negato" in blocked.lower() or "denied" in blocked.lower()
        assert not (workspace.parent / "external.txt").exists()

    @pytest.mark.asyncio
    async def test_list_directory_tool_confined_to_workspace(self, tmp_path):
        """ListDirectoryTool lists only inside sandbox workspace and blocks outside."""
        workspace = tmp_path / "sandboxes" / "sbx_01" / "workspace"
        workspace.mkdir(parents=True)
        (workspace / "inner.txt").write_text("inner content")

        tool = ListDirectoryTool()
        ctx = ToolExecutionContext(is_sandbox=True, sandbox_id="sbx_01", workspace_dir=workspace)

        # Permitted access
        result = await tool.execute({"path": "."}, execution_context=ctx)
        assert "inner.txt" in str(result)

        # Blocked access
        result_blocked = await tool.execute({"path": "../../"}, execution_context=ctx)
        assert "negato" in str(result_blocked).lower() or "denied" in str(result_blocked).lower()


# ─── 5. Minimal Workspace Seeding ───────────────────────────────────────────

class TestMinimalWorkspaceSeeding:
    def test_new_sandbox_starts_empty_or_minimal(self, tmp_path):
        """Newly created sandbox workspace starts clean without complex synthetic data."""
        workspace = tmp_path / "sandboxes" / "sbx_new" / "workspace"
        Paths.resolve_workspace("sbx_new", base_dir=tmp_path / "sandboxes")
        assert workspace.exists()
        files = list(workspace.iterdir())
        assert len(files) == 0 or all(f.name.startswith(".") for f in files)


# ─── 6. Paths.resolve_workspace Confinement ─────────────────────────────────

class TestPathsResolveWorkspaceConfinement:
    """Ensure Paths.resolve_workspace strictly adheres to default-deny in sandbox mode."""

    def test_paths_resolve_workspace_safe_subpaths(self, tmp_path):
        """Relative subpaths inside workspace resolve cleanly to canonical locations."""
        workspace = tmp_path / "sandboxes" / "sbx_res_01" / "workspace"
        workspace.mkdir(parents=True)
        ctx = ToolExecutionContext(is_sandbox=True, sandbox_id="sbx_res_01", workspace_dir=workspace)

        assert Paths.resolve_workspace("", ctx=ctx) == workspace.resolve()
        assert Paths.resolve_workspace(".", ctx=ctx) == workspace.resolve()
        assert Paths.resolve_workspace("sub/data.txt", ctx=ctx) == (workspace / "sub" / "data.txt").resolve()

    def test_paths_resolve_workspace_rejects_traversal(self, tmp_path):
        """Relative path traversals escape attempts raise SecurityAccessDeniedError."""
        workspace = tmp_path / "sandboxes" / "sbx_res_01" / "workspace"
        workspace.mkdir(parents=True)
        ctx = ToolExecutionContext(is_sandbox=True, sandbox_id="sbx_res_01", workspace_dir=workspace)

        traversals = [
            "..",
            "../",
            "../../",
            "../../../../config.yaml",
            "subdir/../../config.yaml",
            "subdir/../..",
        ]
        for t in traversals:
            with pytest.raises(SecurityAccessDeniedError):
                Paths.resolve_workspace(t, ctx=ctx)

    def test_paths_resolve_workspace_rejects_absolute_and_unc_paths(self, tmp_path):
        """External absolute system and UNC network share paths are blocked."""
        workspace = tmp_path / "sandboxes" / "sbx_res_01" / "workspace"
        workspace.mkdir(parents=True)
        ctx = ToolExecutionContext(is_sandbox=True, sandbox_id="sbx_res_01", workspace_dir=workspace)

        escapes = [
            Path("C:/Windows/System32"),
            Paths.root / "config.yaml",
            Paths.root / "agents" / "BradiBot" / "memory.md",
            "\\\\localhost\\c$",
            "//127.0.0.1/c$",
        ]
        for esc in escapes:
            with pytest.raises(SecurityAccessDeniedError):
                Paths.resolve_workspace(esc, ctx=ctx)

    def test_paths_resolve_workspace_missing_workspace_dir_raises(self):
        """Sandbox context missing workspace_dir raises SecurityAccessDeniedError."""
        ctx = ToolExecutionContext(is_sandbox=True, sandbox_id="sbx_res_01", workspace_dir=None)
        with pytest.raises(SecurityAccessDeniedError):
            Paths.resolve_workspace("data.txt", ctx=ctx)



# ─── 7. Sandbox Agent Cloning Validation ────────────────────────────────────

class TestSandboxAgentCloningValidation:
    """Ensure SandboxManager.clone_agent_profile strictly validates source agent existence."""

    def test_clone_nonexistent_agent_raises_keyerror(self, tmp_path):
        """Attempting to clone an unknown agent name raises ValidationError."""
        from core.sandbox.manager import SandboxManager
        mgr = SandboxManager(sandboxes_dir=tmp_path / "sandboxes")
        with pytest.raises(ValidationError) as exc_info:
            mgr.clone_agent_profile("NonExistentAgent999", sandbox_id="sbx_val_01")
        assert "does not exist" in str(exc_info.value).lower()

    def test_clone_wildcard_placeholder_raises_keyerror(self, tmp_path):
        """Attempting to clone the '<agent_name>' wildcard template raises ValidationError."""
        from core.sandbox.manager import SandboxManager
        mgr = SandboxManager(sandboxes_dir=tmp_path / "sandboxes")
        with pytest.raises(ValidationError) as exc_info:
            mgr.clone_agent_profile("<agent_name>", sandbox_id="sbx_val_01")
        assert "does not exist" in str(exc_info.value).lower()

    def test_clone_valid_agent_succeeds(self, tmp_path):
        """Cloning a configured agent profile returns complete isolated metadata."""
        from core.sandbox.manager import SandboxManager
        mgr = SandboxManager(sandboxes_dir=tmp_path / "sandboxes")
        profile = mgr.clone_agent_profile("BradiBot", sandbox_id="sbx_val_02")
        assert profile["cloned_from"] == "BradiBot"
        assert profile["name"] == "BradiBot_sbx_val_02"
        assert profile["working_dir"] == "sandboxes/sbx_val_02/workspace"
        assert profile["shared_dirs"] == []

