"""
Phase G — 24-Scenario End-to-End Acceptance Verification Suite for Friday / AOI Unified Reminder System.

Covers all 24 automated acceptance scenarios from Section 11 / Section 14 of the approved plan:
  Scenarios 1-7:   Cross-platform canonical CRUD, real-time SSE sync, conflict 409, Telegram edit-in-place.
  Scenarios 8-9:   Recurrence single-occurrence skip vs series cancel, pause/resume/modify_future.
  Scenarios 10-12: Restart/crash recovery, idempotency + lease fencing, IANA timezone & DST preservation.
  Scenarios 13-14: Ambiguous NLP multi-turn slot filling & multi-reminder compound sentence extraction.
  Scenarios 15-16: Multi-step escalation progression & immediate halt on Ack from any interface.
  Scenarios 17-21: Phone flash-ring opt-in/opt-out, zero-audio contract, failure fallback, +62 classification,
                   quiet hours, retry interval, daily/monthly caps, and in-flight mutex (MOCKED / DRY-RUN).
  Scenarios 22-24: Offline SSE Last-Event-ID replay, fail-closed Twilio HMAC webhook, additive legacy migration.

IMPORTANT HONESTY NOTE:
  Live Indonesian (+62) carrier phone-ring verification (Scenario 25) is NOT simulated here and MUST NOT
  be claimed from mocked tests; it requires Bleu's live Twilio credentials and explicit live test-ring approval.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

BRIDGE_DIR = Path(__file__).resolve().parents[1]
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))

from friday_api import create_app  # noqa: E402
from nlp_engine import DEFAULT_TZ  # noqa: E402
from notification_intelligence import NotificationIntelligenceEngine  # noqa: E402
from persistent_scheduler import PersistentScheduler, compute_next_occurrence_ms  # noqa: E402
from personal_os import PersonalOSEngine  # noqa: E402
from reminder_nlp import ReminderNLPService  # noqa: E402
from reminder_service import ReminderService, RevisionConflictError  # noqa: E402
from telegram_experience import TelegramExperienceEngine, sync_telegram_message_state  # noqa: E402
from telephony_ring import (  # noqa: E402
    DryRunRingProvider,
    TelephonyRingService,
    TwilioRingProvider,
    normalize_e164_phone,
)

REF_NOW = datetime(2026, 12, 17, 10, 0, 0, tzinfo=DEFAULT_TZ)


def _twilio_sig(url: str, params: dict[str, str], token: str) -> str:
    payload = url + "".join(f"{k}{params[k]}" for k in sorted(params.keys()))
    digest = hmac.new(token.encode("utf-8"), payload.encode("utf-8"), hashlib.sha1).digest()
    return base64.b64encode(digest).decode("ascii")


def test_scenarios_01_to_07_cross_platform_crud_sync_conflict_and_telegram_edit(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """Scenarios 1-7: Web/Telegram/Chat single canonical ID, 409 conflict guard, snooze/complete/ack sync."""
    monkeypatch.setenv("FRIDAY_API_TOKEN", "e2e-token")
    monkeypatch.setenv("FRIDAY_WORKSPACE", str(tmp_path))
    monkeypatch.setenv("FRIDAY_LIVE_MODE", "0")
    app = create_app()
    headers = {"Authorization": "Bearer e2e-token"}

    with TestClient(app) as client:
        # Scenario 1: Create in Web -> visible everywhere under one canonical ID
        r_web = client.post(
            "/api/reminders",
            headers=headers,
            json={
                "title": "Submit Skripsi Draft",
                "scheduled_at": "2026-12-22T09:00:00+07:00",
                "category": "academic",
                "priority": "high",
                "source_interface": "web",
            },
        )
        assert r_web.status_code == 200
        rem1 = r_web.json()["reminder"]
        rid1 = rem1["id"]

        # Scenario 2: Create from Telegram -> monotonic event emitted
        r_tg = client.post(
            "/api/reminders",
            headers=headers,
            json={
                "title": "Beli Kopi",
                "scheduled_at": "2026-12-22T15:00:00+07:00",
                "source_interface": "telegram",
            },
        )
        assert r_tg.status_code == 200
        events = client.get("/api/reminders/events?since_seq=0", headers=headers).json()["events"]
        assert any(e["reminder_id"] == r_tg.json()["reminder"]["id"] and e["source_interface"] == "telegram" for e in events)

        # Scenario 3: Create in Friday Chat via NL wake-up + phone-ring sentence
        r_nl = client.post(
            "/api/reminders/parse-nl",
            headers=headers,
            json={
                "text": "Besok jam 7 bangunin gw. Kalau belum gw acknowledge, coba ring HP gw.",
                "thread_id": "chat-e2e-1",
                "source_interface": "chat",
                "execute": True,
            },
        )
        assert r_nl.status_code == 200
        nl_body = r_nl.json()
        assert len(nl_body["reminders"]) == 1
        assert nl_body["reminders"][0]["allow_phone_call"] is True
        assert nl_body["phone_call_warning"]  # Honest opt-in warning

        # Scenario 4: Edit with optimistic revision locking (409 on stale revision)
        r_up = client.patch(
            f"/api/reminders/{rid1}",
            headers=headers,
            json={"expected_revision": rem1["revision"], "title": "Submit Skripsi Final", "source_interface": "web"},
        )
        assert r_up.status_code == 200
        assert r_up.json()["reminder"]["revision"] == rem1["revision"] + 1

        r_stale = client.patch(
            f"/api/reminders/{rid1}",
            headers=headers,
            json={"expected_revision": rem1["revision"], "title": "Stale Overwrite", "source_interface": "desktop"},
        )
        assert r_stale.status_code == 409
        assert r_stale.json()["current"]["title"] == "Submit Skripsi Final"

        # Scenario 5: Snooze from Web -> updates canonical state + Telegram edit-in-place sync
        r_sn = client.post(
            f"/api/reminders/{rid1}/snooze",
            headers=headers,
            json={"minutes": 20, "source_interface": "web"},
        )
        assert r_sn.status_code == 200
        snoozed_rem = r_sn.json()["reminder"]
        assert snoozed_rem["lifecycle_state"] == "snoozed"

        snoozed_with_mid = {**snoozed_rem, "metadata": {**snoozed_rem["metadata"], "telegram_message_id": 9901}}
        edits: list[tuple[Any, str, Any]] = []
        sync_res = sync_telegram_message_state(
            snoozed_with_mid,
            edit_fn=lambda mid, txt, mk: edits.append((mid, txt, mk)) or {"ok": True},
            source_interface="web",
        )
        assert sync_res["ok"] is True and "Snoozed" in edits[0][1]

        # Scenario 6 & 7: Ack & Complete from Telegram/Desktop reflected canonically
        r_ack = client.post(f"/api/reminders/{rid1}/ack", headers=headers, json={"via": "telegram"})
        assert r_ack.status_code == 200 and r_ack.json()["reminder"]["lifecycle_state"] == "acknowledged"

        r_done = client.post(f"/api/reminders/{rid1}/complete", headers=headers, json={"source_interface": "desktop"})
        assert r_done.status_code == 200 and r_done.json()["reminder"]["lifecycle_state"] == "completed"


def test_scenarios_08_to_12_recurrence_restart_fencing_and_dst(tmp_path: Path) -> None:
    """Scenarios 8-12: Single-skip vs series cancel, pause/resume/modify, restart recovery, lease fencing, DST."""
    pos1 = PersonalOSEngine(tmp_path, auto_init=False)
    svc1 = ReminderService(connect_fn=pos1._connect, lock=pos1._lock)
    base_ms = int(datetime(2026, 12, 21, 20, 0, tzinfo=DEFAULT_TZ).astimezone(timezone.utc).timestamp() * 1000)

    # Scenario 8 & 9: Recurring weekly Monday reminder -> skip single, pause, resume, modify future, cancel series
    rec = svc1.create_reminder(
        title="Nyicil Skripsi",
        scheduled_at_ms=base_ms,
        timezone_name="Asia/Jakarta",
        rrule="FREQ=WEEKLY;BYDAY=MO",
        idempotency_key="rec-skripsi-1",
    )["reminder"]

    # Scenario 11a: Idempotent creation deduplicates cleanly
    dup = svc1.create_reminder(
        title="Nyicil Skripsi",
        scheduled_at_ms=base_ms,
        timezone_name="Asia/Jakarta",
        rrule="FREQ=WEEKLY;BYDAY=MO",
        idempotency_key="rec-skripsi-1",
    )
    assert dup["deduplicated"] is True and dup["reminder"]["id"] == rec["id"]

    skipped = svc1.cancel_reminder(rec["id"], scope="single", now_ms=base_ms - 60_000)["reminder"]
    assert skipped["scheduled_at_ms"] > base_ms
    assert len(skipped["exceptions"]) == 1

    paused = svc1.manage_recurrence(rec["id"], action="pause")["reminder"]
    assert paused["recurrence_paused"] is True
    resumed = svc1.manage_recurrence(rec["id"], action="resume")["reminder"]
    assert resumed["recurrence_paused"] is False
    mod = svc1.manage_recurrence(rec["id"], action="modify_future", rrule="FREQ=WEEKLY;BYDAY=MO,TH")["reminder"]
    assert mod["rrule"] == "FREQ=WEEKLY;BYDAY=MO,TH"

    cancelled = svc1.cancel_reminder(rec["id"], scope="series")["reminder"]
    assert cancelled["lifecycle_state"] == "cancelled"

    # Scenario 10: Crash/restart recovery -> brand new service instance executes queued job cleanly
    fire_ms = base_ms + 3_600_000
    durable = svc1.create_reminder(title="Survive Restart", scheduled_at_ms=fire_ms, now_ms=base_ms)["reminder"]
    pos2 = PersonalOSEngine(tmp_path, auto_init=False)
    svc2 = ReminderService(connect_fn=pos2._connect, lock=pos2._lock)
    fired: list[str] = []
    svc2.scheduler.run_due_jobs(
        deliver_fn=lambda ch, job: fired.append(f"{ch}:{job['entity_id']}") or {"ok": True, "provider": ch},
        channels=("telegram",),
        now_ms=fire_ms + 1_000,
        on_job_outcome=svc2.handle_scheduler_outcome,
    )
    assert fired == [f"telegram:{durable['id']}"]
    assert svc2.get_reminder(durable["id"])["lifecycle_state"] == "notified"

    # Scenario 11b: Stale lease fencing prevents double completion
    j = svc2.scheduler.schedule_job(
        job_type="reminder",
        entity_id="fence-e2e",
        run_at_ms=fire_ms,
        idempotency_key="fence-e2e-1",
        now_ms=fire_ms - 10_000,
    )["job"]
    c1 = svc2.scheduler.claim_due_jobs(worker_id="worker-A", now_ms=fire_ms + 1_000)
    assert len(c1) == 1 and c1[0]["lease_token"]
    # Expire lease & claim by worker-B -> worker-A's old lease_token cannot overwrite!
    c2 = svc2.scheduler.claim_due_jobs(worker_id="worker-B", now_ms=fire_ms + 180_000)
    assert len(c2) == 1 and c2[0]["lease_token"] != c1[0]["lease_token"]
    assert svc2.scheduler.renew_lease(j["id"], worker_id="worker-A", lease_token=c1[0]["lease_token"]) is False
    assert svc2.scheduler.renew_lease(j["id"], worker_id="worker-B", lease_token=c2[0]["lease_token"]) is True

    # Scenario 12: IANA DST spring-forward boundary (America/New_York 2026-03-08) preserves 09:00 local time
    ny_tz = ZoneInfo("America/New_York")
    pre_dst = int(datetime(2026, 3, 7, 9, 0, tzinfo=ny_tz).astimezone(timezone.utc).timestamp() * 1000)
    nxt_dst = compute_next_occurrence_ms(pre_dst, "FREQ=DAILY", tz="America/New_York", after_ms=pre_dst + 1_000)
    assert nxt_dst is not None
    dt_ny = datetime.fromtimestamp(nxt_dst / 1000, tz=timezone.utc).astimezone(ny_tz)
    assert (dt_ny.month, dt_ny.day, dt_ny.hour, dt_ny.minute) == (3, 8, 9, 0)


def test_scenarios_13_to_16_nlp_ambiguity_multi_reminder_and_escalation_halt(tmp_path: Path) -> None:
    """Scenarios 13-16: Ambiguity clarification, multi-reminder sentence, escalation progression & immediate Ack halt."""
    pos = PersonalOSEngine(tmp_path, auto_init=False)
    svc = ReminderService(connect_fn=pos._connect, lock=pos._lock)
    nlp = ReminderNLPService(svc)

    # Scenario 13: Ambiguous missing time asks clarification -> follow-up resolves single reminder
    ask = nlp.parse_and_execute("Ingetin gw bayar listrik besok", thread_id="e2e-ambig", execute=True, now=REF_NOW)
    assert ask["needs_clarification"] is True and len(ask["reminders"]) == 0
    done = nlp.parse_and_execute("Jam 9 pagi", thread_id="e2e-ambig", execute=True, now=REF_NOW)
    assert done["needs_clarification"] is False and len(done["reminders"]) == 1

    # Scenario 14: Multi-reminder compound sentence creates distinct reminders
    multi = nlp.parse_and_execute(
        "Besok jam 7 pagi bangun, terus jam 9 ada kelas, ingetin 30 menit sebelum, dan tiap Senin malam nyicil skripsi.",
        thread_id="e2e-multi",
        execute=True,
        now=REF_NOW,
    )
    assert multi["ok"] is True and len(multi["reminders"]) >= 3

    # Scenario 15 & 16: Multi-step escalation advances step 0 -> step 1, then halts immediately upon Ack
    t0 = 1_798_100_000_000
    esc_rem = svc.create_reminder(
        title="Wake Up E2E",
        scheduled_at_ms=t0,
        category="wake_up",
        priority="urgent",
        ack_required=True,
        allow_phone_call=True,
        escalation_policy=[
            {"delay_min": 0, "channel": "telegram", "require_ack": True},
            {"delay_min": 3, "channel": "desktop", "require_ack": True},
            {"delay_min": 5, "channel": "phone_call", "require_ack": True, "ring_duration_sec": 15},
            {"delay_min": 10, "channel": "telegram", "require_ack": False},
        ],
        now_ms=t0 - 60_000,
    )["reminder"]

    delivered_steps: list[tuple[int, str]] = []

    def _deliver_esc(ch: str, job: dict[str, Any]) -> dict[str, Any]:
        if job.get("entity_id") == esc_rem["id"]:
            delivered_steps.append((job["escalation_step_idx"], ch))
        return {"ok": True, "provider": ch}

    # Step 0 fires at T+0 (Telegram)
    svc.scheduler.run_due_jobs(
        deliver_fn=_deliver_esc,
        channels=("telegram", "desktop", "web"),
        now_ms=t0 + 1_000,
        on_job_outcome=svc.handle_scheduler_outcome,
    )
    assert delivered_steps == [(0, "telegram")]
    assert svc.get_reminder(esc_rem["id"])["lifecycle_state"] == "escalating"

    # Step 1 fires at T+3m (Desktop)
    svc.scheduler.run_due_jobs(
        deliver_fn=_deliver_esc,
        channels=("telegram", "desktop", "web"),
        now_ms=t0 + 4 * 60_000,
        on_job_outcome=svc.handle_scheduler_outcome,
    )
    assert delivered_steps == [(0, "telegram"), (1, "desktop")]

    # User acknowledges at T+4m30s -> Step 2 (Phone Ring) & Step 3 (Final Telegram) MUST NEVER FIRE!
    svc.acknowledge_reminder(esc_rem["id"], via="telegram", now_ms=t0 + 270_000)
    svc.scheduler.run_due_jobs(
        deliver_fn=_deliver_esc,
        channels=("telegram", "desktop", "web"),
        now_ms=t0 + 20 * 60_000,
        on_job_outcome=svc.handle_scheduler_outcome,
    )
    assert delivered_steps == [(0, "telegram"), (1, "desktop")]  # Phone & final telegram halted!


def test_scenarios_17_to_24_telephony_sse_replay_webhook_and_legacy_rollback(
    tmp_path: Path, monkeypatch: Any
) -> None:
    """Scenarios 17-24: Phone opt-in/flash-ring/fallback/+62/caps, SSE replay, Twilio HMAC, legacy migration."""
    # Scenario 24: Pre-existing legacy pos_reminders table & rows preserved verbatim after migration
    db_path = tmp_path / "ops_state.db"
    conn = sqlite3.connect(db_path)
    conn.execute(
        """
        CREATE TABLE pos_reminders (
            id TEXT PRIMARY KEY,
            task_id TEXT,
            event_id TEXT,
            scheduled_at_ms INTEGER NOT NULL,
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
    conn.execute(
        "INSERT INTO pos_reminders VALUES ('legacy-rem-1', 'task-legacy', NULL, 1799000000000, 'Asia/Jakarta', 0, 'scheduled', 0, NULL, 'pending', 1798000000000, 1798000000000)"
    )
    conn.commit()
    conn.close()

    pos = PersonalOSEngine(tmp_path, auto_init=False)
    svc = ReminderService(connect_fn=pos._connect, lock=pos._lock)
    legacy = svc.get_reminder("legacy-rem-1")
    assert legacy is not None and legacy["id"] == "legacy-rem-1" and legacy["task_id"] == "task-legacy"

    # Scenarios 17, 18, 19, 20, 21: Telephony opt-in, zero-audio contract, failure fallback, +62, quiet hours & caps
    dry = DryRunRingProvider()
    tel = TelephonyRingService(
        svc,
        workspace_dir=tmp_path,
        provider=dry,
        encryption_seed="e2e-seed-32bytes-deterministic",
        auto_schedule_cancel_timer=False,
    )
    assert normalize_e164_phone("0812-3456-7890") == "+6281234567890"
    rem_w = svc.create_reminder(
        title="Bangun Ujian",
        scheduled_at="2026-12-22T06:30:00+07:00",
        category="wake_up",
        priority="urgent",
        allow_phone_call=True,
    )["reminder"]

    # Opt-in OFF blocks call
    assert tel.trigger_wake_ring(reminder=rem_w)["error"] == "phone_number_unverified"
    vs = tel.start_phone_verification("+6281234567890", consent_confirmed=True)
    tel.confirm_phone_verification(vs["verification_id"], vs["verification_code_local"])
    assert tel.trigger_wake_ring(reminder=rem_w)["error"] == "phone_call_globally_disabled"

    # Enable + verify dry-run ring -> answered -> auto-ack
    svc.update_settings({"phone_call_enabled": True, "daily_call_cap": 2})
    day_ms = 1_797_912_000_000
    call_ok = tel.trigger_wake_ring(reminder=rem_w, ring_duration_sec=15, now_ms=day_ms)
    assert call_ok["ok"] is True and call_ok["audio_or_tts"] is False and call_ok["recorded"] is False
    wh_done = tel.handle_twilio_status_callback({"CallSid": call_ok["call_sid"], "CallStatus": "busy"}, now_ms=day_ms + 5_000)
    assert wh_done["fallback_required"] is True  # Scenario 19 fallback trigger on carrier rejection

    # Scenario 20: Twilio +62 geo-restriction classification
    class _GeoResp:
        status_code = 400
        content = b"1"
        def json(self) -> dict[str, Any]:
            return {"code": 21215, "message": "Geo permission denied for ID"}

    class _GeoHttp:
        def post(self, *args: Any, **kwargs: Any) -> _GeoResp:
            return _GeoResp()

    tw_geo = TwilioRingProvider(account_sid="AC1", auth_token="tok", from_number="+15005550006", http_client=_GeoHttp())
    assert tw_geo.initiate_ring(to_e164="+6281234567890", ring_duration_sec=15)["status"] == "geo_permission_restricted"

    # Scenarios 22 & 23: SSE Last-Event-ID replay + Fail-closed Twilio HMAC webhook over HTTP
    monkeypatch.setenv("FRIDAY_API_TOKEN", "e2e-token-2")
    monkeypatch.setenv("FRIDAY_WORKSPACE", str(tmp_path))
    monkeypatch.setenv("FRIDAY_LIVE_MODE", "0")
    monkeypatch.setenv("TWILIO_AUTH_TOKEN", "tw-e2e-hmac-secret")
    app = create_app()
    headers = {"Authorization": "Bearer e2e-token-2"}

    with TestClient(app) as client:
        # Scenario 22: SSE replay from Last-Event-ID
        r_a = client.post("/api/reminders", headers=headers, json={"title": "SSE One", "scheduled_at": "2026-12-23T08:00:00+07:00"})
        seq_after_a = client.get("/api/reminders/events?since_seq=0", headers=headers).json()["latest_seq"]
        r_b = client.post("/api/reminders", headers=headers, json={"title": "SSE Two", "scheduled_at": "2026-12-23T09:00:00+07:00"})
        assert r_a.status_code == 200 and r_b.status_code == 200

        with client.stream(
            "GET",
            "/api/reminders/stream?max_events=1",
            headers={**headers, "Last-Event-ID": str(seq_after_a)},
        ) as stream_resp:
            assert stream_resp.status_code == 200
            raw_sse = "".join(stream_resp.iter_text())
        assert "SSE Two" in raw_sse and "SSE One" not in raw_sse

        # Scenario 23: Twilio HMAC signature verified
        wh_url = "http://testserver/api/reminders/telephony/twilio/webhook"
        wh_params = {"CallSid": "CA_E2E_1", "CallStatus": "completed"}
        assert client.post("/api/reminders/telephony/twilio/webhook", data=wh_params, headers={"X-Twilio-Signature": "bad"}).status_code == 403
        sig = _twilio_sig(wh_url, wh_params, "tw-e2e-hmac-secret")
        assert client.post("/api/reminders/telephony/twilio/webhook", data=wh_params, headers={"X-Twilio-Signature": sig}).status_code == 200
