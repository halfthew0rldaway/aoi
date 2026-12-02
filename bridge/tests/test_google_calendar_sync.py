from __future__ import annotations

import asyncio
import json
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import httpx

from google_workspace import GoogleWorkspaceEngine, SCOPE_CALENDAR_READONLY


def test_google_calendar_selection_syncs_pages_exceptions_and_tombstones(tmp_path: Path) -> None:
    requests: list[tuple[str, dict[str, list[str]]]] = []

    def provider(request: httpx.Request) -> httpx.Response:
        path = urlparse(str(request.url)).path
        query = parse_qs(urlparse(str(request.url)).query)
        requests.append((path, query))
        if path.endswith("/users/me/calendarList"):
            if query.get("pageToken"):
                return httpx.Response(200, json={"items": [{"id": "study", "summary": "Study", "timeZone": "Asia/Jakarta", "accessRole": "reader"}]})
            return httpx.Response(200, json={"items": [{"id": "primary", "summary": "Bleu", "primary": True, "timeZone": "Asia/Jakarta", "accessRole": "owner"}], "nextPageToken": "calendar-page-2"})
        if path.endswith("/events"):
            sync_token = query.get("syncToken", [None])[0]
            page_token = query.get("pageToken", [None])[0]
            if sync_token == "sync-2":
                return httpx.Response(410, json={"error": {"message": "Sync token expired"}})
            if sync_token == "sync-1":
                return httpx.Response(200, json={
                    "items": [{
                        "id": "instance-1",
                        "status": "cancelled",
                        "recurringEventId": "weekly-study",
                        "originalStartTime": {"dateTime": "2026-12-10T20:00:00+07:00", "timeZone": "Asia/Jakarta"},
                    }],
                    "nextSyncToken": "sync-2",
                })
            if page_token == "event-page-2":
                return httpx.Response(200, json={
                    "items": [{
                        "id": "instance-1",
                        "etag": "exc-1",
                        "status": "confirmed",
                        "summary": "Study moved",
                        "start": {"dateTime": "2026-12-11T20:00:00+07:00", "timeZone": "Asia/Jakarta"},
                        "end": {"dateTime": "2026-12-11T21:00:00+07:00", "timeZone": "Asia/Jakarta"},
                        "recurringEventId": "weekly-study",
                        "originalStartTime": {"dateTime": "2026-12-10T20:00:00+07:00", "timeZone": "Asia/Jakarta"},
                    }],
                    "nextSyncToken": "sync-1",
                })
            return httpx.Response(200, json={
                "items": [{
                    "id": "weekly-study",
                    "etag": "master-1",
                    "status": "confirmed",
                    "summary": "Study",
                    "start": {"dateTime": "2026-12-03T20:00:00+07:00", "timeZone": "Asia/Jakarta"},
                    "end": {"dateTime": "2026-12-03T21:00:00+07:00", "timeZone": "Asia/Jakarta"},
                    "recurrence": ["RRULE:FREQ=WEEKLY;BYDAY=TH"],
                }],
                "nextPageToken": "event-page-2",
            })
        raise AssertionError(f"Unexpected Google request: {request.url}")

    engine = GoogleWorkspaceEngine(tmp_path, http_transport=httpx.MockTransport(provider))
    conn = engine._connect()
    conn.execute(
        "UPDATE google_accounts SET status='connected', scopes_json=?, tokens_json=? WHERE account_key='college_workspace'",
        (json.dumps([SCOPE_CALENDAR_READONLY]), json.dumps({"access_token": "access", "expires_at": 9e12})),
    )
    conn.commit()
    conn.close()

    async def valid_token(_account_key: str):
        return "access", None

    engine._get_valid_access_token = valid_token
    calendars = asyncio.run(engine.list_calendars("college_workspace"))
    assert calendars["ok"] is True
    assert len(calendars["calendars"]) == 2
    assert calendars["calendars"][0]["selected"] is True
    assert engine.set_calendar_selections("college_workspace", ["primary"])["ok"] is True

    first_sync = asyncio.run(engine.sync_selected_calendars("college_workspace"))
    assert first_sync["ok"] is True
    assert first_sync["synced"] == 2
    snapshot = engine.list_selected_calendar_events()
    master = snapshot["events"][0]
    assert master["recurrence_rule"] == "FREQ=WEEKLY;BYDAY=TH"
    assert master["exceptions"][0]["overrides"]["start_iso"].startswith("2026-12-11")

    second_sync = asyncio.run(engine.sync_selected_calendars("college_workspace"))
    assert second_sync["ok"] is True
    master = engine.list_selected_calendar_events()["events"][0]
    assert master["exceptions"][0]["cancelled"] is True
    assert any(query.get("syncToken") == ["sync-1"] for _, query in requests)

    recovered_sync = asyncio.run(engine.sync_selected_calendars("college_workspace"))
    assert recovered_sync["ok"] is True
    assert recovered_sync["full_resync_count"] == 1
    master = engine.list_selected_calendar_events()["events"][0]
    assert master["exceptions"][0]["cancelled"] is False
    assert any(query.get("syncToken") == ["sync-2"] for _, query in requests)


def test_google_exdates_keep_their_calendar_timezone() -> None:
    values = GoogleWorkspaceEngine._google_exdate_values(
        ["EXDATE;TZID=Asia/Jakarta:20261210T200000,20261217T200000"],
        "Asia/Jakarta",
        all_day=False,
    )

    assert values == ["2026-12-10T20:00:00+07:00", "2026-12-17T20:00:00+07:00"]
