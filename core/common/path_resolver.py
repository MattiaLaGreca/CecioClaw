"""project_paths.py
Namespace unificato per i percorsi del progetto.
Importa `paths` e accedi a tutti i percorsi come attributi.
"""
from pathlib import Path
from typing import Optional

# ------------------------------------------------------------------
# 1. Rilevamento automatico della root del progetto
# ------------------------------------------------------------------
ROOT = Path(__file__).parent.parent.parent

# ------------------------------------------------------------------
# 2. Struttura unificata con accesso via dot-notation
# ------------------------------------------------------------------
class Paths:
    """Namespace centralizzato per i percorsi del progetto."""
    root = ROOT
    scripts = ROOT / "core"
    docs = ROOT / "docs"
    logs = ROOT / "logs"
    workspace = ROOT / "main_workspace"
    sessions = ROOT / "sessions"
    tools = ROOT / "tools"
    config_template = ROOT / "config_template.yaml"
    config = ROOT / "config.yaml"
    requirements = ROOT / "requirements.txt"

    @staticmethod
    def ensure(*dirs: Path) -> None:
        """Crea le directory se non esistono (thread-safe)."""
        for d in dirs:
            d.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def resolve(relative: str | Path, *, base: Optional[Path] = None) -> Path:
        """Risolve un percorso relativo alla base specificata (default: root)."""
        base = base or Paths.root
        return (base / relative).resolve()