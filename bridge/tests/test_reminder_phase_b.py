"""Phase B — Cross-Platform Real-Time Synchronization, SSE Replay & Chat Tool Tests."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from chat_execution import tool_policy_for
from friday_api import create_app
from friday_chat import _select_tools_for_message
from friday_tools import execute_friday_tool
from personal_os import PersonalOSEngine
from reminder_service import ReminderService
from snapshot_store import SnapshotStore
from tools.schemas import FRIDAY_TOOL_SCHEMAS

WIB = ZoneInfo("Asia/Jakarta")


def _parse_sse_frames(raw_text: str) -> list[dict]:
    frames: list[dict] = []
    for block in raw_text.strip().split("\n\n"):
        if not block.strip():
            continue
        ev_id = None
        ev_name = "message"
        data_lines: list[str] = []
        for line in block.splitlines():
            if line.startswith("id:"):
                ev_id = line[3:].strip()
            elif line.startswith("event:"):
                ev_name = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].strip())
        if data_lines:
            frames.append({"id": ev_id, "event": ev_name, "data": json.loads("\n".join(data_lines))})
    return frames


def test_sse_reminder_stream_replays_with_last_event_id_and_preserves_order(tmp_path: Path) -> None:
    app = create_app(workspace_dir=tmp_path, live_mode=False, api_token="sync-token")
    headers = {"Authorization": "Bearer sync-token"}
    client = TestClient(app)
    future_iso = (datetime.now(WIB) + timedelta(hours=2)).isoformat()

    # Create from Telegram, snooze from Web, ack from Desktop -> 3 ordered events on ONE canonical reminder
    c_res = client.post(
        "/api/reminders",
        headers=headers,
        json={"title": "Bangun pagi", "scheduled_at": future_iso, "source_interface": "telegram"},
    ).json()
    rid = c_res["reminder"]["id"]
    client.post(f"/api/reminders/{rid}/snooze", headers=headers, json={"minutes": 10, "source_interface": "web"})
    client.post(f"/api/reminders/{rid}/ack", headers=headers, json={"via": "desktop"})

    # Full replay from seq 0 via SSE returns sync_ready + all 3 events with monotonic id headers
    resp_all = client.get("/api/reminders/stream?since_seq=0&max_events=3", headers=headers)
    assert resp_all.status_code == 200
    assert "text/event-stream" in resp_all.headers.get("content-type", "")
    frames = _parse_sse_frames(resp_all.text)
    assert frames[0]["event"] == "sync_ready"
    assert frames[0]["data"]["replayed_count"] == 3
    event_types = [f["event"] for f in frames[1:]]
    assert event_types == ["created", "snoozed", "acknowledged"]
    seqs = [int(f["id"]) for f in frames[1:]]
    assert seqs == sorted(seqs) and len(set(seqs)) == 3

    # Reconnect using Last-Event-ID header replays ONLY missed events (> seq 1)
    resp_resume = client.get(
        "/api/reminders/stream?max_events=2",
        headers={**headers, "Last-Event-ID": str(seqs[0])},
    )
    assert resp_resume.status_code == 200
    resumed = _parse_sse_frames(resp_resume.text)
    assert [f["event"] for f in resumed[1:]] == ["snoozed", "acknowledged"]
    assert [int(f["id"]) for f in resumed[1:]] == seqs[1:]


def test_chat_tool_selection_covers_indonesian_and_english_reminders_and_read_policy() -> None:
    for prompt in (
        "Besok jam 7 bangunin gw, kalau belum ack ring HP gw",
        "Ingetin gw 30 menit sebelum kelas",
        "Cancel reminder yang tadi gw buat",
        "Snooze pengingat minum vitamin 15 menit",
        "List my upcoming reminders",
    ):
        selected = _select_tools_for_message(FRIDAY_TOOL_SCHEMAS, prompt, voice_mode=False)
        names = {s["function"]["name"] for s in selected}
        assert "manage_reminders" in names, f"manage_reminders missing for: {prompt}"

    # Read actions are retryable non-mutations; write actions stay at-most-once mutations
    assert tool_policy_for("manage_reminders", {"action": "list"}).mutation is False
    assert tool_policy_for("manage_reminders", {"action": "diagnostics"}).mutation is False
    assert tool_policy_for("manage_reminders", {"action": "create"}).mutation is True
    assert tool_policy_for("manage_reminders", {"action": "cancel"}).mutation is True


def test_friday_chat_manage_reminders_and_pocketdock_sync_canonical_store(tmp_path: Path) -> None:
    store = SnapshotStore(workspace_dir=tmp_path, live_mode=False)
    pos = PersonalOSEngine(workspace_dir=tmp_path)
    pos.ensure_schema()
    rem_svc = ReminderService(connect_fn=pos._connect, lock=pos._lock)
    received_events: list[dict] = []
    unsub = rem_svc.subscribe(lambda ev: received_events.append(ev))
    try:
        future_iso = (datetime.now(WIB) + timedelta(hours=4)).isoformat()

        # 1. Create reminder via Friday Chat tool (requesting phone call while global opt-in is OFF)
        created_raw = asyncio.run(
            execute_friday_tool(
                "manage_reminders",
                {
                    "action": "create",
                    "title": "Bangun kuliah pagi",
                    "scheduled_at": future_iso,
                    "category": "wake_up",
                    "priority": "urgent",
                    "reminder_type": "wake_up",
                    "allow_phone_call": True,
                },
                store,
                conversation_id="thread-chat-1",
                reminder_service=rem_svc,
                source_platform="web",
            )
        )
        created = json.loads(created_raw)
        assert created["ok"] is True
        assert "phone_call_notice" in created
        rid = created["reminder"]["id"]
        assert created["reminder"]["thread_id"] == "thread-chat-1"
        assert created["reminder"]["source_interface"] == "chat"

        # 2. Thread-aware follow-up ("yang tadi") resolves without explicit reminder_id
        snoozed = json.loads(
            asyncio.run(
                execute_friday_tool(
                    "manage_reminders",
                    {"action": "snooze", "snooze_minutes": 20},
                    store,
                    conversation_id="thread-chat-1",
                    reminder_service=rem_svc,
                )
            )
        )
        assert snoozed["ok"] is True
        assert snoozed["reminder"]["id"] == rid
        assert snoozed["reminder"]["lifecycle_state"] == "snoozed"

        # 3. Stale expected_revision returns conflict=True with latest canonical state
        conflict = json.loads(
            asyncio.run(
                execute_friday_tool(
                    "manage_reminders",
                    {"action": "update", "reminder_id": rid, "title": "Stale", "expected_revision": 1},
                    store,
                    conversation_id="thread-chat-1",
                    reminder_service=rem_svc,
                )
            )
        )
        assert conflict["ok"] is False
        assert conflict["conflict"] is True
        assert conflict["current"]["revision"] == 2

        # 4. PocketDock task added via Chat syncs automatically to canonical ReminderService
        pd_add = json.loads(
            asyncio.run(
                execute_friday_tool(
                    "manage_pocketdock_tasks",
                    {"action": "add", "title": "Kumpul laporan lab", "due_at": future_iso},
                    store,
                    conversation_id="thread-chat-1",
                    reminder_service=rem_svc,
                )
            )
        )
        assert pd_add["ok"] is True
        tid = pd_add["task"]["id"]
        linked = rem_svc.list_reminders(task_id=tid)["items"]
        assert len(linked) == 1
        assert linked[0]["title"] == "Kumpul laporan lab"

        # Completing via PocketDock tool cancels the linked canonical reminder automatically
        asyncio.run(
            execute_friday_tool(
                "manage_pocketdock_tasks",
                {"action": "complete", "task_id": tid},
                store,
                conversation_id="thread-chat-1",
                reminder_service=rem_svc,
            )
        )
        assert rem_svc.get_reminder(linked[0]["id"])["lifecycle_state"] == "cancelled"

        # Live listener received real-time events across all mutations
        assert len(received_events) >= 4
    finally:
        unsub()
