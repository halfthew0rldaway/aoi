"""End-to-end integration tests for Unified Live Notification Experience & Cross-Platform Action Sync."""

from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.routes_reminders import build_router as build_reminders_router
from notification_contract import build_notification_presentation, classify_reminder_severity
from notification_intelligence import NotificationIntelligenceEngine
from personal_os import PersonalOSEngine
from reminder_service import ReminderService
from telegram_experience import (
    TelegramExperienceEngine,
    build_reminder_inline_keyboard,
    sync_telegram_message_state,
)


def _make_service(tmp_path: Path) -> ReminderService:
    db = tmp_path / "ops_state.db"

    def _connect() -> sqlite3.Connection:
        conn = sqlite3.connect(str(db), check_same_thread=False)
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

    return ReminderService(connect_fn=_connect, lock=threading.RLock())


def _make_test_app(svc: ReminderService) -> FastAPI:
    app = FastAPI()

    class _Ctx:
        reminder_service = svc
        personal_os = None
        proactive_engine = None
        ops_engine = None
        intel_engine = None
        google_workspace = None
        store = None
        pocketdock_url = "http://127.0.0.1:18880"
        pocketdock_key = ""
        live_mode = False

        @staticmethod
        def require_auth():
            return {"tier": "operator"}

        @staticmethod
        def require_privileged():
            return {"tier": "operator"}

    app.include_router(build_reminders_router(_Ctx()))  # type: ignore[arg-type]
    return app


def test_six_tier_severity_classification_and_settings_overrides():
    now_ms = int(time.time() * 1000)

    cases = [
        ({"id": "r1", "priority": "low", "lifecycle_state": "draft"}, "informational", 0),
        ({"id": "r2", "priority": "low", "lifecycle_state": "scheduled", "scheduled_at_ms": now_ms + 600_000}, "low", 0),
        ({"id": "r3", "priority": "normal", "lifecycle_state": "notified", "scheduled_at_ms": now_ms}, "normal", 0),
        ({"id": "r4", "priority": "high", "lifecycle_state": "notified", "scheduled_at_ms": now_ms}, "high", 1),
        ({"id": "r5", "priority": "urgent", "lifecycle_state": "notified", "scheduled_at_ms": now_ms}, "urgent", 2),
        ({"id": "r6", "priority": "critical", "lifecycle_state": "escalating", "scheduled_at_ms": now_ms - 180_000}, "critical", 3),
    ]
    for rem, expected_sev, expected_repeats in cases:
        sev, _, _ = classify_reminder_severity(rem, now_ms=now_ms)
        assert sev == expected_sev
        pres = build_notification_presentation(rem, now_ms=now_ms)
        assert pres["severity"] == expected_sev
        assert pres["shake_repeats"] == expected_repeats
        assert pres["notification_id"].startswith(f"notif-{rem['id']}-r")

    # Shake disabled & sound default off
    pres_noshake = build_notification_presentation(
        {"id": "r6", "priority": "critical", "lifecycle_state": "escalating", "scheduled_at_ms": now_ms - 180_000},
        now_ms=now_ms,
        settings={"notch_shake_enabled": False, "sound_enabled": False},
    )
    assert pres_noshake["motion_profile"] == "pulse"
    assert pres_noshake["shake_repeats"] == 0
    assert pres_noshake["sound_cue"] == "none"

    # Overdue normal escalates to high after 5m
    sev_od, is_od, od_min = classify_reminder_severity(
        {"id": "r7", "priority": "normal", "lifecycle_state": "notified", "scheduled_at_ms": now_ms - 10 * 60_000},
        now_ms=now_ms,
    )
    assert sev_od == "high"
    assert is_od is True
    assert od_min >= 9


def test_cross_platform_actions_telegram_web_notch_and_stale_callback_guard(tmp_path: Path):
    svc = _make_service(tmp_path)
    pos = PersonalOSEngine(workspace_dir=tmp_path)
    notif_eng = NotificationIntelligenceEngine(connect_fn=pos._connect, lock=pos._lock)
    tg = TelegramExperienceEngine(
        notif_engine=notif_eng,
        owner_chat_id="123456789",
        reminder_service=svc,
    )

    events: list[dict] = []
    svc.subscribe(lambda ev: events.append(ev), client_kind="web")

    created = svc.create_reminder(
        title="Submit skripsi revision",
        priority="urgent",
        scheduled_at_ms=int(time.time() * 1000) - 120_000,
        source_interface="web",
    )["reminder"]
    rid = created["id"]
    rev1 = created["revision"]

    # Verify notification presentation is attached on creation and SSE event
    assert created["notification_presentation"]["severity"] == "urgent"
    assert events[-1]["payload"]["notification"]["severity"] == "urgent"

    # Record a Telegram message reference (simulating outbound delivery)
    svc.record_telegram_message_ref(rid, message_id=7771)

    # Build revision-stamped inline keyboard & verify Dismiss button + :r<rev>
    kb = build_reminder_inline_keyboard(rid, revision=rev1)
    flat_cb = [b["callback_data"] for row in kb["inline_keyboard"] for b in row]
    assert f"aoirem:ack:{rid}:r{rev1}" in flat_cb
    assert f"aoirem:dismiss:{rid}:r{rev1}" in flat_cb
    assert f"aoirem:done:{rid}:r{rev1}" in flat_cb

    # Scenario C: Notch Snoozes with expected_revision -> Telegram edit gets fresh :r<rev>
    snoozed = svc.snooze_reminder(rid, minutes=20, source_interface="desktop", expected_revision=rev1)["reminder"]
    rev2 = snoozed["revision"]
    assert rev2 > rev1

    edits: list[tuple] = []
    ed_res = sync_telegram_message_state(
        snoozed,
        edit_fn=lambda msg_id, text, markup: edits.append((msg_id, text, markup)) or {"ok": True},
        source_interface="desktop",
        event_type="snoozed",
    )
    assert ed_res["ok"] is True
    assert edits[-1][0] == 7771
    assert "Snoozed" in edits[-1][1]
    assert f"aoirem:done:{rid}:r{rev2}" in [b["callback_data"] for row in edits[-1][2]["inline_keyboard"] for b in row]

    # Scenario E: Stale Telegram button referencing old rev1 is safely rejected without mutating state
    stale_res = tg.handle_callback(f"aoirem:done:{rid}:r{rev1}", sender_id="123456789")
    assert stale_res["ok"] is False
    assert stale_res["stale"] is True
    assert svc.get_reminder(rid)["lifecycle_state"] == "snoozed"

    # Fresh Telegram button completes reminder -> strips keyboard & emits event for Web/Notch
    ok_done = tg.handle_callback(f"aoirem:done:{rid}:r{rev2}", sender_id="123456789")
    assert ok_done["ok"] is True
    assert ok_done["reply_markup"] == {"inline_keyboard": []}
    assert svc.get_reminder(rid)["lifecycle_state"] == "completed"


