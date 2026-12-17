"""
Phase 3 — Persistent Scheduler Reliability, Reboot Recovery, Backoff, DLQ & Concurrency Tests.

All tests use controlled deterministic UTC epoch-ms clocks (zero real-time sleeps).
"""

from __future__ import annotations

import asyncio
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

BRIDGE_DIR = Path(__file__).resolve().parents[1]
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))

from brain_notes import SecondBrainStore  # noqa: E402
from nlp_engine import DEFAULT_TZ  # noqa: E402
from persistent_scheduler import PersistentScheduler  # noqa: E402
from personal_os import PersonalOSEngine  # noqa: E402
from unified_pos import UnifiedPersonalOS  # noqa: E402


class _FakePocketDockRepo:
    def __init__(self) -> None:
        self.tasks: list[dict[str, Any]] = []

    async def list_tasks(self) -> dict[str, Any]:
        return {"reachable": True, "source": "pocketdock", "tasks": list(self.tasks)}

    async def push_tasks(self, incoming: list[dict[str, Any]]) -> dict[str, Any]:
        by_id = {str(t["id"]): t for t in self.tasks}
        for item in incoming:
            by_id[str(item["id"])] = item
        self.tasks = list(by_id.values())
        return {"reachable": True, "source": "pocketdock", "applied": len(incoming), "tasks": list(self.tasks)}


def _ms(y: int, m: int, d: int, hh: int, mm: int = 0) -> int:
    return int(datetime(y, m, d, hh, mm, 0, tzinfo=DEFAULT_TZ).astimezone(timezone.utc).timestamp() * 1000)


def test_durable_persistence_and_vps_reboot_missed_job_recovery(tmp_path: Path) -> None:
    pos1 = PersonalOSEngine(tmp_path)
    sched1 = PersistentScheduler(connect_fn=pos1._connect, lock=pos1._lock, tz=DEFAULT_TZ)

    t_create = _ms(2026, 12, 18, 8, 0)
    t_due = _ms(2026, 12, 18, 9, 0)
    res = sched1.schedule_job(
        job_type="reminder",
        entity_id="rem-reboot-1",
        run_at_ms=t_due,
        payload={"title": "Meeting dosen"},
        idempotency_key="reboot-key-1",
        now_ms=t_create,
    )
    assert res["ok"] and not res["deduplicated"]
    jid = res["job"]["id"]

    # Duplicate schedule with same idempotency_key -> deduplicated!
    dup = sched1.schedule_job(
        job_type="reminder",
        entity_id="rem-reboot-1",
        run_at_ms=t_due,
        payload={"title": "Meeting dosen"},
        idempotency_key="reboot-key-1",
        now_ms=t_create + 1000,
    )
    assert dup["deduplicated"] is True and dup["job"]["id"] == jid

    # Simulate service restart / VPS reboot: brand-new engine & scheduler instances at 09:20 (missed by 20m!)
    pos2 = PersonalOSEngine(tmp_path)
    sched2 = PersistentScheduler(connect_fn=pos2._connect, lock=pos2._lock, tz=DEFAULT_TZ)
    delivered: list[tuple[str, str]] = []
    out = sched2.run_due_jobs(
        deliver_fn=lambda ch, job: (delivered.append((ch, job["id"])) or {"ok": True, "status": "delivered"}),
        now_ms=_ms(2026, 12, 18, 9, 20),
    )
    assert out["delivered"] == [jid]
    assert delivered == [("telegram", jid)]
    assert sched2.get_job(jid)["status"] == "delivered"


