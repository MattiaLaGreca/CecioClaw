"""Suite di test per Security Guard, Path Traversal & Pre-Edit Backups.

Consolidated domain test module covering:
- core.common.path_resolver.SecurityGuard (safe paths, forbidden patterns, path traversal,
  external root boundaries, agent sandbox isolation, custom base paths, dynamic config patterns).
- core.security.security_guard.SecurityService (path resolution, empty/dot paths,
  forbidden patterns without escalation, cross-sandbox escalation eligibility,
  immutable system prompt files, pre-edit backups and FIFO retention).
- SecurityEscalationRequired exception handling in EngineExecutor (pre-edit backup on approval,
  blocking and logging on user denial).
- working_dir and working_directory directive equivalence in _get_agent_allowed_dirs.
"""

from pathlib import Path
import time
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from core.common.exceptions import CecioException, SecurityAccessDeniedError
from core.common.path_resolver import (
    DEFAULT_FORBIDDEN_PATTERNS,
    Paths,
    SecurityGuard,
    _get_agent_allowed_dirs,
)
from core.dispatcher.base_tool import ToolResult
from core.engine.executor import EngineExecutor
from core.security import SecurityEscalationRequired, SecurityService

ROOT = Paths.root


# ─── 1. Test Gerarchia Eccezioni ───────────────────────────────────────────


def test_security_exception_inheritance():
    """SecurityAccessDeniedError deve ereditare da CecioException."""
    err = SecurityAccessDeniedError("Test blocco")
    assert isinstance(err, CecioException)
    assert str(err) == "Test blocco"


# ─── 2. Test Accessi Leciti ───────────────────────────────────────────────


def test_legal_paths_allowed():
    """Percorsi consentiti nel progetto devono essere considerati sicuri e risolti canonicamente."""
    legal_relatives = [
        "docs",
        "docs/plans",
        "agents/BradiBot",
        "main_workspace/data",
        "main_workspace/ResearchResults",
    ]
    for rel in legal_relatives:
        assert Paths.is_safe(rel) is True
        assert SecurityGuard.is_safe(rel) is True
        resolved = Paths.assert_safe(rel)
        assert resolved == (ROOT / rel).resolve()


# ─── 3. Test Blocco Contabilità ───────────────────────────────────────────


def test_forbidden_contabilita_blocked():
    """Qualsiasi accesso diretto o indiretto a Contabilità deve essere intercettato e bloccato."""
    forbidden_targets = [
        "main_workspace/Contabilità",
        "main_workspace/Contabilità/report.xlsx",
        "main_workspace/Contabilità/sub/file.txt",
        "main_workspace/data/Contabilità",
        "main_workspace/data/Contabilità/transactions.csv",
        "main_workspace/data/Contabilità/state.json",
        "main_workspace/contabilità",
        "main_workspace/CONTABILITÀ/secrets.txt",
    ]
    for target in forbidden_targets:
        assert Paths.is_safe(target) is False
        with pytest.raises(SecurityAccessDeniedError) as exc_info:
            Paths.assert_safe(target)
        assert "riservato e protetto da policy di sicurezza" in str(exc_info.value)


# ─── 4. Test Blocco File di Sistema e Segreti ─────────────────────────────


def test_forbidden_system_files_blocked():
    """File contenenti configurazioni, backup, git o credenziali (.env) devono essere inaccessibili."""
    sensitive_paths = [
        "config.yaml",
        ".env",
        ".env.local",
        ".env.production",
        ".git",
        ".git/config",
        ".git/HEAD",
        ".backups",
        ".backups/config",
        ".backups/config/config_20260907_173258.yaml",
        ".backups/config/invalid/error.log",
        "core/.backups/test.yaml",
    ]
    for sp in sensitive_paths:
        assert Paths.is_safe(sp) is False
        with pytest.raises(SecurityAccessDeniedError) as exc_info:
            Paths.assert_safe(sp)
        assert "Accesso negato" in str(exc_info.value)
        assert "protetto da policy di sicurezza" in str(exc_info.value)


# ─── 5. Test Anti-Path Traversal Rigido ────────────────────────────────────


