"""Adversarial stress and verification tests for Single Active Binary management.

Milestone 1 Adversarial Suite (Challenger 2):
Focus:
1. Scanning non-existent / empty directories with discover_binaries().
2. Creating temporary simulated binary layouts (multiple backends: vulkan, dspark, custom)
   and validating discover_binaries(), set_active_binary(), and get_active_binary().
3. Switching active binary dynamically and asserting resolve_binary() returns the newly
   selected binary regardless of backend argument.
4. Setting non-existent binary paths and IDs: asserting FileNotFoundError in Python
   and HTTP 404 in POST /api/engine/binaries/select.
5. Testing resolve_binary(must_exist=True) vs resolve_binary(must_exist=False) edge cases.
6. API endpoint stress testing and state rollback on invalid input.
"""

import os
import shutil
import tempfile
from pathlib import Path
from typing import Dict, Any, List
import pytest
from fastapi.testclient import TestClient

from core.engine.supervisor import InferenceEngineSupervisor
from core.inference_monitor.app import app, engine_supervisor


# ─── Fixtures ────────────────────────────────────────────────────────────────

@pytest.fixture
def empty_temp_dir():
    """Provides an empty temporary directory that is cleaned up after test."""
    td = tempfile.mkdtemp(prefix="cecio_empty_")
    path = Path(td)
    yield path
    shutil.rmtree(td, ignore_errors=True)


@pytest.fixture
def simulated_binary_tree():
    """Provides a temporary base_bin_dir with multiple simulated backends and edge-case binaries."""
    td = tempfile.mkdtemp(prefix="cecio_bins_")
    base = Path(td)

    # 1. Standard vulkan backend
    (base / "vulkan").mkdir(parents=True)
    vul_exe = base / "vulkan" / "llama-server.exe"
    vul_exe.write_text("vulkan-binary-content")

    # 2. Standard dspark backend
    (base / "dspark").mkdir(parents=True)
    dsp_exe = base / "dspark" / "llama-server.exe"
    dsp_exe.write_text("dspark-binary-content-larger")

    # 3. Custom cuda backend
    (base / "custom-cuda").mkdir(parents=True)
    cuda_exe = base / "custom-cuda" / "llama-server.exe"
    cuda_exe.write_text("cuda-binary-content")

    # 4. Top-level standalone binary with backend suffix
    top_exe = base / "llama-server-cpu.exe"
    top_exe.write_text("cpu-standalone-binary")

    # 5. Linux/POSIX style without extension
    (base / "posix-rocm").mkdir(parents=True)
    posix_bin = base / "posix-rocm" / "llama-server"
    posix_bin.write_text("posix-rocm-binary")

    # 6. Deeply nested layout
    (base / "deep" / "nested" / "experimental").mkdir(parents=True)
    deep_exe = base / "deep" / "nested" / "experimental" / "llama-server.exe"
    deep_exe.write_text("deep-experimental-binary")

    # 7. Irrelevant non-server files that MUST NOT be discovered as llama-server
    (base / "README.md").write_text("# Llama binaries documentation")
    (base / "llama-bench.exe").write_text("bench-tool")
    (base / "vulkan" / "config.json").write_text("{}")

    yield base
    shutil.rmtree(td, ignore_errors=True)


# ─── 1. Non-Existent and Empty Directory Edge Cases ──────────────────────────

