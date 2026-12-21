"""
Phase D — Escalation Preview, Rich Telegram Formatting, Edit-in-Place Sync & Interactive Callbacks Tests.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

BRIDGE_DIR = Path(__file__).resolve().parents[1]
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))

from friday_api import create_app  # noqa: E402
from notification_intelligence import NotificationIntelligenceEngine  # noqa: E402
from personal_os import PersonalOSEngine  # noqa: E402
from reminder_service import ReminderService  # noqa: E402
from telegram_experience import (  # noqa: E402
    TelegramExperienceEngine,
    build_reminder_inline_keyboard,
    format_reminder_telegram_message,
    sync_telegram_message_state,
)


def _setup(tmp_path: Path) -> tuple[ReminderService, TelegramExperienceEngine]:
    pos = PersonalOSEngine(tmp_path, auto_init=False)
    svc = ReminderService(connect_fn=pos._connect, lock=pos._lock)
    notif = NotificationIntelligenceEngine(connect_fn=pos._connect, lock=pos._lock)
    tg = TelegramExperienceEngine(
        notif_engine=notif,
        owner_chat_id="777888",
        reminder_service=svc,
    )
    return svc, tg


def test_escalation_preview_wall_clock_and_honest_phone_gating(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setenv("FRIDAY_API_TOKEN", "phase-d-token")
    monkeypatch.setenv("FRIDAY_WORKSPACE", str(tmp_path))
    monkeypatch.setenv("FRIDAY_LIVE_MODE", "0")
    app = create_app()
    headers = {"Authorization": "Bearer phase-d-token"}

    policy = [
        {"delay_min": 0, "channel": "telegram", "require_ack": True},
        {"delay_min": 3, "channel": "desktop", "require_ack": True},
        {"delay_min": 5, "channel": "phone_call", "require_ack": True, "ring_duration_sec": 15},
        {"delay_min": 10, "channel": "telegram", "require_ack": False},
    ]

    with TestClient(app) as client:
        resp = client.post(
            "/api/reminders/escalation-preview",
            headers=headers,
            json={
                "scheduled_at": "2026-12-22T07:00:00+07:00",
                "timezone": "Asia/Jakarta",
                "escalation_policy": policy,
                "allow_phone_call": True,
            },
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["ok"] is True
        assert data["stops_immediately_on_ack"] is True
        assert data["phone_ready"] is False
        assert len(data["steps"]) == 4
        assert data["steps"][0]["fire_at_iso"].startswith("2026-12-22T07:00")
        assert data["steps"][1]["fire_at_iso"].startswith("2026-12-22T07:03")
        assert data["steps"][2]["fire_at_iso"].startswith("2026-12-22T07:05")
        assert data["steps"][2]["channel"] == "phone_call"
        assert data["steps"][2]["effective_channel"] == "telegram"  # Honest fallback while OFF!
        assert data["steps"][2]["gated_reason"] == "global_phone_call_disabled"
        assert data["steps"][3]["fire_at_iso"].startswith("2026-12-22T07:10")
        assert data["warnings"]


def test_telegram_formatting_message_id_persistence_and_edit_in_place_sync(tmp_path: Path) -> None:
    svc, _ = _setup(tmp_path)
    now_ms = 1_798_000_000_000

    created = svc.create_reminder(
        title="Bangun Pagi <Test>",
        description="Siap-siap kuliah",
        scheduled_at_ms=now_ms,
        category="wake_up",
        priority="urgent",
        ack_required=True,
        escalation_policy=[
            {"delay_min": 0, "channel": "telegram", "require_ack": True},
            {"delay_min": 3, "channel": "desktop", "require_ack": True},
        ],
        now_ms=now_ms - 60_000,
    )
    rem = created["reminder"]
    msg = format_reminder_telegram_message(rem)
    assert "Bangun Pagi &lt;Test&gt;" in msg
    assert "Wake Up" in msg
    kb = build_reminder_inline_keyboard(rem["id"], default_snooze_min=15)
    assert kb["inline_keyboard"][0][0]["callback_data"] == f"aoirem:ack:{rem['id']}"
    assert kb["inline_keyboard"][0][1]["callback_data"] == f"aoirem:snooze:{rem['id']}:15"

    # Deliver step 0 via scheduler -> persists telegram_message_id and transitions to escalating
    def _deliver(channel: str, job: dict[str, Any]) -> dict[str, Any]:
        if channel == "telegram":
            return {"ok": True, "provider": "telegram", "status": "delivered", "message_id": 424242}
        return {"ok": False, "provider": channel, "error": "skip"}

    svc.scheduler.run_due_jobs(
        deliver_fn=_deliver,
        channels=("telegram",),
        now_ms=now_ms + 1_000,
        on_job_outcome=svc.handle_scheduler_outcome,
    )
    after_step0 = svc.get_reminder(rem["id"])
    assert after_step0 is not None
    assert after_step0["lifecycle_state"] == "escalating"
    assert after_step0["metadata"]["telegram_message_id"] == 424242

    # Ack from Web -> stops escalation AND edits original Telegram message in place
    acked = svc.acknowledge_reminder(rem["id"], via="web", now_ms=now_ms + 30_000)["reminder"]
    assert acked["lifecycle_state"] == "acknowledged"
    # Verify no pending escalation jobs remain
    pending_jobs = [j for j in svc.scheduler.list_jobs(status="pending") if j.get("entity_id") == rem["id"]]
    assert pending_jobs == []

    edits: list[tuple[int | str, str, dict[str, Any] | None]] = []

    def _fake_edit(mid: int | str, text: str, markup: dict[str, Any] | None) -> dict[str, Any]:
        edits.append((mid, text, markup))
        return {"ok": True}

    sync_res = sync_telegram_message_state(acked, edit_fn=_fake_edit, source_interface="web")
    assert sync_res["ok"] is True
    assert len(edits) == 1
    assert edits[0][0] == 424242
    assert "Acknowledged" in edits[0][1]
    assert "Web" in edits[0][1]
    assert edits[0][2] == {"inline_keyboard": []}


def test_telegram_experience_reminder_commands_and_interactive_callbacks(tmp_path: Path) -> None:
    svc, tg = _setup(tmp_path)
    r1 = svc.create_reminder(
        title="Bayar Internet",
        scheduled_at="2026-12-22T09:00:00+07:00",
        category="finance",
        priority="high",
    )["reminder"]

    # Unauthorized sender blocked
    unauth = tg.handle_callback(f"aoirem:ack:{r1['id']}", sender_id="999999")
    assert unauth["ok"] is False and unauth["authorized"] is False

    # /reminders & /remsettings render canonical state
    cmd_rem = tg.handle_command("reminders", sender_id="777888")
    assert cmd_rem["ok"] is True and "Bayar Internet" in cmd_rem["text"]

    cmd_set = tg.handle_command("remsettings", sender_id="777888")
    assert cmd_set["ok"] is True and "Phone Wake-Up Ring" in cmd_set["text"]

    # Snooze via Telegram inline button
    cb_sn = tg.handle_callback(f"aoirem:snooze:{r1['id']}:15", sender_id="777888")
    assert cb_sn["ok"] is True and "Snoozed +15m" in cb_sn["text"]
    assert svc.get_reminder(r1["id"])["lifecycle_state"] == "snoozed"

    # Ack via Telegram inline button
    cb_ack = tg.handle_callback(f"aoirem:ack:{r1['id']}", sender_id="777888")
    assert cb_ack["ok"] is True and "Acknowledged" in cb_ack["text"]
    assert cb_ack["reply_markup"] == {"inline_keyboard": []}
    assert svc.get_reminder(r1["id"])["lifecycle_state"] == "acknowledged"

    # Complete via Telegram inline button
    r2 = svc.create_reminder(title="Kirim Laporan", scheduled_at="2026-12-22T10:00:00+07:00")["reminder"]
    cb_done = tg.handle_callback(f"aoirem:done:{r2['id']}", sender_id="777888")
    assert cb_done["ok"] is True and "Completed" in cb_done["text"]
    assert svc.get_reminder(r2["id"])["lifecycle_state"] == "completed"

    # Cancel via Telegram inline button
    r3 = svc.create_reminder(title="Dummy Test", scheduled_at="2026-12-22T11:00:00+07:00")["reminder"]
    cb_cancel = tg.handle_callback(f"aoirem:cancel:{r3['id']}", sender_id="777888")
    assert cb_cancel["ok"] is True and "Cancelled" in cb_cancel["text"]
    assert svc.get_reminder(r3["id"])["lifecycle_state"] == "cancelled"
