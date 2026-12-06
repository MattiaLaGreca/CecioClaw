"""test_lotto_2_pathguard_sandbox.py
Suite di test dedicata per Lotto 2 del CecioClaw Master Plan:
- R1: PathGuard & Relative Paths Enforcement
- R2: Agent Perimeter RBAC & SecurityGate (timeout 120s)
- R3: system_access: true Code Access & Critical Secrets (.env) Protection
- R4: Sandbox Workspace Starts Empty (0 files) & Copy-on-Demand via shutil.copy2
- R5: Tool Integration & Production Immutability Verification
"""

import hashlib
import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import yaml

from core.common.exceptions import (
    CecioException,
    SecurityAccessDeniedError,
    SecurityGateRequired,
)
from core.common.paths import ROOT, Paths
from core.security.security_guard import (
    PathGuard,
    SecurityGuard,
    SecurityEscalationRequired,
    _get_agent_allowed_dirs,
    _is_subpath,
)
from core.config import ConfigStore
from core.config.validate_config import validate_config
from core.sandbox.manager import SandboxManager, SandboxInstance
from core.security.context import ToolExecutionContext
from core.security.security_service import SecurityService, PathAuthResult
from core.system_tools.leggi_file.tool import LeggiFileTool as ReadFileTool
from core.system_tools.scrivi_file.tool import ScriviFileTool as WriteFileTool
from core.system_tools.esplora_cartella.tool import EsploraCartellaTool as ListDirectoryTool
from core.dispatcher.base_tool import ToolResult


# ── R1: Relative Paths Enforcement & Traversal Rejection ───────────────────────

def test_pathguard_normalize_agent_path_relative_paths():
    """R1: Percorsi relativi standard e con ./ devono essere normalizzati a Path relativi puliti."""
    assert PathGuard.normalize_agent_path("data/file.txt") == Path("data/file.txt")
    assert PathGuard.normalize_agent_path("./data/file.txt") == Path("data/file.txt")
    assert PathGuard.normalize_agent_path(".\\data\\file.txt") == Path("data/file.txt")
    assert PathGuard.normalize_agent_path("Contabilità/transactions.csv") == Path("Contabilità/transactions.csv")
    assert PathGuard.normalize_agent_path(".") == Path(".")
    assert PathGuard.normalize_agent_path("./") == Path(".")


def test_pathguard_normalize_leading_slashes():
    """R1: Slash e backslash ingannevoli iniziali devono essere normalizzati a percorsi relativi."""
    norm_slash = PathGuard.normalize_agent_path("/data/file.txt")
    assert norm_slash == Path("data/file.txt")
    assert not norm_slash.is_absolute()

    norm_bslash = PathGuard.normalize_agent_path("\\data\\file.txt")
    assert norm_bslash == Path("data/file.txt")
    assert not norm_bslash.is_absolute()

    norm_contab = PathGuard.normalize_agent_path("/Contabilità/transactions.csv")
    assert norm_contab == Path("Contabilità/transactions.csv")


def test_pathguard_normalize_internal_absolute_paths():
    """R1: Percorsi assoluti interni a main_workspace o alla root del progetto devono essere normalizzati a relativi."""
    ws_file = Paths.workspace / "data" / "file.txt"
    norm_ws = PathGuard.normalize_agent_path(str(ws_file))
    assert norm_ws == Path("data/file.txt")
    assert not norm_ws.is_absolute()

    root_file = ROOT / "core" / "main.py"
    norm_root = PathGuard.normalize_agent_path(str(root_file))
    assert norm_root == Path("core/main.py")
    assert not norm_root.is_absolute()


def test_pathguard_rejects_external_absolute_paths():
    """R1: Percorsi assoluti esterni alla root del progetto devono essere respinti con SecurityAccessDeniedError."""
    external_paths = [
        "C:\\Windows\\System32\\drivers\\etc\\hosts",
        "C:\\Windows\\cmd.exe",
        "/etc/passwd",
        "/var/log/syslog",
    ]
    for ext_path in external_paths:
        with pytest.raises(SecurityAccessDeniedError) as exc_info:
            PathGuard.normalize_agent_path(ext_path)
        assert "esterno alla root" in str(exc_info.value)


