"""
Phase C — Advanced Natural-Language Reminder Intelligence Tests.
"""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

BRIDGE_DIR = Path(__file__).resolve().parents[1]
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))

from friday_api import create_app  # noqa: E402
from nlp_engine import DEFAULT_TZ, extract_structured_intent, validate_extraction  # noqa: E402
from personal_os import PersonalOSEngine  # noqa: E402
from reminder_nlp import ReminderNLPService  # noqa: E402
from reminder_service import ReminderService  # noqa: E402
from task_intelligence import resolve_temporal_expression  # noqa: E402

# Fixed deterministic clock: Thu 2026-12-17 10:00 WIB
REF_NOW = datetime(2026, 12, 17, 10, 0, 0, tzinfo=DEFAULT_TZ)


def _make_services(tmp_path: Path) -> tuple[ReminderService, ReminderNLPService]:
    pos = PersonalOSEngine(tmp_path, auto_init=False)
    svc = ReminderService(connect_fn=pos._connect, lock=pos._lock)
    nlp = ReminderNLPService(svc)
    return svc, nlp


def test_temporal_absolute_dates_kurang_lewat_multiday_interval_and_multi_offsets() -> None:
    # Absolute dates
    r1 = resolve_temporal_expression("25 Desember jam 9 pagi", now=REF_NOW, tz=DEFAULT_TZ)
    assert r1.has_date and r1.has_time and r1.local_iso and r1.local_iso.startswith("2026-12-25T09:00")

    r2 = resolve_temporal_expression("tanggal 5 Januari jam 8 pagi", now=REF_NOW, tz=DEFAULT_TZ)
    assert r2.has_date and r2.local_iso and r2.local_iso.startswith("2027-01-05T08:00")

    r3 = resolve_temporal_expression("Dec 28 at 14:30", now=REF_NOW, tz=DEFAULT_TZ)
    assert r3.has_date and r3.has_time and r3.local_iso and r3.local_iso.startswith("2026-12-28T14:30")

    r4 = resolve_temporal_expression("2026-12-31 tengah malam", now=REF_NOW, tz=DEFAULT_TZ)
    assert r4.has_date and r4.has_time and r4.local_iso and r4.local_iso.startswith("2026-12-31T00:00")

    r5 = resolve_temporal_expression("besok jam 8 kurang 15 pagi", now=REF_NOW, tz=DEFAULT_TZ)
    assert r5.has_time and r5.local_iso and r5.local_iso.startswith("2026-12-18T07:45")

    r6 = resolve_temporal_expression("besok jam 8 lewat seperempat pagi", now=REF_NOW, tz=DEFAULT_TZ)
    assert r6.has_time and r6.local_iso and r6.local_iso.startswith("2026-12-18T08:15")

    r7 = resolve_temporal_expression("besok subuh", now=REF_NOW, tz=DEFAULT_TZ)
    assert r7.has_time and r7.local_iso and r7.local_iso.startswith("2026-12-18T05:00")

    r8 = resolve_temporal_expression("tgl 15 jam 10 pagi", now=REF_NOW, tz=DEFAULT_TZ)
    assert r8.has_date and r8.local_iso and r8.local_iso.startswith("2027-01-15T10:00")

    r9 = resolve_temporal_expression("20/12 jam 13:00", now=REF_NOW, tz=DEFAULT_TZ)
    assert r9.has_date and r9.local_iso and r9.local_iso.startswith("2026-12-20T13:00")

    # Multi-day, interval & bounded recurrence
    rec1 = resolve_temporal_expression("setiap Senin dan Kamis jam 8 malam", now=REF_NOW, tz=DEFAULT_TZ)
    assert rec1.recurrence == "FREQ=WEEKLY;BYDAY=MO,TH"

    rec2 = resolve_temporal_expression("tiap 2 hari jam 7 pagi selama 5 kali", now=REF_NOW, tz=DEFAULT_TZ)
    assert rec2.recurrence == "FREQ=DAILY;INTERVAL=2;COUNT=5"

    rec3 = resolve_temporal_expression("every 3 days at 9 am", now=REF_NOW, tz=DEFAULT_TZ)
    assert rec3.recurrence == "FREQ=DAILY;INTERVAL=3"

    rec4 = resolve_temporal_expression("setiap hari jam 7 pagi sampai akhir bulan", now=REF_NOW, tz=DEFAULT_TZ)
    assert rec4.recurrence and rec4.recurrence.startswith("FREQ=DAILY;UNTIL=20261231")

    # Multiple pre-event offsets
    off1 = resolve_temporal_expression("Besok jam 10 pagi ada ujian, ingetin H-1 dan 30 menit sebelumnya", now=REF_NOW, tz=DEFAULT_TZ)
    assert 1440 in off1.reminder_offsets_min
    assert 30 in off1.reminder_offsets_min

    off2 = resolve_temporal_expression("Besok jam 10 pagi ada meeting, ingetin 1 jam dan 15 menit sebelum", now=REF_NOW, tz=DEFAULT_TZ)
    assert 60 in off2.reminder_offsets_min
    assert 15 in off2.reminder_offsets_min