def test_http_409_conflict_idempotent_retry_and_dismiss_endpoint(tmp_path: Path):
    svc = _make_service(tmp_path)
    app = _make_test_app(svc)
    client = TestClient(app)

    created = client.post(
        "/api/reminders",
        json={"title": "Take vitamins", "priority": "high", "scheduled_at_ms": int(time.time() * 1000) + 60_000},
    ).json()["reminder"]
    rid = created["id"]
    r1 = created["revision"]

    # Idempotent dismiss via HTTP endpoint
    d1 = client.post(
        f"/api/reminders/{rid}/dismiss",
        json={"via": "web", "expected_revision": r1, "idempotency_key": "idem-dismiss-1"},
    )
    assert d1.status_code == 200
    assert d1.json()["reminder"]["metadata"]["active_notification_dismissed"] is True
    assert d1.json()["reminder"]["notification_presentation"]["dismissed"] is True

    # Retry with same idempotency_key returns identical result without bumping revision
    d2 = client.post(
        f"/api/reminders/{rid}/dismiss",
        json={"via": "web", "expected_revision": r1, "idempotency_key": "idem-dismiss-1"},
    )
    assert d2.status_code == 200
    assert d2.json()["reminder"]["revision"] == d1.json()["reminder"]["revision"]

    # Concurrent stale snooze with old revision returns HTTP 409 + canonical snapshot
    s_conflict = client.post(
        f"/api/reminders/{rid}/snooze",
        json={"minutes": 15, "source_interface": "desktop", "expected_revision": r1},
    )
    assert s_conflict.status_code == 409
    body = s_conflict.json()
    assert body["error"] == "revision_conflict"
    assert body["current"]["id"] == rid

    # Global notification experience settings patch + reserved metadata spoof guard
    s_patch = client.patch(
        "/api/reminders/settings",
        json={
            "notification_animation_enabled": True,
            "notch_shake_enabled": False,
            "animation_intensity": "subtle",
            "sound_enabled": False,
            "reduced_motion_override": "always",
        },
    )
    assert s_patch.status_code == 200
    st = s_patch.json()["settings"]
    assert st["notch_shake_enabled"] is False
    assert st["animation_intensity"] == "subtle"
    assert st["reduced_motion_override"] == "always"

    # Attempt to spoof telegram_message_id via PATCH metadata is blocked
    cur_rev = svc.get_reminder(rid)["revision"]
    patched = svc.update_reminder(
        rid,
        {"metadata": {"telegram_message_id": 99999, "active_notification_dismissed": False, "user_note": "ok"}},
        expected_revision=cur_rev,
    )["reminder"]
    assert patched["metadata"].get("telegram_message_id") is None
    assert patched["metadata"].get("active_notification_dismissed") is True
    assert patched["metadata"].get("user_note") == "ok"


def test_recurring_dismiss_does_not_terminate_series_and_bundle_refs(tmp_path: Path):
    svc = _make_service(tmp_path)
    now_ms = int(time.time() * 1000)
    r1 = svc.create_reminder(
        title="Daily standup",
        scheduled_at_ms=now_ms + 300_000,
        rrule="FREQ=DAILY",
        priority="normal",
    )["reminder"]
    r2 = svc.create_reminder(
        title="Water plants",
        scheduled_at_ms=now_ms + 300_000,
        priority="low",
    )["reminder"]

    # Record grouped bundle message ID on both reminders
    for rid in (r1["id"], r2["id"]):
        svc.record_telegram_message_ref(rid, message_id=4242, is_bundle=True, bundle_id="grp-abc")

    assert svc.get_reminder(r1["id"])["metadata"]["telegram_message_id"] == 4242
    assert svc.get_reminder(r2["id"])["metadata"]["telegram_bundle_id"] == "grp-abc"

    # Dismissing a recurring reminder advances to next future occurrence without cancelling the series
    dis = svc.dismiss_reminder(r1["id"], via="web")["reminder"]
    assert dis["lifecycle_state"] == "scheduled"
    assert dis["scheduled_at_ms"] > r1["scheduled_at_ms"]