def test_pathguard_rejects_directory_traversal():
    """R1: Directory traversal (../) che tenta di evadere dalla root del progetto deve essere respinto."""
    traversal_paths = [
        "../../outside.txt",
        "../../../etc/passwd",
        "data/../../outside_root.txt",
    ]
    for trav in traversal_paths:
        with pytest.raises(SecurityAccessDeniedError) as exc_info:
            PathGuard.normalize_agent_path(trav)
        assert "esterno alla root" in str(exc_info.value)


def test_pathguard_rejects_null_byte():
    """R1: Tentativi di evasione con caratteri nulli (\0) devono essere respinti immediatamente."""
    with pytest.raises(SecurityAccessDeniedError) as exc_info:
        PathGuard.normalize_agent_path("data/file\0.txt")
    assert "carattere nullo" in str(exc_info.value)


def test_pathguard_rejects_none_and_empty():
    """R1: Percorsi None o vuoti devono sollevare SecurityAccessDeniedError."""
    with pytest.raises(SecurityAccessDeniedError):
        PathGuard.normalize_agent_path(None)
    with pytest.raises(SecurityAccessDeniedError):
        PathGuard.normalize_agent_path("")
    with pytest.raises(SecurityAccessDeniedError):
        PathGuard.normalize_agent_path("   ")


def test_pathguard_subclasses_security_guard():
    """R1: PathGuard deve essere una sottoclasse di SecurityGuard con api backward-compatible."""
    assert issubclass(PathGuard, SecurityGuard)
    assert hasattr(Paths, "normalize_agent_path")
    assert callable(Paths.normalize_agent_path)


# ── R2: Agent Perimeter RBAC & SecurityGateRequired ────────────────────────────

def test_agent_perimeter_rbac_allowed_dirs_configuration():
    """R2: _get_agent_allowed_dirs deve supportare allowed_dirs dentro main_workspace."""
    mock_store = MagicMock()
    mock_store.get_default.side_effect = lambda key, default=None: {
        "agents.AuditBot": {
            "working_dir": "agents/AuditBot",
            "allowed_dirs": ["Contabilità", "main_workspace/data"],
        }
    }.get(key, default)

    with patch("core.config.get_store", return_value=mock_store):
        allowed = _get_agent_allowed_dirs("AuditBot")
        allowed_str = [str(p) for p in allowed]

    # Deve contenere sia il percorso in main_workspace che la working directory
    assert any("AuditBot" in p for p in allowed_str)
    assert any(str((ROOT / "main_workspace" / "Contabilità").resolve()) == p for p in allowed_str)
    assert any(str((ROOT / "main_workspace" / "data").resolve()) == p for p in allowed_str)


def test_agent_perimeter_rbac_breach_triggers_security_gate():
    """R2: Accesso fuori dal perimetro di allowed_dirs deve richiedere il Gate con timeout di 120s."""
    mock_store = MagicMock()
    mock_store.get_default.side_effect = lambda key, default=None: {
        "agents.ScopedAgent": {
            "working_dir": "agents/ScopedAgent",
            "allowed_dirs": ["data"],
        },
        "global.gate_timeout_seconds": 120,
    }.get(key, default)

    with patch("core.config.get_store", return_value=mock_store):
        # 1. Accesso consentito dentro allowed_dirs
        res_allowed = SecurityService.resolve_and_authorize(
            "data/allowed_file.txt",
            agent_name="ScopedAgent",
            operation="read",
        )
        assert res_allowed.is_authorized is True
        assert res_allowed.escalation_eligible is False

        # 2. Accesso fuori dal perimetro (Contabilità non è in allowed_dirs per ScopedAgent)
        res_denied = SecurityService.resolve_and_authorize(
            "Contabilità/transactions.csv",
            agent_name="ScopedAgent",
            operation="read",
        )
        assert res_denied.is_authorized is False
        assert res_denied.escalation_eligible is True
        assert "esterno" in res_denied.error_message


