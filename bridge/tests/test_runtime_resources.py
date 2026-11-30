from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace


def _fake_linux_resources(
    tmp_path: Path,
    *,
    memory_current: str = "700",
    memory_high: str = "1000",
    memory_max: str = "2000",
    available_kb: int = 2_000_000,
    swap_free_kb: int = 1_000_000,
    pressure_full: float = 0.0,
) -> tuple[Path, Path, Path]:
    proc_root = tmp_path / "proc"
    mountpoint = tmp_path / "sys" / "fs" / "cgroup" / "system.slice"
    service_cgroup = mountpoint / "aoi.service"
    (proc_root / "self").mkdir(parents=True)
    (proc_root / "pressure").mkdir(parents=True)
    service_cgroup.mkdir(parents=True)
    (proc_root / "self" / "cgroup").write_text("0::/system.slice/aoi.service\n", encoding="utf-8")
    (proc_root / "self" / "mountinfo").write_text(
        f"29 23 0:26 /system.slice {mountpoint} rw,nosuid,nodev,noexec,relatime - cgroup2 cgroup rw\n",
        encoding="utf-8",
    )
    (service_cgroup / "memory.current").write_text(f"{memory_current}\n", encoding="utf-8")
    (service_cgroup / "memory.high").write_text(f"{memory_high}\n", encoding="utf-8")
    (service_cgroup / "memory.max").write_text(f"{memory_max}\n", encoding="utf-8")
    (service_cgroup / "memory.events").write_text(
        "low 1\nhigh 2\nmax 3\noom 0\noom_kill 0\n", encoding="utf-8"
    )
    (proc_root / "meminfo").write_text(
        f"MemAvailable: {available_kb} kB\nSwapFree: {swap_free_kb} kB\n", encoding="utf-8"
    )
    (proc_root / "self" / "status").write_text("Name:\taoi\nVmRSS:\t12345 kB\n", encoding="utf-8")
    (proc_root / "pressure" / "memory").write_text(
        f"some avg10=0.10 avg60=0.20 avg300=0.30 total=100\nfull avg10={pressure_full:.2f} avg60=0.20 avg300=0.30 total=50\n",
        encoding="utf-8",
    )
    return proc_root, mountpoint, service_cgroup


def test_cgroup_probe_resolves_nested_v2_hierarchy(tmp_path: Path) -> None:
    from runtime_resources import CgroupProbe

    proc_root, _mountpoint, service_cgroup = _fake_linux_resources(tmp_path)
    snapshot = CgroupProbe(proc_root=proc_root).read()

    assert snapshot.cgroup_path == str(service_cgroup)
    assert snapshot.cgroup_status == "available"
    assert snapshot.memory_current_bytes == 700
    assert snapshot.memory_high_bytes == 1000
    assert snapshot.memory_max_bytes == 2000
    assert snapshot.memory_events == {"low": 1, "high": 2, "max": 3, "oom": 0, "oom_kill": 0}
    assert snapshot.host_available_memory_bytes == 2_000_000 * 1024
    assert snapshot.swap_free_bytes == 1_000_000 * 1024
    assert snapshot.memory_pressure_some_avg10 == 0.1
    assert snapshot.memory_pressure_full_avg10 == 0.0
    assert snapshot.process_rss_bytes == 12_345 * 1024