def test_wakeup_phone_ring_currency_precedence_clause_negation_and_conditions(tmp_path: Path) -> None:
    svc, nlp = _make_services(tmp_path)

    # 1. Wake-up + phone-ring escalation ("Besok jam 7 bangunin gw. Kalau belum gw acknowledge, coba ring HP gw.")
    wake = nlp.parse_and_execute(
        "Besok jam 7 bangunin gw. Kalau belum gw acknowledge, coba ring HP gw.",
        thread_id="thr-wake",
        execute=True,
        now=REF_NOW,
    )
    assert wake["ok"] is True
    assert wake["needs_clarification"] is False
    assert len(wake["reminders"]) == 1
    w_rem = wake["reminders"][0]
    assert w_rem["category"] == "wake_up"
    assert w_rem["reminder_type"] == "wake_up"
    assert w_rem["priority"] == "urgent"
    assert w_rem["allow_phone_call"] is True
    assert any(step.get("channel") == "phone_call" for step in w_rem["escalation_policy"])
    assert wake["phone_call_warning"]  # Honest warning since global phone calling defaults OFF!
    dt_w = datetime.fromtimestamp(w_rem["scheduled_at_ms"] / 1000, tz=timezone.utc).astimezone(DEFAULT_TZ)
    assert (dt_w.year, dt_w.month, dt_w.day, dt_w.hour, dt_w.minute) == (2026, 12, 18, 7, 0)

    # 2. Future bill reminder with currency amount MUST NOT be hijacked as past expense transaction!
    bill = extract_structured_intent("Ingetin bayar kos 1.5jt besok jam 9 pagi", now=REF_NOW)
    ok, errs = validate_extraction(bill)
    assert ok, errs
    assert "CREATE_REMINDER" in bill["intents"]
    assert "RECORD_TRANSACTION" not in bill["intents"]

    bill_plan = nlp.parse_and_execute("Ingetin bayar kos 1.5jt besok jam 9 pagi", execute=False, now=REF_NOW)
    assert len(bill_plan["plans"]) == 1
    assert bill_plan["plans"][0]["category"] == "finance"

    # 3. Clause-scoped negation keeps positive clause while pure negation stays NO_OP_NEGATED
    neg_compound = extract_structured_intent(
        "Gak usah ingetin makan, tapi besok jam 8 pagi ingetin gw kirim laporan.",
        now=REF_NOW,
    )
    assert "CREATE_REMINDER" in neg_compound["intents"]
    assert "NO_OP_NEGATED" not in neg_compound["intents"]

    neg_pure = extract_structured_intent("Jangan hapus task skripsi gw.", now=REF_NOW)
    assert neg_pure["intents"] == ["NO_OP_NEGATED"]

    # 4. Broad Indonesian conditional reminders
    c1 = nlp.parse_and_execute(
        "Kalau gw belum pulang jam 9 malam, remind gw buat kabarin Ataa.",
        thread_id="thr-cond",
        execute=True,
        now=REF_NOW,
    )
    assert c1["ok"] and len(c1["reminders"]) == 1
    assert c1["reminders"][0]["category"] == "conditional"
    assert c1["reminders"][0]["reminder_type"] == "conditional"
    assert "Ataa" in c1["reminders"][0]["title"]

    c2 = nlp.parse_and_execute(
        "Jam 5 sore besok, kalau belum selesai tugasnya, kasih notif lagi sejam kemudian.",
        thread_id="thr-cond",
        execute=True,
        now=REF_NOW,
    )
    assert c2["ok"] and len(c2["reminders"]) == 1
    dt_c2 = datetime.fromtimestamp(c2["reminders"][0]["scheduled_at_ms"] / 1000, tz=timezone.utc).astimezone(DEFAULT_TZ)
    assert (dt_c2.day, dt_c2.hour) == (18, 18)  # 17:00 + 1h follow-up = 18:00 WIB

    # 5. Relative offset idempotency bucket distinguishes different times of day
    k_1000 = extract_structured_intent("ingetin gw 10 menit lagi minum air", now=REF_NOW)["idempotency_key"]
    k_1400 = extract_structured_intent(
        "ingetin gw 10 menit lagi minum air",
        now=datetime(2026, 12, 17, 14, 0, 0, tzinfo=DEFAULT_TZ),
    )["idempotency_key"]
    assert k_1000 != k_1400