def test_security_escalation_inherits_security_gate_required_with_120s():
    """R2: SecurityEscalationRequired deve ereditare da SecurityGateRequired con timeout a 120s."""
    exc = SecurityEscalationRequired(
        path="main_workspace/Contabilità/transactions.csv",
        operation="read",
        reason="Perimetro non autorizzato",
    )
    assert isinstance(exc, SecurityGateRequired)
    assert isinstance(exc, CecioException)
    assert exc.timeout_seconds == 120
    assert "Contabilità" in str(exc.path)
    assert exc.operation == "read"


def test_security_escalation_respects_custom_configured_gate_timeout():
    """R2: SecurityEscalationRequired legge dinamicamente global.gate_timeout_seconds da config."""
    mock_store = MagicMock()
    mock_store.get_default.side_effect = lambda key, default=None: {
        "global.gate_timeout_seconds": 90,
    }.get(key, default)

    with patch("core.config.get_store", return_value=mock_store):
        exc = SecurityEscalationRequired(
            path="data/test.csv",
            operation="write",
        )
        assert exc.timeout_seconds == 90


@pytest.mark.asyncio
async def test_read_file_tool_triggers_security_gate_on_perimeter_breach():
    """R2: ReadFileTool solleva SecurityGateRequired quando require_escalation=True su violazione perimetro."""
    mock_store = MagicMock()
    mock_store.get_default.side_effect = lambda key, default=None: {
        "agents.RestrictedBot": {
            "working_dir": "agents/RestrictedBot",
            "allowed_dirs": ["data"],
        },
        "global.gate_timeout_seconds": 120,
    }.get(key, default)

    tool = ReadFileTool()
    with patch("core.config.get_store", return_value=mock_store):
        # Accesso fuori perimetro solleva SecurityGateRequired
        with pytest.raises(SecurityGateRequired) as exc_info:
            await tool.execute(
                {"path": "Contabilità/transactions.csv", "require_escalation": True},
                agent_name="RestrictedBot",
            )
        assert exc_info.value.timeout_seconds == 120
        assert isinstance(exc_info.value, SecurityGateRequired)


# ── R3: system_access: true & Sensitive Secrets Protection ─────────────────────

def test_system_access_true_allows_repository_code_access():
    """R3: Agenti con system_access: true possono accedere direttamente ai file di codice del repository."""
    mock_store = MagicMock()
    mock_store.get_default.side_effect = lambda key, default=None: {
        "agents.DevAgent": {
            "working_dir": "main_workspace",
            "system_access": True,
        }
    }.get(key, default)

    code_targets = [
        "core/common/paths.py",
        "core/security/security_service.py",
        "templates/config.template.yaml",
        "test/test_lotto_1_fondamenta.py",
    ]

    with patch("core.config.get_store", return_value=mock_store):
        for target in code_targets:
            res = SecurityService.resolve_and_authorize(target, agent_name="DevAgent", operation="read")
            assert res.is_authorized is True, f"DevAgent with system_access: true should access {target}"
            assert res.escalation_eligible is False
            assert res.resolved_path == (ROOT / target).resolve()


def test_system_access_false_requires_gate_for_repository_code():
    """R3: Agenti senza system_access: true richiedono Gate (escalation_eligible=True) per accedere al codice."""
    mock_store = MagicMock()
    mock_store.get_default.side_effect = lambda key, default=None: {
        "agents.NormalAgent": {
            "working_dir": "agents/NormalAgent",
            "system_access": False,
        }
    }.get(key, default)

    with patch("core.config.get_store", return_value=mock_store):
        res = SecurityService.resolve_and_authorize("core/common/paths.py", agent_name="NormalAgent", operation="read")
        assert res.is_authorized is False
        assert res.escalation_eligible is True


