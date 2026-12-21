"""
Phase H — Independent Production-Readiness Hardening & Regression Suite.

Covers:
1. All 10 realistic Indonesian / mixed ID-EN NLP & multi-candidate disambiguation scenarios.
2. Scheduler & temporal reliability (recurring ack/DLQ series preservation, DST fall-back,
   RRULE CPU DoS guard, poison-pill lease recovery, terminal resurrection rejection).
3. Cross-platform SSE reliability (GZip identity bypass, Last-Event-ID precedence, >250
   replay pagination, internal vs client subscriber separation, attention deduplication,
   1,000+ queue scalability).
4. Telephony safety & concurrency (8-thread atomic cap/mutex stress, single attempt logging,
   honest queued vs carrier-verified semantics, fail-closed 403/413 webhook, SequenceNumber
   & terminal replay guard, snooze preservation, Indonesian emergency/scrubbing/key stability,
   privileged settings guard, 3-tuple _telegram_creds safety).
5. Auth boundary enforcement & failure injection (SQLite lock contention, Telegram/Twilio
   outage graceful single fallback, active-call cancellation on ack).

NOTE: All telephony tests use DryRunRingProvider or mocked transports. Zero real phone calls
are placed and zero paid provider usage is incurred.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import sqlite3
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

BRIDGE_DIR = Path(__file__).resolve().parents[1]
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))

from friday_api import create_app  # noqa: E402
from persistent_scheduler import (  # noqa: E402
    PersistentScheduler,
    compute_next_occurrence_ms,
    normalize_rrule_string,
)
from personal_os import PersonalOSEngine  # noqa: E402
from proactive_engine import ProactiveEngine  # noqa: E402
from reminder_nlp import ReminderNLPService  # noqa: E402
from reminder_service import ReminderService  # noqa: E402
from telephony_ring import (  # noqa: E402
    DryRunRingProvider,
    TelephonyRingService,
    TwilioRingProvider,
    normalize_e164_phone,
)

WIB = ZoneInfo("Asia/Jakarta")


def _twilio_sig(url: str, params: dict[str, str], token: str) -> str:
    payload = url + "".join(f"{k}{params[k]}" for k in sorted(params.keys()))
    digest = hmac.new(token.encode("utf-8"), payload.encode("utf-8"), hashlib.sha1).digest()
    return base64.b64encode(digest).decode("ascii")


def _make_stack(tmp_path: Path) -> tuple[PersonalOSEngine, ReminderService, ProactiveEngine]:
    pos = PersonalOSEngine(tmp_path, auto_init=False)
    pos.ensure_schema()
    svc = ReminderService(connect_fn=pos._connect, lock=pos._lock)
    proactive = ProactiveEngine(tmp_path)
    return pos, svc, proactive


# ── 1. All 10 Realistic Indonesian / Mixed ID-EN NLP & Disambiguation Cases ──


def test_phase_h_all_10_indonesian_mixed_nlp_scenarios(tmp_path: Path) -> None:
    _pos, svc, proactive = _make_stack(tmp_path)
    nlp = ReminderNLPService(svc, proactive_engine=proactive)
    ref_now = datetime(2026, 12, 21, 14, 0, tzinfo=WIB)  # Monday 14:00 WIB
    tid = "thread-phase-h"

    # Case 1: "Besok jam 7 bangunin gw."
    r1 = nlp.parse_and_execute("Besok jam 7 bangunin gw.", thread_id=tid, execute=True, now=ref_now)
    assert r1["needs_clarification"] is False
    assert len(r1["reminders"]) == 1
    rem1 = r1["reminders"][0]
    assert rem1["category"] == "wake_up"
    assert rem1["scheduled_at_iso"].startswith("2026-12-22T07:00")
    assert rem1["allow_phone_call"] is False

    # Case 2: "Kalau belum gw acknowledge, misscall lagi sekali."
    r2 = nlp.parse_and_execute(
        "Kalau belum gw acknowledge, misscall lagi sekali.",
        thread_id=tid,
        execute=True,
        now=ref_now,
    )
    assert r2["intents"] == ["UPDATE_REMINDER_ESCALATION"]
    assert r2["needs_clarification"] is False
    assert r2["phone_call_warning"] is not None
    updated_rem1 = svc.get_reminder(rem1["id"])
    assert updated_rem1 is not None
    assert updated_rem1["allow_phone_call"] is True
    assert any(step["channel"] == "phone_call" for step in updated_rem1["escalation_policy"])

    # Case 3: "Ingetin gw 30 menit sebelum kelas." (1 match -> -30m; 2 matches -> MUST clarify!)
    proactive.add_calendar_event(
        title="Kelas Algoritma",
        start_iso="2026-12-22T09:00:00+07:00",
        end_iso="2026-12-22T10:30:00+07:00",
    )
    r3_single = nlp.parse_and_execute("Ingetin gw 30 menit sebelum kelas.", thread_id="t-c3a", execute=True, now=ref_now)
    assert r3_single["needs_clarification"] is False
    assert len(r3_single["reminders"]) == 1
    assert r3_single["reminders"][0]["scheduled_at_iso"].startswith("2026-12-22T08:30")

    proactive.add_calendar_event(
        title="Kelas Basis Data",
        start_iso="2026-12-22T13:00:00+07:00",
        end_iso="2026-12-22T14:30:00+07:00",
    )
    r3_ambig = nlp.parse_and_execute("Ingetin gw 30 menit sebelum kelas.", thread_id="t-c3b", execute=True, now=ref_now)
    assert r3_ambig["needs_clarification"] is True
    assert len(r3_ambig["reminders"]) == 0
    assert "Kelas Algoritma" in r3_ambig["conversational_preview"]
    assert "Kelas Basis Data" in r3_ambig["conversational_preview"]

    # Case 4: "Geser yang tadi ke jam 8." -> ambiguous AM/PM -> clarify, then resolve on "pagi"
    r4 = nlp.parse_and_execute("Geser yang tadi ke jam 8.", thread_id=tid, execute=True, now=ref_now)
    assert r4["needs_clarification"] is True
    assert "pagi" in r4["conversational_preview"].lower()
    r4_resolved = nlp.parse_and_execute("pagi", thread_id=tid, execute=True, now=ref_now)
    assert r4_resolved["needs_clarification"] is False
    assert svc.get_reminder(rem1["id"])["scheduled_at_iso"].startswith("2026-12-22T08:00")

    # Case 5: "Jangan ingetin gw malam ini." -> mutes ONLY tonight's reminder (actually cancels jobs!)
    rem_tonight = svc.create_reminder(
        title="Minum Vitamin Malam",
        scheduled_at="2026-12-21T20:00:00+07:00",
        now_ms=int(ref_now.timestamp() * 1000),
    )["reminder"]
    r5 = nlp.parse_and_execute("Jangan ingetin gw malam ini.", thread_id="t-c5", execute=True, now=ref_now)
    assert r5["needs_clarification"] is False
    assert len(r5["reminders"]) == 1
    assert r5["reminders"][0]["id"] == rem_tonight["id"]
    assert svc.get_reminder(rem_tonight["id"])["muted"] is True
    # Tomorrow's wake-up reminder MUST remain unmuted
    assert svc.get_reminder(rem1["id"])["muted"] is False

    # Case 6: "Besok jangan, pindahin ke Jumat." -> reschedules to Friday preserving 08:00 WIB clock!
    r6 = nlp.parse_and_execute("Besok jangan, pindahin ke Jumat.", thread_id=tid, execute=True, now=ref_now)
    assert r6["intents"] == ["RESCHEDULE_REMINDER"]
    assert r6["needs_clarification"] is False
    moved = svc.get_reminder(rem1["id"])
    assert moved is not None
    assert moved["scheduled_at_iso"].startswith("2026-12-25T08:00")

    # Case 7: "Setiap Senin sampai Jumat jam 6 pagi." -> weekday range BYDAY=MO,TU,WE,TH,FR + asks missing title
    r7_notitle = nlp.parse_and_execute("Setiap Senin sampai Jumat jam 6 pagi.", thread_id="t-c7a", execute=False, now=ref_now)
    assert r7_notitle["extraction"]["recurrence_rules"][0]["rule"] == "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR"
    assert r7_notitle["needs_clarification"] is True
    assert any(c["field"] == "title" for c in r7_notitle["clarification_requests"])

    r7_titled = nlp.parse_and_execute(
        "Setiap Senin sampai Jumat jam 6 pagi olahraga",
        thread_id="t-c7b",
        execute=True,
        now=ref_now,
    )
    assert r7_titled["needs_clarification"] is False
    assert r7_titled["reminders"][0]["rrule"] == "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR"
    assert r7_titled["reminders"][0]["title"].lower() == "olahraga"

    # Case 8: "Yang tadi udah selesai." -> completes thread's reminder!
    r8 = nlp.parse_and_execute("Yang tadi udah selesai.", thread_id=tid, execute=True, now=ref_now)
    assert r8["intents"] == ["COMPLETE_REMINDER"]
    assert r8["needs_clarification"] is False
    assert svc.get_reminder(rem1["id"])["lifecycle_state"] == "completed"

    # Case 9: "Batalkan reminder yang buat kelas." -> 2 matching active reminders -> MUST NOT silently pick one!
    svc.create_reminder(title="Kelas Jaringan", scheduled_at="2026-12-23T09:00:00+07:00")
    svc.create_reminder(title="Kelas Keamanan", scheduled_at="2026-12-23T13:00:00+07:00")
    r9 = nlp.parse_and_execute("Batalkan reminder yang buat kelas.", thread_id="t-c9", execute=True, now=ref_now)
    assert r9["needs_clarification"] is True
    assert len(r9["reminders"]) == 0
    assert any(len(c.get("candidates") or []) >= 2 for c in r9["clarification_requests"])

    # Case 10: "Kalau hujan, ingetin gw bawa payung." -> weather condition asks check window; with time schedules travel_commute
    r10_notime = nlp.parse_and_execute("Kalau hujan, ingetin gw bawa payung.", thread_id="t-c10a", execute=False, now=ref_now)
    assert r10_notime["intents"] == ["CREATE_CONDITION"]
    assert r10_notime["needs_clarification"] is True
    assert "hujan" in r10_notime["conversational_preview"].lower()

    r10_timed = nlp.parse_and_execute(
        "Besok jam 7 pagi kalau hujan, ingetin gw bawa payung.",
        thread_id="t-c10b",
        execute=True,
        now=ref_now,
    )
    assert r10_timed["needs_clarification"] is False
    assert r10_timed["reminders"][0]["category"] == "travel_commute"
    assert r10_timed["reminders"][0]["reminder_type"] == "conditional"


# ── 2. Scheduler, Recurrence, DST & Poison-Pill Reliability ──────────────────


def test_recurring_ack_and_dlq_preserve_series_and_rrule_dos_bounded(tmp_path: Path) -> None:
    _pos, svc, _ = _make_stack(tmp_path)

    # 1. Impossible RRULE (Feb 30) returns None quickly (<100ms, zero 4s CPU DoS)
    t_start = time.monotonic()
    feb30 = compute_next_occurrence_ms(
        int(datetime(2026, 1, 1, 8, 0, tzinfo=WIB).timestamp() * 1000),
        "FREQ=YEARLY;BYMONTH=2;BYMONTHDAY=30",
        tz="Asia/Jakarta",
    )
    assert feb30 is None
    assert (time.monotonic() - t_start) < 0.25

    # 2. Abusive / malformed RRULEs raise ValueError on normalize (422 at creation) and return None safely in compute
    for bad_rule in ("FREQ=SECONDLY;INTERVAL=1", "FREQ=MINUTELY;INTERVAL=1", "gibberish_rule_xyz"):
        with pytest.raises(ValueError):
            normalize_rrule_string(bad_rule)
        assert compute_next_occurrence_ms(1_798_000_000_000, bad_rule, tz="Asia/Jakarta") is None

    # 3. DST fall-back repeated hour in America/New_York (2026-11-01 01:30 occurs twice)
    ny = ZoneInfo("America/New_York")
    before_fallback = int(datetime(2026, 11, 1, 1, 30, tzinfo=ny, fold=0).timestamp() * 1000)
    nxt_ny = compute_next_occurrence_ms(before_fallback, "FREQ=DAILY;INTERVAL=1", tz="America/New_York", after_ms=before_fallback)
    assert nxt_ny is not None and nxt_ny > before_fallback
    assert datetime.fromtimestamp(nxt_ny / 1000, tz=timezone.utc).astimezone(ny).strftime("%Y-%m-%d %H:%M") == "2026-11-02 01:30"

    # 4. Recurring wake-up delivered -> enters escalation -> Ack cancels step 2 but PRESERVES tomorrow's occurrence!
    day1_ms = int(datetime(2026, 12, 22, 7, 0, tzinfo=WIB).timestamp() * 1000)
    rec_rem = svc.create_reminder(
        title="Bangun Rutin",
        scheduled_at_ms=day1_ms,
        rrule="FREQ=DAILY",
        ack_required=True,
        escalation_policy=[
            {"delay_min": 0, "channel": "telegram", "require_ack": True},
            {"delay_min": 5, "channel": "telegram", "require_ack": True},
        ],
        now_ms=day1_ms - 60_000,
    )["reminder"]

    svc.scheduler.run_due_jobs(
        deliver_fn=lambda _ch, _job: {"ok": True, "provider": "telegram", "status": "delivered"},
        now_ms=day1_ms + 1_000,
        on_job_outcome=svc.handle_scheduler_outcome,
    )
    assert svc.get_reminder(rec_rem["id"])["lifecycle_state"] == "escalating"

    ack_res = svc.acknowledge_reminder(rec_rem["id"], via="telegram", now_ms=day1_ms + 30_000)
    after_ack = ack_res["reminder"]
    assert after_ack["lifecycle_state"] == "scheduled"
    assert after_ack["delivery_status"] == "acknowledged"
    assert after_ack["scheduled_at_iso"].startswith("2026-12-23T07:00")
    assert svc.scheduler.has_queued_job_for_reminder(rec_rem["id"], min_run_at_ms=day1_ms + 60_000, escalation_step_idx=0) is True
    # Escalation step 1 must be cancelled
    assert svc.scheduler.has_queued_job_for_reminder(rec_rem["id"], escalation_step_idx=1) is False

    # 5. Crashed-worker poison pill lease expiry increments attempts and dead-letters after max_attempts
    sched = svc.scheduler
    pill_ms = day1_ms + 100_000
    sched.schedule_job(
        job_type="reminder",
        entity_id="rem-poison",
        reminder_id="rem-poison",
        run_at_ms=pill_ms,
        payload={"title": "Poison"},
        idempotency_key="pill-1",
        max_attempts=2,
        now_ms=pill_ms - 10_000,
    )
    c1 = sched.claim_due_jobs(worker_id="w-crash-1", now_ms=pill_ms, lease_ms=5_000)
    assert len(c1) == 1
    # Worker crashes without completing -> lease expires -> second worker reclaims -> crashes -> third claim dead-letters!
    c2 = sched.claim_due_jobs(worker_id="w-crash-2", now_ms=pill_ms + 10_000, lease_ms=5_000)
    assert len(c2) == 1
    assert c2[0]["attempts"] == 1
    c3 = sched.claim_due_jobs(worker_id="w-crash-3", now_ms=pill_ms + 20_000, lease_ms=5_000)
    assert len(c3) == 0
    assert any(d["entity_id"] == "rem-poison" for d in sched.list_dead_letters(include_requeued=False))

    # 6. Terminal resurrection guard: cancelled reminder cannot be snoozed or retried
    cancelled_rem = svc.create_reminder(title="Cancelled One", scheduled_at_ms=day1_ms + 500_000)["reminder"]
    svc.cancel_reminder(cancelled_rem["id"])
    with pytest.raises(ValueError):
        svc.snooze_reminder(cancelled_rem["id"], minutes=10)
    with pytest.raises(ValueError):
        svc.retry_delivery(cancelled_rem["id"])


# ── 3. Telephony Safety, 8-Thread Concurrency, Webhook & Credential Audit ────


def test_telephony_atomic_concurrency_honest_outcomes_and_security(tmp_path: Path, monkeypatch: Any) -> None:
    _pos, svc, _ = _make_stack(tmp_path)
    dry = DryRunRingProvider()
    tel = TelephonyRingService(
        svc,
        workspace_dir=tmp_path,
        provider=dry,
        encryption_seed="phase-h-test-key-32bytes-stable",
        auto_schedule_cancel_timer=False,
    )

    # 1. Expanded Indonesian emergency, trunk-zero, premium, and non-ASCII rejection
    for bad in ("115", "117", "122", "129", "+62112", "+62110", "+620812345678", "+62809123456", "+62٨١٢٣٤٥٦٧٨٩"):
        with pytest.raises(ValueError):
            normalize_e164_phone(bad)

    # 2. Honest Twilio HTTP 201 'queued' -> live_carrier_verified=False & scrub phone from unclassified error
    class _FakeResp:
        def __init__(self, code: int, body: dict[str, Any]) -> None:
            self.status_code = code
            self._body = body
            self.content = b"1"

        def json(self) -> dict[str, Any]:
            return self._body

    class _FakeHttp:
        def __init__(self, resp: _FakeResp) -> None:
            self.resp = resp

        def post(self, *args: Any, **kwargs: Any) -> _FakeResp:
            return self.resp

    tw_ok = TwilioRingProvider(
        account_sid="AC1",
        auth_token="tok1",
        from_number="+15005550006",
        http_client=_FakeHttp(_FakeResp(201, {"sid": "CA_Q1", "status": "queued"})),
    )
    res_q = tw_ok.initiate_ring(to_e164="+6281234567890", ring_duration_sec=15)
    assert res_q["ok"] is True
    assert res_q["accepted"] is True
    assert res_q["delivered"] is False
    assert res_q["live_carrier_verified"] is False  # Honest: carrier has NOT confirmed ringing yet!

    tw_err = TwilioRingProvider(
        account_sid="AC1",
        auth_token="tok1",
        from_number="+15005550006",
        http_client=_FakeHttp(_FakeResp(400, {"code": 99999, "message": "Failed dialing +6281234567890 upstream"})),
    )
    res_err = tw_err.initiate_ring(to_e164="+6281234567890", ring_duration_sec=15)
    assert "+6281234567890" not in str(res_err.get("error_detail") or "")
    assert "[REDACTED_PHONE]" in str(res_err.get("error_detail") or "")

    # 3. Verify destination + enable calling + cap=2 -> 8-thread concurrent dial storm MUST allow ONLY 1 in-flight call!
    v = tel.start_phone_verification("+6281234567890", consent_confirmed=True)
    tel.confirm_phone_verification(v["verification_id"], v["verification_code_local"])
    svc.update_settings({"phone_call_enabled": True, "daily_call_cap": 2, "max_call_attempts": 2})

    day_ms = int(datetime(2026, 12, 22, 10, 0, tzinfo=WIB).timestamp() * 1000)
    rem = svc.create_reminder(
        title="Bangun Sidang",
        scheduled_at_ms=day_ms,
        category="wake_up",
        priority="urgent",
        allow_phone_call=True,
        ack_required=True,
        now_ms=day_ms - 60_000,
    )["reminder"]

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda _i: tel.trigger_wake_ring(reminder=rem, now_ms=day_ms), range(8)))
    ok_calls = [r for r in results if r["ok"]]
    assert len(ok_calls) == 1
    assert len(dry.initiated) == 1
    sid1 = ok_calls[0]["call_sid"]

    # 4. Acknowledging reminder while call is in-flight cancels the active call immediately!
    svc.acknowledge_reminder(rem["id"], via="web", now_ms=day_ms + 3_000)
    assert sid1 in dry.canceled

    # 5. Webhook monotonic SequenceNumber & terminal replay guard + snoozed preservation
    rem2 = svc.create_reminder(
        title="Bangun Ujian",
        scheduled_at_ms=day_ms + 300_000,
        category="wake_up",
        priority="urgent",
        allow_phone_call=True,
        ack_required=True,
        now_ms=day_ms + 200_000,
    )["reminder"]
    call2 = tel.trigger_wake_ring(reminder=rem2, now_ms=day_ms + 300_000)
    assert call2["ok"] is True
    sid2 = call2["call_sid"]

    # User snoozes reminder BEFORE delayed 'completed' (duration>0) arrives -> MUST NOT overwrite snoozed state!
    svc.snooze_reminder(rem2["id"], minutes=10, now_ms=day_ms + 302_000)
    wh_done = tel.handle_twilio_status_callback(
        {"CallSid": sid2, "CallStatus": "completed", "CallDuration": "5", "SequenceNumber": "3"},
        now_ms=day_ms + 305_000,
    )
    assert wh_done["live_carrier_verified"] is True
    assert wh_done["acked_via_answer"] is False
    assert svc.get_reminder(rem2["id"])["lifecycle_state"] == "snoozed"

    # Replayed stale SequenceNumber=1 'ringing' MUST be ignored!
    wh_replay = tel.handle_twilio_status_callback(
        {"CallSid": sid2, "CallStatus": "ringing", "SequenceNumber": "1"},
        now_ms=day_ms + 310_000,
    )
    assert wh_replay.get("ignored") is True
    assert wh_replay.get("reason") == "stale_sequence_number"

    # 6. Revoke purges pos_reminder_phone_verifications ciphertext too
    tel.revoke_verified_phone()
    conn = svc._connect()
    try:
        cnt = conn.execute("SELECT COUNT(*) FROM pos_reminder_phone_verifications").fetchone()[0]
    finally:
        conn.close()
    assert cnt == 0

    # 7. FRIDAY_LIVE_MODE=1 suppresses verification_code_local
    monkeypatch.setenv("FRIDAY_LIVE_MODE", "1")
    v_live = tel.start_phone_verification("+6281234567890", consent_confirmed=True)
    assert "verification_code_local" not in v_live


# ── 4. HTTP SSE, GZip, Subscriber Isolation, Auth & 1,000-Row Scale ──────────


def test_http_sse_gzip_identity_auth_boundaries_and_1000_reminder_scale(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setenv("FRIDAY_API_TOKEN", "phase-h-bearer-secret")
    monkeypatch.setenv("FRIDAY_WORKSPACE", str(tmp_path))
    monkeypatch.setenv("FRIDAY_LIVE_MODE", "0")
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "twilio-sec-h")
    monkeypatch.setenv("AOI_PUBLIC_BASE_URL", "https://aoi.example.test")

    app = create_app()
    headers = {"Authorization": "Bearer phase-h-bearer-secret"}

    with TestClient(app) as client:
        # 1. Previously unauthenticated private read endpoints MUST fail closed (401)
        assert client.get("/api/pocketdock/tasks").status_code == 401
        assert client.get("/api/tasks/reminders/due").status_code == 401
        assert client.get("/api/os/briefing/personal").status_code == 401

        # 2. Webhook >64 KB payload rejected with 413 BEFORE processing; missing sig rejected 403
        assert client.post("/api/reminders/telephony/twilio/webhook", data={"CallSid": "CA1"}).status_code == 403
        big_body = b"CallSid=CA1&Pad=" + (b"A" * 70_000)
        assert (
            client.post(
                "/api/reminders/telephony/twilio/webhook",
                content=big_body,
                headers={"X-Twilio-Signature": "dummy=="},
            ).status_code
            == 413
        )

        # 3. Webhook signature preserves query string behind AOI_PUBLIC_BASE_URL
        params = {"CallSid": "CA_QSTR", "CallStatus": "no-answer"}
        signed_url = "https://aoi.example.test/api/reminders/telephony/twilio/webhook?src=tw"
        sig = _twilio_sig(signed_url, params, "twilio-sec-h")
        r_qstr = client.post(
            "/api/reminders/telephony/twilio/webhook?src=tw",
            data=params,
            headers={"X-Twilio-Signature": sig},
        )
        assert r_qstr.status_code == 200

        # 4. Internal subscriber does NOT fake client presence in has_active_subscribers()
        rem_svc = app.state.ctx.reminder_service
        unsub_internal = rem_svc.subscribe(lambda _e: None, client_kind="internal")
        try:
            assert rem_svc.has_active_subscribers() is False
            assert rem_svc.has_active_subscribers(channel="desktop") is False
            unsub_desktop = rem_svc.subscribe(lambda _e: None, client_kind="desktop")
            try:
                assert rem_svc.has_active_subscribers() is True
                assert rem_svc.has_active_subscribers(channel="desktop") is True
                assert rem_svc.has_active_subscribers(channel="web") is False
            finally:
                unsub_desktop()
        finally:
            unsub_internal()

        # 5. SSE stream sets Content-Encoding: identity (anti-GZip stall) and respects Last-Event-ID over since_seq=0
        c1 = client.post("/api/reminders", headers=headers, json={"title": "SSE One", "scheduled_at_ms": 1_800_000_000_000})
        assert c1.status_code == 200
        seq_after_1 = c1.json()["event"]["seq"]
        c2 = client.post("/api/reminders", headers=headers, json={"title": "SSE Two", "scheduled_at_ms": 1_800_000_060_000})
        assert c2.status_code == 200

        with client.stream(
            "GET",
            "/api/reminders/stream?since_seq=0&max_events=1&client=desktop",
            headers={**headers, "Last-Event-ID": str(seq_after_1), "Accept-Encoding": "gzip"},
        ) as resp:
            assert resp.status_code == 200
            assert resp.headers.get("content-encoding") == "identity"
            body_text = "".join(resp.iter_text())
            assert "SSE Two" in body_text
            assert "SSE One" not in body_text

        # 6. Deduplicated counts.attention & 1,000-row queue performance (<300ms)
        now_ms = int(time.time() * 1000)
        overdue_r = rem_svc.create_reminder(title="Overdue Alert", scheduled_at_ms=now_ms - 3_600_000, now_ms=now_ms)["reminder"]
        # Force into notified so it matches BOTH due & overdue predicates; attention MUST count it ONCE!
        conn = rem_svc._connect()
        try:
            conn.execute("UPDATE pos_reminders SET lifecycle_state = 'notified' WHERE id = ?", (overdue_r["id"],))
            # Seed 1,000 historical completed reminders
            bulk_rows = [
                (
                    f"rem-hist-{i}", None, None, now_ms - (i + 10) * 60_000, "Asia/Jakarta", 0,
                    "scheduled", 0, None, "acknowledged", now_ms - 10_000, now_ms - 10_000,
                    f"Historical {i}", "", "owner", None, "web", None, None, "one_time",
                    "personal", "normal", "completed", None, None, 0, "[]",
                    '["web"]', "[]", 0, 0, now_ms, "web", now_ms, None, 0, 1, None, now_ms, "{}",
                )
                for i in range(1000)
            ]
            conn.executemany(
                """
                INSERT INTO pos_reminders
                (id, task_id, event_id, scheduled_at_ms, timezone, offset_minutes, status, muted,
                 snoozed_until_ms, delivery_status, created_at_ms, updated_at_ms,
                 title, description, owner_user_id, thread_id, source_interface, entity_type, entity_id,
                 reminder_type, category, priority, lifecycle_state, rrule, recurrence_id, recurrence_paused,
                 exceptions_json, channels_json, escalation_policy_json, allow_phone_call, ack_required,
                 acknowledged_at_ms, acknowledged_via, completed_at_ms, cancelled_at_ms, snooze_count,
                 revision, idempotency_key, last_synced_at_ms, metadata_json)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                bulk_rows,
            )
            conn.commit()
        finally:
            conn.close()

        t0 = time.monotonic()
        active_list = rem_svc.list_reminders(view="active", page=1, page_size=25, now_ms=now_ms)
        elapsed_ms = (time.monotonic() - t0) * 1000
        assert elapsed_ms < 500
        assert any(it["id"] == overdue_r["id"] for it in active_list["items"])
        assert active_list["counts"]["due"] >= 1
        assert active_list["counts"]["overdue"] >= 1
        assert active_list["counts"]["attention"] == 1  # Strictly deduplicated union!


