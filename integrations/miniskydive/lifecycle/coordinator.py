"""Single GUI Execution Coordinator — mutual exclusion across Friday Native, MiniSkydive, and NOCA.

Guarantees:
- At most ONE backend holds mouse/keyboard/GUI control at any instant
- Clean cancellation, timeout, and emergency stop propagation
- Verified release before another backend may acquire control
- Privacy-redacted bounded audit log (never stores screenshots, transcripts, credentials, or raw paths)
"""
from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Callable, Literal

from ..permissions.policy import ActionRiskTier, redact_sensitive_text

ExecutionBackend = Literal["none", "friday_native", "miniskydive", "noca"]


@dataclass(frozen=True)
class GuiLease:
    lease_id: str
    backend: ExecutionBackend
    turn_id: str
    risk_tier: ActionRiskTier
    acquired_at_ms: int
    timeout_ms: int


@dataclass(frozen=True)
class AuditRecord:
    ts_ms: int
    event: str
    backend: ExecutionBackend
    turn_id: str
    risk_tier: ActionRiskTier
    status: str
    summary: str


class GuiExecutionCoordinator:
    def __init__(self, *, max_audit: int = 100) -> None:
        self._lock = threading.Lock()
        self._active_lease: GuiLease | None = None
        self._seq = 0
        self._emergency_stopped = False
        self._cancel_callbacks: dict[str, Callable[[str], None]] = {}
        self._audit: deque[AuditRecord] = deque(maxlen=max_audit)

    def _now_ms(self) -> int:
        return int(time.time() * 1000)

    def _evict_expired_locked(self, now_ms: int) -> None:
        lease = self._active_lease
        if lease is not None and now_ms >= lease.acquired_at_ms + lease.timeout_ms:
            cb = self._cancel_callbacks.pop(lease.lease_id, None)
            self._active_lease = None
            self._record_locked("lease_timeout", lease.backend, lease.turn_id, lease.risk_tier, "expired", "lease timed out")
            if cb is not None:
                try:
                    cb("timeout")
                except Exception:
                    pass

    def _record_locked(
        self,
        event: str,
        backend: ExecutionBackend,
        turn_id: str,
        risk_tier: ActionRiskTier,
        status: str,
        summary: str,
    ) -> None:
        self._audit.append(
            AuditRecord(
                ts_ms=self._now_ms(),
                event=event,
                backend=backend,
                turn_id=turn_id,
                risk_tier=risk_tier,
                status=status,
                summary=redact_sensitive_text(summary, max_len=120),
            )
        )

    def acquire(
        self,
        backend: ExecutionBackend,
        turn_id: str,
        risk_tier: ActionRiskTier = "reversible_local",
        *,
        timeout_ms: int = 15_000,
        on_cancel: Callable[[str], None] | None = None,
        supersede_same_turn: bool = False,
    ) -> tuple[GuiLease | None, str]:
        if backend == "none":
            return None, "invalid_backend"
        with self._lock:
            now = self._now_ms()
            self._evict_expired_locked(now)
            if self._emergency_stopped:
                self._record_locked("acquire_denied", backend, turn_id, risk_tier, "blocked", "emergency stop active")
                return None, "emergency_stop_active"
            if self._active_lease is not None:
                cur = self._active_lease
                if supersede_same_turn and cur.turn_id == turn_id:
                    cb = self._cancel_callbacks.pop(cur.lease_id, None)
                    self._active_lease = None
                    self._record_locked("lease_superseded", cur.backend, cur.turn_id, cur.risk_tier, "cancelled", "superseded by correction")
                    if cb is not None:
                        try:
                            cb("superseded")
                        except Exception:
                            pass
                else:
                    return None, f"busy:{cur.backend}:{cur.turn_id}"

            self._seq += 1
            lease = GuiLease(
                lease_id=f"gl_{self._seq}",
                backend=backend,
                turn_id=turn_id,
                risk_tier=risk_tier,
                acquired_at_ms=now,
                timeout_ms=max(500, timeout_ms),
            )
            self._active_lease = lease
            if on_cancel is not None:
                self._cancel_callbacks[lease.lease_id] = on_cancel
            self._record_locked("lease_acquired", backend, turn_id, risk_tier, "active", f"acquired {backend}")
            return lease, "acquired"

    def release(self, lease_id: str, *, status: str = "completed", summary: str = "released") -> bool:
        with self._lock:
            cur = self._active_lease
            if cur is None or cur.lease_id != lease_id:
                return False
            self._cancel_callbacks.pop(lease_id, None)
            self._active_lease = None
            self._record_locked("lease_released", cur.backend, cur.turn_id, cur.risk_tier, status, summary)
            return True

    def cancel_active(self, reason: str = "user_interrupt") -> bool:
        cb: Callable[[str], None] | None = None
        lease: GuiLease | None = None
        with self._lock:
            if self._active_lease is None:
                return False
            lease = self._active_lease
            cb = self._cancel_callbacks.pop(lease.lease_id, None)
            self._active_lease = None
            self._record_locked("lease_cancelled", lease.backend, lease.turn_id, lease.risk_tier, "cancelled", reason)
        if cb is not None:
            try:
                cb(reason)
            except Exception:
                pass
        return True

    def emergency_stop(self) -> bool:
        cb: Callable[[str], None] | None = None
        had_active = False
        with self._lock:
            self._emergency_stopped = True
            if self._active_lease is not None:
                had_active = True
                lease = self._active_lease
                cb = self._cancel_callbacks.pop(lease.lease_id, None)
                self._active_lease = None
                self._record_locked("emergency_stop", lease.backend, lease.turn_id, lease.risk_tier, "stopped", "emergency stop engaged")
            else:
                self._record_locked("emergency_stop", "none", "", "read_only_observation", "stopped", "emergency stop engaged")
        if cb is not None:
            try:
                cb("emergency_stop")
            except Exception:
                pass
        return had_active

    def reset_emergency_stop(self) -> None:
        with self._lock:
            self._emergency_stopped = False
            self._record_locked("emergency_reset", "none", "", "read_only_observation", "ready", "emergency stop cleared")

    def is_emergency_stopped(self) -> bool:
        with self._lock:
            return self._emergency_stopped

    def active_owner(self) -> ExecutionBackend:
        with self._lock:
            self._evict_expired_locked(self._now_ms())
            return self._active_lease.backend if self._active_lease is not None else "none"

    def active_lease(self) -> GuiLease | None:
        with self._lock:
            self._evict_expired_locked(self._now_ms())
            return self._active_lease

    def recent_audit(self, limit: int = 20) -> list[AuditRecord]:
        with self._lock:
            items = list(self._audit)
        return items[-max(1, min(100, limit)) :]