def test_system_access_true_strictly_protects_env_secrets_with_gate():
    """R3: Anche con system_access: true, file segreti (.env*) richiedono approvazione Gate esplicita."""
    mock_store = MagicMock()
    mock_store.get_default.side_effect = lambda key, default=None: {
        "agents.DevAgent": {
            "working_dir": "main_workspace",
            "system_access": True,
        }
    }.get(key, default)

    env_files = [".env", ".env.local", ".env.production", ".env.staging"]

    with patch("core.config.get_store", return_value=mock_store):
        for env_f in env_files:
            # 1. Senza conferma esplicita (allow_escalation=False) -> Gate richiesto (NON consentito direttamente)
            res_no_esc = SecurityService.resolve_and_authorize(env_f, agent_name="DevAgent", operation="read", allow_escalation=False)
            assert res_no_esc.is_authorized is False
            assert res_no_esc.escalation_eligible is True
            assert res_no_esc.error_type == "GateRequired"

            # 2. Con conferma esplicita (allow_escalation=True) -> Autorizzato
            res_esc = SecurityService.resolve_and_authorize(env_f, agent_name="DevAgent", operation="read", allow_escalation=True)
            assert res_esc.is_authorized is True
            assert res_esc.escalation_eligible is False


def test_standard_agent_env_is_permanently_forbidden():
    """R3: Per un agente standard (senza system_access), .env è bloccato e non scalabile."""
    mock_store = MagicMock()
    mock_store.get_default.side_effect = lambda key, default=None: {
        "agents.RegularBot": {
            "working_dir": "agents/RegularBot",
            "system_access": False,
        }
    }.get(key, default)

    with patch("core.config.get_store", return_value=mock_store):
        res = SecurityService.resolve_and_authorize(".env", agent_name="RegularBot", operation="read", allow_escalation=True)
        assert res.is_authorized is False
        assert res.escalation_eligible is False
        assert res.error_type == "ForbiddenPath"


# ── R4: Sandbox Workspace Starts Empty & Copy-on-Demand ────────────────────────

def test_sandbox_workspace_starts_completely_empty(tmp_path):
    """R4: La cartella workspace della sandbox (sandboxes/<id>/workspace/) deve iniziare completamente vuota (0 file)."""
    manager = SandboxManager(sandboxes_dir=tmp_path / "sandboxes")
    sb = manager.create_sandbox("sb_test_empty_init")

    assert sb.workspace_dir.exists()
    assert sb.workspace_dir.is_dir()
    files_in_workspace = list(sb.workspace_dir.iterdir())
    assert len(files_in_workspace) == 0, f"Expected 0 files in initial sandbox workspace, got {files_in_workspace}"


def test_sandbox_copy_on_demand_on_read_clones_via_copy2(tmp_path):
    """R4: Al primo accesso in lettura a un file esistente in produzione, viene clonato al volo nella sandbox."""
    # Prepara finto ambiente di produzione
    prod_ws = tmp_path / "main_workspace"
    prod_ws.mkdir(parents=True, exist_ok=True)
    contab_dir = prod_ws / "Contabilità"
    contab_dir.mkdir(parents=True, exist_ok=True)
    prod_file = contab_dir / "transactions.csv"
    initial_content = "id,date,amount,desc\n1,2026-11-20,99.9,Server\n"
    prod_file.write_text(initial_content, encoding="utf-8")
    initial_hash = hashlib.sha256(prod_file.read_bytes()).hexdigest()

    # Inizializza sandbox vuota
    manager = SandboxManager(sandboxes_dir=tmp_path / "sandboxes")
    sb = manager.create_sandbox("sb_test_cod_read")
    assert len(list(sb.workspace_dir.iterdir())) == 0

    ctx = sb.get_execution_context()
    target_rel = "Contabilità/transactions.csv"

    # Simula assert_sandbox_safe con Paths.workspace puntato al nostro finto main_workspace
    with patch.object(Paths, "workspace", prod_ws):
        resolved = PathGuard.assert_sandbox_safe(target_rel, ctx=ctx)

        # 1. Il file deve essere stato clonato nella sandbox
        assert resolved == (sb.workspace_dir / "Contabilità" / "transactions.csv").resolve()
        assert resolved.exists()
        assert resolved.is_file()
        assert resolved.read_text(encoding="utf-8") == initial_content

        # 2. Il file di produzione deve essere rimasto intatto al 100%
        assert prod_file.exists()
        current_hash = hashlib.sha256(prod_file.read_bytes()).hexdigest()
        assert current_hash == initial_hash