class TestEmptyAndMissingDiscovery:
    """Stress test discover_binaries() against missing or empty paths."""

    def test_discover_binaries_none_base_dir(self):
        """None base_bin_dir must return empty list without crashing."""
        sup = InferenceEngineSupervisor(base_bin_dir=None)
        binaries = sup.discover_binaries()
        assert isinstance(binaries, list)
        assert len(binaries) == 0

    def test_discover_binaries_non_existent_dir(self, empty_temp_dir):
        """Non-existent directory must return empty list without raising exception."""
        non_existent = empty_temp_dir / "does_not_exist_xyz"
        sup = InferenceEngineSupervisor(base_bin_dir=non_existent)
        binaries = sup.discover_binaries()
        assert isinstance(binaries, list)
        assert len(binaries) == 0

    def test_discover_binaries_empty_dir(self, empty_temp_dir):
        """Empty directory must return empty list."""
        sup = InferenceEngineSupervisor(base_bin_dir=empty_temp_dir)
        binaries = sup.discover_binaries()
        assert binaries == []

    def test_discover_binaries_only_empty_subdirs(self, empty_temp_dir):
        """Directory with empty subdirectories must return empty list."""
        (empty_temp_dir / "vulkan").mkdir()
        (empty_temp_dir / "dspark").mkdir()
        (empty_temp_dir / "cuda" / "deep").mkdir(parents=True)

        sup = InferenceEngineSupervisor(base_bin_dir=empty_temp_dir)
        binaries = sup.discover_binaries()
        assert binaries == []

    def test_discover_binaries_irrelevant_files_ignored(self, empty_temp_dir):
        """Directory containing only non-llama-server files must return empty list."""
        (empty_temp_dir / "llama-bench.exe").write_text("bench")
        (empty_temp_dir / "llama-cli.exe").write_text("cli")
        (empty_temp_dir / "server.py").write_text("print('hello')")
        (empty_temp_dir / "notes.txt").write_text("notes")

        sup = InferenceEngineSupervisor(base_bin_dir=empty_temp_dir)
        binaries = sup.discover_binaries()
        assert binaries == []

    def test_discover_binaries_non_executable_extensions_excluded(self, empty_temp_dir):
        """Non-executable files (.log, .txt, .pdb) starting with llama-server must NOT be discovered."""
        (empty_temp_dir / "llama-server.log").write_text("server log")
        (empty_temp_dir / "llama-server.txt").write_text("server doc")
        (empty_temp_dir / "llama-server.pdb").write_text("debug symbols")
        (empty_temp_dir / "vulkan").mkdir()
        (empty_temp_dir / "vulkan" / "llama-server.exe").write_text("valid binary")

        sup = InferenceEngineSupervisor(base_bin_dir=empty_temp_dir)
        binaries = sup.discover_binaries()
        paths = [b["path"] for b in binaries]

        # The valid binary must be discovered
        assert any("vulkan" in p for p in paths)
        # Non-executable files must NOT be discovered as engine binaries
        assert not any(p.endswith(".log") for p in paths), "llama-server.log falsely discovered as binary"
        assert not any(p.endswith(".txt") for p in paths), "llama-server.txt falsely discovered as binary"
        assert not any(p.endswith(".pdb") for p in paths), "llama-server.pdb falsely discovered as binary"



# ─── 2. Multi-Backend Discovery & Layout Simulation ─────────────────────────

class TestMultiBackendSimulatedLayouts:
    """Verify discovery, metadata extraction, and sorting on complex binary layouts."""

    def test_discover_all_valid_binaries(self, simulated_binary_tree):
        """All valid llama-server variants must be discovered and sorted."""
        sup = InferenceEngineSupervisor(base_bin_dir=simulated_binary_tree)
        binaries = sup.discover_binaries()

        # Should discover the 6 llama-server binaries, ignoring README, bench, config.json
        discovered_paths = [b["path"] for b in binaries]
        assert len(discovered_paths) == 6

        # Check required schema for each entry
        for b in binaries:
            assert "id" in b
            assert "name" in b
            assert "path" in b
            assert "active" in b
            assert "size_bytes" in b
            assert "modified_at" in b
            assert "backend" in b
            assert b["size_bytes"] > 0
            assert Path(b["path"]).is_file()

        # Check deterministic ordering (sorted by relative path)
        rel_ids = [b["id"] for b in binaries]
        assert rel_ids == sorted(rel_ids)

        # First discovered binary must be marked active=True when none was selected
        assert binaries[0]["active"] is True
        for b in binaries[1:]:
            assert b["active"] is False

    def test_get_active_binary_auto_discovery(self, simulated_binary_tree):
        """When _active_binary is None, get_active_binary() must auto-discover and set the first one."""
        sup = InferenceEngineSupervisor(base_bin_dir=simulated_binary_tree)
        assert sup._active_binary is None

        active_path = sup.get_active_binary()
        assert active_path is not None
        assert active_path.is_file()
        assert sup._active_binary == active_path

        # Subsequent get_active_binary returns the same path
        assert sup.get_active_binary() == active_path

    def test_set_active_binary_identifier_formats(self, simulated_binary_tree):
        """set_active_binary() must accept absolute Path, str, relative path, backend name, or id."""
        sup = InferenceEngineSupervisor(base_bin_dir=simulated_binary_tree)

        # 1. By relative path
        p1 = sup.set_active_binary("vulkan/llama-server.exe")
        assert p1.is_file()
        assert "vulkan" in str(p1).lower()
        assert sup.get_active_binary() == p1

        # 2. By backend folder name
        p2 = sup.set_active_binary("dspark")
        assert p2.is_file()
        assert "dspark" in str(p2).lower()
        assert sup.get_active_binary() == p2

        # 3. By custom backend name
        p3 = sup.set_active_binary("custom-cuda")
        assert p3.is_file()
        assert "custom-cuda" in str(p3).lower()
        assert sup.get_active_binary() == p3

        # 4. By exact absolute Path
        cuda_path = simulated_binary_tree / "custom-cuda" / "llama-server.exe"
        p4 = sup.set_active_binary(cuda_path)
        assert p4 == cuda_path.resolve()

        # 5. By discovered ID (including forward slashes)
        p5 = sup.set_active_binary("deep/nested/experimental/llama-server.exe")
        assert p5.is_file()
        assert "experimental" in str(p5).lower()