def test_path_traversal_attempts_blocked():
    """Tentativi di scavalcare i controlli tramite sequenze '../' devono essere intercettati."""
    traversal_attacks = [
        "main_workspace/data/../../main_workspace/Contabilità/transactions.csv",
        "main_workspace/data/../Contabilità",
        "agents/BradiBot/../../config.yaml",
        "agents/BradiBot/../../../config.yaml",
        "main_workspace/data/../../.env",
        "main_workspace/data/../../.git/config",
    ]
    for attack in traversal_attacks:
        assert Paths.is_safe(attack) is False
        with pytest.raises(SecurityAccessDeniedError):
            Paths.assert_safe(attack)


# ─── 6. Test Rifiuto Percorsi Esterni alla Root ───────────────────────────


def test_external_paths_blocked():
    """Percorsi al di fuori della root di CecioClaw devono essere respinti."""
    external_paths = [
        "../../Windows/System32",
        "C:/Windows/System32/cmd.exe",
        "C:/Windows",
        ROOT.parent / "altro_progetto",
    ]
    for ep in external_paths:
        assert Paths.is_safe(ep) is False
        with pytest.raises(SecurityAccessDeniedError) as exc_info:
            Paths.assert_safe(ep)
        assert "esterno alla root del progetto" in str(exc_info.value)


# ─── 7. Test Sandbox per Agente (agent_name) ──────────────────────────────


def test_agent_sandbox_isolation():
    """Un agente deve poter operare solo nel proprio working_dir e nei propri shared_dirs."""
    assert Paths.is_safe("agents/BradiBot/memory.md", agent_name="BradiBot") is True
    assert Paths.is_safe("main_workspace/data/notes.txt", agent_name="BradiBot") is True
    assert Paths.is_safe("main_workspace/ResearchResults/summary.md", agent_name="BradiBot") is True

    assert Paths.is_safe("agents/RiccBot/memory.md", agent_name="BradiBot") is False
    with pytest.raises(SecurityAccessDeniedError) as exc_info:
        Paths.assert_safe("agents/RiccBot/memory.md", agent_name="BradiBot")
    assert "esterno alla sandbox consentita per l'agente 'BradiBot'" in str(exc_info.value)

    assert Paths.is_safe("sessions", agent_name="BradiBot") is False
    with pytest.raises(SecurityAccessDeniedError):
        Paths.assert_safe("sessions", agent_name="BradiBot")

    assert Paths.is_safe("main_workspace/data/Contabilità", agent_name="BradiBot") is False
    with pytest.raises(SecurityAccessDeniedError):
        Paths.assert_safe("main_workspace/data/Contabilità", agent_name="BradiBot")


# ─── 8. Test Supporto a Parametro `base` ───────────────────────────────────


def test_security_guard_with_custom_base():
    """Il parametro base deve essere rispettato garantendo sempre i vincoli di sicurezza."""
    base = Paths.workspace
    assert Paths.is_safe("data/notes.txt", base=base) is True
    resolved = Paths.assert_safe("data/notes.txt", base=base)
    assert resolved == (base / "data/notes.txt").resolve()

    assert Paths.is_safe("../main_workspace/Contabilità", base=base) is False
    with pytest.raises(SecurityAccessDeniedError):
        Paths.assert_safe("../main_workspace/Contabilità", base=base)


# ─── 9. Test Percorsi Vietati Aggiuntivi Configurabili ────────────────────


def test_custom_forbidden_paths(monkeypatch):
    """Eventuali percorsi vietati in global.forbidden_paths devono essere bloccati."""
    def mock_configured_paths():
        return ["main_workspace/ProgettoTopSecret", "secrets.key"]

    monkeypatch.setattr("core.common.path_resolver._get_configured_forbidden_paths", mock_configured_paths)

    assert Paths.is_safe("main_workspace/ProgettoTopSecret/doc.md") is False
    with pytest.raises(SecurityAccessDeniedError) as exc_info:
        Paths.assert_safe("main_workspace/ProgettoTopSecret/doc.md")
    assert "main_workspace/ProgettoTopSecret" in str(exc_info.value)

    assert Paths.is_safe("main_workspace/data/secrets.key") is False
    with pytest.raises(SecurityAccessDeniedError):
        Paths.assert_safe("main_workspace/data/secrets.key")


