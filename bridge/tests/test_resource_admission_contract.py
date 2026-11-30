from __future__ import annotations

from runtime_resources import ResourceCoordinator, ResourceSnapshot


class SequenceProbe:
    def __init__(self, memory_values: list[int]) -> None:
        self.memory_values = iter(memory_values)

    def read(self) -> ResourceSnapshot:
        memory_current = next(self.memory_values)
        return ResourceSnapshot(
            cgroup_path="/sys/fs/cgroup/system.slice/aoi.service",
            cgroup_status="available",
            memory_current_bytes=memory_current,
            memory_high_bytes=2000,
            memory_max_bytes=3000,
            memory_events={},
            host_available_memory_bytes=2_000_000 * 1024,
            swap_free_bytes=1_000_000 * 1024,
            memory_pressure_some_avg10=0.0,
            memory_pressure_full_avg10=0.0,
            process_rss_bytes=100,
            sampled_at=0.0,
        )


def test_admission_result_is_bound_to_the_denied_workload_and_bounded() -> None:
    coordinator = ResourceCoordinator(SequenceProbe([500] * 10), max_records=2)
    active = coordinator.try_acquire("active_workload")
    assert active is not None
    try:
        observed = []
        for workload in ("denied_one", "denied_two", "denied_three"):
            lease, decision = coordinator.try_acquire_with_decision(workload)
            assert lease is None
            observed.append(decision)
        assert [item["workload"] for item in observed] == [
            "denied_one",
            "denied_two",
            "denied_three",
        ]
        assert [item["workload"] for item in coordinator.denials] == ["denied_two", "denied_three"]
    finally:
        active.close()


def test_release_sample_is_included_in_peak() -> None:
    coordinator = ResourceCoordinator(
        SequenceProbe([100, 900]),
        sample_interval_seconds=60,
    )
    lease = coordinator.try_acquire("vector_sync")
    assert lease is not None

    record = lease.close()

    assert record["peak"]["memory_current_bytes"] == 900
    assert record["after"]["memory_current_bytes"] == 900
