from __future__ import annotations

from pathlib import Path

import pytest
import httpx

from datetime import datetime, timezone

from personal_os import PersonalOSEngine
from ops_engine import OpsEngine
from proactive_engine import CalendarRevisionConflict, ProactiveEngine, expand_calendar_occurrences


def test_calendar_event_persists_recurrence_reminder_and_revision(tmp_path: Path) -> None:
    engine = ProactiveEngine(tmp_path, auto_init=True)

    event = engine.add_calendar_event(
        title="Capstone work",
        start_iso="2026-12-03T20:00:00+07:00",
        end_iso="2026-12-03T21:00:00+07:00",
        notes="private planning notes",
        recurrence_rule="FREQ=WEEKLY;BYDAY=TH",
        reminder_minutes=30,
    )

    assert event["revision"] == 1
    assert event["timezone"] == "Asia/Jakarta"
    assert engine.list_calendar_events()[0]["recurrence_rule"] == "FREQ=WEEKLY;BYDAY=TH"

    updated = engine.update_calendar_event(
        event["id"],
        {"title": "Capstone review"},
        expected_revision=1,
    )
    assert updated["title"] == "Capstone review"
    assert updated["revision"] == 2

    with pytest.raises(CalendarRevisionConflict):
        engine.update_calendar_event(event["id"], {"title": "stale edit"}, expected_revision=1)


def test_recurring_calendar_event_supports_single_occurrence_override_and_cancel(tmp_path: Path) -> None:
    engine = ProactiveEngine(tmp_path, auto_init=True)
    event = engine.add_calendar_event(
        title="Study block",
        start_iso="2026-12-03T20:00:00+07:00",
        end_iso="2026-12-03T21:00:00+07:00",
        recurrence_rule="FREQ=WEEKLY;BYDAY=TH",
    )

    moved = engine.update_calendar_event(
        event["id"],
        {
            "start_iso": "2026-12-04T20:00:00+07:00",
            "end_iso": "2026-12-04T21:00:00+07:00",
        },
        expected_revision=1,
        occurrence_start="2026-12-03T20:00:00+07:00",
    )
    assert moved["revision"] == 2
    assert moved["exceptions"][0]["cancelled"] is False
    assert moved["exceptions"][0]["overrides"]["start_iso"].startswith("2026-12-04")

    cancelled = engine.delete_calendar_event(
        event["id"],
        expected_revision=2,
        occurrence_start="2026-12-10T20:00:00+07:00",
    )
    assert cancelled["revision"] == 3
    assert cancelled["exceptions"][1]["cancelled"] is True


def test_private_calendar_feed_token_is_hashed_and_revocable(tmp_path: Path) -> None:
    engine = ProactiveEngine(tmp_path, auto_init=True)

    token = engine.create_calendar_feed_token()

    assert len(token) >= 40
    assert engine.verify_calendar_feed_token(token) is True
    conn = engine._connect()
    try:
        stored = conn.execute("SELECT token_hash FROM calendar_feed_tokens").fetchone()[0]
    finally:
        conn.close()
    assert token not in stored

    engine.revoke_calendar_feed_tokens()
    assert engine.verify_calendar_feed_token(token) is False


def test_creating_new_private_feed_revokes_previous_subscription(tmp_path: Path) -> None:
    engine = ProactiveEngine(tmp_path, auto_init=True)
    first = engine.create_calendar_feed_token()
    second = engine.create_calendar_feed_token()

    assert engine.verify_calendar_feed_token(first) is False
    assert engine.verify_calendar_feed_token(second) is True


def test_ics_feed_includes_recurrence_alarm_and_omits_event_notes(tmp_path: Path) -> None:
    engine = ProactiveEngine(tmp_path, auto_init=True)
    engine.add_calendar_event(
        title="Private study block",
        start_iso="2026-12-03T20:00:00+07:00",
        end_iso="2026-12-03T21:00:00+07:00",
        notes="do not export this note",
        recurrence_rule="FREQ=WEEKLY;BYDAY=TH",
        reminder_minutes=15,
    )

    feed = engine.build_combined_ics_feed()

    assert "RRULE:FREQ=WEEKLY;BYDAY=TH" in feed
    assert "BEGIN:VALARM" in feed
    assert "do not export this note" not in feed