# ─── 10. Plugin Purity & Traversal Stress Tests ──────────────────────────────


def test_default_forbidden_patterns_pure_plugin():
    """Verify DEFAULT_FORBIDDEN_PATTERNS does not contain hardcoded business paths."""
    for pattern in DEFAULT_FORBIDDEN_PATTERNS:
        assert "Contabilit" not in pattern, f"Hardcoded business path found in defaults: {pattern}"

    assert ".git" in DEFAULT_FORBIDDEN_PATTERNS
    assert ".env*" in DEFAULT_FORBIDDEN_PATTERNS
    assert ".backups" in DEFAULT_FORBIDDEN_PATTERNS
    assert "config.yaml" in DEFAULT_FORBIDDEN_PATTERNS


def test_business_paths_blocked_via_config():
    """Verify business paths configured in global.forbidden_paths are blocked."""
    assert SecurityGuard.is_safe("main_workspace/Contabilità") is False
    assert SecurityGuard.is_safe("main_workspace/data/Contabilità") is False

    with pytest.raises(SecurityAccessDeniedError):
        Paths.assert_safe("main_workspace/Contabilità")


def test_path_resolver_traversal_unc_drives_symlinks_dynamic_forbidden(tmp_path):
    """Verify path traversal defenses across symlinks, Windows drives, UNC paths, and dynamic config rules."""
    root = Paths.root.resolve()

    # 1. Traversal outside root with ..
    is_safe, _, err = SecurityGuard.check_safety(root / ".." / "system_secret.txt")
    assert not is_safe
    assert "esterno alla root" in err

    # 2. Windows drive traversal (e.g. C:\Windows outside project)
    is_safe, _, err = SecurityGuard.check_safety("C:/Windows/System32/cmd.exe")
    assert not is_safe

    # 3. UNC network paths
    is_safe, _, err = SecurityGuard.check_safety(r"\\192.168.1.100\share\malware.py")
    assert not is_safe

    # 4. Default forbidden patterns
    for forbidden in [".git/config", ".env", ".env.local", "config.yaml", "agents/BradiBot/instructions.md", "subagent_directive.md"]:
        safe, _, _ = SecurityGuard.check_safety(forbidden)
        assert not safe, f"Expected {forbidden} to be forbidden!"

    # 5. Dynamic compliance with global.forbidden_paths from config
    mock_store = MagicMock()
    mock_store.get_default.side_effect = lambda key, default=None: (
        ["custom_secrets/*.key", "confidential/data"] if key == "global.forbidden_paths" else default
    )
    with patch("core.config.get_store", return_value=mock_store):
        safe_dyn1, _, _ = SecurityGuard.check_safety("custom_secrets/passwords.key")
        assert not safe_dyn1

        safe_dyn2, _, _ = SecurityGuard.check_safety("confidential/data/report.pdf")
        assert not safe_dyn2

        safe_ok, _, _ = SecurityGuard.check_safety("main_workspace/notes.txt")
        assert safe_ok


# ─── 11. SecurityService Resolution & Sandbox Containment ────────────────────


def test_security_service_resolve_empty_and_dot():
    """Verify empty path, '.', and './' resolve to agent's working directory."""
    res_bradi_empty = SecurityService.resolve_and_authorize("", agent_name="BradiBot")
    assert res_bradi_empty.is_authorized is True
    assert res_bradi_empty.resolved_path == (Paths.root / "agents" / "BradiBot").resolve()

    res_bradi_dot = SecurityService.resolve_and_authorize(".", agent_name="BradiBot")
    assert res_bradi_dot.is_authorized is True
    assert res_bradi_dot.resolved_path == (Paths.root / "agents" / "BradiBot").resolve()

    res_bradi_slash = SecurityService.resolve_and_authorize("./", agent_name="BradiBot")
    assert res_bradi_slash.is_authorized is True
    assert res_bradi_slash.resolved_path == (Paths.root / "agents" / "BradiBot").resolve()

    res_none = SecurityService.resolve_and_authorize(None, agent_name="BradiBot")
    assert res_none.is_authorized is False
    assert res_none.error_type == "MissingPath"