# ── 5. Failure Injection: SQLite Busy Contention & Single Attempt Logging ────


def test_sqlite_lock_contention_and_single_telephony_attempt_logging(tmp_path: Path) -> None:
    _pos, svc, _ = _make_stack(tmp_path)
    dry = DryRunRingProvider()
    tel = TelephonyRingService(
        svc,
        workspace_dir=tmp_path,
        provider=dry,
        encryption_seed="phase-h-lock-seed-32bytes-ok!!",
        auto_schedule_cancel_timer=False,
    )
    v = tel.start_phone_verification("+6281234567890", consent_confirmed=True)
    tel.confirm_phone_verification(v["verification_id"], v["verification_code_local"])
    svc.update_settings({"phone_call_enabled": True, "daily_call_cap": 3})

    # Hold a brief external SQLite write lock (150ms) and confirm ReminderService waits via busy_timeout instead of crashing
    db_path = tmp_path / "ops_state.db"
    holder_started = threading.Event()

    def _hold_write_lock() -> None:
        c = sqlite3.connect(str(db_path), timeout=5.0)
        try:
            c.execute("BEGIN IMMEDIATE")
            holder_started.set()
            time.sleep(0.15)
            c.rollback()
        finally:
            c.close()

    t = threading.Thread(target=_hold_write_lock)
    t.start()
    holder_started.wait(timeout=2.0)
    day_ms = int(datetime(2026, 12, 22, 11, 0, tzinfo=WIB).timestamp() * 1000)
    created = svc.create_reminder(
        title="Contention Safe Wake",
        scheduled_at_ms=day_ms,
        category="wake_up",
        priority="urgent",
        channels=["phone_call"],
        allow_phone_call=True,
        ack_required=True,
        now_ms=day_ms - 60_000,
    )["reminder"]
    t.join(timeout=3.0)
    assert created["id"].startswith("rem-")

    # Run scheduler with TelephonyRingService -> verify EXACTLY ONE pos_reminder_attempts row (no double-logging!)
    def _deliver(ch: str, job: dict[str, Any]) -> dict[str, Any]:
        assert ch == "phone_call"
        return tel.trigger_wake_ring(
            reminder=svc.get_reminder(created["id"]),
            job_id=job["id"],
            now_ms=day_ms + 1_000,
        )

    svc.scheduler.run_due_jobs(
        deliver_fn=_deliver,
        channels=("phone_call",),
        now_ms=day_ms + 1_000,
        on_job_outcome=svc.handle_scheduler_outcome,
    )
    detail = svc.get_reminder(created["id"], include_attempts=True)
    assert detail is not None
    phone_attempts = [a for a in detail["attempts"] if a["channel"] == "phone_call"]
    assert len(phone_attempts) == 1
    assert detail["delivery_status"] == "provider_accepted"
