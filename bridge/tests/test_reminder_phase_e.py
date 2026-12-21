"""
Phase E — Automated Phone Wake-Up Ring (Flash / Short-Ring Mode) Tests.

NOTE: These tests exercise mocked / contract HTTP transports and `DryRunRingProvider`.
They DO NOT claim live Indonesian carrier delivery — live carrier acceptance requires
Bleu's real Twilio credentials and an explicit authorized test ring to Bleu's verified +62 number.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import sys
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

BRIDGE_DIR = Path(__file__).resolve().parents[1]
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))

from friday_api import create_app  # noqa: E402
from personal_os import PersonalOSEngine  # noqa: E402
from reminder_service import ReminderService  # noqa: E402
from telephony_ring import (  # noqa: E402
    DryRunRingProvider,
    TelephonyRingService,
    TwilioRingProvider,
    normalize_e164_phone,
    verify_twilio_signature,
)


def _twilio_sig(url: str, params: dict[str, str], token: str) -> str:
    payload = url + "".join(f"{k}{params[k]}" for k in sorted(params.keys()))
    digest = hmac.new(token.encode("utf-8"), payload.encode("utf-8"), hashlib.sha1).digest()
    return base64.b64encode(digest).decode("ascii")


def _make_tel(tmp_path: Path, provider: Any = None, auto_timer: bool = False) -> tuple[ReminderService, TelephonyRingService]:
    pos = PersonalOSEngine(tmp_path, auto_init=False)
    svc = ReminderService(connect_fn=pos._connect, lock=pos._lock)
    tel = TelephonyRingService(
        svc,
        workspace_dir=tmp_path,
        provider=provider or DryRunRingProvider(),
        encryption_seed="unit-test-secret-seed-32bytes-ok",
        auto_schedule_cancel_timer=auto_timer,
    )
    return svc, tel


def test_phone_normalization_encryption_consent_otp_and_revocation(tmp_path: Path) -> None:
    assert normalize_e164_phone("0812-3456-7890") == "+6281234567890"
    assert normalize_e164_phone("6281234567890") == "+6281234567890"
    assert normalize_e164_phone("+62 812 3456 7890") == "+6281234567890"

    for bad in ("112", "911", "110", "12345", "not-a-phone", ""):
        with pytest.raises(ValueError):
            normalize_e164_phone(bad)

    svc, tel = _make_tel(tmp_path)

    # Consent required
    with pytest.raises(ValueError):
        tel.start_phone_verification("+6281234567890", consent_confirmed=False)

    # Start verification -> encrypted in SQLite, NEVER plaintext
    start = tel.start_phone_verification("+6281234567890", consent_confirmed=True)
    assert start["ok"] is True
    assert start["phone_masked"] == "+62********890"
    code = start["verification_code_local"]
    assert len(code) == 6

    conn = svc._connect()
    try:
        raw_dump = str(conn.execute("SELECT phone_encrypted, phone_masked FROM pos_reminder_phone_verifications").fetchall())
    finally:
        conn.close()
    assert "+6281234567890" not in raw_dump
    assert "34567890" not in raw_dump

    # Wrong OTP rejected
    with pytest.raises(ValueError):
        tel.confirm_phone_verification(start["verification_id"], "000000")

    # Valid OTP marks verified (still phone_call_enabled=False by default!)
    conf = tel.confirm_phone_verification(start["verification_id"], code)
    assert conf["ok"] is True
    assert conf["phone_verified"] is True
    assert conf["phone_call_enabled"] is False
    assert conf["verified_phone_masked"] == "+62********890"

    # Revoke purges encrypted phone & disables calling
    svc.update_settings({"phone_call_enabled": True})
    rev = tel.revoke_verified_phone()
    assert rev["phone_verified"] is False
    assert rev["phone_call_enabled"] is False
    assert svc.get_settings()["verified_phone_masked"] is None


def test_twilio_provider_zero_audio_contract_and_indonesia_error_classification() -> None:
    calls_made: list[dict[str, Any]] = []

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

        def post(self, url: str, data: Any = None, auth: Any = None, timeout: float = 10.0) -> _FakeResp:
            calls_made.append({"url": url, "data": data, "auth": auth})
            return self.resp

    # 1. Success contract: zero audio/TTS/recording
    prov_ok = TwilioRingProvider(
        account_sid="AC_TEST",
        auth_token="tok_secret",
        from_number="+15005550006",
        http_client=_FakeHttp(_FakeResp(201, {"sid": "CA123456", "status": "queued"})),
    )
    res_ok = prov_ok.initiate_ring(
        to_e164="+6281234567890",
        ring_duration_sec=15,
        status_callback_url="https://example.test/api/reminders/telephony/twilio/webhook",
    )
    assert res_ok["ok"] is True
    assert res_ok["call_sid"] == "CA123456"
    assert res_ok["audio_or_tts"] is False
    assert res_ok["recorded"] is False
    form_dict = dict(calls_made[-1]["data"])
    assert form_dict["Twiml"] == "<Response><Hangup/></Response>"
    assert form_dict["Record"] == "false"
    assert form_dict["Timeout"] == "15"
    assert form_dict["To"] == "+6281234567890"

    # 2. Indonesia geo-permission restriction (21215)
    prov_geo = TwilioRingProvider(
        account_sid="AC_TEST",
        auth_token="tok_secret",
        from_number="+15005550006",
        http_client=_FakeHttp(_FakeResp(400, {"code": 21215, "message": "Geo permission denied"})),
    )
    res_geo = prov_geo.initiate_ring(to_e164="+6281234567890", ring_duration_sec=15)
    assert res_geo["ok"] is False
    assert res_geo["status"] == "geo_permission_restricted"

    # 3. Trial unverified destination (21219)
    prov_trial = TwilioRingProvider(
        account_sid="AC_TEST",
        auth_token="tok_secret",
        from_number="+15005550006",
        http_client=_FakeHttp(_FakeResp(400, {"code": 21219, "message": "Unverified"})),
    )
    res_trial = prov_trial.initiate_ring(to_e164="+6281234567890", ring_duration_sec=15)
    assert res_trial["ok"] is False
    assert res_trial["status"] == "trial_unverified_destination"


def test_safeguards_quiet_hours_caps_mutex_and_webhook_lifecycle(tmp_path: Path) -> None:
    dry = DryRunRingProvider()
    svc, tel = _make_tel(tmp_path, provider=dry, auto_timer=False)

    # Verify number
    v = tel.start_phone_verification("+6281234567890", consent_confirmed=True)
    tel.confirm_phone_verification(v["verification_id"], v["verification_code_local"])

    rem_wake = svc.create_reminder(
        title="Bangun Pagi",
        scheduled_at="2026-12-22T05:30:00+07:00",
        category="wake_up",
        priority="urgent",
        allow_phone_call=True,
        ack_required=True,
    )["reminder"]
    rem_norm = svc.create_reminder(
        title="Normal Reminder",
        scheduled_at="2026-12-22T02:00:00+07:00",
        category="personal",
        priority="normal",
        allow_phone_call=False,
    )["reminder"]

    # 1. Blocked while phone_call_enabled is still OFF
    now_day_ms = 1_797_912_000_000  # 2026-12-22 ~11:00 WIB
    blocked_off = tel.trigger_wake_ring(reminder=rem_wake, now_ms=now_day_ms)
    assert blocked_off["ok"] is False
    assert blocked_off["error"] == "phone_call_globally_disabled"

    # Enable global phone calling + quiet hours 23:00-06:00 WIB
    svc.update_settings({"phone_call_enabled": True, "daily_call_cap": 2, "max_call_attempts": 2, "retry_interval_sec": 180})

    # 2. Normal priority without allow_phone_call is blocked
    blocked_prio = tel.trigger_wake_ring(reminder=rem_norm, now_ms=now_day_ms)
    assert blocked_prio["ok"] is False
    assert blocked_prio["error"] == "reminder_priority_not_allowed_for_call"

    # 3. Quiet hours policy `block_all` blocks even wake_up at 02:00 WIB; `block_unless_wakeup` allows wake_up!
    quiet_2am_ms = 1_797_879_600_000  # 2026-12-22 02:00 WIB
    svc.update_settings({"call_quiet_hours_policy": "block_all"})
    blocked_qh = tel.trigger_wake_ring(reminder=rem_wake, now_ms=quiet_2am_ms)
    assert blocked_qh["ok"] is False
    assert blocked_qh["error"] == "blocked_by_quiet_hours"

    svc.update_settings({"call_quiet_hours_policy": "block_unless_wakeup"})
    ok_call = tel.trigger_wake_ring(reminder=rem_wake, ring_duration_sec=12, now_ms=quiet_2am_ms)
    assert ok_call["ok"] is True
    call_sid = ok_call["call_sid"]
    assert ok_call["ring_duration_sec"] == 12

    # 4. In-flight mutex prevents concurrent duplicate call
    dup_call = tel.trigger_wake_ring(reminder=rem_wake, now_ms=quiet_2am_ms + 5_000)
    assert dup_call["ok"] is False
    assert dup_call["error"] in ("retry_interval_not_elapsed", "call_already_in_flight")

    # 5. Webhook: ringing -> no-answer clears in-flight & marks ring_completed_unanswered ($0.00)
    wh_ring = tel.handle_twilio_status_callback({"CallSid": call_sid, "CallStatus": "ringing"}, now_ms=quiet_2am_ms + 3_000)
    assert wh_ring["ok"] is True and wh_ring["result"] == "ringing"

    wh_noans = tel.handle_twilio_status_callback({"CallSid": call_sid, "CallStatus": "no-answer"}, now_ms=quiet_2am_ms + 15_000)
    assert wh_noans["result"] == "ring_completed_unanswered"
    assert wh_noans["cost_estimate_usd"] == 0.0

    # 6. Second attempt after retry_interval -> answered -> auto-acknowledges reminder!
    ok_call2 = tel.trigger_wake_ring(reminder=rem_wake, now_ms=quiet_2am_ms + 200_000)
    assert ok_call2["ok"] is True
    wh_ans = tel.handle_twilio_status_callback(
        {"CallSid": ok_call2["call_sid"], "CallStatus": "answered"},
        now_ms=quiet_2am_ms + 205_000,
    )
    assert wh_ans["result"] == "answered_and_hung_up"
    assert wh_ans["acked_via_answer"] is True
    assert svc.get_reminder(rem_wake["id"])["lifecycle_state"] == "acknowledged"

    # 7. Daily cap (2 used) blocks a 3rd call on a new wake-up reminder!
    rem_wake2 = svc.create_reminder(
        title="Bangun Cadangan",
        scheduled_at="2026-12-22T07:00:00+07:00",
        category="wake_up",
        priority="urgent",
        allow_phone_call=True,
    )["reminder"]
    capped = tel.trigger_wake_ring(reminder=rem_wake2, now_ms=quiet_2am_ms + 400_000)
    assert capped["ok"] is False
    assert capped["error"] == "daily_call_cap_reached"


def test_http_telephony_endpoints_and_fail_closed_twilio_signature(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setenv("FRIDAY_API_TOKEN", "phase-e-token")
    monkeypatch.setenv("FRIDAY_WORKSPACE", str(tmp_path))
    monkeypatch.setenv("FRIDAY_LIVE_MODE", "0")
    monkeypatch.delenv("TWILIO_AUTH_TOKEN", raising=False)
    app = create_app()
    headers = {"Authorization": "Bearer phase-e-token"}

    with TestClient(app) as client:
        # 1. Fail-closed webhook when TWILIO_AUTH_TOKEN is unconfigured -> 403!
        r_unconf = client.post(
            "/api/reminders/telephony/twilio/webhook",
            data={"CallSid": "CA_TEST_1", "CallStatus": "ringing"},
        )
        assert r_unconf.status_code == 403

        # 2. Configure TWILIO_AUTH_TOKEN -> invalid signature still 403, valid signature -> 200!
        monkeypatch.setenv("TWILIO_AUTH_TOKEN", "super-secret-twilio-token")
        r_bad_sig = client.post(
            "/api/reminders/telephony/twilio/webhook",
            data={"CallSid": "CA_TEST_1", "CallStatus": "ringing"},
            headers={"X-Twilio-Signature": "invalid=="},
        )
        assert r_bad_sig.status_code == 403

        webhook_url = "http://testserver/api/reminders/telephony/twilio/webhook"
        params = {"CallSid": "CA_UNKNOWN_OK", "CallStatus": "busy"}
        good_sig = _twilio_sig(webhook_url, params, "super-secret-twilio-token")
        r_good = client.post(
            "/api/reminders/telephony/twilio/webhook",
            data=params,
            headers={"X-Twilio-Signature": good_sig},
        )
        assert r_good.status_code == 200
        assert r_good.json()["ok"] is True

        # 3. Verify phone start + confirm + status + test-ring via HTTP
        r_st0 = client.get("/api/reminders/phone/status", headers=headers)
        assert r_st0.status_code == 200
        assert r_st0.json()["phone_call_enabled"] is False
        assert r_st0.json()["phone_verified"] is False

        r_vs = client.post(
            "/api/reminders/phone/verify/start",
            headers=headers,
            json={"phone_number": "081234567890", "consent_confirmed": True},
        )
        assert r_vs.status_code == 200
        vdata = r_vs.json()
        assert vdata["phone_masked"] == "+62********890"

        r_vc = client.post(
            "/api/reminders/phone/verify/confirm",
            headers=headers,
            json={"verification_id": vdata["verification_id"], "code": vdata["verification_code_local"]},
        )
        assert r_vc.status_code == 200
        assert r_vc.json()["phone_verified"] is True

        # Live provider without AOI_TELEPHONY_ENABLED=1 returns honest kill-switch block (never dials!)
        r_tr = client.post("/api/reminders/phone/test-ring", headers=headers, json={"ring_duration_sec": 12})
        assert r_tr.status_code == 200
        assert r_tr.json()["ok"] is False
        assert r_tr.json()["error"] == "telephony_kill_switch_off"

        # verify_twilio_signature direct fail-closed checks
        assert verify_twilio_signature(webhook_url, params, "", "tok") is False
        assert verify_twilio_signature(webhook_url, params, good_sig, "") is False
        assert verify_twilio_signature(webhook_url, params, good_sig, "super-secret-twilio-token") is True