# ─── 3. Dynamic Switching & resolve_binary Override ─────────────────────────

class TestDynamicSwitchingAndBackendOverride:
    """Validate that switching active binary overrides backend argument across all APIs."""

    def test_resolve_binary_strictly_obeys_active_binary(self, simulated_binary_tree):
        """resolve_binary(backend=...) MUST return active binary regardless of backend argument."""
        sup = InferenceEngineSupervisor(base_bin_dir=simulated_binary_tree)

        # Set to dspark
        sup.set_active_binary("dspark")
        active_dsp = sup.get_active_binary()

        # Test with vulkan, dspark, None, and arbitrary strings
        assert sup.resolve_binary(backend="vulkan") == active_dsp
        assert sup.resolve_binary(backend="dspark") == active_dsp
        assert sup.resolve_binary(backend=None) == active_dsp
        assert sup.resolve_binary(backend="arbitrary_unsupported_backend") == active_dsp
        assert sup.resolve_binary(backend="") == active_dsp

        # Switch to custom-cuda
        sup.set_active_binary("custom-cuda")
        active_cuda = sup.get_active_binary()
        assert active_cuda != active_dsp

        # resolve_binary must now immediately return custom-cuda for all queries
        assert sup.resolve_binary(backend="vulkan") == active_cuda
        assert sup.resolve_binary(backend="dspark") == active_cuda
        assert sup.resolve_binary(backend="custom-cuda") == active_cuda
        assert sup.resolve_binary(backend=None) == active_cuda

    def test_build_launch_command_uses_active_binary(self, simulated_binary_tree):
        """build_launch_command() CLI invocation must use active binary in argv[0]."""
        sup = InferenceEngineSupervisor(base_bin_dir=simulated_binary_tree, port=9090)

        # Set active to dspark
        sup.set_active_binary("dspark")
        cmd_vulkan = sup.build_launch_command("test_model.gguf", backend="vulkan")
        assert cmd_vulkan[0] == str(sup.get_active_binary())
        assert "dspark" in cmd_vulkan[0].lower()

        # Switch active to vulkan
        sup.set_active_binary("vulkan")
        cmd_dspark = sup.build_launch_command("test_model.gguf", backend="dspark")
        assert cmd_dspark[0] == str(sup.get_active_binary())
        assert "vulkan" in cmd_dspark[0].lower()

    def test_rapid_alternating_binary_switches(self, simulated_binary_tree):
        """Stress test 50 rapid alternating switches between 3 backends."""
        sup = InferenceEngineSupervisor(base_bin_dir=simulated_binary_tree)
        backends = ["vulkan", "dspark", "custom-cuda"]

        for i in range(50):
            target = backends[i % len(backends)]
            resolved = sup.set_active_binary(target)
            assert target in str(resolved).lower()
            assert sup.get_active_binary() == resolved
            assert sup.resolve_binary(backend="opposite_backend") == resolved