def test_contextual_lifecycle_multi_reminder_and_offset_event_resolution(tmp_path: Path) -> None:
    svc, nlp = _make_services(tmp_path)

    # 1. Create a reminder then cancel "yang tadi gw buat"
    created = nlp.parse_and_execute(
        "Besok jam 12 siang ingetin gw makan siang.",
        thread_id="thr-life",
        execute=True,
        now=REF_NOW,
    )
    assert len(created["reminders"]) == 1
    lunch_id = created["reminders"][0]["id"]

    # 2. Reschedule by title match ("Reschedule reminder makan siang jadi jam 1 siang.")
    resched = nlp.parse_and_execute(
        "Reschedule reminder makan siang jadi jam 1 siang.",
        thread_id="thr-life",
        execute=True,
        now=REF_NOW,
    )
    assert resched["ok"] and len(resched["reminders"]) == 1
    assert resched["reminders"][0]["id"] == lunch_id
    dt_r = datetime.fromtimestamp(resched["reminders"][0]["scheduled_at_ms"] / 1000, tz=timezone.utc).astimezone(DEFAULT_TZ)
    assert dt_r.hour == 13

    # 3. Snooze contextual reminder
    snoozed = nlp.parse_and_execute(
        "Snooze reminder yang tadi 20 menit.",
        thread_id="thr-life",
        execute=True,
        now=REF_NOW,
    )
    assert snoozed["reminders"][0]["lifecycle_state"] == "snoozed"

    # 4. Cancel contextual reminder
    cancelled = nlp.parse_and_execute(
        "Cancel reminder yang tadi gw buat.",
        thread_id="thr-life",
        execute=True,
        now=REF_NOW,
    )
    assert cancelled["reminders"][0]["id"] == lunch_id
    assert cancelled["reminders"][0]["lifecycle_state"] == "cancelled"

    # 5. Standalone offset without matching event asks clarification (never invents time!)
    ask_off = nlp.parse_and_execute("Ingetin gw 30 menit sebelum kelas.", thread_id="thr-off", execute=True, now=REF_NOW)
    assert ask_off["needs_clarification"] is True
    assert len(ask_off["reminders"]) == 0

    # 6. Once an upcoming "Kelas Jaringan" exists, standalone offset auto-resolves -30m!
    svc.create_reminder(
        title="Kelas Jaringan Komputer",
        scheduled_at="2026-12-18T10:00:00+07:00",
        category="academic",
    )
    resolved_off = nlp.parse_and_execute("Ingetin gw 30 menit sebelum kelas.", thread_id="thr-off-2", execute=True, now=REF_NOW)
    assert resolved_off["needs_clarification"] is False
    assert len(resolved_off["reminders"]) == 1
    dt_off = datetime.fromtimestamp(resolved_off["reminders"][0]["scheduled_at_ms"] / 1000, tz=timezone.utc).astimezone(DEFAULT_TZ)
    assert (dt_off.day, dt_off.hour, dt_off.minute) == (18, 9, 30)

    # 7. Multi-turn slot filling for missing time
    turn1 = nlp.parse_and_execute("Ingetin gw bayar listrik besok", thread_id="thr-mt", execute=True, now=REF_NOW)
    assert turn1["needs_clarification"] is True
    assert len(turn1["reminders"]) == 0

    turn2 = nlp.parse_and_execute("Jam 9 pagi", thread_id="thr-mt", execute=True, now=REF_NOW)
    assert turn2["needs_clarification"] is False
    assert turn2.get("clarification_resolved") is True
    assert len(turn2["reminders"]) == 1
    dt_mt = datetime.fromtimestamp(turn2["reminders"][0]["scheduled_at_ms"] / 1000, tz=timezone.utc).astimezone(DEFAULT_TZ)
    assert (dt_mt.day, dt_mt.hour) == (18, 9)


def test_parse_nl_http_endpoint(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setenv("FRIDAY_API_TOKEN", "phase-c-token")
    monkeypatch.setenv("FRIDAY_WORKSPACE", str(tmp_path))
    monkeypatch.setenv("FRIDAY_LIVE_MODE", "0")
    app = create_app()
    headers = {"Authorization": "Bearer phase-c-token"}

    with TestClient(app) as client:
        # Preview only (execute=False) -> zero persisted reminders
        r_prev = client.post(
            "/api/reminders/parse-nl",
            headers=headers,
            json={"text": "Setiap Senin dan Kamis jam 8 malam ingetin gw nyicil skripsi", "execute": False},
        )
        assert r_prev.status_code == 200
        body_prev = r_prev.json()
        assert body_prev["ok"] is True
        assert len(body_prev["plans"]) == 1
        assert body_prev["plans"][0]["rrule"] == "FREQ=WEEKLY;BYDAY=MO,TH"
        assert len(body_prev["reminders"]) == 0

        # Execute=True -> persists canonical recurring reminder
        r_exec = client.post(
            "/api/reminders/parse-nl",
            headers=headers,
            json={
                "text": "Setiap Senin dan Kamis jam 8 malam ingetin gw nyicil skripsi",
                "thread_id": "web-nl-1",
                "execute": True,
            },
        )
        assert r_exec.status_code == 200
        body_exec = r_exec.json()
        assert body_exec["ok"] is True
        assert len(body_exec["reminders"]) == 1
        assert body_exec["reminders"][0]["rrule"] == "FREQ=WEEKLY;BYDAY=MO,TH"
        assert body_exec["reminders"][0]["category"] == "academic"