def test_ics_google_recurrence_exports_detached_override_and_exdate(tmp_path: Path) -> None:
    engine = ProactiveEngine(tmp_path, auto_init=True)
    feed = engine.build_combined_ics_feed(google_events=[{
        "id": "google-series",
        "external_id": "google-series",
        "account_key": "college_workspace",
        "calendar_id": "primary",
        "title": "Study",
        "start_iso": "2026-12-03T20:00:00+07:00",
        "end_iso": "2026-12-03T21:00:00+07:00",
        "timezone": "Asia/Jakarta",
        "recurrence_rule": "FREQ=WEEKLY;BYDAY=TH",
        "exceptions": [{
            "occurrence_start": "2026-12-10T20:00:00+07:00",
            "cancelled": False,
            "overrides": {
                "title": "Study moved",
                "start_iso": "2026-12-11T19:00:00+07:00",
                "end_iso": "2026-12-11T20:00:00+07:00",
                "timezone": "Asia/Jakarta",
            },
        }],
    }])

    assert "EXDATE;TZID=Asia/Jakarta:20261210T200000" in feed
    assert "RECURRENCE-ID;TZID=Asia/Jakarta:20261210T200000" in feed
    assert "SUMMARY:Study moved" in feed


def test_calendar_occurrence_expansion_preserves_cancelled_and_moved_exceptions() -> None:
    event = {
        "id": "weekly",
        "title": "Study",
        "start_iso": "2026-12-03T20:00:00+07:00",
        "end_iso": "2026-12-03T21:00:00+07:00",
        "timezone": "Asia/Jakarta",
        "recurrence_rule": "FREQ=WEEKLY;BYDAY=TH",
        "exceptions": [
            {"occurrence_start": "2026-12-10T20:00:00+07:00", "cancelled": True},
            {
                "occurrence_start": "2026-12-17T20:00:00+07:00",
                "cancelled": False,
                "overrides": {
                    "title": "Study moved",
                    "start_iso": "2026-12-18T19:00:00+07:00",
                    "end_iso": "2026-12-18T20:00:00+07:00",
                },
            },
        ],
    }

    instances = expand_calendar_occurrences(
        [event],
        "2026-12-03T00:00:00+07:00",
        "2026-12-25T00:00:00+07:00",
    )

    assert [item["title"] for item in instances] == ["Study", "Study moved", "Study"]
    moved = next(item for item in instances if item["title"] == "Study moved")
    assert moved["start_iso"] == "2026-12-18T19:00:00+07:00"
    assert moved["occurrence_start"] == "2026-12-17T20:00:00+07:00"


def test_optional_system_calendar_layer_maps_only_real_schedule_windows(tmp_path: Path) -> None:
    ops = OpsEngine(tmp_path)

    schedules = ops.get_calendar_schedules(intel_auto_enabled=False)
    ids = {event["id"].split(":")[1] for event in schedules}

    assert {"morning_brief", "dream_consolidation", "knowledge_curation", "sqlite_backup"} <= ids
    assert "commute_refresh" not in ids
    assert all(event["read_only"] is True and event["source"] == "system" for event in schedules)
    weekly = next(event for event in schedules if "weekly review" in event["title"])
    assert weekly["recurrence_rule"] == "FREQ=WEEKLY;BYDAY=SU"


def test_calendar_reminders_queue_once_through_personal_os(tmp_path: Path, monkeypatch) -> None:
    import personal_os as personal_os_module

    calendar = ProactiveEngine(tmp_path, auto_init=True)
    personal_os = PersonalOSEngine(tmp_path, auto_init=True)
    calendar.add_calendar_event(
        title="Capstone work",
        start_iso="2026-12-03T20:00:00+07:00",
        end_iso="2026-12-03T21:00:00+07:00",
        reminder_minutes=15,
    )
    now = datetime.fromisoformat("2026-12-03T19:45:00+07:00")
    monkeypatch.setattr(personal_os_module, "_now_wib", lambda: now)

    first = calendar.queue_calendar_reminders(personal_os, now=now)
    second = calendar.queue_calendar_reminders(personal_os, now=now.replace(minute=59))

    assert first["queued"] == 1
    assert second["queued"] == 0
    notices = personal_os.list_proactive_notifications(limit=10)
    assert len([notice for notice in notices if notice["topic"] == "calendar_reminder"]) == 1


