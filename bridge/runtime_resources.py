"""Cgroup-aware memory snapshots and admission for memory-intensive workloads."""

from __future__ import annotations

import contextvars
import re
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path, PurePosixPath
from typing import Callable, Literal

_MIB = 1024 * 1024
_HOST_MEMORY_RESERVE = 420 * _MIB
_SWAP_RESERVE = 128 * _MIB
_CGROUP_MEMORY_THRESHOLD = 0.78
_MEMORY_PRESSURE_THRESHOLD = 1.0


@dataclass(frozen=True)
class ResourceSnapshot:
    cgroup_path: str | None
    cgroup_status: Literal["available", "unlimited", "unavailable"]
    memory_current_bytes: int | None
    memory_high_bytes: int | None
    memory_max_bytes: int | None
    memory_events: dict[str, int]
    host_available_memory_bytes: int | None
    swap_free_bytes: int | None
    memory_pressure_some_avg10: float | None
    memory_pressure_full_avg10: float | None
    process_rss_bytes: int | None
    sampled_at: float
    memory_peak_bytes: int | None = None

    @property
    def effective_cgroup_limit_bytes(self) -> int | None:
        limits = [value for value in (self.memory_high_bytes, self.memory_max_bytes) if value is not None]
        return min(limits) if limits else None

    def as_dict(self) -> dict[str, object]:
        return {
            "cgroup_path": self.cgroup_path,
            "cgroup_status": self.cgroup_status,
            "memory_current_bytes": self.memory_current_bytes,
            "memory_peak_bytes": self.memory_peak_bytes,
            "memory_high_bytes": self.memory_high_bytes,
            "memory_max_bytes": self.memory_max_bytes,
            "memory_events": dict(self.memory_events),
            "host_available_memory_bytes": self.host_available_memory_bytes,
            "swap_free_bytes": self.swap_free_bytes,
            "memory_pressure_some_avg10": self.memory_pressure_some_avg10,
            "memory_pressure_full_avg10": self.memory_pressure_full_avg10,
            "process_rss_bytes": self.process_rss_bytes,
            "sampled_at": self.sampled_at,
        }


CgroupSnapshot = ResourceSnapshot


class ResourceAdmissionDenied(RuntimeError):
    def __init__(self, workload: str, reason: str | None, *, cgroup_observed: bool = False) -> None:
        self.workload = workload
        self.reason = reason or "resource_admission_denied"
        self.cgroup_observed = bool(cgroup_observed)
        super().__init__(f"Resource admission denied for {workload}: {self.reason}")

    def as_dict(self) -> dict[str, object]:
        return {
            "error": "resource_admission_denied",
            "workload": self.workload,
            "reason": self.reason,
            "cgroup_observed": self.cgroup_observed,
        }


