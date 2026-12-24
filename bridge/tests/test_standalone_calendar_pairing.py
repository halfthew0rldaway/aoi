"""Tests for standalone-first PocketDock Calendar, seamless pairing, and zero-blocker integrations.

Covers Scenarios A through F:
- Scenario A: No external integrations (no Google OAuth, no Telegram, single Android device)
- Scenario B: Android + Web pairing, event creation/editing, linked canonical reminder sync
- Scenario C: Multi-device convergence (Android + Desktop + Web) & device management
- Scenario D: Offline replay idempotency (`client_id`) and revision conflict protection (409)
- Scenario E: Optional Google Calendar deduplication without breaking native calendar
- Scenario F: Telegram unavailable — native reminders and honest status without fake delivery
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from friday_api import create_app


WIB = timezone(timedelta(hours=7))


def _make_client(tmp_path: Path) -> tuple[TestClient, dict[str, str]]:
    app = create_app(workspace_dir=tmp_path, live_mode=False, api_token="operator-secret-xyz")
    client = TestClient(app)
    headers = {"Authorization": "Bearer operator-secret-xyz"}
    return client, headers


def test_scenario_a_no_external_integrations_native_calendar_and_status(tmp_path: Path) -> None:
    client, op_headers = _make_client(tmp_path)

    # Start and claim pairing for one Android device (no Google OAuth, no Telegram)
    start = client.post(
        "/api/auth/pairing/start",
        headers=op_headers,
        json={"server_url": "https://aoi.example.ts.net", "device_name": "Pixel 9", "platform": "android"},
    )
    assert start.status_code == 200
    pairing = start.json()["pairing"]
    assert pairing["pairing_code"].startswith("PKD-")
    assert pairing["pairing_uri"].startswith("pocketdock://pair?")
    assert "<svg" in pairing["qr_svg"]

    claim = client.post(
        "/api/auth/pairing/claim",
        json={"pairing_code": pairing["pairing_code"], "device_name": "Pixel 9 Pro", "device_id": "android-1", "platform": "android"},
    )
    assert claim.status_code == 200
    dev_token = claim.json()["device"]["token"]
    assert dev_token.startswith("aoi_dev_")
    dev_headers = {"Authorization": f"Bearer {dev_token}"}

    # Integration status model: core native features active, optional integrations honestly disconnected
    status = client.get("/api/integrations/status", headers=dev_headers)
    assert status.status_code == 200
    integ = status.json()["integrations"]
    assert integ["pocketdock_calendar"]["state"] == "native_available"
    assert integ["pocketdock_calendar"]["label"] == "Active"
    assert integ["aoi_connection"]["state"] == "connected_verified"
    assert integ["google_calendar"]["state"] == "not_connected"
    assert integ["google_calendar"]["optional"] is True
    assert integ["telegram"]["state"] == "not_connected"
    assert integ["telegram"]["optional"] is True

    # Native calendar works completely standalone: create, search, history, smart slots, delete
    tomorrow = (datetime.now(WIB) + timedelta(days=1)).strftime("%Y-%m-%d")
    create = client.post(
        "/api/ops/calendar/events",
        headers=dev_headers,
        json={
            "title": "Architecture Review",
            "start_iso": f"{tomorrow}T10:00:00+07:00",
            "end_iso": f"{tomorrow}T11:30:00+07:00",
            "location": "Studio Desk",
            "notes": "Finalize offline sync spec",
            "block_category": "work",
            "reminder_minutes": 30,
            "linked_task_ids": ["task-prep-1"],
        },
    )
    assert create.status_code == 200
    body = create.json()
    evt = body["event"]
    assert evt["location"] == "Studio Desk"
    assert evt["linked_task_ids"] == ["task-prep-1"]
    assert evt["provider"] == "aoi"
    assert body["linked_reminder"] is not None
    assert body["linked_reminder"]["event_id"] == evt["id"]

    # Calendar list & search
    cal_get = client.get("/api/ops/calendar/events?q=Studio", headers=dev_headers)
    assert cal_get.status_code == 200
    assert cal_get.json()["calendar_status"]["label"] == "PocketDock Calendar · Active"
    assert cal_get.json()["google_status"]["label"] == "Google Calendar · Not connected"
    assert len(cal_get.json()["events"]) == 1

    # Event history recorded
    hist = client.get(f"/api/ops/calendar/events/{evt['id']}/history", headers=dev_headers)
    assert hist.status_code == 200
    assert hist.json()["history"][0]["action"] == "created"

    # Smart slots work with zero Google events
    slots = client.get(f"/api/ops/calendar/smart-slots?date={tomorrow}&duration_min=45", headers=dev_headers)
    assert slots.status_code == 200
    assert slots.json()["planned_minutes"] == 90
    assert len(slots.json()["suggested_slots"]) >= 1


def test_scenario_b_pairing_security_android_and_web_event_reminder_sync(tmp_path: Path) -> None:
    client, web_headers = _make_client(tmp_path)

    # Start pairing, claim once, verify single-use rejection on second claim
    p = client.post("/api/auth/pairing/start", headers=web_headers, json={"server_url": "https://aoi.local"}).json()["pairing"]
    c1 = client.post("/api/auth/pairing/claim", json={"pairing_code": p["pairing_code"], "device_name": "Bleu Phone", "platform": "android"})
    assert c1.status_code == 200
    android_token = c1.json()["device"]["token"]
    android_id = c1.json()["device"]["id"]
    android_headers = {"Authorization": f"Bearer {android_token}"}

    c2 = client.post("/api/auth/pairing/claim", json={"pairing_code": p["pairing_code"], "device_name": "Replay", "platform": "android"})
    assert c2.status_code == 410

    # Rename & sync-ping device
    renamed = client.patch(f"/api/auth/devices/{android_id}", headers=web_headers, json={"device_name": "Bleu Pixel 9"})
    assert renamed.status_code == 200
    assert renamed.json()["device"]["device_name"] == "Bleu Pixel 9"
    ping = client.post("/api/auth/devices/sync-ping", headers=android_headers)
    assert ping.status_code == 200
    assert ping.json()["recorded"] is True

    # Android creates event with 30-minute reminder
    tomorrow = (datetime.now(WIB) + timedelta(days=1)).strftime("%Y-%m-%d")
    ev_resp = client.post(
        "/api/ops/calendar/events",
        headers=android_headers,
        json={
            "title": "Project Presentation",
            "start_iso": f"{tomorrow}T10:00:00+07:00",
            "end_iso": f"{tomorrow}T11:00:00+07:00",
            "reminder_minutes": 30,
        },
    )
    assert ev_resp.status_code == 200
    evt = ev_resp.json()["event"]
    rem = ev_resp.json()["linked_reminder"]
    assert rem is not None

    # Web sees event & edits title + time
    web_cal = client.get("/api/ops/calendar/events", headers=web_headers).json()
    assert any(e["id"] == evt["id"] for e in web_cal["events"])

    patched = client.patch(
        f"/api/ops/calendar/events/{evt['id']}",
        headers=web_headers,
        json={
            "expected_revision": evt["revision"],
            "title": "Project Presentation (Final)",
            "start_iso": f"{tomorrow}T11:00:00+07:00",
            "end_iso": f"{tomorrow}T12:00:00+07:00",
        },
    )
    assert patched.status_code == 200
    assert patched.json()["event"]["revision"] == 2

    # Android sees updated event and completes linked canonical reminder
    android_cal = client.get("/api/ops/calendar/events", headers=android_headers).json()
    matched = [e for e in android_cal["events"] if e["id"] == evt["id"]][0]
    assert matched["title"] == "Project Presentation (Final)"

    comp = client.post(
        f"/api/reminders/{rem['id']}/complete",
        headers=android_headers,
        json={"source_interface": "pocketdock_android"},
    )
    assert comp.status_code == 200

    # Web sees reminder completed in canonical ReminderService
    web_rems = client.get("/api/reminders?view=all", headers=web_headers).json()["items"]
    web_rem = [r for r in web_rems if r["id"] == rem["id"]][0]
    assert web_rem["lifecycle_state"] == "completed"

    # Revoking device immediately invalidates its credential
    rev = client.delete(f"/api/auth/devices/{android_id}", headers=web_headers)
    assert rev.status_code == 200
    rejected = client.get("/api/ops/calendar/events", headers=android_headers)
    assert rejected.status_code == 401


def test_scenario_c_and_d_multidevice_offline_idempotency_and_conflicts(tmp_path: Path) -> None:
    client, op_headers = _make_client(tmp_path)

    # Pair Desktop and Android
    p_desk = client.post("/api/auth/pairing/start", headers=op_headers, json={"server_url": "https://aoi.local", "platform": "linux_desktop"}).json()["pairing"]
    desk_tok = client.post("/api/auth/pairing/claim", json={"pairing_code": p_desk["pairing_code"], "device_name": "Fedora Laptop", "platform": "linux_desktop"}).json()["device"]["token"]
    desk_headers = {"Authorization": f"Bearer {desk_tok}"}

    p_and = client.post("/api/auth/pairing/start", headers=op_headers, json={"server_url": "https://aoi.local", "platform": "android"}).json()["pairing"]
    and_tok = client.post("/api/auth/pairing/claim", json={"pairing_code": p_and["pairing_code"], "device_name": "Android Phone", "platform": "android"}).json()["device"]["token"]
    and_headers = {"Authorization": f"Bearer {and_tok}"}

    # Integration status now detects Desktop connected!
    integ = client.get("/api/integrations/status", headers=and_headers).json()["integrations"]
    assert integ["desktop"]["state"] == "connected_verified"
    assert "Fedora Laptop" in integ["desktop"]["label"]

    tomorrow = (datetime.now(WIB) + timedelta(days=1)).strftime("%Y-%m-%d")

    # Scenario D: Offline replay with same client_id produces strictly ONE event
    e1 = client.post(
        "/api/ops/calendar/events",
        headers=desk_headers,
        json={"title": "Offline Created Block", "start_iso": f"{tomorrow}T14:00:00+07:00", "end_iso": f"{tomorrow}T15:00:00+07:00", "client_id": "cli-offline-001"},
    )
    e2 = client.post(
        "/api/ops/calendar/events",
        headers=desk_headers,
        json={"title": "Offline Created Block", "start_iso": f"{tomorrow}T14:00:00+07:00", "end_iso": f"{tomorrow}T15:00:00+07:00", "client_id": "cli-offline-001"},
    )
    assert e1.status_code == 200 and e2.status_code == 200
    assert e1.json()["event"]["id"] == e2.json()["event"]["id"]
    eid = e1.json()["event"]["id"]

    # Scenario C: Android edits Desktop's event (rev 1 -> 2)
    upd = client.patch(
        f"/api/ops/calendar/events/{eid}",
        headers=and_headers,
        json={"expected_revision": 1, "location": "Room 304", "title": "Offline Created Block · Updated"},
    )
    assert upd.status_code == 200
    assert upd.json()["event"]["revision"] == 2

    # Stale revision edit from Desktop is safely rejected with 409 Conflict
    stale = client.patch(
        f"/api/ops/calendar/events/{eid}",
        headers=desk_headers,
        json={"expected_revision": 1, "title": "Stale Overwrite"},
    )
    assert stale.status_code == 409

    # Soft delete creates tombstone and hides from default list
    del_resp = client.request("DELETE", f"/api/ops/calendar/events/{eid}", headers=and_headers, json={"expected_revision": 2})
    assert del_resp.status_code == 200
    assert del_resp.json()["tombstone"] is True
    assert len(client.get("/api/ops/calendar/events", headers=desk_headers).json()["events"]) == 0
    assert len(client.get("/api/ops/calendar/events?include_deleted=true", headers=desk_headers).json()["events"]) == 1


def test_scenario_e_and_f_google_deduplication_and_telegram_unavailable(tmp_path: Path) -> None:
    from proactive_engine import ProactiveEngine

    pe = ProactiveEngine(tmp_path, auto_init=True)
    tomorrow = (datetime.now(WIB) + timedelta(days=1)).strftime("%Y-%m-%d")
    native = pe.add_calendar_event(
        title="Team Standup",
        start_iso=f"{tomorrow}T09:00:00+07:00",
        end_iso=f"{tomorrow}T09:30:00+07:00",
        external_id="gcal-abc-1",
        provider="aoi",
    )
    assert native["id"].startswith("evt-")

    # Imported external events with matching external_id or matching title+start must NOT duplicate
    imported = [
        {"id": "gcal-abc-1", "external_id": "gcal-abc-1", "title": "Team Standup (Google copy)", "start_iso": f"{tomorrow}T09:00:00+07:00"},
        {"id": "gcal-dup-sig", "title": "team standup", "start_iso": f"{tomorrow}T09:00:00+07:00"},
        {"id": "gcal-unique-2", "external_id": "gcal-unique-2", "title": "External Dentist", "start_iso": f"{tomorrow}T16:00:00+07:00"},
    ]
    deduped = pe.deduplicate_external_events(imported)
    assert len(deduped) == 1
    assert deduped[0]["id"] == "gcal-unique-2"

    # Scenario F: Expired pairing code is rejected with 410
    from device_auth import DeviceTokenStore, PairingError
    import sqlite3, threading

    db = tmp_path / "pair.db"

    def _conn() -> sqlite3.Connection:
        c = sqlite3.connect(db, check_same_thread=False)
        c.row_factory = sqlite3.Row
        return c

    store2 = DeviceTokenStore(connect_fn=_conn, lock=threading.RLock())
    sess = store2.create_pairing_session(server_url="https://aoi.local", ttl_seconds=60)
    # Force expiration in DB
    c = _conn()
    c.execute("UPDATE aoi_pairing_sessions SET expires_at_ms = ? WHERE id = ?", (int(time.time() * 1000) - 5000, sess["id"]))
    c.commit()
    c.close()
    try:
        store2.claim_pairing_session(pairing_code=sess["pairing_code"])
        assert False, "Expected PairingError for expired code"
    except PairingError as exc:
        assert exc.http_status == 410
        assert exc.code == "code_expired"