def test_sandbox_copy_on_demand_on_write_preserves_production(tmp_path):
    """R4: La scrittura/append su file clonato on-demand nella sandbox non tocca mai la produzione."""
    prod_ws = tmp_path / "main_workspace"
    prod_ws.mkdir(parents=True, exist_ok=True)
    prod_file = prod_ws / "dataset.txt"
    original_text = "Riga originale di produzione\n"
    prod_file.write_text(original_text, encoding="utf-8")
    prod_mtime = prod_file.stat().st_mtime
    prod_sha = hashlib.sha256(prod_file.read_bytes()).hexdigest()

    manager = SandboxManager(sandboxes_dir=tmp_path / "sandboxes")
    sb = manager.create_sandbox("sb_test_cod_write")
    ctx = sb.get_execution_context()

    with patch.object(Paths, "workspace", prod_ws):
        # Prima operazione: append nella sandbox
        wf = WriteFileTool()
        append_res = None
        # Simula esecuzione WriteFileTool in sandbox
        auth_res = SecurityService.resolve_and_authorize("dataset.txt", agent_name="RiccBot", operation="append", execution_context=ctx)
        assert auth_res.is_authorized is True

        sb_target = auth_res.resolved_path
        assert sb_target.exists()
        assert sb_target.parent == sb.workspace_dir

        # Modifica il file nella sandbox
        with open(sb_target, "a", encoding="utf-8") as f:
            f.write("Riga aggiunta esclusivamente nella sandbox\n")

        # Verifica isolamento:
        # Sandbox ha 2 righe
        sb_lines = sb_target.read_text(encoding="utf-8").splitlines()
        assert len(sb_lines) == 2
        assert sb_lines[1] == "Riga aggiunta esclusivamente nella sandbox"

        # Produzione ha ancora solo la riga originale e hash identico
        prod_now_text = prod_file.read_text(encoding="utf-8")
        assert prod_now_text == original_text
        assert hashlib.sha256(prod_file.read_bytes()).hexdigest() == prod_sha
        assert prod_file.stat().st_mtime == prod_mtime


def test_sandbox_copy_on_demand_helper_method(tmp_path):
    """R4: Verifica il metodo helper SandboxManager.copy_on_demand."""
    prod_ws = tmp_path / "main_workspace"
    prod_ws.mkdir(parents=True, exist_ok=True)
    src_file = prod_ws / "report.md"
    src_file.write_text("# Report", encoding="utf-8")

    manager = SandboxManager(sandboxes_dir=tmp_path / "sandboxes")
    sb = manager.create_sandbox("sb_helper_test")

    # 1. Prima chiamata: clona
    cloned_path = manager.copy_on_demand("report.md", sb.workspace_dir, source_base=prod_ws)
    assert cloned_path is not None
    assert cloned_path.exists()
    assert cloned_path == sb.workspace_dir / "report.md"

    # 2. Seconda chiamata: file già presente, ritorna il percorso senza errori
    second_call = manager.copy_on_demand("report.md", sb.workspace_dir, source_base=prod_ws)
    assert second_call == cloned_path

    # 3. Chiamata su file inesistente in produzione: ritorna None
    nonexistent = manager.copy_on_demand("ghost.txt", sb.workspace_dir, source_base=prod_ws)
    assert nonexistent is None

    # 4. Helper su SandboxInstance
    inst_call = sb.copy_on_demand("report.md", source_base=prod_ws)
    assert inst_call == cloned_path