class CgroupProbe:
    """Read the current process's unified cgroup and host memory measurements."""

    def __init__(self, proc_root: Path | str = "/proc") -> None:
        self.proc_root = Path(proc_root)

    def read(self) -> CgroupSnapshot:
        cgroup_path = self._resolve_cgroup_path()
        memory_current = self._read_integer(cgroup_path / "memory.current") if cgroup_path else None
        memory_high, high_known = self._read_limit(cgroup_path / "memory.high") if cgroup_path else (None, False)
        memory_max, max_known = self._read_limit(cgroup_path / "memory.max") if cgroup_path else (None, False)
        if cgroup_path is None or memory_current is None:
            cgroup_status: Literal["available", "unlimited", "unavailable"] = "unavailable"
        elif memory_high is not None or memory_max is not None:
            cgroup_status = "available"
        elif high_known and max_known:
            cgroup_status = "unlimited"
        else:
            cgroup_status = "unavailable"

        return ResourceSnapshot(
            cgroup_path=str(cgroup_path) if cgroup_path else None,
            cgroup_status=cgroup_status,
            memory_current_bytes=memory_current,
            memory_peak_bytes=self._read_integer(cgroup_path / "memory.peak") if cgroup_path else None,
            memory_high_bytes=memory_high,
            memory_max_bytes=memory_max,
            memory_events=self._read_events(cgroup_path / "memory.events") if cgroup_path else {},
            host_available_memory_bytes=self._read_meminfo_value("MemAvailable"),
            swap_free_bytes=self._read_meminfo_value("SwapFree"),
            memory_pressure_some_avg10=self._read_pressure_avg10("some"),
            memory_pressure_full_avg10=self._read_pressure_avg10("full"),
            process_rss_bytes=self._read_status_kib("VmRSS"),
            sampled_at=time.time(),
        )

    def _resolve_cgroup_path(self) -> Path | None:
        cgroup_text = self._read_text(self.proc_root / "self" / "cgroup")
        mount_text = self._read_text(self.proc_root / "self" / "mountinfo")
        if not cgroup_text or not mount_text:
            return None

        process_path: PurePosixPath | None = None
        for line in cgroup_text.splitlines():
            fields = line.split(":", 2)
            if len(fields) == 3 and fields[0] == "0" and fields[1] == "":
                candidate = PurePosixPath(fields[2])
                if candidate.is_absolute() and ".." not in candidate.parts:
                    process_path = candidate
                    break
        if process_path is None:
            return None

        mounts: list[tuple[int, PurePosixPath, Path]] = []
        for line in mount_text.splitlines():
            before, separator, after = line.partition(" - ")
            if not separator:
                continue
            left = before.split()
            right = after.split()
            if len(left) < 5 or not right or right[0] != "cgroup2":
                continue
            mount_root = PurePosixPath(self._unescape_mount_path(left[3]))
            mountpoint = Path(self._unescape_mount_path(left[4]))
            if process_path == mount_root or mount_root in process_path.parents:
                mounts.append((len(mount_root.parts), mount_root, mountpoint))
        if not mounts:
            return None

        _depth, mount_root, mountpoint = max(mounts, key=lambda item: item[0])
        relative = process_path.relative_to(mount_root)
        resolved = mountpoint.joinpath(*relative.parts)
        return resolved if resolved.is_dir() else None

    @staticmethod
    def _unescape_mount_path(value: str) -> str:
        return re.sub(r"\\([0-7]{3})", lambda match: chr(int(match.group(1), 8)), value)

    @staticmethod
    def _read_text(path: Path) -> str | None:
        try:
            return path.read_text(encoding="utf-8").strip()
        except (OSError, UnicodeError):
            return None

    @classmethod
    def _read_integer(cls, path: Path) -> int | None:
        text = cls._read_text(path)
        try:
            value = int(text) if text is not None else None
        except (TypeError, ValueError, OverflowError):
            return None
        return value if value is not None and value >= 0 else None

    @classmethod
    def _read_limit(cls, path: Path) -> tuple[int | None, bool]:
        text = cls._read_text(path)
        if text is None:
            return None, False
        if text == "max":
            return None, True
        try:
            value = int(text)
        except (TypeError, ValueError, OverflowError):
            return None, False
        return (value, True) if value >= 0 else (None, False)

    @classmethod
    def _read_events(cls, path: Path) -> dict[str, int]:
        text = cls._read_text(path)
        events: dict[str, int] = {}
        for line in (text or "").splitlines():
            fields = line.split()
            if len(fields) != 2:
                continue
            try:
                value = int(fields[1])
            except (ValueError, OverflowError):
                continue
            if value >= 0:
                events[fields[0]] = value
        return events

    def _read_meminfo_value(self, key: str) -> int | None:
        text = self._read_text(self.proc_root / "meminfo")
        for line in (text or "").splitlines():
            label, separator, value = line.partition(":")
            if label.strip() != key or not separator:
                continue
            fields = value.split()
            try:
                amount = int(fields[0])
            except (IndexError, ValueError, OverflowError):
                return None
            return amount * 1024 if len(fields) < 2 or fields[1].lower() == "kb" else amount
        return None

    def _read_pressure_avg10(self, category: str) -> float | None:
        text = self._read_text(self.proc_root / "pressure" / "memory")
        for line in (text or "").splitlines():
            fields = line.split()
            if not fields or fields[0] != category:
                continue
            for field in fields[1:]:
                if field.startswith("avg10="):
                    try:
                        return float(field.partition("=")[2])
                    except ValueError:
                        return None
        return None

    def _read_status_kib(self, key: str) -> int | None:
        text = self._read_text(self.proc_root / "self" / "status")
        for line in (text or "").splitlines():
            label, separator, value = line.partition(":")
            if label.strip() != key or not separator:
                continue
            try:
                return int(value.strip().split()[0]) * 1024
            except (IndexError, ValueError, OverflowError):
                return None
        return None


