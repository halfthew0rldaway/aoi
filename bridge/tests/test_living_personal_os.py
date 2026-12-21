"""End-to-end integration tests for AOI Living Personal OS Evolution (Phases 1–11)."""

from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routes_living_os import build_router as build_living_router
from api.routes_reminders import build_router as build_reminders_router
from event_fabric import AOIEventFabric
from focus_engine import FocusSessionEngine
from personal_os_intelligence import PersonalOSIntelligence
from reminder_service import ReminderService


def _make_conn_fn(db_path: Path):
    def _connect() -> sqlite3.Connection:
        conn = sqlite3.connect(str(db_path), check_same_thread=False)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute(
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
            )
            """
        )
        return conn

    return _connect


def test_event_fabric_idempotency_isolation_and_replay(tmp_path: Path):
    lock = threading.RLock()
    ef = AOIEventFabric(connect_fn=_make_conn_fn(tmp_path / "pos.db"), lock=lock)

    seen_ok: list[str] = []
    flaky_calls = [0]

    def good_consumer(ev):
        seen_ok.append(ev["event_id"])
        return {"handled": True}

    def flaky_consumer(ev):
        flaky_calls[0] += 1
        if flaky_calls[0] == 1:
            raise RuntimeError("transient downstream failure")
        return {"recovered": True}

    ef.register_consumer("good", good_consumer, event_types=("task.completed",))
    ef.register_consumer("flaky", flaky_consumer, event_types=("task.completed",))

    r1 = ef.publish(
        event_type="task.completed",
        source="pocketdock",
        entity_type="task",
        entity_id="tsk-100",
        context={"title": "Finish thesis chapter 3"},
        idempotency_key="tsk-100-done-1",
    )
    assert r1["duplicate"] is False
    assert r1["event"]["status"] == "partial_failed"
    assert len(seen_ok) == 1  # good consumer still ran despite flaky failure!

    # Duplicate event is safely ignored
    r_dup = ef.publish(
        event_type="task.completed",
        source="pocketdock",
        entity_type="task",
        entity_id="tsk-100",
        context={"title": "Finish thesis chapter 3"},
        idempotency_key="tsk-100-done-1",
    )
    assert r_dup["duplicate"] is True
    assert len(seen_ok) == 1

    # Replay recovers only the failed consumer without re-running good_consumer
    rep = ef.replay_unprocessed()
    assert rep["replayed"] == 1
    assert rep["succeeded"] == 1
    assert len(seen_ok) == 1


def test_focus_session_lifecycle_activity_city_momentum_and_undo(tmp_path: Path):
    lock = threading.RLock()
    conn_fn = _make_conn_fn(tmp_path / "pos.db")
    ef = AOIEventFabric(connect_fn=conn_fn, lock=lock)
    fe = FocusSessionEngine(connect_fn=conn_fn, lock=lock, event_fabric=ef)
    pi = PersonalOSIntelligence(connect_fn=conn_fn, lock=lock, event_fabric=ef, focus_engine=fe)
    rem_svc = ReminderService(connect_fn=conn_fn, lock=lock)
    rem_svc.attach_event_fabric(ef)

    t0 = int(time.time() * 1000)
    # Start -> Pause -> Resume -> Extend -> Complete focus session
    started = fe.start_session(title="Skripsi Chapter 4", duration_min=45, project_id="proj-skripsi", dnd_enabled=True, now_ms=t0)["session"]
    assert started["dnd_active"] is True
    paused = fe.pause_session(started["id"], now_ms=t0 + 600_000)["session"]
    assert paused["status"] == "paused"
    assert paused["dnd_active"] is False
    assert paused["elapsed_sec"] == 600
    resumed = fe.resume_session(started["id"], now_ms=t0 + 900_000)["session"]
    assert resumed["status"] == "running"
    ext = fe.extend_session(started["id"], add_minutes=15, now_ms=t0 + 900_000)["session"]
    assert ext["duration_min"] == 60
    comp = fe.complete_session(started["id"], now_ms=t0 + 1_500_000)["session"]
    assert comp["status"] == "completed"
    assert comp["elapsed_sec"] == 1200

    # Activity City & Timeline reflect the verified completed focus session
    city = pi.build_activity_city(days=14)
    assert city["totals"]["focus"] == 1
    assert city["totals"]["total"] >= 1
    tl = pi.build_timeline(days=7, domain="focus_session")
    assert any(i["event_type"] == "focus_session.completed" for i in tl["items"])

    # Create reminder -> Complete -> Undo within 5s grace window!
    rem = rem_svc.create_reminder(title="Email advisor", priority="high", scheduled_at_ms=t0 - 120_000)["reminder"]
    done = rem_svc.complete_reminder(rem["id"], source_interface="web", now_ms=t0)["reminder"]
    assert done["lifecycle_state"] == "completed"

    # Override presentation (validated enum)
    ov = rem_svc.set_presentation_override(rem["id"], {"silent": True, "motion_profile": "pulse"})
    assert ov["reminder"]["notification_presentation"]["sound_cue"] == "none"

    undone = rem_svc.undo_reminder_action(
        rem["id"],
        previous_state="due",
        expected_revision=ov["reminder"]["revision"],
        now_ms=t0 + 2_000,
    )["reminder"]
    assert undone["lifecycle_state"] == "due"

    # Knowledge Connection dedup & weekly receipts consistency
    c1 = pi.create_connection(source_type="project", source_id="proj-skripsi", relation="has_task", target_type="task", target_id="tsk-1")
    c2 = pi.create_connection(source_type="project", source_id="proj-skripsi", relation="has_task", target_type="task", target_id="tsk-1")
    assert c1["created"] is True
    assert c2["created"] is False
    assert len(pi.list_connections()) == 1

    rec = pi.generate_weekly_receipts(reminder_service=rem_svc)
    assert rec["ok"] is True
    assert rec["receipt"]["metrics"]["reminders_completed_week"] >= 1


def test_living_os_http_endpoints_and_missed_summary(tmp_path: Path):
    lock = threading.RLock()
    conn_fn = _make_conn_fn(tmp_path / "pos.db")
    rem_svc = ReminderService(connect_fn=conn_fn, lock=lock)

    class _Pos:
        _connect = staticmethod(conn_fn)
        _lock = lock

    class _Ctx:
        personal_os = _Pos()
        reminder_service = rem_svc
        second_brain = None
        learning_engine = None
        store = None
        token_ledger = None
        pocketdock_url = "http://127.0.0.1:18880"
        pocketdock_key = ""
        live_mode = False

        @staticmethod
        def require_auth():
            return {"tier": "operator"}

        @staticmethod
        def require_privileged():
            return {"tier": "operator"}

    app = FastAPI()
    ctx = _Ctx()
    app.include_router(build_living_router(ctx))  # type: ignore[arg-type]
    app.include_router(build_reminders_router(ctx))  # type: ignore[arg-type]
    client = TestClient(app)

    now_ms = int(time.time() * 1000)
    rem_svc.create_reminder(title="Missed standup", priority="urgent", scheduled_at_ms=now_ms - 300_000)

    assert client.get("/api/living/health/pulse").status_code == 200
    ctx_sum = client.get("/api/living/context/summary").json()
    assert set(ctx_sum["tokens"].keys()) == {"memory", "pulse", "graph", "tasks"}

    today = client.get("/api/living/today").json()
    assert today["ok"] is True

    prompts = client.get("/api/living/prompts").json()["prompts"]
    assert [p["label"] for p in prompts] == ["Morning Brief", "Skripsi Critique", "VPS Check"]

    missed = client.get(f"/api/reminders/missed-summary?since_ms={now_ms - 600_000}").json()
    assert missed["ok"] is True


def test_external_activity_sync_and_weekly_receipt_telegram_dedup(tmp_path: Path):
    lock = threading.RLock()
    conn_fn = _make_conn_fn(tmp_path / "pos.db")
    ef = AOIEventFabric(connect_fn=conn_fn, lock=lock)
    fe = FocusSessionEngine(connect_fn=conn_fn, lock=lock, event_fabric=ef)
    pi = PersonalOSIntelligence(connect_fn=conn_fn, lock=lock, event_fabric=ef, focus_engine=fe)

    class _FakeStore:
        @staticmethod
        def get_github():
            return {"commits": [{"sha": "abc123def456", "message": "feat: add event fabric", "repo": "aoi"}]}

        @staticmethod
        def get_campus():
            return {"assignments": [{"id": "kulon-99", "title": "Lab Report 4", "status": "submitted"}]}

    s1 = pi.sync_external_activity_to_fabric(store=_FakeStore())
    assert s1["github_added"] == 1
    assert s1["kulon_added"] == 1
    # Re-running is strictly idempotent
    s2 = pi.sync_external_activity_to_fabric(store=_FakeStore())
    assert s2["github_added"] == 0
    assert s2["kulon_added"] == 0

    sent_msgs: list[str] = []
    d1 = pi.deliver_weekly_receipt_telegram(send_fn=lambda txt: sent_msgs.append(txt) or {"ok": True})
    assert d1["ok"] is True
    assert len(sent_msgs) == 1
    assert "Weekly Receipts" in sent_msgs[0]
    # Second call in the same week is skipped cleanly
    d2 = pi.deliver_weekly_receipt_telegram(send_fn=lambda txt: sent_msgs.append(txt) or {"ok": True})
    assert d2.get("skipped") == "already_delivered_this_week"
    assert len(sent_msgs) == 1