def test_sandbox_creates_brand_new_file_without_affecting_production(tmp_path):
    """R4: File nuovi creati nella sandbox esistono solo nella sandbox."""
    prod_ws = tmp_path / "main_workspace"
    prod_ws.mkdir(parents=True, exist_ok=True)

    manager = SandboxManager(sandboxes_dir=tmp_path / "sandboxes")
    sb = manager.create_sandbox("sb_brand_new")
    ctx = sb.get_execution_context()

    with patch.object(Paths, "workspace", prod_ws):
        resolved = PathGuard.assert_sandbox_safe("brand_new_doc.txt", ctx=ctx)
        resolved.write_text("Created in sandbox", encoding="utf-8")

        assert resolved.exists()
        assert not (prod_ws / "brand_new_doc.txt").exists()


def test_sandbox_prevents_air_gap_escape(tmp_path):
    """R4: Qualsiasi tentativo di evasione dalla sandbox tramite .. deve sollevare SecurityAccessDeniedError."""
    manager = SandboxManager(sandboxes_dir=tmp_path / "sandboxes")
    sb = manager.create_sandbox("sb_air_gap")
    ctx = sb.get_execution_context()

    escape_attempts = [
        "../blackboard.md",
        "../../main_workspace/Contabilità/transactions.csv",
        "../../../etc/passwd",
        "C:\\Windows\\cmd.exe",
    ]
    for attempt in escape_attempts:
        with pytest.raises(SecurityAccessDeniedError):
            PathGuard.assert_sandbox_safe(attempt, ctx=ctx)


# ── R3 & Schema: Config Validation for system_access & allowed_dirs ───────────

def test_validate_config_accepts_valid_system_access_and_allowed_dirs(tmp_path):
    """R3/Schema: validate_config accetta system_access booleano e allowed_dirs lista di stringhe."""
    valid_cfg = {
        "global": {
            "default_agent": "CoderAgent",
            "default_model": "test_prov/test_mod",
            "gate_timeout_seconds": 120,
        },
        "providers": {
            "test_prov": {
                "base_url": "http://localhost:1234/v1",
                "models": {
                    "test_mod": {"id": "test_mod_id"}
                }
            }
        },
        "agents": {
            "CoderAgent": {
                "model": "test_prov/test_mod",
                "working_dir": "main_workspace",
                "system_access": True,
                "allowed_dirs": ["data", "main_workspace/Contabilità"],
            }
        }
    }
    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text(yaml.dump(valid_cfg), encoding="utf-8")

    errors = validate_config(cfg_file)
    assert errors == []


def test_validate_config_rejects_invalid_system_access_and_allowed_dirs(tmp_path):
    """R3/Schema: validate_config rifiuta valori non conformi per system_access e allowed_dirs."""
    invalid_cfg = {
        "global": {
            "default_agent": "BadAgent",
            "default_model": "test_prov/test_mod",
        },
        "providers": {
            "test_prov": {
                "base_url": "http://localhost:1234/v1",
                "models": {
                    "test_mod": {"id": "test_mod_id"}
                }
            }
        },
        "agents": {
            "BadAgent": {
                "model": "test_prov/test_mod",
                "system_access": "yes_please",  # Deve essere booleano
                "allowed_dirs": "string_not_list",  # Deve essere lista
            },
            "BadAgent2": {
                "model": "test_prov/test_mod",
                "allowed_dirs": [123, True],  # Elementi devono essere stringhe
            }
        }
    }
    cfg_file = tmp_path / "invalid_config.yaml"
    cfg_file.write_text(yaml.dump(invalid_cfg), encoding="utf-8")

    errors = validate_config(cfg_file)
    assert len(errors) >= 3
    assert any("system_access" in e and "booleano" in e for e in errors)
    assert any("allowed_dirs" in e and "lista" in e for e in errors)
    assert any("allowed_dirs" in e and "stringa" in e for e in errors)