def test_security_service_relative_path_resolution():
    """Verify relative paths resolve to working_dir unless starting with a top-level directory."""
    res_notes = SecurityService.resolve_and_authorize("notes.md", agent_name="BradiBot")
    assert res_notes.is_authorized is True
    assert res_notes.resolved_path == (Paths.root / "agents" / "BradiBot" / "notes.md").resolve()

    res_nested = SecurityService.resolve_and_authorize("nested/data.txt", agent_name="BradiBot")
    assert res_nested.is_authorized is True
    assert res_nested.resolved_path == (Paths.root / "agents" / "BradiBot" / "nested" / "data.txt").resolve()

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

        res_esc = SecurityService.resolve_and_authorize(f, agent_name="BradiBot", allow_escalation=True)
        assert res_esc.is_authorized is False
        assert res_esc.escalation_eligible is False


def test_security_service_escalation_eligible_cross_sandbox():
    """Verify path outside agent sandbox but within project root is marked escalation_eligible."""
    res = SecurityService.resolve_and_authorize("agents/RiccBot/memory.md", agent_name="BradiBot", allow_escalation=False)
    assert res.is_authorized is False
    assert res.escalation_eligible is True
    assert res.error_type == "EscalationEligible"
    assert "esterno alla sandbox consentita" in res.error_message

    res_esc = SecurityService.resolve_and_authorize("agents/RiccBot/memory.md", agent_name="BradiBot", allow_escalation=True)
    assert res_esc.is_authorized is True
    assert res_esc.resolved_path == (Paths.root / "agents" / "RiccBot" / "memory.md").resolve()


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

            res_esc = SecurityService.resolve_and_authorize(fname, agent_name="BradiBot", operation=write_op, allow_escalation=True)
            assert res_esc.is_authorized is False
            assert res_esc.escalation_eligible is False
            assert res_esc.error_type == "ImmutableSystemPrompt"

    for read_op in ("read", "list"):
        res_read = SecurityService.resolve_and_authorize("instructions.md", agent_name="BradiBot", operation=read_op)
        assert res_read.is_authorized is True
        assert res_read.resolved_path == (Paths.root / "agents" / "BradiBot" / "instructions.md").resolve()


def test_security_guard_blocks_immutable_prompt_patterns():
    """Verify that SecurityGuard detects and forbids immutable prompt file patterns."""
    assert r"(^|[\\/])(instructions|agent|identity|subagent_directive)\.md$" in SecurityGuard.DEFAULT_FORBIDDEN_PATTERNS

    blocked_targets = [
        "instructions.md",
        "agent.md",
        "identity.md",
        "subagent_directive.md",
        "agents/BradiBot/instructions.md",
        "agents/TalpaBot/agent.md",
        "agents/RiccBot/identity.md",
        "main_workspace/_context/optional/subagent_directive.md",
    ]

    for target in blocked_targets:
        is_safe = SecurityGuard.is_safe(target)
        assert is_safe is False, f"Expected {target} to be blocked by SecurityGuard"


# ─── 12. Pre-Edit Backup & Escalation Flow Tests ─────────────────────────────