class ResourceLease:
    """Own the serialized heavy-work slot and retain before/peak/after samples."""

    def __init__(
        self,
        coordinator: ResourceCoordinator,
        workload: str,
        before: ResourceSnapshot,
        sample_interval_seconds: float,
    ) -> None:
        self.coordinator = coordinator
        self.workload = workload
        self.before = before
        self._peak = before
        self._interval = max(0.01, float(sample_interval_seconds))
        self._stop = threading.Event()
        self._closed = False
        self._close_record: dict[str, object] = {}
        self._close_lock = threading.Lock()
        self._thread = threading.Thread(target=self._sample_until_closed, name="aoi-resource-sampler", daemon=True)
        self._context_token: contextvars.Token[ResourceLease | None] | None = None
        self._thread.start()

    def close(self) -> dict[str, object]:
        with self._close_lock:
            if self._closed:
                return dict(self._close_record)
            self._closed = True
            self._stop.set()
        self._thread.join(timeout=max(0.1, self._interval * 2))
        after = self.coordinator.probe.read()
        self._record_peak(after)
        with self._close_lock:
            peak = self._peak
        record = self.coordinator._release(self, peak, after)
        with self._close_lock:
            self._close_record = record
        return record

    def __enter__(self) -> ResourceLease:
        self._context_token = self.coordinator._current_lease.set(self)
        return self

    def __exit__(self, _exc_type: object, _exc_value: object, _traceback: object) -> None:
        try:
            self.close()
        finally:
            if self._context_token is not None:
                self.coordinator._current_lease.reset(self._context_token)
                self._context_token = None

    def _sample_until_closed(self) -> None:
        while not self._stop.wait(self._interval):
            self._record_peak(self.coordinator.probe.read())

    def _record_peak(self, snapshot: ResourceSnapshot) -> None:
        with self._close_lock:
            current = self._peak
            self._peak = replace(
                current,
                memory_current_bytes=_max_optional(current.memory_current_bytes, snapshot.memory_current_bytes),
                memory_events={
                    key: max(current.memory_events.get(key, 0), value)
                    for key, value in (current.memory_events | snapshot.memory_events).items()
                },
                host_available_memory_bytes=_min_optional(
                    current.host_available_memory_bytes, snapshot.host_available_memory_bytes
                ),
                swap_free_bytes=_min_optional(current.swap_free_bytes, snapshot.swap_free_bytes),
                memory_pressure_some_avg10=_max_optional(
                    current.memory_pressure_some_avg10, snapshot.memory_pressure_some_avg10
                ),
                memory_pressure_full_avg10=_max_optional(
                    current.memory_pressure_full_avg10, snapshot.memory_pressure_full_avg10
                ),
                process_rss_bytes=_max_optional(current.process_rss_bytes, snapshot.process_rss_bytes),
            )


