"""Empirical Adversarial Stress-Tests for InferenceEngineSupervisor (Milestone 3 Gate Verification).

Tests edge cases, boundary conditions, concurrency race conditions,
Win32 Job Object cleanup, path resolution extremes, and confinement security.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
import struct
import subprocess
import sys
import time
from typing import Any, Dict
from unittest.mock import AsyncMock, MagicMock, patch
import httpx
import pytest

from core.engine.supervisor import (
    InferenceEngineSupervisor,
    EngineState,
    EngineStatus,
    HotSwapResult,
    parse_gguf_header,
)


# ─── Synthetic GGUF Generator ────────────────────────────────────────────────

def create_synthetic_gguf(
    filepath: Path,
    architecture: str = "spark2_5",
    block_count: int = 33,
    expert_count: int = 0,
    context_length: int = 32768,
    corrupt_magic: bool = False,
    truncate_bytes: int = 0,
) -> Path:
    filepath.parent.mkdir(parents=True, exist_ok=True)
    magic = b"FUZZ" if corrupt_magic else b"GGUF"
    header = bytearray(magic)
    header += struct.pack("<I", 3)  # version 3
    header += struct.pack("<Q", 0)  # tensor count

    metadata = {
        "general.architecture": architecture,
        f"{architecture}.block_count": block_count,
        f"{architecture}.context_length": context_length,
    }
    if expert_count > 0:
        metadata[f"{architecture}.expert_count"] = expert_count

    header += struct.pack("<Q", len(metadata))
    for k, v in metadata.items():
        k_bytes = k.encode("utf-8")
        header += struct.pack("<Q", len(k_bytes)) + k_bytes
        if isinstance(v, str):
            v_bytes = v.encode("utf-8")
            header += struct.pack("<I", 8)  # GGUF_TYPE_STRING
            header += struct.pack("<Q", len(v_bytes)) + v_bytes
        elif isinstance(v, int):
            header += struct.pack("<I", 4)  # GGUF_TYPE_UINT32
            header += struct.pack("<I", v)

    if truncate_bytes > 0:
        header = header[: len(header) - truncate_bytes]

    with open(filepath, "wb") as f:
        f.write(header)
    return filepath


# ─── 1. Rapid Start/Stop & Idempotency ───────────────────────────────────────

class TestRapidStartStopAndConcurrency:
    @pytest.mark.asyncio
    async def test_rapid_sequential_stop_idempotency(self):
        """100 sequential stop() calls on stopped/active supervisor must never raise."""
        sup = InferenceEngineSupervisor()
        for _ in range(50):
            await sup.stop()
            assert sup.get_status().state == EngineState.STOPPED

        # Now set to active and repeat
        proc = MagicMock()
        proc.wait = MagicMock(return_value=0)
        sup._process = proc
        sup._state = EngineState.ACTIVE
        for _ in range(50):
            await sup.stop()
            assert sup.get_status().state == EngineState.STOPPED
            assert sup.pid is None

    @pytest.mark.asyncio
    async def test_concurrent_stop_flood(self):
        """50 concurrent stop() calls must not deadlock or corrupt state."""
        sup = InferenceEngineSupervisor()
        proc = MagicMock()
        proc.wait = AsyncMock(return_value=0)
        sup._process = proc
        sup._state = EngineState.ACTIVE
        sup._pid = 9999

        await asyncio.gather(*[sup.stop() for _ in range(50)])
        assert sup.get_status().state == EngineState.STOPPED
        assert sup.get_status().pid is None
        assert sup._process is None

    @pytest.mark.asyncio
    async def test_stop_from_booting_state(self):
        """Calling stop() when supervisor is in BOOTING state resets to STOPPED cleanly."""
        sup = InferenceEngineSupervisor()
        sup._state = EngineState.BOOTING
        await sup.stop()
        assert sup.get_status().state == EngineState.STOPPED
        assert sup.get_status().pid is None

    @pytest.mark.asyncio
    async def test_concurrent_ensure_running_race_condition(self):
        """Demonstrates whether concurrent ensure_running() spawns multiple processes on same port."""
        sup = InferenceEngineSupervisor()
        spawn_count = 0

        async def fake_spawn(*args, **kwargs):
            nonlocal spawn_count
            spawn_count += 1
            await asyncio.sleep(0.02)
            mock_p = MagicMock()
            mock_p.pid = 1000 + spawn_count
            mock_p.poll.return_value = None
            return mock_p

        with patch.object(sup, "_http_probe", new=AsyncMock(return_value=None)), \
             patch.object(sup, "_spawn_process", side_effect=fake_spawn):
            await asyncio.gather(
                sup.ensure_running("model_alpha"),
                sup.ensure_running("model_alpha"),
            )

        # In a fully locked supervisor, spawn_count must be exactly 1.
        assert spawn_count == 1


# ─── 2. Win32 Job Object & Process Cleanup ───────────────────────────────────

class TestWin32JobObjectAndProcessCleanup:
    @pytest.mark.asyncio
    async def test_real_win32_job_object_cleanup(self):
        """Spawning real process and stopping supervisor must terminate the process completely."""
        sup = InferenceEngineSupervisor()
        # Spawn real idle python sleeper
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(15)"])
        try:
            sup._process = p
            sup._state = EngineState.ACTIVE
            sup._assign_job_object(p)

            assert sup.job_object_assigned is True
            assert p.poll() is None  # process is running

            await sup.stop()

            # Process should be terminated
            time.sleep(0.1)
            assert p.poll() is not None
            assert sup.get_status().state == EngineState.STOPPED
            assert sup.job_object_assigned is False
        finally:
            if p.poll() is None:
                p.kill()

    @pytest.mark.asyncio
    async def test_job_object_handle_closed_on_stop(self):
        """Verify that _job_handle is reset to None on stop."""
        sup = InferenceEngineSupervisor()
        proc = MagicMock()
        proc.pid = 1234
        sup._assign_job_object(proc)
        assert sup.job_object_assigned is True

        await sup.stop()
        assert sup._job_handle is None
        assert sup.job_object_assigned is False


# ─── 3. Multi-Binary Resolution & Path Extremes ──────────────────────────────

class TestMultiBinaryResolutionAndPathExtremes:
    def test_resolution_with_uppercase_backend(self, tmp_path):
        """Backend strings like 'VULKAN' and 'DSPARK' must resolve correctly."""
        sup = InferenceEngineSupervisor(base_bin_dir=tmp_path / "bin" / "llama")
        assert "vulkan" in str(sup.resolve_binary("VULKAN")).lower()
        assert "dspark" in str(sup.resolve_binary("DSPARK")).lower()

    def test_resolution_with_whitespace_and_empty(self, tmp_path):
        """Empty string or whitespace backend defaults cleanly to vulkan."""
        sup = InferenceEngineSupervisor(base_bin_dir=tmp_path / "bin" / "llama")
        assert "vulkan" in str(sup.resolve_binary("")).lower()
        assert "vulkan" in str(sup.resolve_binary("   ")).lower()
        assert "vulkan" in str(sup.resolve_binary(None)).lower()

    def test_resolution_must_exist_flag(self, tmp_path):
        """When must_exist=True and binary does not exist, FileNotFoundError must be raised."""
        sup = InferenceEngineSupervisor(base_bin_dir=tmp_path / "missing_dir")
        with pytest.raises(FileNotFoundError):
            sup.resolve_binary("vulkan", must_exist=True)

    def test_path_detection_disparity(self, tmp_path):
        """Verify resolve_binary consistently raises FileNotFoundError for missing base_bin_dir."""
        s1 = InferenceEngineSupervisor(base_bin_dir=tmp_path / "non_existent")
        s2 = InferenceEngineSupervisor(base_bin_dir=tmp_path / "arbitrary_missing_dir")

        with pytest.raises(FileNotFoundError):
            s1.resolve_binary("vulkan", must_exist=False)

        with pytest.raises(FileNotFoundError):
            s2.resolve_binary("vulkan", must_exist=False)


# ─── 4. GGUF Auto-Discovery Edge Cases ────────────────────────────────────────

class TestGGUFAutoDiscoveryEdgeCases:
    def test_discovery_0_byte_and_corrupt_files(self, tmp_path):
        """0-byte and corrupt GGUF files must be cataloged via fallback without crashing."""
        models_dir = tmp_path / "models"
        models_dir.mkdir(parents=True)
        (models_dir / "zero.Q4_K_M.gguf").touch()
        (models_dir / "bad_magic.Q8_0.gguf").write_bytes(b"NOPE\x03\x00\x00\x00")
        (models_dir / "truncated.BF16.gguf").write_bytes(b"GGUF\x03\x00")

        sup = InferenceEngineSupervisor(models_dir=models_dir)
        catalog = sup.discover_models()
        assert len(catalog) == 3
        assert "zero.Q4_K_M.gguf" in catalog
        assert catalog["zero.Q4_K_M.gguf"]["quantization"] == "Q4_K_M"

    def test_discovery_ignores_non_gguf_extensions(self, tmp_path):
        """Non-GGUF files (.bin, .txt, .json, .gguf.bak) must not be cataloged."""
        models_dir = tmp_path / "models"
        models_dir.mkdir(parents=True)
        (models_dir / "readme.txt").write_text("info")
        (models_dir / "weights.bin").write_bytes(b"\x00" * 10)
        (models_dir / "config.json").write_text("{}")
        (models_dir / "model.gguf.bak").write_bytes(b"\x00" * 10)
        (models_dir / "model.gguf.tmp").write_bytes(b"\x00" * 10)

        sup = InferenceEngineSupervisor(models_dir=models_dir)
        catalog = sup.discover_models()
        assert catalog == {}

    def test_discovery_deep_nesting(self, tmp_path):
        """Models nested 10+ subdirectories deep must be found."""
        models_dir = tmp_path / "models"
        deep_dir = models_dir
        for i in range(12):
            deep_dir = deep_dir / f"nested_{i}"
        deep_dir.mkdir(parents=True)
        create_synthetic_gguf(deep_dir / "deep_spark.gguf", block_count=33)

        sup = InferenceEngineSupervisor(models_dir=models_dir)
        catalog = sup.discover_models()
        assert "deep_spark.gguf" in catalog

    def test_parse_gguf_header_validations(self, tmp_path):
        """parse_gguf_header must validate file existence, empty file, and magic bytes."""
        non_existent = tmp_path / "does_not_exist.gguf"
        with pytest.raises(FileNotFoundError):
            parse_gguf_header(non_existent)

        empty_file = tmp_path / "empty.gguf"
        empty_file.touch()
        with pytest.raises(ValueError, match="empty file"):
            parse_gguf_header(empty_file)

        bad_magic = tmp_path / "bad_magic.gguf"
        bad_magic.write_bytes(b"BADM\x03\x00\x00\x00")
        with pytest.raises(ValueError, match="Invalid GGUF magic bytes"):
            parse_gguf_header(bad_magic)

    def test_discovery_skips_locked_files_gracefully(self, tmp_path):
        """When path.stat raises PermissionError, discover_models skips file gracefully."""
        models_dir = tmp_path / "models"
        models_dir.mkdir(parents=True)
        (models_dir / "locked.gguf").touch()
        (models_dir / "accessible.Q4_K_M.gguf").touch()

        sup = InferenceEngineSupervisor(models_dir=models_dir)

        orig_stat = Path.stat
        def fake_stat(self, *args, **kwargs):
            if "locked" in getattr(self, "name", ""):
                raise PermissionError("File locked by process")
            return orig_stat(self, *args, **kwargs)

        with patch.object(Path, "stat", fake_stat):
            catalog = sup.discover_models()
            assert "accessible.Q4_K_M.gguf" in catalog
            assert "locked.gguf" not in catalog


# ─── 5. Anti-Duplicate Probe & Port Conflicts ────────────────────────────────

class TestAntiDuplicateProbeAndPortConflicts:
    @pytest.mark.asyncio
    async def test_probe_handles_404_cleanly(self):
        """When /health returns 404, probe returns None and probe_health is False."""
        sup = InferenceEngineSupervisor()
        t = httpx.MockTransport(lambda req: httpx.Response(404, text="Not Found"))
        client = httpx.AsyncClient(transport=t)

        res = await sup._http_probe(client=client)
        assert res is None
        is_healthy = await sup.probe_health(client=client)
        assert is_healthy is False

    @pytest.mark.asyncio
    async def test_probe_handles_500_cleanly(self):
        """When /health returns 500, probe returns None and probe_health is False."""
        sup = InferenceEngineSupervisor()
        t = httpx.MockTransport(lambda req: httpx.Response(500, text="Server Error"))
        client = httpx.AsyncClient(transport=t)

        res = await sup._http_probe(client=client)
        assert res is None
        is_healthy = await sup.probe_health(client=client)
        assert is_healthy is False

    @pytest.mark.asyncio
    async def test_probe_handles_garbage_json(self):
        """When /v1/models returns garbage non-JSON, probe catches error and returns None."""
        sup = InferenceEngineSupervisor()
        def handler(req):
            if "/health" in str(req.url):
                return httpx.Response(200, json={"status": "ok"})
            return httpx.Response(200, text="<html>502 Bad Gateway</html>")

        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        res = await sup._http_probe(client=client)
        assert res is None

    @pytest.mark.asyncio
    async def test_port_conflict_false_adoption_defect(self):
        """Verify that 404 on /v1/models causes probe to return None (preventing alien adoption)."""
        sup = InferenceEngineSupervisor()
        def handler(req):
            if "/health" in str(req.url):
                return httpx.Response(200, json={"status": "ok"})
            return httpx.Response(404, text="Not Found")

        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        res = await sup._http_probe(client=client)

        # /v1/models 404 is rejected as alien/unready
        assert res is None


# ─── 6. Master Switch STANDBY Confinement ────────────────────────────────────

class TestMasterSwitchConfinement:
    @pytest.mark.asyncio
    async def test_standby_strictly_blocks_ensure_running(self):
        """ensure_running strictly raises RuntimeError when supervisor is in STANDBY."""
        sup = InferenceEngineSupervisor()
        sup.set_master_switch(EngineState.STANDBY)
        assert sup.get_status().state == EngineState.STANDBY

        with pytest.raises(RuntimeError, match="STANDBY"):
            await sup.ensure_running("model_key")

    @pytest.mark.asyncio
    async def test_standby_confinement_bypass_defect(self):
        """Verify that hot_swap() strictly respects STANDBY mode and raises RuntimeError."""
        sup = InferenceEngineSupervisor()
        sup.set_master_switch(EngineState.STANDBY)
        assert sup.get_status().state == EngineState.STANDBY

        with patch.object(sup, "_spawn_process", new=AsyncMock(return_value=MagicMock(pid=8888))):
            with pytest.raises(RuntimeError, match="STANDBY"):
                await sup.hot_swap("bypassed_model")
            assert sup.get_status().state == EngineState.STANDBY

    @pytest.mark.asyncio
    async def test_crashed_process_not_detected_by_ensure_running(self):
        """Verify that get_status() and ensure_running() detect crashed processes and cold restart."""
        sup = InferenceEngineSupervisor()
        sup._state = EngineState.ACTIVE
        sup._active_model = "active_model"
        proc = MagicMock()
        proc.pid = 4444
        proc.poll.return_value = 1  # Process crashed / terminated
        sup._process = proc

        # get_status() immediately transitions state to STOPPED and clears PID
        status = sup.get_status()
        assert status.state == EngineState.STOPPED
        assert status.pid is None

        # Cold restart via ensure_running spawns new process
        new_proc = MagicMock()
        new_proc.pid = 5555
        new_proc.poll.return_value = None

        with patch.object(sup, "_http_probe", new=AsyncMock(return_value=None)), \
             patch.object(sup, "_spawn_process", new=AsyncMock(return_value=new_proc)):
            res_status = await sup.ensure_running("active_model")
            assert res_status.state == EngineState.ACTIVE
            assert res_status.pid == 5555
