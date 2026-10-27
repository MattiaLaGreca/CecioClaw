import os
import pytest

@pytest.fixture(autouse=True, scope="session")
def sanitize_test_runner_env():
    """Ensure excessively large test runner env vars do not cause Windows os.environ failures."""
    for key in list(os.environ.keys()):
        if len(os.environ[key]) > 30000:
            os.environ.pop(key, None)
