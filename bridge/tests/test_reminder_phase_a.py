"""Phase A — Canonical Reminder Architecture, Migrations, Scheduler Hardening & API Tests."""

from __future__ import annotations

import asyncio
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from friday_api import create_app
from ops_engine import OpsEngine
from persistent_scheduler import PersistentScheduler, compute_next_occurrence_ms
from personal_os import PersonalOSEngine
from pocketdock_repository import PocketDockRepository
from proactive_engine import ProactiveEngine
from reminder_service import ReminderService, RevisionConflictError
from snapshot_store import SnapshotStore
from unified_pos import UnifiedPersonalOS

WIB = ZoneInfo("Asia/Jakarta")


def _make_service(tmp_path: Path) -> tuple[PersonalOSEngine, ReminderService]:
    pos = PersonalOSEngine(workspace_dir=tmp_path)
    pos.ensure_schema()
    svc = ReminderService(connect_fn=pos._connect, lock=pos._lock)
    return pos, svc


def test_legacy_pos_reminders_additive_migration_preserves_rows(tmp_path: Path) -> None:
    """Existing pre-Phase-A pos_reminders rows survive additive migration intact."""
    pos = PersonalOSEngine(workspace_dir=tmp_path)
    pos.ensure_schema()
    conn = pos._connect()
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS pos_reminders (
                id TEXT PRIMARY KEY,
                task_id TEXT,
                event_id TEXT,
                scheduled_at_ms INTEGER,
                timezone TEXT NOT NULL DEFAULT 'Asia/Jakarta',
                offset_minutes INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'scheduled',
                muted INTEGER NOT NULL DEFAULT 0,
                snoozed_until_ms INTEGER,
                delivery_status TEXT NOT NULL DEFAULT 'pending',
                created_at_ms INTEGER NOT NULL,
                updated_at_ms INTEGER NOT NULL
            );
            INSERT INTO pos_reminders VALUES
                ('rem-legacy-1', 'task-1', NULL, 1797000000000, 'Asia/Jakarta', 0, 'scheduled', 0, NULL, 'pending', 1796900000000, 1796900000000),
                ('rem-legacy-2', 'task-2', NULL, 1797001000000, 'Asia/Jakarta', 15, 'muted', 1, NULL, 'muted', 1796900000000, 1796900000000);
            """
        )
        conn.commit()
    finally:
        conn.close()

    svc = ReminderService(connect_fn=pos._connect, lock=pos._lock)
    r1 = svc.get_reminder("rem-legacy-1")
    r2 = svc.get_reminder("rem-legacy-2")
    assert r1 is not None
    assert r2 is not None
    assert r1["task_id"] == "task-1"
    assert r1["lifecycle_state"] == "scheduled"
    assert r1["title"] == "Reminder rem-legacy-1"
    assert r1["revision"] == 1
    assert r2["lifecycle_state"] == "cancelled"
    assert r2["muted"] is True

    # Calling ensure_schema again is idempotent
    svc._schema_ready = False
    svc.ensure_schema()
    assert svc.get_reminder("rem-legacy-1")["id"] == "rem-legacy-1"


def test_canonical_lifecycle_idempotency_revision_conflict_and_restart_recovery(tmp_path: Path) -> None:
    pos, svc = _make_service(tmp_path)
    base_ms = int(datetime(2026, 12, 22, 7, 0, tzinfo=WIB).timestamp() * 1000)

    c1 = svc.create_reminder(
        title="Bangun pagi kuliah",
        scheduled_at_ms=base_ms,
        reminder_type="wake_up",
        category="wake_up",
        priority="urgent",
        channels=["telegram", "desktop"],
        escalation_policy=[
            {"delay_min": 0, "channel": "telegram", "require_ack": True},
            {"delay_min": 3, "channel": "desktop", "require_ack": True},
            {"delay_min": 10, "channel": "telegram", "require_ack": False},
        ],
        idempotency_key="wakeup-20261222-0700",
        source_interface="chat",
    )
    assert c1["ok"] is True
    assert c1["deduplicated"] is False
    rid = c1["reminder"]["id"]
    assert c1["reminder"]["lifecycle_state"] == "scheduled"
    assert c1["reminder"]["revision"] == 1
    assert c1["scheduled_job"] is not None

    # Idempotent replay returns exact same canonical reminder ID
    c2 = svc.create_reminder(
        title="Bangun pagi kuliah",
        scheduled_at_ms=base_ms,
        idempotency_key="wakeup-20261222-0700",
        source_interface="telegram",
    )
    assert c2["deduplicated"] is True
    assert c2["reminder"]["id"] == rid

    # Optimistic revision check rejects stale client
    u1 = svc.update_reminder(rid, {"title": "Bangun jam 7 tepat"}, expected_revision=1, source_interface="web")
    assert u1["reminder"]["revision"] == 2
    with pytest.raises(RevisionConflictError) as exc_info:
        svc.update_reminder(rid, {"title": "Stale overwrite"}, expected_revision=1, source_interface="desktop")
    assert exc_info.value.current["revision"] == 2
    assert exc_info.value.current["title"] == "Bangun jam 7 tepat"

    # Simulate delivery of step 0 -> transitions to escalating and schedules step 1 (+3m)
    run0 = svc.scheduler.run_due_jobs(
        deliver_fn=lambda ch, job: {"ok": True, "provider": ch, "message_id": 4242, "status": "delivered"},
        now_ms=base_ms + 1000,
        on_job_outcome=svc.handle_scheduler_outcome,
    )
    assert len(run0["delivered"]) == 1
    after_step0 = svc.get_reminder(rid, include_attempts=True)
    assert after_step0 is not None
    assert after_step0["lifecycle_state"] == "escalating"
    assert len(after_step0["attempts"]) == 1
    assert after_step0["attempts"][0]["provider_ref"] == "4242"

    queued_jobs = svc.scheduler.list_jobs(status="queued", reminder_id=rid)
    assert len(queued_jobs) == 1
    assert queued_jobs[0]["escalation_step_idx"] == 1

    # Acknowledge immediately halts pending escalation step 1
    ack_res = svc.acknowledge_reminder(rid, via="telegram", now_ms=base_ms + 60_000)
    assert ack_res["reminder"]["lifecycle_state"] == "acknowledged"
    assert ack_res["reminder"]["acknowledged_via"] == "telegram"
    assert ack_res["cancelled_jobs"] >= 1
    assert svc.scheduler.list_jobs(status="queued", reminder_id=rid) == []

    # Snooze reschedules cleanly and survives full service/scheduler restart
    snooze_res = svc.snooze_reminder(rid, minutes=10, source_interface="web", now_ms=base_ms + 90_000)
    assert snooze_res["reminder"]["lifecycle_state"] == "snoozed"
    assert snooze_res["reminder"]["snooze_count"] == 1
    assert snooze_res["reminder"]["snoozed_until_ms"] == base_ms + 90_000 + 600_000

    # Simulate process restart: brand-new ReminderService instance against same SQLite DB
    svc_restarted = ReminderService(connect_fn=pos._connect, lock=pos._lock)
    reloaded = svc_restarted.get_reminder(rid)
    assert reloaded is not None
    assert reloaded["lifecycle_state"] == "snoozed"
    assert len(svc_restarted.scheduler.list_jobs(status="queued", reminder_id=rid)) == 1
    assert len(svc_restarted.list_events_since(0)) >= 5


def test_rfc5545_recurrence_dst_skip_pause_and_misfire_coalesce(tmp_path: Path) -> None:
    # 1. DST wall-clock preservation in America/New_York across spring-forward (2026-03-08)
    ny = ZoneInfo("America/New_York")
    before_dst_ms = int(datetime(2026, 3, 7, 7, 0, tzinfo=ny).timestamp() * 1000)
    after_dst_ms = compute_next_occurrence_ms(before_dst_ms, "FREQ=DAILY;INTERVAL=1", tz="America/New_York")
    assert after_dst_ms is not None
    after_local = datetime.fromtimestamp(after_dst_ms / 1000, tz=timezone.utc).astimezone(ny)
    assert (after_local.year, after_local.month, after_local.day, after_local.hour, after_local.minute) == (
        2026,
        3,
        8,
        7,
        0,
    )

    # 2. Multi-day weekly (Mon + Thu) with skipped date and monthly support
    mon_ms = int(datetime(2026, 12, 21, 20, 0, tzinfo=WIB).timestamp() * 1000)  # Monday
    nxt_thu = compute_next_occurrence_ms(mon_ms, "FREQ=WEEKLY;BYDAY=MO,TH", tz="Asia/Jakarta")
    assert nxt_thu is not None
    assert datetime.fromtimestamp(nxt_thu / 1000, tz=timezone.utc).astimezone(WIB).strftime("%Y-%m-%d") == "2026-12-24"

    # Skip Thursday Dec 24 -> jumps to Monday Dec 28
    nxt_skip = compute_next_occurrence_ms(
        mon_ms,
        "FREQ=WEEKLY;BYDAY=MO,TH",
        tz="Asia/Jakarta",
        skipped_dates={"2026-12-24"},
    )
    assert nxt_skip is not None
    assert datetime.fromtimestamp(nxt_skip / 1000, tz=timezone.utc).astimezone(WIB).strftime("%Y-%m-%d") == "2026-12-28"

    # Monthly rule
    jan_ms = int(datetime(2026, 1, 15, 9, 0, tzinfo=WIB).timestamp() * 1000)
    feb_ms = compute_next_occurrence_ms(jan_ms, "monthly:15", tz="Asia/Jakarta")
    assert feb_ms is not None
    assert datetime.fromtimestamp(feb_ms / 1000, tz=timezone.utc).astimezone(WIB).strftime("%Y-%m-%d %H:%M") == "2026-02-15 09:00"

    # 3. Misfire coalescing after 10 days of downtime jumps straight to future occurrence
    ten_days_later = mon_ms + 10 * 86_400_000
    coalesced = compute_next_occurrence_ms(
        mon_ms,
        "daily",
        tz="Asia/Jakarta",
        after_ms=ten_days_later,
        misfire_policy="coalesce",
    )
    assert coalesced is not None and coalesced > ten_days_later

    # 4. ReminderService pause, resume, skip_next, modify_future, and single-occurrence cancel
    _, svc = _make_service(tmp_path)
    created = svc.create_reminder(
        title="Nyicil skripsi",
        scheduled_at_ms=mon_ms,
        rrule="FREQ=WEEKLY;BYDAY=MO,TH",
        now_ms=mon_ms - 60_000,
    )
    rid = created["reminder"]["id"]

    skipped = svc.cancel_reminder(rid, scope="single", now_ms=mon_ms - 30_000)
    assert "2026-12-21" in skipped["reminder"]["exceptions"]
    assert skipped["reminder"]["lifecycle_state"] == "scheduled"

    paused = svc.manage_recurrence(rid, action="pause", now_ms=mon_ms - 20_000)
    assert paused["reminder"]["recurrence_paused"] is True
    assert svc.scheduler.list_jobs(status="queued", reminder_id=rid) == []

    resumed = svc.manage_recurrence(rid, action="resume", now_ms=mon_ms - 10_000)
    assert resumed["reminder"]["recurrence_paused"] is False
    assert len(svc.scheduler.list_jobs(status="queued", reminder_id=rid)) == 1

    modified = svc.manage_recurrence(rid, action="modify_future", rrule="daily", now_ms=mon_ms)
    assert modified["reminder"]["rrule"] == "FREQ=DAILY;INTERVAL=1"


def test_lease_fencing_prevents_stale_worker_double_completion_and_dlq_works(tmp_path: Path) -> None:
    pos, svc = _make_service(tmp_path)
    sched = svc.scheduler
    due_ms = 1_797_000_000_000

    res = sched.schedule_job(
        job_type="reminder",
        entity_id="rem-fence-1",
        reminder_id="rem-fence-1",
        run_at_ms=due_ms,
        payload={"reminder_id": "rem-fence-1", "title": "Fence test"},
        max_attempts=2,
        now_ms=due_ms - 5_000,
    )
    jid = res["job"]["id"]

    # Worker A claims job with 10s lease, then stalls while Worker B reclaims after lease expires
    c_a = sched.claim_due_jobs(worker_id="worker-A", now_ms=due_ms, lease_ms=10_000)
    assert len(c_a) == 1
    token_a = c_a[0]["lease_token"]
    assert token_a

    # Valid lease renewal works for owner A with correct token, fails with wrong token
    assert sched.renew_lease(jid, worker_id="worker-A", lease_token="wrong-token", now_ms=due_ms + 2_000) is False
    assert sched.renew_lease(jid, worker_id="worker-A", lease_token=token_a, extend_ms=5_000, now_ms=due_ms + 2_000) is True

    # After extended lease expires, Worker B reclaims the same job
    c_b = sched.claim_due_jobs(worker_id="worker-B", now_ms=due_ms + 15_000, lease_ms=60_000)
    assert len(c_b) == 1
    assert c_b[0]["lease_owner"] == "worker-B"
    assert c_b[0]["lease_token"] != token_a

    # Simulate Worker A returning late during run_due_jobs: if Worker B took over mid-delivery,
    # Worker A's fenced update must detect lease_lost and NOT overwrite Worker B!
    rem = svc.create_reminder(title="Mid-flight race", scheduled_at_ms=due_ms + 100_000, now_ms=due_ms)["reminder"]
    race_jid = svc.scheduler.list_jobs(reminder_id=rem["id"])[0]["id"]

    def _slow_deliver_that_loses_lease(_ch: str, job: dict) -> dict:
        # Another worker reclaims this job while delivery is in flight
        sched.claim_due_jobs(worker_id="worker-stealer", now_ms=job["lease_expires_at_ms"] + 1_000, lease_ms=60_000)
        return {"ok": True, "status": "delivered"}

    race_out = sched.run_due_jobs(
        deliver_fn=_slow_deliver_that_loses_lease,
        worker_id="worker-slow",
        now_ms=due_ms + 100_000,
    )
    assert race_jid in race_out["lease_lost"]
    assert race_jid not in race_out["delivered"]
    assert sched.get_job(race_jid)["lease_owner"] == "worker-stealer"

    # Real delivery failures hit exponential retry -> DLQ -> retry_delivery requeue
    fail_rem = svc.create_reminder(title="Retry test", scheduled_at_ms=due_ms + 200_000, now_ms=due_ms)["reminder"]
    svc.update_settings({"retry_max_attempts": 2})
    # Force max_attempts=2 on newly created reminder
    fail_rem2 = svc.create_reminder(title="DLQ test", scheduled_at_ms=due_ms + 200_000, now_ms=due_ms)["reminder"]
    r1 = sched.run_due_jobs(
        deliver_fn=lambda ch, job: {"ok": False, "error": "telegram_timeout"},
        now_ms=due_ms + 200_000,
        channels=("telegram",),
        on_job_outcome=svc.handle_scheduler_outcome,
    )
    assert len(r1["retrying"]) >= 1
    assert svc.get_reminder(fail_rem2["id"])["lifecycle_state"] == "notification_pending"

    r2 = sched.run_due_jobs(
        deliver_fn=lambda ch, job: {"ok": False, "error": "telegram_timeout"},
        now_ms=due_ms + 260_000,
        channels=("telegram",),
        on_job_outcome=svc.handle_scheduler_outcome,
    )
    assert len(r2["dead_letters"]) >= 1
    assert svc.get_reminder(fail_rem2["id"])["lifecycle_state"] == "delivery_failed"

    retry_res = svc.retry_delivery(fail_rem2["id"], now_ms=due_ms + 300_000)
    assert retry_res["ok"] is True
    assert retry_res["reminder"]["lifecycle_state"] == "scheduled"
    assert len(retry_res["requeued_dlq"]) == 1


def test_phone_opt_in_guardrails_and_single_reminder_scheduler_fix(tmp_path: Path) -> None:
    pos, svc = _make_service(tmp_path)
    # Default phone calling MUST be OFF and cannot be enabled before verification
    settings = svc.get_settings()
    assert settings["phone_call_enabled"] is False
    assert settings["phone_verified"] is False
    with pytest.raises(ValueError, match="verifying"):
        svc.update_settings({"phone_call_enabled": True})

    # Categories never silently inject phone_call
    cat = svc.upsert_category(
        category_id="custom_urgent",
        label="Custom Urgent",
        default_channels=["telegram", "phone_call"],
        default_escalation=[{"delay_min": 5, "channel": "phone_call"}],
    )
    assert "phone_call" not in cat["default_channels"]
    assert all(step["channel"] != "phone_call" for step in cat["default_escalation"])

    # Single-reminder via UnifiedPersonalOS creates canonical pos_reminders + pos_scheduled_jobs
    store = SnapshotStore(workspace_dir=tmp_path, live_mode=False)
    ops = OpsEngine(workspace_dir=tmp_path)
    repo = PocketDockRepository(base_url="http://127.0.0.1:19999", api_key="", store=store, ops_engine=ops, live_mode=False)
    upos = UnifiedPersonalOS(pocketdock_repository=repo, personal_os=pos, ops_engine=ops)

    ref_now = datetime(2026, 12, 21, 10, 0, tzinfo=WIB)
    nl_res = asyncio.run(
        upos.execute_natural_language("ingetin gw minum vitamin besok jam 8 pagi", now=ref_now, client_surface="chat")
    )
    assert nl_res["ok"] is True
    assert nl_res.get("reminder") is not None
    rem_id = nl_res["reminder"]["id"]
    assert len(upos.scheduler.list_jobs(status="queued", reminder_id=rem_id)) == 1

    # Completing the linked task cancels the pending canonical reminder & scheduler job
    tid = nl_res["task"]["id"]
    asyncio.run(upos.execute_crud(entity="task", action="complete", entity_id=tid, surface="web"))
    assert upos.reminders.get_reminder(rem_id)["lifecycle_state"] == "cancelled"
    assert upos.scheduler.list_jobs(status="queued", reminder_id=rem_id) == []


def test_split_brain_db_calendar_priority_and_backup_fixes(tmp_path: Path) -> None:
    pos = PersonalOSEngine(workspace_dir=tmp_path)
    pos.ensure_schema()
    svc = ReminderService(connect_fn=pos._connect, lock=pos._lock)
    proactive = ProactiveEngine(workspace_dir=tmp_path)
    ops = OpsEngine(workspace_dir=tmp_path)

    # 1. Calendar reminder enters canonical ReminderService ONLY (zero duplicate proactive Telegram alert)
    now = datetime(2026, 12, 21, 8, 50, tzinfo=WIB)
    proactive.add_calendar_event(
        title="Kelas Arsitektur Komputer",
        start_iso="2026-12-21T09:00:00+07:00",
        end_iso="2026-12-21T10:30:00+07:00",
        reminder_minutes=15,
    )
    q_res = proactive.queue_calendar_reminders(pos, now=now, reminder_service=svc)
    assert q_res["ok"] is True
    assert q_res["queued"] == 1
    listed = svc.list_reminders(view="all")
    assert any("Kelas Arsitektur Komputer" in r["title"] and r["category"] == "appointments" for r in listed["items"])
    # Verify NO duplicate proactive_notification was emitted when canonical ReminderService handled it
    assert len(pos.list_proactive_notifications(limit=10)) == 0

    # Verify legacy fallback path (reminder_service=None) still classifies calendar_reminder into personal_reminders/high
    q_legacy = proactive.queue_calendar_reminders(pos, now=now, reminder_service=None)
    assert q_legacy["ok"] is True
    assert q_legacy["queued"] == 1

    # Verify deliver_proactive_to_telegram classifies calendar_reminder into personal_reminders/high
    sent_msgs: list[str] = []

    async def _fake_send(msg: str, **_kwargs):
        sent_msgs.append(msg)
        return {"ok": True, "delivered": True}

    ops.send_telegram_message = _fake_send  # type: ignore[method-assign]
    deliv = asyncio.run(pos.deliver_proactive_to_telegram(ops, limit=5))
    assert deliv["ok"] is True
    # Confirm NotificationIntelligenceEngine in ops_state.db recorded category='personal_reminders', severity='high'
    conn = pos._connect()
    try:
        ev = conn.execute("SELECT category, severity FROM tg_notification_events ORDER BY detected_at_ms DESC LIMIT 1").fetchone()
    finally:
        conn.close()
    assert ev is not None
    assert ev[0] == "personal_reminders"
    assert ev[1] == "high"

    # 2. Legacy pos_calendar_events migration mirrors into ProactiveEngine cleanly & idempotently
    conn = pos._connect()
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS pos_calendar_events (
                id TEXT PRIMARY KEY, title TEXT NOT NULL, start_at TEXT NOT NULL, end_at TEXT NOT NULL,
                start_ms INTEGER NOT NULL, end_ms INTEGER NOT NULL, duration_min INTEGER NOT NULL DEFAULT 60,
                notes TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'scheduled',
                surface TEXT NOT NULL DEFAULT 'aoi_web', created_at_ms INTEGER NOT NULL, updated_at_ms INTEGER NOT NULL
            );
            INSERT INTO pos_calendar_events VALUES
                ('cal-old-1', 'Bimbingan Skripsi', '2026-12-23T14:00:00+07:00', '2026-12-23T15:00:00+07:00',
                 1798009200000, 1798012800000, 60, 'Ruang 301', 'scheduled', 'aoi_web', 1797900000000, 1797900000000);
            """
        )
        conn.commit()
    finally:
        conn.close()
    m1 = svc.migrate_legacy_pos_calendar_events(proactive)
    assert m1["migrated"] == 1
    m2 = svc.migrate_legacy_pos_calendar_events(proactive)
    assert m2["migrated"] == 0

    # 3. Backup now includes ops_state.db and intel_brain.db
    (tmp_path / "memory" / "intel_brain.db").write_bytes(b"")
    sqlite3.connect(tmp_path / "memory" / "intel_brain.db").close()
    b_res = ops.run_sqlite_backup(keep=3)
    backed_names = {d["name"] for d in b_res["databases"]}
    assert "ops_state.db" in backed_names
    assert "intel_brain.db" in backed_names
    assert "aoi_ops.db" in backed_names