def test_crashed_worker_lease_recovery_and_zero_double_claim(tmp_path: Path) -> None:
    pos = PersonalOSEngine(tmp_path)
    sched = PersistentScheduler(connect_fn=pos._connect, lock=pos._lock, tz=DEFAULT_TZ)
    t_due = _ms(2026, 12, 18, 10, 0)
    jid = sched.schedule_job(job_type="reminder", entity_id="rem-c1", run_at_ms=t_due, now_ms=t_due - 10_000)["job"]["id"]

    # Worker A claims the job; Worker B racing at the same timestamp MUST get 0 jobs!
    a_claimed = sched.claim_due_jobs(worker_id="worker-A", now_ms=t_due, lease_ms=30_000)
    b_claimed = sched.claim_due_jobs(worker_id="worker-B", now_ms=t_due + 1_000, lease_ms=30_000)
    assert [j["id"] for j in a_claimed] == [jid]
    assert b_claimed == []

    # Simulate Worker A crashing: after 30s lease expires, Worker B recovers the job!
    recovered = sched.claim_due_jobs(worker_id="worker-B", now_ms=t_due + 31_000, lease_ms=30_000)
    assert [j["id"] for j in recovered] == [jid]
    assert recovered[0]["lease_owner"] == "worker-B"


def test_channel_fallback_backoff_retry_dlq_and_requeue(tmp_path: Path) -> None:
    pos = PersonalOSEngine(tmp_path)
    sched = PersistentScheduler(connect_fn=pos._connect, lock=pos._lock, tz=DEFAULT_TZ)
    t0 = _ms(2026, 12, 18, 11, 0)

    # 1. Channel fallback: telegram fails -> desktop_notch succeeds
    j_fb = sched.schedule_job(job_type="reminder", entity_id="rem-fb", run_at_ms=t0, now_ms=t0)["job"]["id"]

    def _deliver_fb(ch: str, job: dict[str, Any]) -> dict[str, Any]:
        if ch == "telegram":
            return {"ok": False, "error": "telegram_timeout"}
        return {"ok": True, "status": "delivered"}

    r_fb = sched.run_due_jobs(deliver_fn=_deliver_fb, now_ms=t0)
    assert r_fb["delivered"] == [j_fb]
    assert sched.get_job(j_fb)["delivery_channel"] == "desktop_notch"
    logs = sched.list_delivery_log(j_fb)
    assert any(l["channel"] == "telegram" and l["status"] == "failed" for l in logs)
    assert any(l["channel"] == "desktop_notch" and l["status"] == "delivered" for l in logs)

    # 2. All channels fail -> bounded backoff retry -> Dead-Letter Queue -> Requeue recovery
    j_dlq = sched.schedule_job(
        job_type="reminder",
        entity_id="rem-dlq",
        run_at_ms=t0,
        max_attempts=2,
        now_ms=t0,
    )["job"]["id"]

    r1 = sched.run_due_jobs(deliver_fn=lambda ch, job: {"ok": False, "error": "offline"}, now_ms=t0)
    assert r1["retrying"] == [j_dlq]
    job_after_1 = sched.get_job(j_dlq)
    assert job_after_1["attempts"] == 1
    assert job_after_1["run_at_ms"] == t0 + 30_000  # 30s backoff

    # Second failure exhausts max_attempts=2 -> moved to dead_letter!
    r2 = sched.run_due_jobs(deliver_fn=lambda ch, job: {"ok": False, "error": "offline"}, now_ms=t0 + 35_000)
    assert len(r2["dead_letters"]) == 1
    dlq_id = r2["dead_letters"][0]
    assert sched.get_job(j_dlq)["status"] == "dead_letter"
    assert sched.get_health(now_ms=t0 + 35_000)["open_dead_letters"] == 1

    # Requeue dead letter -> delivers cleanly once network returns
    rq = sched.requeue_dead_letter(dlq_id, now_ms=t0 + 60_000)
    assert rq["ok"] and rq["status"] == "queued"
    r3 = sched.run_due_jobs(deliver_fn=lambda ch, job: {"ok": True, "status": "delivered"}, now_ms=t0 + 60_000)
    assert r3["delivered"] == [j_dlq]
    assert sched.get_health(now_ms=t0 + 60_000)["open_dead_letters"] == 0