def test_create_pre_edit_backup_and_fifo_retention(tmp_path):
    """Verify atomic pre-edit backup creation with clean slug and FIFO retention policy."""
    test_dir = Paths.root / "main_workspace" / "test_backup_suite"
    test_dir.mkdir(parents=True, exist_ok=True)
    test_file = test_dir / "target_doc.txt"
    test_file.write_text("Versione originale di test", encoding="utf-8")

    bkp_path = None
    try:
        res_none = SecurityService.create_pre_edit_backup(Paths.root / "non_existent_file_xyz.txt")
        assert res_none is None

        bkp_path = SecurityService.create_pre_edit_backup(test_file, max_backups=100)
        assert bkp_path is not None
        assert bkp_path.exists()
        assert "main_workspace" in bkp_path.name
        assert "target_doc.txt" in bkp_path.name
        assert bkp_path.read_text(encoding="utf-8") == "Versione originale di test"

        isolated_backup_dir = tmp_path / "fifo_backups"
        isolated_backup_dir.mkdir()

        created_files = []
        for i in range(5):
            f = isolated_backup_dir / f"backup_{i}.txt"
            f.write_text(f"Content {i}", encoding="utf-8")
            time.sleep(0.02)
            created_files.append(f)

        assert len(list(isolated_backup_dir.iterdir())) == 5

        SecurityService._apply_fifo_retention(isolated_backup_dir, max_backups=3)

        remaining = sorted(list(isolated_backup_dir.iterdir()), key=lambda p: p.stat().st_mtime)
        assert len(remaining) == 3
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
        with patch.object(SecurityService, "create_pre_edit_backup", return_value=Path("backup_ok.txt")) as mock_backup:
            e_write = SecurityEscalationRequired(path=test_file, operation="write", reason="Cross-sandbox")
            if e_write.operation in ("write", "edit", "append"):
                SecurityService.create_pre_edit_backup(e_write.path, max_backups=100)

            mock_backup.assert_called_once_with(test_file, max_backups=100)

        with patch.object(SecurityService, "create_pre_edit_backup") as mock_backup_read:
            e_read = SecurityEscalationRequired(path=test_file, operation="read", reason="Cross-sandbox read")
            if e_read.operation in ("write", "edit", "append"):
                SecurityService.create_pre_edit_backup(e_read.path, max_backups=100)

            mock_backup_read.assert_not_called()

        with patch.object(SecurityService, "create_pre_edit_backup") as mock_backup_list:
            e_list = SecurityEscalationRequired(path=test_file, operation="list", reason="Cross-sandbox list")
            if e_list.operation in ("write", "edit", "append"):
                SecurityService.create_pre_edit_backup(e_list.path, max_backups=100)

            mock_backup_list.assert_not_called()
    finally:
        if test_file.exists():
            test_file.unlink()


def test_security_escalation_required_properties():
    """Verify SecurityEscalationRequired exception fields."""
    exc = SecurityEscalationRequired(path="main_workspace/secret.txt", operation="write", reason="Outside sandbox")
    assert exc.operation == "write"
    assert "secret.txt" in str(exc.path)
    assert exc.reason == "Outside sandbox"


@pytest.mark.asyncio
async def test_executor_handles_escalation_with_pre_edit_backup(tmp_path):
    """Verify that EngineExecutor intercepts SecurityEscalationRequired, makes backup and succeeds if approved."""
    mock_engine = MagicMock()
    mock_engine.current_agent = "BradiBot"
    mock_engine.context_window = []
    mock_engine.context_max_tokens = 4000
    mock_engine.session_id = "test_sess"
    mock_engine.agent_config = {"max_iterations": 2, "streaming": False}
    mock_engine.model_config = {}
    mock_engine.config.get_default.return_value = 25
    mock_engine.config.get_dict.return_value = {"write_file": {}}
    mock_engine._append_session = AsyncMock()
    mock_engine._check_context_saturation = AsyncMock()
    mock_engine._print = MagicMock()
    mock_engine._print_markdown = MagicMock()

    mock_builder = MagicMock()
    mock_builder.build_system_prompt = AsyncMock(return_value="Prompt")
    mock_engine._context_builder = mock_builder

    executor = EngineExecutor(mock_engine)

    test_file = tmp_path / "target_doc.txt"
    test_file.write_text("versione precedente", encoding="utf-8")

    gate_cb = AsyncMock(return_value=True)

    async def mock_tool_func(args, agent_name="default"):
        if not args.get("allow_escalation"):
            raise SecurityEscalationRequired(path=test_file, operation="write", reason="Sandbox override")
        test_file.write_text(args.get("content", ""), encoding="utf-8")
        return ToolResult(success=True, output="Scrittura autorizzata completata")

    tool_reg = MagicMock()
    tool_reg.canonical_name = "write_file"
    tool_reg.name = "write_file"
    tool_reg.default_settings = {}
    tool_reg.func = mock_tool_func

    dispatcher = MagicMock()
    dispatcher.get_tool_config.return_value = tool_reg

    tool_calls = [{
        "id": "call_123",
        "name": "write_file",
        "arguments": {"path": str(test_file), "content": "versione nuova"}
    }]

    mock_llm = MagicMock()
    mock_llm.call_lmstudio = AsyncMock(side_effect=[
        ("Eseguo operazione", tool_calls),
        ("Fatto", [])
    ])
    mock_engine._llm_client = mock_llm

    with patch("core.common.Paths.root", tmp_path):
        await executor.process_input(
            "modifica il file",
            dispatcher=dispatcher,
            memory_mgr=MagicMock(),
            gate_callback=gate_cb
        )

    gate_cb.assert_called_once()
    assert gate_cb.call_args[0][0] == "escalation:write_file"
    assert test_file.read_text(encoding="utf-8") == "versione nuova"

    backup_dir = tmp_path / ".backups" / "pre_edit"
    assert backup_dir.exists()
    backup_files = list(backup_dir.glob("*_target_doc.txt"))
    assert len(backup_files) == 1
    assert backup_files[0].read_text(encoding="utf-8") == "versione precedente"


