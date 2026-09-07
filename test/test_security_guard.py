"""Suite di test per M1.2 — Security & Privacy Guard (Forbidden Paths).

Verifica:
  1. Accesso Lecito: percorsi all'interno del progetto risolti regolarmente.
  2. Blocco Contabilità: inaccessibilità assoluta di main_workspace/Contabilità e main_workspace/data/Contabilità.
  3. Blocco File di Sistema e Segreti: .git, .env*, .backups, config.yaml protetti.
  4. Anti-Path Traversal Rigido: neutralizzazione di insidie relative con ../.
  5. Rifiuto Percorsi Fuori Root: percorsi esterni o assoluti fuori dal progetto bloccati.
  6. Sandbox Agente: isolamento basato su working_dir e shared_dirs.
  7. Configurabilità Custom: supporto per global.forbidden_paths.
  8. Eccezione Dedicata: SecurityAccessDeniedError derivata da CecioException con messaggi descrittivi.
"""

from pathlib import Path
import pytest

from core.common.exceptions import CecioException, SecurityAccessDeniedError
from core.common.path_resolver import Paths, SecurityGuard, DEFAULT_FORBIDDEN_PATTERNS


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
        # Test case-insensitivity su Windows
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
        # Tentativo di accedere a Contabilità tramite cartella condivisa
        "main_workspace/data/../../main_workspace/Contabilità/transactions.csv",
        "main_workspace/data/../Contabilità",
        # Tentativo di leggere config.yaml da una cartella agente
        "agents/BradiBot/../../config.yaml",
        "agents/BradiBot/../../../config.yaml",
        # Tentativo di risalire verso .env
        "main_workspace/data/../../.env",
        # Tentativo di accedere a .git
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
    # BradiBot ha working_dir: agents/BradiBot e shared_dirs: main_workspace/data, main_workspace/ResearchResults
    assert Paths.is_safe("agents/BradiBot/memory.md", agent_name="BradiBot") is True
    assert Paths.is_safe("main_workspace/data/notes.txt", agent_name="BradiBot") is True
    assert Paths.is_safe("main_workspace/ResearchResults/summary.md", agent_name="BradiBot") is True

    # Tentativo di BradiBot di accedere alla cartella privata di RiccBot
    assert Paths.is_safe("agents/RiccBot/memory.md", agent_name="BradiBot") is False
    with pytest.raises(SecurityAccessDeniedError) as exc_info:
        Paths.assert_safe("agents/RiccBot/memory.md", agent_name="BradiBot")
    assert "esterno alla sandbox consentita per l'agente 'BradiBot'" in str(exc_info.value)

    # Tentativo di BradiBot di accedere a cartelle non condivise
    assert Paths.is_safe("sessions", agent_name="BradiBot") is False
    with pytest.raises(SecurityAccessDeniedError):
        Paths.assert_safe("sessions", agent_name="BradiBot")

    # Tentativo di accedere a Contabilità (anche se fosse condiviso, il pattern vietato vince)
    assert Paths.is_safe("main_workspace/data/Contabilità", agent_name="BradiBot") is False
    with pytest.raises(SecurityAccessDeniedError):
        Paths.assert_safe("main_workspace/data/Contabilità", agent_name="BradiBot")


# ─── 8. Test Supporto a Parametro `base` ───────────────────────────────────

def test_security_guard_with_custom_base():
    """Il parametro base deve essere rispettato garantendo sempre i vincoli di sicurezza."""
    base = Paths.workspace  # ROOT / "main_workspace"
    # File lecito relativo a base
    assert Paths.is_safe("data/notes.txt", base=base) is True
    resolved = Paths.assert_safe("data/notes.txt", base=base)
    assert resolved == (base / "data/notes.txt").resolve()

    # Path traversal tramite base verso Contabilità
    assert Paths.is_safe("../main_workspace/Contabilità", base=base) is False
    with pytest.raises(SecurityAccessDeniedError):
        Paths.assert_safe("../main_workspace/Contabilità", base=base)


# ─── 9. Test Percorsi Vietati Aggiuntivi Configurabili ────────────────────

def test_custom_forbidden_paths(monkeypatch):
    """Eventuali percorsi vietati in global.forbidden_paths devono essere bloccati."""
    def mock_configured_paths():
        return ["main_workspace/ProgettoTopSecret", "secrets.key"]

    monkeypatch.setattr("core.common.path_resolver._get_configured_forbidden_paths", mock_configured_paths)

    # Verifica che il percorso custom venga bloccato
    assert Paths.is_safe("main_workspace/ProgettoTopSecret/doc.md") is False
    with pytest.raises(SecurityAccessDeniedError) as exc_info:
        Paths.assert_safe("main_workspace/ProgettoTopSecret/doc.md")
    assert "main_workspace/ProgettoTopSecret" in str(exc_info.value)

    assert Paths.is_safe("main_workspace/data/secrets.key") is False
    with pytest.raises(SecurityAccessDeniedError):
        Paths.assert_safe("main_workspace/data/secrets.key")