def test_quiet_hours_deferral_and_urgent_override(tmp_path: Path) -> None:
    pos = PersonalOSEngine(tmp_path)
    sched = PersistentScheduler(connect_fn=pos._connect, lock=pos._lock, tz=DEFAULT_TZ, quiet_hours=(23, 6))
    t_night = _ms(2026, 12, 18, 2, 0)  # 02:00 WIB (inside 23:00-06:00 quiet hours)

    j_norm = sched.schedule_job(job_type="reminder", entity_id="rem-q1", run_at_ms=t_night, priority="normal", now_ms=t_night)["job"]["id"]
    j_urg = sched.schedule_job(job_type="reminder", entity_id="rem-q2", run_at_ms=t_night, priority="urgent", now_ms=t_night)["job"]["id"]

    out = sched.run_due_jobs(deliver_fn=lambda ch, job: {"ok": True, "status": "delivered"}, now_ms=t_night)
    assert out["delivered"] == [j_urg]
    assert out["deferred_quiet_hours"] == [j_norm]
    deferred_job = sched.get_job(j_norm)
    assert deferred_job["status"] == "queued"
    assert deferred_job["run_at_ms"] == _ms(2026, 12, 18, 6, 0)


def test_recurrence_advancement_snooze_ack_and_reminder_mute_integration(tmp_path: Path) -> None:
    async def run() -> None:
        pos = PersonalOSEngine(tmp_path)
        brain = SecondBrainStore(tmp_path)
        repo = _FakePocketDockRepo()
        upos = UnifiedPersonalOS(pocketdock_repository=repo, personal_os=pos, second_brain=brain, tz=DEFAULT_TZ)

        # 1. Create task + reminder -> automatically enqueues durable scheduler job!
        c = await upos.execute_crud(entity="task", action="create", data={"title": "Minum vitamin"})
        tid = c["task"]["id"]
        t_due = _ms(2026, 12, 18, 8, 0)
        rem_res = upos.create_reminder(task_id=tid, scheduled_at_ms=t_due)
        assert rem_res["scheduled_job"] is not None
        jid = rem_res["scheduled_job"]["id"]

        # Snooze 15m -> advances run_at_ms
        snz = upos.scheduler.snooze_job(jid, minutes=15, now_ms=t_due)
        assert snz["ok"] and snz["run_at_ms"] == t_due + 15 * 60_000

        # Mute reminder -> cancels queued scheduler job WITHOUT deleting underlying task!
        muted = upos.mute_reminders_for_task(tid, muted=True)
        assert muted["cancelled_jobs"] == 1
        assert upos.scheduler.get_job(jid)["status"] == "cancelled"
        assert (await upos.execute_crud(entity="task", action="get", entity_id=tid))["task"]["statusName"] == "TODO"

        # 2. Recurring job advances automatically when active, stops when paused!
        upos.create_recurrence_rule(task_id=tid, rrule="daily", next_occurrence_ms=t_due)
        j_rec = upos.scheduler.schedule_job(
            job_type="reminder",
            entity_id=tid,
            run_at_ms=t_due,
            payload={"task_id": tid},
            rrule="daily",
            now_ms=t_due,
        )["job"]["id"]
        out1 = upos.scheduler.run_due_jobs(deliver_fn=lambda ch, job: {"ok": True, "status": "delivered"}, now_ms=t_due)
        assert len(out1["next_recurring"]) == 1
        next_jid = out1["next_recurring"][0]

        # Acknowledge delivered job
        ack = upos.scheduler.acknowledge_job(j_rec, now_ms=t_due + 5_000)
        assert ack["ok"] and upos.scheduler.get_job(j_rec)["status"] == "acknowledged"

        # Pause recurrence -> delivering next_jid MUST NOT schedule a 3rd occurrence!
        upos.manage_recurrence(tid, action="pause")
        out2 = upos.scheduler.run_due_jobs(
            deliver_fn=lambda ch, job: {"ok": True, "status": "delivered"},
            now_ms=t_due + 86_400_000,
        )
        assert out2["delivered"] == [next_jid]
        assert out2["next_recurring"] == []

    asyncio.run(run())