def test_canonical_reminder_rest_api_and_legacy_shims(tmp_path: Path) -> None:
    app = create_app(workspace_dir=tmp_path, live_mode=False, api_token="test-op-token")
    headers = {"Authorization": "Bearer test-op-token"}
    client = TestClient(app)

    # Unauthorized request blocked
    assert client.get("/api/reminders").status_code == 401

    # Create canonical reminder
    future_iso = (datetime.now(WIB) + timedelta(hours=3)).isoformat()
    r_create = client.post(
        "/api/reminders",
        headers=headers,
        json={
            "title": "Submit proposal AI",
            "scheduled_at": future_iso,
            "category": "academic",
            "priority": "high",
            "rrule": "weekly:mon,thu",
            "channels": ["telegram", "desktop", "web"],
            "idempotency_key": "api-test-1",
        },
    )
    assert r_create.status_code == 200
    body = r_create.json()
    assert body["ok"] is True
    rid = body["reminder"]["id"]
    assert body["reminder"]["rrule"] == "FREQ=WEEKLY;BYDAY=MO,TH"

    # List & get
    r_list = client.get("/api/reminders?view=upcoming", headers=headers)
    assert r_list.status_code == 200
    assert r_list.json()["total"] == 1
    assert r_list.json()["counts"]["recurring"] == 1

    r_get = client.get(f"/api/reminders/{rid}", headers=headers)
    assert r_get.status_code == 200
    assert r_get.json()["reminder"]["id"] == rid

    # Patch with valid revision succeeds; stale revision returns 409 with latest state
    r_patch = client.patch(
        f"/api/reminders/{rid}",
        headers=headers,
        json={"title": "Submit proposal AI v2", "expected_revision": 1},
    )
    assert r_patch.status_code == 200
    assert r_patch.json()["reminder"]["revision"] == 2

    r_conflict = client.patch(
        f"/api/reminders/{rid}",
        headers=headers,
        json={"title": "Stale edit", "expected_revision": 1},
    )
    assert r_conflict.status_code == 409
    assert r_conflict.json()["current"]["revision"] == 2

    # Snooze, Ack, Complete, Recurrence, Diagnostics, Events, Settings, Categories
    assert client.post(f"/api/reminders/{rid}/snooze", headers=headers, json={"minutes": 20}).status_code == 200
    assert client.post(f"/api/reminders/{rid}/ack", headers=headers, json={"via": "telegram"}).status_code == 200
    assert client.post(f"/api/reminders/{rid}/recurrence", headers=headers, json={"action": "pause"}).status_code == 200
    assert client.post(f"/api/reminders/{rid}/complete", headers=headers, json={}).status_code == 200

    r_diag = client.get("/api/reminders/diagnostics", headers=headers)
    assert r_diag.status_code == 200
    assert r_diag.json()["phone_call_enabled"] is False

    r_events = client.get("/api/reminders/events?since_seq=0", headers=headers)
    assert r_events.status_code == 200
    assert len(r_events.json()["events"]) >= 5

    # Settings refuses enabling phone calls without verified destination number
    r_bad_set = client.patch("/api/reminders/settings", headers=headers, json={"phone_call_enabled": True})
    assert r_bad_set.status_code == 422

    # Categories include built-ins & support custom category
    r_cats = client.get("/api/reminders/categories", headers=headers)
    assert r_cats.status_code == 200
    assert len(r_cats.json()["categories"]) >= 11

    # Legacy task ack shim syncs canonical reminder linked by task_id
    linked = client.post(
        "/api/reminders",
        headers=headers,
        json={"title": "Linked task reminder", "task_id": "t-legacy-99", "scheduled_at": future_iso},
    ).json()["reminder"]
    r_legacy_ack = client.post(
        "/api/tasks/reminders/ack",
        headers=headers,
        json={"dedup_key": "task:t-legacy-99:1", "task_id": "t-legacy-99", "client_surface": "desktop_notch"},
    )
    assert r_legacy_ack.status_code == 200
    assert client.get(f"/api/reminders/{linked['id']}", headers=headers).json()["reminder"]["lifecycle_state"] == "acknowledged"
