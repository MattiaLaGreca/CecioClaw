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


_created_config = False


def pytest_configure(config):
    """Ensure environment is prepared BEFORE test modules are imported and collected."""
    global _created_config
    for key in list(os.environ.keys()):
        if len(os.environ[key]) > 30000:
            os.environ.pop(key, None)

    from core.common.paths import Paths
    from core.config import reset_store

    if not Paths.config.exists() and Paths.config_template.exists():
        tpl = Paths.config_template.read_text(encoding="utf-8")
        valid_cfg = (
            tpl.replace("<agent_name>", "TestAgent")
               .replace("<provider_name>", "TestProvider")
               .replace("<model_name>", "test-model")
               .replace("<provider_type>", "openai_compatible")
               .replace("<provider_api_endpoint>", "http://127.0.0.1:1234/v1")
               .replace("<model_id>", "test-model-id")
        )
        Paths.config.write_text(valid_cfg, encoding="utf-8")
        _created_config = True
        reset_store()


def pytest_unconfigure(config):
    """Clean up any temporary configuration created during pytest_configure."""
    global _created_config
    from core.common.paths import Paths
    from core.config import reset_store

    if _created_config and Paths.config.exists():
        try:
            Paths.config.unlink(missing_ok=True)
        except Exception:
            pass
        reset_store()


@pytest.fixture(autouse=True, scope="session")
def sanitize_test_runner_env():
    """Ensure excessively large test runner env vars do not cause Windows os.environ failures."""
    for key in list(os.environ.keys()):
        if len(os.environ[key]) > 30000:
            os.environ.pop(key, None)




