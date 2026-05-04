"""Script per eseguire tutti i test di CecioClaw."""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parent


def run_tests():
    print("🧪 Avvio i test di CecioClaw...")
    
    # Vai alla root del progetto
    import os
    os.chdir(ROOT)
    
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "", "--tb=short", "-v"],
        cwd=ROOT,
    )
    
    sys.exit(result.returncode)


if __name__ == "__main__":
    run_tests()