class ResourceCoordinator:
    """Admit one memory-intensive workload at a time using cgroup and host headroom."""

    def __init__(
        self,
        probe: CgroupProbe | None = None,
        *,
        sample_interval_seconds: float = 0.5,
        max_records: int = 100,
    ) -> None:
        self.probe = probe or CgroupProbe()
        self.sample_interval_seconds = max(0.01, float(sample_interval_seconds))
        self.max_records = max(1, int(max_records))
        self._lock = threading.RLock()
        self._current_lease: contextvars.ContextVar[ResourceLease | None] = contextvars.ContextVar(
            f"aoi_resource_lease_{id(self)}", default=None
        )
        self._active: ResourceLease | None = None
        self._records: list[dict[str, object]] = []
        self._denials: list[dict[str, object]] = []
        self._last_decision: dict[str, object] = {"allowed": False, "reason": "not_checked"}
        self._external_busy_checks: list[Callable[[], str | None]] = []

    def register_external_busy_check(self, check_fn: Callable[[], str | None]) -> None:
        """Register a non-blocking callback reporting an active external heavy job (e.g. OpenClaw dreaming)."""
        with self._lock:
            if check_fn not in self._external_busy_checks:
                self._external_busy_checks.append(check_fn)

    def _external_busy_reason(self) -> str | None:
        with self._lock:
            checks = list(self._external_busy_checks)
        for fn in checks:
            try:
                reason = fn()
            except Exception:
                reason = None
            if reason:
                return str(reason)
        return None

    @property
    def last_decision(self) -> dict[str, object]:
        with self._lock:
            return dict(self._last_decision)

    @property
    def records(self) -> list[dict[str, object]]:
        with self._lock:
            return list(self._records)

    @property
    def latest_record(self) -> dict[str, object]:
        with self._lock:
            return dict(self._records[-1]) if self._records else {}

    @property
    def denials(self) -> list[dict[str, object]]:
        with self._lock:
            return [dict(item) for item in self._denials]

    def get_stats(self) -> dict[str, object]:
        with self._lock:
            return {
                "active_workload": self._active.workload if self._active is not None else None,
                "records": [dict(item) for item in self._records],
                "denials": [dict(item) for item in self._denials],
                "last_decision": dict(self._last_decision),
            }

    def snapshot(self) -> ResourceSnapshot:
        return self.probe.read()

    def has_current_lease(self) -> bool:
        return self._current_lease.get() is not None

    def memory_tight(self) -> bool:
        return self._denial_reason(self.snapshot()) is not None

    def try_acquire(self, workload: str) -> ResourceLease | None:
        lease, _decision = self.try_acquire_with_decision(workload)
        return lease

    def try_acquire_with_decision(
        self,
        workload: str,
    ) -> tuple[ResourceLease | None, dict[str, object]]:
        clean_workload = str(workload or "heavy_workload")[:100]
        with self._lock:
            if self._active is not None:
                snapshot = self.probe.read()
                decision = self._decision(False, clean_workload, "heavy_workload_in_progress", snapshot)
                self._record_denial(decision)
                return None, dict(decision)

            before = self.probe.read()
            ext_reason = self._external_busy_reason()
            if ext_reason:
                decision = self._decision(False, clean_workload, ext_reason, before)
                self._record_denial(decision)
                return None, dict(decision)
            reason = self._denial_reason(before)
            if reason:
                decision = self._decision(False, clean_workload, reason, before)
                self._record_denial(decision)
                return None, dict(decision)

            lease = ResourceLease(self, clean_workload, before, self.sample_interval_seconds)
            self._active = lease
            decision = self._decision(True, clean_workload, None, before)
            self._last_decision = decision
            return lease, dict(decision)

    def _record_denial(self, decision: dict[str, object]) -> None:
        self._last_decision = dict(decision)
        record = {**decision, "decided_at": time.time()}
        self._denials.append(record)
        del self._denials[:-self.max_records]

    def _release(
        self,
        lease: ResourceLease,
        peak: ResourceSnapshot,
        after: ResourceSnapshot,
    ) -> dict[str, object]:
        record: dict[str, object] = {
            "workload": lease.workload,
            "admitted": True,
            "denial_reason": None,
            "cgroup_observed": lease.before.cgroup_status == "available",
            "before": lease.before.as_dict(),
            "peak": peak.as_dict(),
            "after": after.as_dict(),
        }
        with self._lock:
            if self._active is lease:
                self._active = None
            self._records.append(record)
            del self._records[:-self.max_records]
            self._last_decision = {
                "allowed": True,
                "workload": lease.workload,
                "reason": None,
                "cgroup_observed": record["cgroup_observed"],
                "snapshot": after.as_dict(),
            }
        return record

    @staticmethod
    def _decision(
        allowed: bool,
        workload: str,
        reason: str | None,
        snapshot: ResourceSnapshot,
    ) -> dict[str, object]:
        return {
            "allowed": allowed,
            "workload": workload,
            "reason": reason,
            "cgroup_observed": snapshot.cgroup_status == "available",
            "snapshot": snapshot.as_dict(),
        }

    @staticmethod
    def _denial_reason(snapshot: ResourceSnapshot) -> str | None:
        limit = snapshot.effective_cgroup_limit_bytes
        if limit is not None:
            if snapshot.memory_current_bytes is None:
                return "cgroup_memory_usage_unavailable"
            if snapshot.memory_current_bytes >= limit * _CGROUP_MEMORY_THRESHOLD:
                return "cgroup_memory_at_threshold"
        if snapshot.host_available_memory_bytes is None:
            return "host_memory_unavailable"
        if snapshot.host_available_memory_bytes < _HOST_MEMORY_RESERVE:
            return "host_memory_below_reserve"
        if snapshot.swap_free_bytes is None:
            return "swap_unavailable"
        if snapshot.swap_free_bytes < _SWAP_RESERVE:
            return "swap_below_reserve"
        if (
            snapshot.memory_pressure_full_avg10 is not None
            and snapshot.memory_pressure_full_avg10 >= _MEMORY_PRESSURE_THRESHOLD
        ):
            return "memory_pressure_high"
        return None


@contextmanager
def resource_admission(coordinator: ResourceCoordinator | None, workload: str):
    """Hold a shared heavy-work lease for the full synchronous operation."""
    if coordinator is None or coordinator.has_current_lease():
        yield
        return
    lease, decision = coordinator.try_acquire_with_decision(workload)
    if lease is None:
        raise ResourceAdmissionDenied(
            workload,
            str(decision.get("reason") or "resource_admission_denied"),
            cgroup_observed=bool(decision.get("cgroup_observed")),
        )
    with lease:
        yield


def _max_optional(left: int | float | None, right: int | float | None) -> int | float | None:
    if left is None:
        return right
    if right is None:
        return left
    return max(left, right)


def _min_optional(left: int | float | None, right: int | float | None) -> int | float | None:
    if left is None:
        return right
    if right is None:
        return left
    return min(left, right)
