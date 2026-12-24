"""Integration tests for the PocketDock <-> AOI unified Productivity OS contracts."""

from __future__ import annotations

import json
from pathlib import Path

from fastapi.testclient import TestClient

from friday_api import create_app


def _make_client(tmp_path: Path, *, api_token: str = "master-op-token") -> TestClient:
    app = create_app(
        workspace_dir=tmp_path,
        live_mode=False,
        api_token=api_token,
        trust_tailscale_identity=False,
    )
    return TestClient(app)


def test_device_token_lifecycle_owner_scope_and_revocation(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        op_headers = {"Authorization": "Bearer master-op-token"}
        mint = client.post(
            "/api/auth/devices",
            headers=op_headers,
            json={"device_name": "Pixel 9 PocketDock", "platform": "android"},
        )
        assert mint.status_code == 200
        device = mint.json()["device"]
        assert device["token"].startswith("aoi_dev_")
        dev_headers = {"Authorization": f"Bearer {device['token']}"}

        # Device token can access owner-scoped endpoints
        today = client.get("/api/living/today", headers=dev_headers)
        assert today.status_code == 200
        assert today.json()["ok"] is True

        # Device token is listed (without exposing raw secret)
        listed = client.get("/api/auth/devices", headers=dev_headers)
        assert listed.status_code == 200
        assert len(listed.json()["devices"]) == 1
        assert "token" not in listed.json()["devices"][0]

        # Self-logout revokes immediately
        logout = client.post("/api/auth/devices/logout", headers=dev_headers)
        assert logout.status_code == 200
        assert logout.json()["revoked"] is True

        denied = client.get("/api/living/today", headers=dev_headers)
        assert denied.status_code == 401


def test_routines_engine_streaks_rest_days_and_explicit_time_block(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        headers = {"Authorization": "Bearer master-op-token"}
        created = client.post(
            "/api/living/routines",
            headers=headers,
            json={
                "title": "Morning Systems Reading",
                "schedule_type": "daily",
                "category": "study",
                "preferred_time": "08:30",
                "duration_min": 30,
            },
        )
        assert created.status_code == 200
        rid = created.json()["routine"]["id"]

        # Complete two days ago, rest yesterday, complete today -> supportive streak = 2
        c1 = client.post(
            f"/api/living/routines/{rid}/checkin",
            headers=headers,
            json={"status": "completed", "date": "2026-12-20", "source_interface": "pocketdock_android"},
        )
        assert c1.status_code == 200
        c2 = client.post(
            f"/api/living/routines/{rid}/checkin",
            headers=headers,
            json={"status": "skipped_rest", "date": "2026-12-21", "note": "Recovery day"},
        )
        assert c2.status_code == 200
        c3 = client.post(
            f"/api/living/routines/{rid}/checkin",
            headers=headers,
            json={"status": "completed", "date": "2026-12-22", "source_interface": "pocketdock_android"},
        )
        assert c3.status_code == 200
        assert c3.json()["routine"]["streak_days"] == 2
        assert c3.json()["routine"]["today_status"] == "completed"

        # Explicit opt-in calendar block scheduling
        blk = client.post(
            f"/api/living/routines/{rid}/schedule-block",
            headers=headers,
            json={"start_iso": "2026-12-22T08:30:00+07:00"},
        )
        assert blk.status_code == 200
        assert blk.json()["event"]["block_category"] == "study"

        # Appears in Today snapshot
        today = client.get("/api/living/today", headers=headers)
        assert today.status_code == 200
        assert today.json()["routines_summary"]["total"] == 1

        # Cleanup delete
        deleted = client.delete(f"/api/living/routines/{rid}", headers=headers)
        assert deleted.status_code == 200


def test_calendar_time_blocking_and_smart_slots(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        headers = {"Authorization": "Bearer master-op-token"}
        e1 = client.post(
            "/api/ops/calendar/events",
            headers=headers,
            json={
                "title": "Deep Coding Block",
                "start_iso": "2026-12-22T09:00:00+07:00",
                "end_iso": "2026-12-22T11:00:00+07:00",
                "block_category": "coding",
                "color_token": "cobalt",
            },
        )
        assert e1.status_code == 200
        evt1 = e1.json()["event"]
        assert evt1["block_category"] == "coding"
        assert evt1["completed"] is False

        # Overlapping event triggers conflict detection
        e2 = client.post(
            "/api/ops/calendar/events",
            headers=headers,
            json={
                "title": "Lab Standup",
                "start_iso": "2026-12-22T10:30:00+07:00",
                "end_iso": "2026-12-22T11:30:00+07:00",
                "block_category": "appointment",
            },
        )
        assert e2.status_code == 200

        # Mark first block completed via revision-checked PATCH
        patched = client.patch(
            f"/api/ops/calendar/events/{evt1['id']}",
            headers=headers,
            json={"expected_revision": evt1["revision"], "completed": True},
        )
        assert patched.status_code == 200
        assert patched.json()["event"]["completed"] is True

        slots = client.get("/api/ops/calendar/smart-slots?date=2026-12-22&duration_min=60", headers=headers)
        assert slots.status_code == 200
        data = slots.json()
        assert len(data["conflicts"]) == 1
        assert data["conflicts"][0]["overlap_minutes"] == 30
        assert data["completed_minutes"] == 120
        assert len(data["suggested_slots"]) >= 1


def test_projects_milestones_and_chat_thread_sse_stream(tmp_path: Path) -> None:
    with _make_client(tmp_path) as client:
        headers = {"Authorization": "Bearer master-op-token"}
        proj = client.post(
            "/api/os/projects",
            headers=headers,
            json={
                "name": "PocketDock Transformation",
                "category": "work",
                "target_date": "2027-01-15",
                "notes": "Unified Android + Desktop + Web",
                "milestones": [
                    {"id": "m1", "title": "Backend contracts", "done": True},
                    {"id": "m2", "title": "Memphis Compose UI", "done": False},
                ],
            },
        )
        assert proj.status_code == 200
        p = proj.json()["project"]
        assert p["category"] == "work"
        assert p["progress_pct"] == 50
        assert len(p["milestones"]) == 2

        # Push a thread update and verify SSE replay captures it
        put = client.put(
            "/api/chat/threads/shared-thread-1",
            headers=headers,
            json={
                "id": "shared-thread-1",
                "title": "Android Sync Thread",
                "updatedAt": 1797900000000,
                "messages": [
                    {
                        "id": "m-u1",
                        "role": "user",
                        "content": "Remind me at 6pm",
                        "sourceInterface": "pocketdock_android",
                    }
                ],
            },
        )
        assert put.status_code == 200

        with client.stream(
            "GET",
            "/api/chat/threads/stream?since_seq=0&max_events=1",
            headers=headers,
        ) as resp:
            assert resp.status_code == 200
            body = "".join(resp.iter_text())
        assert "event: sync_ready" in body
        assert "event: thread_updated" in body
        assert "shared-thread-1" in body

        # Delete project cleanly
        del_p = client.delete(f"/api/os/projects/{p['id']}", headers=headers)
        assert del_p.status_code == 200