def test_resource_admission_parses_unlimited_and_host_fallback(tmp_path: Path) -> None:
    from runtime_resources import CgroupProbe, ResourceCoordinator

    proc_root, _mountpoint, service_cgroup = _fake_linux_resources(
        tmp_path, memory_high="max", memory_max="max"
    )
    probe = CgroupProbe(proc_root=proc_root)
    unlimited = probe.read()
    assert unlimited.cgroup_status == "unlimited"
    assert unlimited.memory_high_bytes is None
    assert unlimited.memory_max_bytes is None
    healthy_lease = ResourceCoordinator(probe).try_acquire("unlimited-cgroup")
    assert healthy_lease is not None
    healthy_lease.close()

    meminfo = proc_root / "meminfo"
    meminfo.write_text("MemAvailable: 300000 kB\nSwapFree: 1000000 kB\n", encoding="utf-8")
    low_host = ResourceCoordinator(probe)
    assert low_host.try_acquire("low-host-memory") is None
    assert low_host.last_decision["reason"] == "host_memory_below_reserve"

    meminfo.write_text("MemAvailable: 2000000 kB\nSwapFree: 100000 kB\n", encoding="utf-8")
    low_swap = ResourceCoordinator(probe)
    assert low_swap.try_acquire("low-swap") is None
    assert low_swap.last_decision["reason"] == "swap_below_reserve"

    meminfo.write_text("MemAvailable: 2000000 kB\nSwapFree: 1000000 kB\n", encoding="utf-8")
    pressure = proc_root / "pressure" / "memory"
    pressure.write_text(
        "some avg10=0.10 avg60=0.20 avg300=0.30 total=100\nfull avg10=1.00 avg60=0.20 avg300=0.30 total=50\n",
        encoding="utf-8",
    )
    high_pressure = ResourceCoordinator(probe)
    assert high_pressure.try_acquire("high-pressure") is None
    assert high_pressure.last_decision["reason"] == "memory_pressure_high"

    (service_cgroup / "memory.current").unlink()
    (service_cgroup / "memory.high").unlink()
    (service_cgroup / "memory.max").unlink()
    pressure.write_text(
        "some avg10=0.10 avg60=0.20 avg300=0.30 total=100\nfull avg10=0.00 avg60=0.20 avg300=0.30 total=50\n",
        encoding="utf-8",
    )
    fallback = probe.read()
    assert fallback.cgroup_status == "unavailable"
    fallback_lease = ResourceCoordinator(probe).try_acquire("host-fallback")
    assert fallback_lease is not None
    fallback_lease.close()


def test_resource_coordinator_limits_one_heavy_lease(tmp_path: Path) -> None:
    from runtime_resources import CgroupProbe, ResourceCoordinator

    proc_root, _mountpoint, service_cgroup = _fake_linux_resources(tmp_path, memory_current="779")
    coordinator = ResourceCoordinator(CgroupProbe(proc_root=proc_root), sample_interval_seconds=0.01)
    first = coordinator.try_acquire("vector-rerank")
    assert first is not None
    assert coordinator.try_acquire("artifact-pdf") is None
    assert coordinator.last_decision["reason"] == "heavy_workload_in_progress"
    first.close()
    second = coordinator.try_acquire("artifact-pdf")
    assert second is not None
    record = second.close()
    assert record["workload"] == "artifact-pdf"
    assert record["cgroup_observed"] is True
    assert {"before", "peak", "after"}.issubset(record)

    (service_cgroup / "memory.current").write_text("780\n", encoding="utf-8")
    threshold_coordinator = ResourceCoordinator(CgroupProbe(proc_root=proc_root))
    assert threshold_coordinator.try_acquire("at-threshold") is None
    assert threshold_coordinator.last_decision["reason"] == "cgroup_memory_at_threshold"


def test_vector_memory_check_uses_injected_resource_coordinator(tmp_path: Path) -> None:
    from runtime_resources import CgroupProbe, ResourceCoordinator
    from vector_engine import VectorRecallEngine

    proc_root, _mountpoint, _service_cgroup = _fake_linux_resources(tmp_path, memory_current="800")
    coordinator = ResourceCoordinator(CgroupProbe(proc_root=proc_root))
    engine = VectorRecallEngine(tmp_path / "workspace", resource_coordinator=coordinator)

    assert engine._is_memory_tight() is True
    engine.close()