def test_friday_schedule_tool_reads_live_calendar_without_memory_write(tmp_path: Path, monkeypatch) -> None:
    import asyncio
    import json

    import ops_engine as ops_engine_module
    from friday_tools import execute_friday_tool
    from proactive_engine import ProactiveEngine
    from snapshot_store import SnapshotStore

    monkeypatch.setenv("POCKETDOCK_URL", "http://127.0.0.1:1")
    store = SnapshotStore(tmp_path, live_mode=False)
    calendar = ProactiveEngine(tmp_path, auto_init=True)
    event = calendar.add_calendar_event(
        title="Focus block",
        start_iso="2026-12-04T20:00:00+07:00",
        end_iso="2026-12-04T21:00:00+07:00",
    )
    event_id = event["id"]
    args = {"start_iso": "2026-12-04", "end_iso": "2026-12-05", "include_system": True}
    monkeypatch.setattr(ops_engine_module, "_now_wib", lambda: datetime.fromisoformat("2026-12-04T12:00:00+07:00"))

    first = json.loads(asyncio.run(execute_friday_tool("get_aoi_schedule", args, store)))
    calendar.update_calendar_event(event["id"], {"title": "Updated focus block"}, expected_revision=1)
    second = json.loads(asyncio.run(execute_friday_tool("get_aoi_schedule", args, store)))

    assert next(event for event in first["events"] if event["id"] == event_id)["title"] == "Focus block"
    assert next(event for event in second["events"] if event["id"] == event_id)["title"] == "Updated focus block"
    assert any(event["source"] == "system" for event in second["events"])
    assert second["memory_written"] is False


def test_calendar_api_protects_writes_and_uses_revocable_private_feed(tmp_path: Path) -> None:
    from friday_api import create_app

    app = create_app(workspace_dir=tmp_path, live_mode=False, api_token="calendar-route-test")

    async def exercise_routes() -> None:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://aoi.test") as client:
            assert (await client.get("/api/ops/calendar/events")).status_code == 401
            assert (await client.post("/api/ops/calendar/events", json={"title": "Private event", "start_iso": "2026-12-04T20:00:00+07:00"})).status_code == 401
            headers = {"Authorization": "Bearer calendar-route-test"}
            created = await client.post(
                "/api/ops/calendar/events",
                headers=headers,
                json={"title": "Private event", "start_iso": "2026-12-04T20:00:00+07:00", "end_iso": "2026-12-04T21:00:00+07:00"},
            )
            assert created.status_code == 200
            event_id = created.json()["event"]["id"]
            token_result = await client.post("/api/ops/calendar/feed-token", headers=headers)
            assert token_result.status_code == 200
            token = token_result.json()["token"]
            assert (await client.get("/api/ops/calendar/feed.ics")).status_code == 401
            feed = await client.get("/api/ops/calendar/feed.ics", params={"token": token})
            assert feed.status_code == 200
            assert "Private event" in feed.text
            updated = await client.patch(
                f"/api/ops/calendar/events/{event_id}",
                headers=headers,
                json={"expected_revision": 1, "title": "Fresh title"},
            )
            assert updated.status_code == 200
            assert updated.json()["event"]["title"] == "Fresh title"
            stale = await client.patch(
                f"/api/ops/calendar/events/{event_id}",
                headers=headers,
                json={"expected_revision": 1, "title": "Stale edit"},
            )
            assert stale.status_code == 409
            revoked = await client.delete("/api/ops/calendar/feed-token", headers=headers)
            assert revoked.status_code == 200
            assert (await client.get("/api/ops/calendar/feed.ics", params={"token": token})).status_code == 401

    import asyncio
    asyncio.run(exercise_routes())