# ─── 4. Non-Existent Binary Errors & Fault Tolerance ────────────────────────

class TestNonExistentBinaryErrors:
    """Stress test invalid inputs, non-existent files, and error handling."""

    def test_set_active_binary_missing_path_raises_filenotfound(self, simulated_binary_tree):
        """Setting non-existent path raises FileNotFoundError."""
        sup = InferenceEngineSupervisor(base_bin_dir=simulated_binary_tree)

        with pytest.raises(FileNotFoundError) as exc_info:
            sup.set_active_binary(simulated_binary_tree / "non_existent" / "llama-server.exe")
        assert "not found" in str(exc_info.value).lower()

    def test_set_active_binary_invalid_identifier_raises_filenotfound(self, simulated_binary_tree):
        """Setting invalid identifier string raises FileNotFoundError."""
        sup = InferenceEngineSupervisor(base_bin_dir=simulated_binary_tree)

        for bad in ["ghost_backend", "", "   ", "random/path/xyz.exe", "../../outside"]:
            with pytest.raises(FileNotFoundError):
                sup.set_active_binary(bad)

    def test_set_active_binary_non_executable_file_rejected(self, empty_temp_dir):
        """Setting non-executable file as active binary must be rejected."""
        txt_file = empty_temp_dir / "notes.txt"
        txt_file.write_text("not an executable")

        sup = InferenceEngineSupervisor(base_bin_dir=empty_temp_dir)
        with pytest.raises((FileNotFoundError, ValueError)):
            sup.set_active_binary(txt_file)


    def test_state_preserved_after_failed_set_active_binary(self, simulated_binary_tree):
        """If set_active_binary() fails with invalid input, previous active binary must not be lost."""
        sup = InferenceEngineSupervisor(base_bin_dir=simulated_binary_tree)
        initial = sup.set_active_binary("vulkan")
        assert sup.get_active_binary() == initial

        # Attempt invalid switch
        with pytest.raises(FileNotFoundError):
            sup.set_active_binary("invalid_phantom_binary")

        # Verify previous active binary is still intact and not corrupted
        assert sup.get_active_binary() == initial
        assert sup.resolve_binary() == initial


# ─── 5. resolve_binary(must_exist=True) vs resolve_binary(must_exist=False) ──

class TestResolveBinaryMustExistSemantics:
    """Verify behavior of must_exist flag under various binary availability scenarios."""

    def test_active_binary_exists_both_succeed(self, simulated_binary_tree):
        """When active binary exists on disk, both must_exist=True and False succeed."""
        sup = InferenceEngineSupervisor(base_bin_dir=simulated_binary_tree)
        active = sup.set_active_binary("vulkan")

        p_false = sup.resolve_binary(must_exist=False)
        p_true = sup.resolve_binary(must_exist=True)

        assert p_false == active
        assert p_true == active

    def test_active_binary_deleted_must_exist_raises(self, empty_temp_dir):
        """If active binary is deleted after selection, must_exist=True raises FileNotFoundError."""
        temp_bin = empty_temp_dir / "ephemeral" / "llama-server.exe"
        temp_bin.parent.mkdir(parents=True)
        temp_bin.write_text("ephemeral-binary")

        sup = InferenceEngineSupervisor(base_bin_dir=empty_temp_dir)
        active = sup.set_active_binary(temp_bin)
        assert active.exists()

        # Delete the binary
        temp_bin.unlink()
        assert not temp_bin.exists()

        # must_exist=False returns path without throwing
        assert sup.resolve_binary(must_exist=False) == active

        # must_exist=True must raise FileNotFoundError
        with pytest.raises(FileNotFoundError) as exc:
            sup.resolve_binary(must_exist=True)
        assert "not found" in str(exc.value).lower()

    def test_fallback_binary_missing_must_exist_raises(self, empty_temp_dir):
        """When no active binary is set and default vulkan binary is missing on disk:
        must_exist=False returns hypothetical path, must_exist=True raises."""
        sup = InferenceEngineSupervisor(base_bin_dir=empty_temp_dir)
        assert sup._active_binary is None

        # must_exist=False returns calculated default path
        fallback = sup.resolve_binary(backend="vulkan", must_exist=False)
        assert fallback == (empty_temp_dir / "vulkan" / "llama-server.exe").resolve()

        # must_exist=True raises FileNotFoundError because file does not exist
        with pytest.raises(FileNotFoundError):
            sup.resolve_binary(backend="vulkan", must_exist=True)