def test_shared_coordinator_denies_concurrent_heavy_work(tmp_path: Path, monkeypatch) -> None:
    import asyncio

    from friday_api import create_app
    import web_intelligence
    from vector_engine import VectorRecallEngine
    from web_intelligence import WebIntelligenceEngine

    app = create_app(workspace_dir=tmp_path / "workspace", live_mode=False)
    context = app.state.ctx
    coordinator = context.resource_coordinator

    assert context.vector_engine.resource_coordinator is coordinator
    assert context.web_intel.resource_coordinator is coordinator
    proc_root, _mountpoint, _service_cgroup = _fake_linux_resources(tmp_path / "linux", memory_current="500")
    from runtime_resources import CgroupProbe

    coordinator.probe = CgroupProbe(proc_root=proc_root)
    vector = VectorRecallEngine(tmp_path / "vector", resource_coordinator=coordinator)
    web = WebIntelligenceEngine(tmp_path / "web", resource_coordinator=coordinator)
    monkeypatch.setattr(web_intelligence, "validate_public_url", lambda url, **_kwargs: (True, url))

    # A browser that exists and is ready. Admission, not availability, is what this test
    # is about, so the fake manager never launches anything.
    class _ReadyManager:
        def status(self):  # noqa: ANN201
            return {
                "enabled_by_config": True,
                "playwright_installed": True,
                "chromium_installed": True,
                "available": True,
                "sandbox_supported": True,
            }

        # `browse_page` reads these before rendering; the fake manager stands in for a
        # real one, so it must look the same from the outside.
        health = SimpleNamespace(
            enabled=True, playwright_installed=True, chromium_installed=True
        )
        resource_coordinator = coordinator

        async def render_once(self, url, **_k):  # noqa: ANN001, ANN003
            # A real render goes through admission; the refusal surfaces here as an
            # unavailable browser carrying the coordinator's reason.
            lease, decision = self.resource_coordinator.try_acquire_with_decision("browser")
            if lease is None:
                return {
                    "ok": False,
                    "url": url,
                    "browser_unavailable": True,
                    "resource_denied": True,
                    "error": f"resource_admission_denied: {decision.get('reason')}",
                }
            lease.__exit__(None, None, None)
            return {"ok": True, "url": url}

    web._browser_manager = _ReadyManager()

    async def attempt_concurrent_paths() -> tuple[dict, dict]:
        start = asyncio.Event()

        async def sync_after_start() -> dict:
            await start.wait()
            return vector.sync_all()

        async def browse_after_start() -> dict:
            await start.wait()
            return await web.browse_page("https://example.test/article")

        sync_task = asyncio.create_task(sync_after_start())
        browse_task = asyncio.create_task(browse_after_start())
        lease = coordinator.try_acquire("first-heavy-tool")
        assert lease is not None
        with lease:
            start.set()
            return await asyncio.gather(sync_task, browse_task)

    sync_result, browse_result = asyncio.run(attempt_concurrent_paths())

    assert sync_result["error"] == "resource_admission_denied"
    assert sync_result["workload"] == "vector_sync"
    assert browse_result["browser_unavailable"] is True
    assert browse_result["resource_denied"] is True
    assert "resource_admission_denied" in browse_result["error"]
    vector.close()


def test_near_threshold_heavy_work_is_denied() -> None:
    from runtime_resources import ResourceCoordinator, ResourceSnapshot

    class Probe:
        def read(self) -> ResourceSnapshot:
            return ResourceSnapshot(
                cgroup_path="/sys/fs/cgroup/system.slice/aoi.service",
                cgroup_status="available",
                memory_current_bytes=780,
                memory_high_bytes=1000,
                memory_max_bytes=2000,
                memory_events={},
                host_available_memory_bytes=2_000_000 * 1024,
                swap_free_bytes=1_000_000 * 1024,
                memory_pressure_some_avg10=0.0,
                memory_pressure_full_avg10=0.0,
                process_rss_bytes=100,
                sampled_at=0.0,
            )

    coordinator = ResourceCoordinator(Probe())
    assert coordinator.try_acquire("near-threshold") is None
    assert coordinator.last_decision["reason"] == "cgroup_memory_at_threshold"


def test_subprocess_call_times_out_terminates_and_recovers(tmp_path: Path) -> None:
    import time

    from vector_engine import _SubprocessInferenceClient

    worker = tmp_path / "worker.py"
    worker.write_text(
        "import sys, time\n"
        "sys.stdin.readline()\n"
        "sys.stdout.write('{\\\"ok\\\":')\n"
        "sys.stdout.flush()\n"
        "time.sleep(1.0)\n"
        "print('true}')\n",
        encoding="utf-8",
    )
    client = _SubprocessInferenceClient(tmp_path / "cache")
    client._worker_path = worker
    worker_processes = []
    ensure_proc = client._ensure_proc

    def capture_process():
        proc = ensure_proc()
        if proc is not None:
            worker_processes.append(proc)
        return proc

    client._ensure_proc = capture_process

    started = time.monotonic()
    timed_out = client.call({"id": "slow"}, timeout=0.08)
    elapsed = time.monotonic() - started

    assert timed_out is None
    assert elapsed < 0.5
    assert client._proc is None
    assert worker_processes[0].poll() is not None

    recovered_worker = tmp_path / "worker-recovered.py"
    recovered_worker.write_text(
        "import json, sys\n"
        "for line in sys.stdin:\n"
        "    request = json.loads(line)\n"
        "    print(json.dumps({'ok': True, 'id': request['id']}), flush=True)\n",
        encoding="utf-8",
    )
    client._worker_path = recovered_worker

    assert client.call({"id": "recovered"}, timeout=0.5) == {"ok": True, "id": "recovered"}
    assert client.is_alive()
    client.terminate()


