import os
import sys
from pathlib import Path
import pytest

_THIS_DIR = Path(__file__).resolve().parent
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))
_ROOT_DIR = _THIS_DIR.parent
if str(_ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(_ROOT_DIR))

try:
    import test as _std_test
    import e2e as _e2e
    _std_test.e2e = _e2e
    sys.modules["test.e2e"] = _e2e
except Exception:
    pass


@pytest.fixture(autouse=True, scope="session")
def sanitize_test_runner_env():
    """Ensure excessively large test runner env vars do not cause Windows os.environ failures."""
    for key in list(os.environ.keys()):
        if len(os.environ[key]) > 30000:
            os.environ.pop(key, None)