# ─── 6. FastAPI /api/engine/binaries* HTTP Endpoints ─────────────────────────

class TestFastApiEngineBinariesEndpoints:
    """Stress test /api/engine/binaries and /api/engine/binaries/select."""

    def test_api_binaries_lifecycle_and_switching(self, simulated_binary_tree):
        """Test GET and POST /api/engine/binaries with real client."""
        old_bin_dir = engine_supervisor.base_bin_dir
        old_active = engine_supervisor._active_binary

        try:
            engine_supervisor.base_bin_dir = simulated_binary_tree
            engine_supervisor._active_binary = None

            client = TestClient(app)

            # 1. Initial GET /api/engine/binaries
            r = client.get("/api/engine/binaries")
            assert r.status_code == 200
            data = r.json()
            assert "active_binary" in data
            assert "binaries" in data
            assert len(data["binaries"]) == 6

            # 2. POST /api/engine/binaries/select by id
            r_sel = client.post("/api/engine/binaries/select", json={"id": "dspark/llama-server.exe"})
            assert r_sel.status_code == 200
            res = r_sel.json()
            assert res["status"] == "ok"
            assert "dspark" in res["active_binary"].lower()

            # 3. Subsequent GET must reflect dspark as the ONLY active binary
            r2 = client.get("/api/engine/binaries")
            data2 = r2.json()
            assert "dspark" in data2["active_binary"].lower()
            active_entries = [b for b in data2["binaries"] if b["active"] is True]
            assert len(active_entries) == 1
            assert "dspark" in active_entries[0]["id"].lower()

            # 4. POST /api/engine/binaries/select by backend name
            r_cuda = client.post("/api/engine/binaries/select", json={"binary": "custom-cuda"})
            assert r_cuda.status_code == 200
            assert "custom-cuda" in r_cuda.json()["active_binary"].lower()

            # 5. POST /api/engine/binaries/select by full path
            deep_path = str((simulated_binary_tree / "deep" / "nested" / "experimental" / "llama-server.exe").resolve())
            r_deep = client.post("/api/engine/binaries/select", json={"path": deep_path})
            assert r_deep.status_code == 200
            assert "experimental" in r_deep.json()["active_binary"].lower()

        finally:
            engine_supervisor.base_bin_dir = old_bin_dir
            engine_supervisor._active_binary = old_active

    def test_api_binaries_select_non_existent_returns_404(self):
        """Selecting non-existent binary via API must return HTTP 404."""
        client = TestClient(app)

        # By invalid path
        r1 = client.post("/api/engine/binaries/select", json={"path": "/non/existent/path/llama-server.exe"})
        assert r1.status_code == 404
        assert "not found" in r1.json()["detail"].lower()

        # By invalid id
        r2 = client.post("/api/engine/binaries/select", json={"id": "ghost_id_999"})
        assert r2.status_code == 404
        assert "not found" in r2.json()["detail"].lower()

        # By invalid backend name
        r3 = client.post("/api/engine/binaries/select", json={"binary": "phantom_backend"})
        assert r3.status_code == 404
        assert "not found" in r3.json()["detail"].lower()

    def test_api_binaries_select_malformed_requests_return_400(self):
        """Malformed requests must return HTTP 400 Bad Request."""
        client = TestClient(app)

        # Empty JSON object
        r1 = client.post("/api/engine/binaries/select", json={})
        assert r1.status_code == 400
        assert "missing" in r1.json()["detail"].lower()

        # Unrelated fields
        r2 = client.post("/api/engine/binaries/select", json={"foo": "bar", "count": 42})
        assert r2.status_code == 400
        assert "missing" in r2.json()["detail"].lower()

        # Malformed non-JSON payload
        r3 = client.post(
            "/api/engine/binaries/select",
            content="NOT_VALID_JSON{",
            headers={"content-type": "application/json"},
        )
        assert r3.status_code == 400
        assert "invalid json" in r3.json()["detail"].lower()