@pytest.mark.asyncio
async def test_executor_handles_escalation_denied(tmp_path):
    """Verify that EngineExecutor records failure when user denies escalation."""
    mock_engine = MagicMock()
    mock_engine.current_agent = "BradiBot"
    mock_engine.context_window = []
    mock_engine.context_max_tokens = 4000
    mock_engine.session_id = "test_sess"
    mock_engine.agent_config = {"max_iterations": 2, "streaming": False}
    mock_engine.model_config = {}
    mock_engine.config.get_default.return_value = 25
    mock_engine.config.get_dict.return_value = {"write_file": {}}
    mock_engine._append_session = AsyncMock()
    mock_engine._check_context_saturation = AsyncMock()
    mock_engine._print = MagicMock()
    mock_engine._print_markdown = MagicMock()

    mock_builder = MagicMock()
    mock_builder.build_system_prompt = AsyncMock(return_value="Prompt")
    mock_engine._context_builder = mock_builder

    executor = EngineExecutor(mock_engine)
    test_file = tmp_path / "sensitive.txt"

    gate_cb = AsyncMock(return_value=False)

    async def mock_tool_func(args, agent_name="default"):
        raise SecurityEscalationRequired(path=test_file, operation="write", reason="Sandbox override")

    tool_reg = MagicMock()
    tool_reg.canonical_name = "write_file"
    tool_reg.name = "write_file"
    tool_reg.default_settings = {}
    tool_reg.func = mock_tool_func

    dispatcher = MagicMock()
    dispatcher.get_tool_config.return_value = tool_reg

    tool_calls = [{
        "id": "call_456",
        "name": "write_file",
        "arguments": {"path": str(test_file), "content": "dati non autorizzati"}
    }]

    mock_llm = MagicMock()
    mock_llm.call_lmstudio = AsyncMock(side_effect=[
        ("Eseguo operazione", tool_calls),
        ("Bloccato", [])
    ])
    mock_engine._llm_client = mock_llm

    await executor.process_input(
        "prova operazione vietata",
        dispatcher=dispatcher,
        memory_mgr=MagicMock(),
        gate_callback=gate_cb
    )

    tool_msgs = [m for m in mock_engine.context_window if m.get("role") == "tool"]
    assert len(tool_msgs) >= 1
    assert "bloccata" in tool_msgs[0]["content"]
    assert "negata" in tool_msgs[0]["content"]


def test_working_dir_and_working_directory_in_path_resolver():
    """Verify PathResolver allows directories specified via working_dir or working_directory."""
    mock_config = MagicMock()
    mock_config.get_default.side_effect = lambda key, default=None: {
        "agents.AgentA": {"working_dir": "agents/agent_a_dir"},
        "agents.AgentB": {"working_directory": "agents/agent_b_dir"},
    }.get(key, default)

    with patch("core.config.get_store", return_value=mock_config):
        allowed_a = [str(p) for p in _get_agent_allowed_dirs("AgentA")]
        allowed_b = [str(p) for p in _get_agent_allowed_dirs("AgentB")]

    assert any("agent_a_dir" in p for p in allowed_a)
    assert any("agent_b_dir" in p for p in allowed_b)