def test_ocr_entry_points_deny_before_image_or_pdf_work(tmp_path: Path) -> None:
    import pytest

    import ocr_engine
    from runtime_resources import CgroupProbe, ResourceAdmissionDenied, ResourceCoordinator

    proc_root, _mountpoint, _service_cgroup = _fake_linux_resources(tmp_path, memory_current="500")
    coordinator = ResourceCoordinator(CgroupProbe(proc_root=proc_root))
    active = coordinator.try_acquire("vector_sync")
    assert active is not None

    with pytest.raises(ResourceAdmissionDenied, match="ocr_image"):
        ocr_engine.ocr_image_bytes(b"not-an-image", resource_coordinator=coordinator)
    with pytest.raises(ResourceAdmissionDenied, match="ocr_pdf"):
        ocr_engine.extract_pdf_with_ocr(b"%PDF-fake", resource_coordinator=coordinator)

    active.close()


def test_subprocess_call_deadline_covers_blocked_stdin_write(tmp_path: Path) -> None:
    import threading
    import time

    from vector_engine import _SubprocessInferenceClient

    worker = tmp_path / "worker-does-not-read.py"
    worker.write_text("import time\ntime.sleep(10)\n", encoding="utf-8")
    client = _SubprocessInferenceClient(tmp_path / "cache")
    client._worker_path = worker
    worker_processes = []
    ensure_proc = client._ensure_proc

    def capture_process():
        proc = ensure_proc()
        if proc is not None:
            worker_processes.append(proc)
        return proc

    client._ensure_proc = capture_process
    results: list[dict | None] = []
    payload = {"text": "x" * (2 * 1024 * 1024)}
    started = time.monotonic()
    caller = threading.Thread(
        target=lambda: results.append(client.call(payload, timeout=0.15)),
        daemon=True,
    )
    caller.start()
    caller.join(timeout=1.0)
    completed_before_intervention = not caller.is_alive()
    if not completed_before_intervention and worker_processes:
        worker_processes[0].kill()
    caller.join(timeout=2.5)
    elapsed = time.monotonic() - started

    assert completed_before_intervention, "request serialization/write escaped the absolute deadline"
    assert not caller.is_alive(), "blocked worker call did not clean up after the deadline"
    assert results == [None]
    assert elapsed < 1.0
    assert worker_processes and worker_processes[0].poll() is not None


def test_models_are_released_after_idle(tmp_path: Path) -> None:
    """ONNX models must not stay resident forever.

    Chat recall loads the embedder and reranker into the service process. Without a
    release they pin roughly 450 MB of native heap indefinitely against a 960 MB
    cgroup, so a long-running service slowly loses its headroom even when idle.
    """
    import time

    from vector_engine import VectorRecallEngine

    engine = VectorRecallEngine(tmp_path / "vec", auto_init=False)
    try:
        engine._embedder = object()
        engine._reranker = object()
        engine.release_models_after_idle(delay_seconds=0.1)

        # Warm during the window.
        assert engine._embedder is not None
        time.sleep(0.45)
        assert engine._embedder is None
        assert engine._reranker is None
    finally:
        engine.close()


def test_recall_activity_cancels_pending_release(tmp_path: Path) -> None:
    """A release must never fire in the middle of an active recall."""
    import time

    from vector_engine import VectorRecallEngine

    engine = VectorRecallEngine(tmp_path / "vec", auto_init=False)
    try:
        engine._embedder = object()
        engine._reranker = object()
        engine.release_models_after_idle(delay_seconds=0.2)
        engine.mark_model_activity()
        time.sleep(0.5)
        assert engine._embedder is not None
    finally:
        engine.close()
