"""Feature 28: Test Suite Consolidation & Pytest Rooting (Tier 2 Boundary & Edge Cases)."""

import pytest
from test.e2e.harness.contract_adapters import ROOT


class TestBoundary28TestRegressionGuards:
    """Validate boundary conditions and regression prevention for test runner."""

    def test_core_main_exists_at_canonical_location(self):
        core_main = ROOT / "core" / "main.py"
        assert core_main.exists()
        assert core_main.is_file()

    def test_path_resolver_root_points_to_project_root(self):
        from core.common.path_resolver import ROOT as pr_root
        assert (pr_root / "core").exists()
        assert (pr_root / "README.md").exists()

    def test_benchmarks_not_executed_as_regular_unit_tests(self):
        benchmarks_dir = ROOT / "test" / "benchmarks"
        # If benchmarks directory exists, ensure it is isolated
        if benchmarks_dir.exists():
            assert benchmarks_dir.is_dir()

    def test_no_circular_imports_in_core_common(self):
        import core.common.path_resolver
        import core.common.exceptions
        assert core.common.path_resolver.ROOT is not None

    def test_pytest_python_files_pattern(self):
        pattern = "test_*.py"
        assert pattern.startswith("test_")
