from __future__ import annotations

from pathlib import Path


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
