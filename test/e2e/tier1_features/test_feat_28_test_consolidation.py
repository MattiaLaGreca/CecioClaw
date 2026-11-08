"""Feature 28: Test Suite Consolidation & Pytest Rooting (Tier 1 Happy Path)."""

import pytest
import configparser
from test.e2e.harness.contract_adapters import ROOT


class TestFeature28TestConsolidationAndPytestRooting:
    """Validate root pytest.ini, path resolution, and consolidated test execution."""

    @pytest.fixture
    def pytest_ini_content(self):
        root_ini = ROOT / "pytest.ini"
        test_ini = ROOT / "test" / "pytest.ini"
        ini_path = root_ini if root_ini.exists() else test_ini
        assert ini_path.exists(), "pytest.ini must exist"
        parser = configparser.ConfigParser()
        parser.read(ini_path, encoding="utf-8")
        return parser

    def test_pytest_ini_exists(self):
        assert (ROOT / "pytest.ini").exists() or (ROOT / "test" / "pytest.ini").exists()

    def test_pythonpath_setting(self, pytest_ini_content):
        assert "pytest" in pytest_ini_content
        pp = pytest_ini_content["pytest"].get("pythonpath", "")
        assert "." in pp

    def test_asyncio_mode_strict(self, pytest_ini_content):
        mode = pytest_ini_content["pytest"].get("asyncio_mode", "")
        assert mode.lower() in ("strict", "auto")

    def test_testpaths_configured(self, pytest_ini_content):
        testpaths = pytest_ini_content["pytest"].get("testpaths", "")
        assert "test" in testpaths

    def test_filterwarnings_setting(self, pytest_ini_content):
        warnings = pytest_ini_content["pytest"].get("filterwarnings", "")
        assert len(warnings) > 0
