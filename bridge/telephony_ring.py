"""
Phase E — Automated Outbound Phone Wake-Up Ring Service (Flash / Short-Ring Mode).

Pure domain module (never imports `friday_api` or `api.*`).

Design & Safety Guarantees:
- FLASH / SHORT-RING MODE ONLY: Zero AI voice, zero TTS, zero audio playback, zero recording.
  Uses `Twiml="<Response><Hangup/></Response>"`, `Record="false"`, bounded ring duration (6-30s),
  and server-side timed cancellation on `ringing` callback.
- Honest Indonesian (+62) Carrier Semantics: Missed-call notifications depend on destination
  Indonesian carrier handling (Telkomsel, Indosat, XL, Tri, Smartfren) and Caller-ID routing.
  Never claims guaranteed missed-call notification without a live authorized carrier test.
- Opt-In & Encryption at Rest:
  - Defaults to OFF (`phone_call_enabled=False`).
  - Requires explicit consent + 6-digit OTP verification before a destination number is marked verified.
  - Destination phone numbers are encrypted at rest via `vault_engine` Fernet / authenticated AEAD
    (NEVER stored plaintext, NEVER logged, NEVER exposed to LLM prompts or frontend JS).
- Strict Pre-Dial Safeguards:
  - Environment kill-switch (`AOI_TELEPHONY_ENABLED=1` required for live provider dialing).
  - Global opt-in + verified destination + per-reminder opt-in/priority check.
  - Quiet-hours policy (`block_all`, `block_unless_wakeup`, `allow_urgent`).
  - Per-reminder max attempts (1-3) + minimum retry interval (>=120s).
  - Global daily & monthly call caps + in-flight call mutex (zero concurrent duplicate calls).
- Fail-Closed Webhook Auth:
  - Twilio `X-Twilio-Signature` HMAC-SHA1 verification fails closed (HTTP 403) when unconfigured
    or invalid.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
import uuid
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx

from reminder_service import ReminderService, _mask_phone
from vault_engine import _chmod_600, _decrypt_with_key, _derive_raw_key, _encrypt_with_key

_TELEPHONY_SALT = b"aoi-telephony-ring-v1-salt"

CARRIER_LIMITATION_NOTE = (
    "Short-ring / flash-call mode places a normal outbound call with zero audio or TTS and hangs up "
    "automatically after the configured ring duration (6-30s). Whether an Indonesian mobile carrier "
    "(Telkomsel, Indosat, XL, Tri, Smartfren) displays a missed-call notification depends on carrier "
    "setup latency and Caller-ID routing. Twilio bills $0.00 if canceled while ringing and ~$0.1066/min "
    "(1-minute increment) if answered or picked up by voicemail."
)

_FORBIDDEN_SHORT_NUMBERS = frozenset(
    {"110", "112", "113", "115", "117", "118", "119", "122", "123", "129", "911", "999", "000"}
)
_FORBIDDEN_PREFIXES = ("+62809", "+1900", "+882", "+883")


def _scrub_phone_numbers(text: str) -> str:
    return re.sub(r"\+\d{6,15}", "[REDACTED_PHONE]", str(text or ""))

_TWILIO_ERROR_CLASSIFICATION: dict[int, tuple[str, str]] = {
    21215: ("geo_permission_restricted", "Twilio Voice Geographic Permissions for Indonesia (+62) are not enabled on this account."),
    21219: ("trial_unverified_destination", "Twilio Trial accounts can only dial phone numbers verified in the Twilio Console."),
    21211: ("invalid_destination_number", "Destination phone number format was rejected by Twilio."),
    21614: ("invalid_destination_number", "Destination number is not a valid mobile/voice number."),
    20003: ("provider_auth_failed", "Twilio Account SID or Auth Token authentication failed."),
    21606: ("invalid_caller_id", "Configured TWILIO_FROM_NUMBER is not a valid voice-capable caller ID on this account."),
}


def normalize_e164_phone(raw: str, *, default_country_code: str = "62") -> str:
    """
    Normalize Indonesian local (`0812...`, `62812...`) or international E.164 numbers to `+<digits>`.
    Raises ValueError for invalid, emergency, premium-rate, non-ASCII, or malformed numbers.
    """
    cleaned = re.sub(r"[\s().\-]+", "", (raw or "").strip())
    if not cleaned:
        raise ValueError("Phone number is required.")
    if not cleaned.isascii():
        raise ValueError("Phone number must contain ASCII digits only.")
    if cleaned in _FORBIDDEN_SHORT_NUMBERS:
        raise ValueError("Emergency or short-code numbers are not permitted.")
    if cleaned.startswith("00"):
        cleaned = "+" + cleaned[2:]
    elif cleaned.startswith("0") and default_country_code:
        cleaned = f"+{default_country_code}{cleaned[1:]}"
    elif not cleaned.startswith("+"):
        if cleaned.startswith(default_country_code):
            cleaned = "+" + cleaned
        else:
            raise ValueError("Phone number must be in E.164 format (e.g. +62812xxxxxxx) or local 08xx format.")

    if not re.fullmatch(r"\+[1-9]\d{8,14}", cleaned, flags=re.ASCII):
        raise ValueError("Invalid E.164 phone number length or characters (expected 9-15 digits with country code).")
    if cleaned.startswith("+620"):
        raise ValueError("Invalid Indonesian number: remove leading trunk '0' after +62.")
    if any(cleaned.startswith(pfx) for pfx in _FORBIDDEN_PREFIXES):
        raise ValueError("Premium-rate or satellite numbers are not permitted.")
    local_tail = cleaned.lstrip("+")
    if local_tail in _FORBIDDEN_SHORT_NUMBERS or (
        cleaned.startswith("+62") and cleaned[3:] in _FORBIDDEN_SHORT_NUMBERS
    ):
        raise ValueError("Emergency or short-code numbers are not permitted.")
    return cleaned


def verify_twilio_signature(
    url: str,
    params: dict[str, Any],
    signature_header: str | None,
    auth_token: str | None,
) -> bool:
    """
    Strict fail-closed Twilio X-Twilio-Signature HMAC-SHA1 verification.
    Returns False if auth_token or signature_header is missing, empty, or mismatched.
    """
    token = (auth_token or "").strip()
    sig = (signature_header or "").strip()
    if not token or not sig or not url:
        return False
    payload = url + "".join(f"{k}{params[k]}" for k in sorted(params.keys()))
    digest = hmac.new(token.encode("utf-8"), payload.encode("utf-8"), hashlib.sha1).digest()
    expected = base64.b64encode(digest).decode("ascii")
    return hmac.compare_digest(expected, sig)


class TelephonyRingProvider(ABC):
    """Abstract outbound short-ring / flash-call provider (zero voice/TTS/recording)."""

    provider_name: str = "unknown"
    is_live_provider: bool = False

    @abstractmethod
    def is_configured(self) -> tuple[bool, str | None]:
        """Return `(configured, reason_if_not)`."""

    @abstractmethod
    def initiate_ring(
        self,
        *,
        to_e164: str,
        ring_duration_sec: int,
        status_callback_url: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Place an outbound ring-only call with zero audio/TTS and no recording."""

    @abstractmethod
    def cancel_call(self, call_sid: str) -> dict[str, Any]:
        """Cancel an active ringing call (`Status=canceled`) so it stops ringing cleanly."""


class TwilioRingProvider(TelephonyRingProvider):
    """
    Official Twilio Programmable Voice REST adapter for short-ring / flash-call wake-ups.
    Strict zero-audio TwiML (`<Response><Hangup/></Response>`) and `Record="false"`.
    """

    provider_name = "twilio"
    is_live_provider = True

    def __init__(
        self,
        *,
        account_sid: str | None = None,
        auth_token: str | None = None,
        from_number: str | None = None,
        http_client: Any | None = None,
    ) -> None:
        self._explicit_sid = account_sid
        self._explicit_token = auth_token
        self._explicit_from = from_number
        self._http = http_client

    def _creds(self) -> tuple[str, str, str]:
        sid = (self._explicit_sid if self._explicit_sid is not None else os.getenv("TWILIO_ACCOUNT_SID", "")).strip()
        tok = (self._explicit_token if self._explicit_token is not None else os.getenv("TWILIO_AUTH_TOKEN", "")).strip()
        frm = (self._explicit_from if self._explicit_from is not None else os.getenv("TWILIO_FROM_NUMBER", "")).strip()
        return sid, tok, frm

    def get_auth_token(self) -> str:
        _, tok, _ = self._creds()
        return tok

    def is_configured(self) -> tuple[bool, str | None]:
        sid, tok, frm = self._creds()
        missing = []
        if not sid:
            missing.append("TWILIO_ACCOUNT_SID")
        if not tok:
            missing.append("TWILIO_AUTH_TOKEN")
        if not frm:
            missing.append("TWILIO_FROM_NUMBER")
        if missing:
            return False, f"missing_env:{','.join(missing)}"
        return True, None

    def initiate_ring(
        self,
        *,
        to_e164: str,
        ring_duration_sec: int,
        status_callback_url: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        ok_cfg, reason = self.is_configured()
        if not ok_cfg:
            return {
                "ok": False,
                "provider": self.provider_name,
                "status": "provider_unconfigured",
                "error": reason or "twilio_unconfigured",
                "live_carrier_verified": False,
            }

        sid, tok, frm = self._creds()
        ring_sec = max(6, min(30, int(ring_duration_sec)))
        url = f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Calls.json"
        form_items: list[tuple[str, str]] = [
            ("To", to_e164),
            ("From", frm),
            ("Twiml", "<Response><Hangup/></Response>"),
            ("Timeout", str(ring_sec)),
            ("Record", "false"),
        ]
        if status_callback_url:
            form_items.append(("StatusCallback", status_callback_url))
            form_items.append(("StatusCallbackMethod", "POST"))
            for ev_name in ("initiated", "ringing", "answered", "completed"):
                form_items.append(("StatusCallbackEvent", ev_name))

        post_fn = self._http.post if self._http is not None else httpx.post
        try:
            resp = post_fn(url, data=form_items, auth=(sid, tok), timeout=12.0)
            body = resp.json() if resp.content else {}
        except Exception as exc:
            return {
                "ok": False,
                "provider": self.provider_name,
                "status": "provider_unreachable",
                "error": f"twilio_http_error:{type(exc).__name__}",
                "live_carrier_verified": False,
            }

        if 200 <= resp.status_code < 300 and body.get("sid"):
            # HTTP 201 only proves Twilio accepted the API request (`queued`), NEVER carrier ringing.
            return {
                "ok": True,
                "accepted": True,
                "delivered": False,
                "provider": self.provider_name,
                "call_sid": str(body["sid"]),
                "status": str(body.get("status") or "queued"),
                "ring_duration_sec": ring_sec,
                "audio_or_tts": False,
                "recorded": False,
                "live_carrier_verified": False,
            }

        tw_code = body.get("code")
        code_int = int(tw_code) if isinstance(tw_code, int) or (isinstance(tw_code, str) and tw_code.isdigit()) else 0
        err_kind, err_hint = _TWILIO_ERROR_CLASSIFICATION.get(
            code_int,
            ("provider_error", _scrub_phone_numbers(str(body.get("message") or f"twilio_http_{resp.status_code}"))),
        )
        return {
            "ok": False,
            "provider": self.provider_name,
            "status": err_kind,
            "twilio_code": code_int or None,
            "error": err_kind,
            "error_detail": _scrub_phone_numbers(err_hint),
            "live_carrier_verified": False,
        }

    def cancel_call(self, call_sid: str) -> dict[str, Any]:
        ok_cfg, reason = self.is_configured()
        if not ok_cfg:
            return {"ok": False, "provider": self.provider_name, "error": reason}
        sid, tok, _ = self._creds()
        url = f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Calls/{call_sid}.json"
        post_fn = self._http.post if self._http is not None else httpx.post
        try:
            resp = post_fn(url, data={"Status": "canceled"}, auth=(sid, tok), timeout=10.0)
            body = resp.json() if resp.content else {}
            ok_flag = 200 <= resp.status_code < 300
            return {
                "ok": ok_flag,
                "provider": self.provider_name,
                "call_sid": call_sid,
                "status": str(body.get("status") or ("canceled" if ok_flag else "cancel_failed")),
            }
        except Exception as exc:
            return {"ok": False, "provider": self.provider_name, "call_sid": call_sid, "error": f"cancel_err:{type(exc).__name__}"}


class DryRunRingProvider(TelephonyRingProvider):
    """Non-network deterministic provider for mocked contract tests and local dry-runs."""

    provider_name = "dry_run"
    is_live_provider = False

    def __init__(self, *, fail_with: str | None = None) -> None:
        self.fail_with = fail_with
        self.initiated: list[dict[str, Any]] = []
        self.canceled: list[str] = []

    def is_configured(self) -> tuple[bool, str | None]:
        return True, None

    def initiate_ring(
        self,
        *,
        to_e164: str,
        ring_duration_sec: int,
        status_callback_url: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        ring_sec = max(6, min(30, int(ring_duration_sec)))
        if self.fail_with:
            return {
                "ok": False,
                "provider": self.provider_name,
                "status": self.fail_with,
                "error": self.fail_with,
                "live_carrier_verified": False,
            }
        call_sid = f"CA_DRY_{uuid.uuid4().hex[:16]}"
        self.initiated.append(
            {
                "call_sid": call_sid,
                "to_masked": _mask_phone(to_e164),
                "ring_duration_sec": ring_sec,
                "status_callback_url": status_callback_url,
                "metadata": metadata or {},
            }
        )
        return {
            "ok": True,
            "provider": self.provider_name,
            "call_sid": call_sid,
            "status": "queued",
            "ring_duration_sec": ring_sec,
            "audio_or_tts": False,
            "recorded": False,
            "live_carrier_verified": False,
        }

    def cancel_call(self, call_sid: str) -> dict[str, Any]:
        self.canceled.append(call_sid)
        return {"ok": True, "provider": self.provider_name, "call_sid": call_sid, "status": "canceled"}


def _in_quiet_hours(qh: dict[str, Any], *, now_ms: int) -> bool:
    if not isinstance(qh, dict) or not qh.get("enabled", False):
        return False
    tz_name = str(qh.get("timezone") or "Asia/Jakarta")
    try:
        tz = ZoneInfo(tz_name)
    except ZoneInfoNotFoundError:
        tz = ZoneInfo("Asia/Jakarta")
    local = datetime.fromtimestamp(now_ms / 1000, tz=timezone.utc).astimezone(tz)
    cur_min = local.hour * 60 + local.minute
    try:
        sh, sm = (int(x) for x in str(qh.get("start") or "23:00").split(":"))
        eh, em = (int(x) for x in str(qh.get("end") or "06:00").split(":"))
    except Exception:
        return False
    start_m = sh * 60 + sm
    end_m = eh * 60 + em
    if start_m <= end_m:
        return start_m <= cur_min < end_m
    return cur_min >= start_m or cur_min < end_m


class TelephonyRingService:
    """Orchestrates verified encrypted destination numbers, safeguards, calls, and Twilio webhooks."""

    def __init__(
        self,
        reminder_service: ReminderService,
        *,
        workspace_dir: Path | str | None = None,
        provider: TelephonyRingProvider | None = None,
        encryption_seed: str | None = None,
        auto_schedule_cancel_timer: bool = True,
    ) -> None:
        self.reminders = reminder_service
        self.workspace_dir = Path(workspace_dir) if workspace_dir is not None else None
        self.provider: TelephonyRingProvider = provider or TwilioRingProvider()
        self._explicit_seed = encryption_seed
        self._auto_schedule_cancel_timer = auto_schedule_cancel_timer
        self._raw_key: bytes | None = None
        self._lock = threading.RLock()
        self._in_flight_until: float = 0.0
        self._in_flight_call_sid: str | None = None
        self._active_timers: dict[str, threading.Timer] = {}
        self._test_ring_timestamps: list[float] = []
        self._schema_ready = False
        if hasattr(self.reminders, "register_resolve_hook"):
            self.reminders.register_resolve_hook(self.cancel_active_call_for_reminder)

    def ensure_schema(self) -> None:
        if self._schema_ready:
            return
        self.reminders.ensure_schema()
        with self.reminders._lock:
            conn = self.reminders._connect()
            try:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS pos_reminder_phone_verifications (
                        id TEXT PRIMARY KEY,
                        phone_encrypted TEXT NOT NULL,
                        phone_masked TEXT NOT NULL,
                        code_hash TEXT NOT NULL,
                        code_salt TEXT NOT NULL,
                        consent_confirmed INTEGER NOT NULL DEFAULT 1,
                        attempts INTEGER NOT NULL DEFAULT 0,
                        status TEXT NOT NULL DEFAULT 'pending',
                        created_at_ms INTEGER NOT NULL,
                        expires_at_ms INTEGER NOT NULL,
                        verified_at_ms INTEGER
                    );
                    CREATE TABLE IF NOT EXISTS pos_telephony_in_flight (
                        slot TEXT PRIMARY KEY,
                        call_sid TEXT,
                        reminder_id TEXT,
                        acquired_at_ms INTEGER NOT NULL,
                        expires_at_ms INTEGER NOT NULL
                    );
                    """
                )
                conn.commit()
            finally:
                conn.close()
        self._schema_ready = True

    def _get_enc_key(self) -> bytes:
        if self._raw_key is not None:
            return self._raw_key
        # Never derive encryption key from rotatable bearer token (FRIDAY_API_TOKEN)
        seed_str = (
            self._explicit_seed
            or os.getenv("AOI_TELEPHONY_ENC_KEY", "").strip()
            or os.getenv("AOI_VAULT_MASTER_KEY", "").strip()
        )
        if not seed_str:
            if self.workspace_dir is not None:
                key_path = self.workspace_dir / "config" / ".telephony_ring.key"
                key_path.parent.mkdir(parents=True, exist_ok=True)
                if key_path.exists():
                    seed_str = key_path.read_text(encoding="utf-8").strip()
                else:
                    seed_str = secrets.token_hex(32)
                    try:
                        fd = os.open(str(key_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                        try:
                            os.write(fd, seed_str.encode("utf-8"))
                        finally:
                            os.close(fd)
                    except FileExistsError:
                        seed_str = key_path.read_text(encoding="utf-8").strip()
                    _chmod_600(key_path)
            else:
                seed_str = secrets.token_hex(32)
        self._raw_key = _derive_raw_key(seed_str.encode("utf-8"), salt=_TELEPHONY_SALT)
        return self._raw_key

    def _encrypt_phone(self, e164: str) -> str:
        ct, _backend = _encrypt_with_key(self._get_enc_key(), e164.encode("utf-8"))
        return ct

    def _decrypt_phone(self, stored: str) -> str:
        return _decrypt_with_key(self._get_enc_key(), stored).decode("utf-8")

    def _is_env_enabled(self) -> bool:
        if not self.provider.is_live_provider:
            return True
        return os.getenv("AOI_TELEPHONY_ENABLED", "0").strip().lower() in ("1", "true", "yes", "on")

    def _status_callback_url(self) -> str | None:
        base = os.getenv("AOI_PUBLIC_BASE_URL", "").strip().rstrip("/")
        if not base:
            return None
        return f"{base}/api/reminders/telephony/twilio/webhook"

    def _get_call_usage_counts(self, *, now_ms: int) -> dict[str, int]:
        self.ensure_schema()
        day_ago = now_ms - 86_400_000
        month_ago = now_ms - 30 * 86_400_000
        with self.reminders._lock:
            conn = self.reminders._connect()
            try:
                daily = conn.execute(
                    """
                    SELECT COUNT(*) FROM pos_reminder_attempts
                    WHERE channel = 'phone_call'
                      AND attempted_at_ms >= ?
                      AND result NOT IN ('blocked_policy', 'suppressed_quiet_hours')
                    """,
                    (day_ago,),
                ).fetchone()[0]
                monthly = conn.execute(
                    """
                    SELECT COUNT(*) FROM pos_reminder_attempts
                    WHERE channel = 'phone_call'
                      AND attempted_at_ms >= ?
                      AND result NOT IN ('blocked_policy', 'suppressed_quiet_hours')
                    """,
                    (month_ago,),
                ).fetchone()[0]
            finally:
                conn.close()
        return {"daily_used": int(daily or 0), "monthly_used": int(monthly or 0)}

    def get_phone_status(self, *, now_ms: int | None = None) -> dict[str, Any]:
        self.ensure_schema()
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        settings = self.reminders.get_settings()
        provider_ok, provider_reason = self.provider.is_configured()
        env_enabled = self._is_env_enabled()
        usage = self._get_call_usage_counts(now_ms=ts)
        diag = self.reminders.get_diagnostics(now_ms=ts)
        decrypt_healthy = True
        if settings.get("phone_verified"):
            e164_probe, _ = self._load_verified_e164()
            if not e164_probe:
                decrypt_healthy = False
                if not provider_reason:
                    provider_reason = "verified_phone_decrypt_failed"
        return {
            "ok": True,
            "phone_call_enabled": bool(settings.get("phone_call_enabled")),
            "phone_verified": bool(settings.get("phone_verified")),
            "decrypt_healthy": decrypt_healthy,
            "verified_phone_masked": settings.get("verified_phone_masked"),
            "phone_verified_at_ms": settings.get("phone_verified_at_ms"),
            "provider": self.provider.provider_name,
            "provider_configured": provider_ok,
            "provider_issue": provider_reason,
            "env_kill_switch_enabled": env_enabled,
            "ready_to_dial": bool(
                settings.get("phone_call_enabled")
                and settings.get("phone_verified")
                and decrypt_healthy
                and provider_ok
                and env_enabled
            ),
            "ring_duration_sec": int(settings.get("ring_duration_sec") or 15),
            "max_call_attempts": int(settings.get("max_call_attempts") or 2),
            "retry_interval_sec": int(settings.get("retry_interval_sec") or 180),
            "daily_call_cap": int(settings.get("daily_call_cap") or 3),
            "monthly_call_cap": int(settings.get("monthly_call_cap") or 30),
            "daily_used": usage["daily_used"],
            "monthly_used": usage["monthly_used"],
            "call_quiet_hours_policy": settings.get("call_quiet_hours_policy"),
            "allowed_call_priorities": settings.get("allowed_call_priorities"),
            "answer_counts_as_ack": bool(settings.get("answer_counts_as_ack", True)),
            "last_call": diag.get("last_phone_call"),
            "webhook_url_configured": bool(self._status_callback_url()),
            "carrier_limitation_note": CARRIER_LIMITATION_NOTE,
        }

    # ── Verification & Consent Flow ───────────────────────────────────────────

    def start_phone_verification(
        self,
        phone_number: str,
        *,
        consent_confirmed: bool = False,
        deliver_code_fn: Callable[[str], dict[str, Any]] | None = None,
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        """Encrypt candidate number, generate 6-digit OTP, and deliver verification challenge."""
        self.ensure_schema()
        if not consent_confirmed:
            raise ValueError("Explicit opt-in consent (`consent_confirmed=true`) is required before verifying a phone number.")
        e164 = normalize_e164_phone(phone_number)
        masked = _mask_phone(e164) or "***"
        enc = self._encrypt_phone(e164)
        code = f"{secrets.randbelow(1_000_000):06d}"
        salt = secrets.token_hex(12)
        code_hash = hashlib.sha256(f"{salt}:{code}".encode("utf-8")).hexdigest()
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        exp_ms = ts + 10 * 60_000
        vid = f"pver-{uuid.uuid4().hex[:12]}"

        with self.reminders._lock:
            conn = self.reminders._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                recent_starts = conn.execute(
                    "SELECT COUNT(*) FROM pos_reminder_phone_verifications WHERE created_at_ms >= ?",
                    (ts - 3_600_000,),
                ).fetchone()[0]
                if int(recent_starts or 0) >= 5:
                    conn.rollback()
                    raise ValueError("Too many phone verification requests in the last hour. Try again later.")
                conn.execute(
                    "UPDATE pos_reminder_phone_verifications SET status = 'superseded' WHERE status = 'pending'"
                )
                conn.execute(
                    """
                    INSERT INTO pos_reminder_phone_verifications
                    (id, phone_encrypted, phone_masked, code_hash, code_salt, consent_confirmed,
                     attempts, status, created_at_ms, expires_at_ms, verified_at_ms)
                    VALUES (?, ?, ?, ?, ?, 1, 0, 'pending', ?, ?, NULL)
                    """,
                    (vid, enc, masked, code_hash, salt, ts, exp_ms),
                )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

        delivery = {"delivered": False, "channel": "manual"}
        if deliver_code_fn is not None:
            try:
                dres = deliver_code_fn(
                    f"🔐 <b>AOI Phone Verification</b>\n"
                    f"Code for <code>{masked}</code>: <b>{code}</b>\n"
                    f"<i>Expires in 10 minutes. Enter this code in AOI Reminder Settings to confirm wake-up ring opt-in.</i>"
                )
                delivery = {"delivered": bool(dres.get("ok") or dres.get("delivered")), "channel": "telegram"}
            except Exception as exc:
                delivery = {"delivered": False, "channel": "telegram", "error": type(exc).__name__}

        res: dict[str, Any] = {
            "ok": True,
            "verification_id": vid,
            "phone_masked": masked,
            "expires_at_ms": exp_ms,
            "delivery": delivery,
            "carrier_limitation_note": CARRIER_LIMITATION_NOTE,
        }
        # Only expose local fallback code in non-live/local dev when Telegram delivery is unavailable
        live_mode = os.getenv("FRIDAY_LIVE_MODE", "0").strip().lower() in ("1", "true", "yes")
        if not delivery["delivered"] and not live_mode:
            res["verification_code_local"] = code
        return res

    def confirm_phone_verification(
        self,
        verification_id: str,
        code: str,
        *,
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        """Validate 6-digit OTP and mark the encrypted destination number as verified."""
        self.ensure_schema()
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        clean_code = re.sub(r"\s+", "", str(code or ""))
        with self.reminders._lock:
            conn = self.reminders._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute(
                    """
                    SELECT phone_encrypted, phone_masked, code_hash, code_salt, attempts, status, expires_at_ms
                    FROM pos_reminder_phone_verifications WHERE id = ?
                    """,
                    (verification_id,),
                ).fetchone()
                if not row:
                    conn.rollback()
                    raise ValueError("Verification challenge not found.")
                enc_phone, masked, stored_hash, salt, attempts, status, exp_ms = row
                if status != "pending":
                    conn.rollback()
                    raise ValueError(f"Verification challenge is already '{status}'.")
                if ts > int(exp_ms):
                    conn.execute(
                        "UPDATE pos_reminder_phone_verifications SET status = 'expired' WHERE id = ?",
                        (verification_id,),
                    )
                    conn.commit()
                    raise ValueError("Verification code expired. Start a new verification.")
                if int(attempts) >= 5:
                    conn.execute(
                        "UPDATE pos_reminder_phone_verifications SET status = 'locked' WHERE id = ?",
                        (verification_id,),
                    )
                    conn.commit()
                    raise ValueError("Too many failed verification attempts. Start a new verification.")

                cand_hash = hashlib.sha256(f"{salt}:{clean_code}".encode("utf-8")).hexdigest()
                if not hmac.compare_digest(cand_hash, stored_hash):
                    conn.execute(
                        "UPDATE pos_reminder_phone_verifications SET attempts = attempts + 1 WHERE id = ?",
                        (verification_id,),
                    )
                    conn.commit()
                    raise ValueError("Invalid verification code.")

                conn.execute(
                    "UPDATE pos_reminder_phone_verifications SET status = 'verified', verified_at_ms = ? WHERE id = ?",
                    (ts, verification_id),
                )
                # Upsert canonical 'owner' settings row atomically only after OTP passes
                cur_settings = conn.execute(
                    "SELECT 1 FROM pos_reminder_settings WHERE owner_key = 'owner'"
                ).fetchone()
                if cur_settings:
                    conn.execute(
                        """
                        UPDATE pos_reminder_settings
                        SET verified_phone_e164_enc = ?, verified_phone_masked = ?,
                            phone_verified_at_ms = ?, updated_at_ms = ?
                        WHERE owner_key = 'owner'
                        """,
                        (enc_phone, masked, ts, ts),
                    )
                else:
                    conn.execute(
                        """
                        INSERT INTO pos_reminder_settings
                        (owner_key, timezone, quiet_hours_json, default_channels_json, default_escalation_json,
                         default_snooze_minutes, retry_max_attempts, phone_call_enabled, phone_provider,
                         verified_phone_e164_enc, verified_phone_masked, phone_verified_at_ms,
                         phone_verification_code_hash, ring_duration_sec, max_call_attempts,
                         retry_interval_sec, daily_call_cap, monthly_call_cap, call_quiet_hours_policy,
                         allowed_call_priorities_json, answer_counts_as_ack, updated_at_ms)
                        VALUES ('owner', 'Asia/Jakarta',
                                '{"enabled":true,"start":"23:00","end":"06:00","timezone":"Asia/Jakarta"}',
                                '["telegram","desktop","web"]', '[]', 15, 4, 0, 'twilio',
                                ?, ?, ?, NULL, 15, 2, 180, 3, 30, 'block_unless_wakeup',
                                '["urgent","critical"]', 1, ?)
                        """,
                        (enc_phone, masked, ts, ts),
                    )
                conn.commit()
            except Exception:
                try:
                    conn.rollback()
                except Exception:
                    pass
                raise
            finally:
                conn.close()

        return {
            "ok": True,
            "phone_verified": True,
            "verified_phone_masked": masked,
            "phone_verified_at_ms": ts,
            "phone_call_enabled": bool(self.reminders.get_settings().get("phone_call_enabled")),
            "next_step": "Enable 'Phone Wake-Up Ring' in Reminder Settings when you want wake-up escalations to ring your phone.",
        }

    def revoke_verified_phone(self, *, now_ms: int | None = None) -> dict[str, Any]:
        """Purge encrypted destination number, verification challenges, and disable outbound calls immediately."""
        self.ensure_schema()
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        with self.reminders._lock:
            conn = self.reminders._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute(
                    """
                    UPDATE pos_reminder_settings
                    SET phone_call_enabled = 0, verified_phone_e164_enc = NULL,
                        verified_phone_masked = NULL,
                        phone_verified_at_ms = NULL, updated_at_ms = ?
                    WHERE owner_key = 'owner'
                    """,
                    (ts,),
                )
                conn.execute("DELETE FROM pos_reminder_phone_verifications")
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()
        return {"ok": True, "phone_verified": False, "phone_call_enabled": False}

    def _load_verified_e164(self) -> tuple[str | None, str | None]:
        with self.reminders._lock:
            conn = self.reminders._connect()
            try:
                row = conn.execute(
                    "SELECT verified_phone_e164_enc, verified_phone_masked, phone_verified_at_ms FROM pos_reminder_settings WHERE owner_key = 'owner'"
                ).fetchone()
            finally:
                conn.close()
        if not row or not row[2] or not row[0]:
            return None, None
        try:
            return self._decrypt_phone(str(row[0])), str(row[1] or "")
        except Exception:
            return None, None

    # ── Pre-Dial Policy & Outbound Execution ──────────────────────────────────

    def _record_call_attempt(
        self,
        *,
        reminder_id: str,
        job_id: str | None,
        step_idx: int,
        provider_ref: str | None,
        provider_status: str,
        result: str,
        failure_reason: str | None,
        cost_estimate_usd: float | None = None,
        metadata: dict[str, Any] | None = None,
        now_ms: int,
    ) -> str:
        att_id = f"att-{uuid.uuid4().hex[:10]}"
        with self.reminders._lock:
            conn = self.reminders._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO pos_reminder_attempts
                    (id, reminder_id, job_id, escalation_step_idx, channel, scheduled_at_ms,
                     attempted_at_ms, completed_at_ms, provider, provider_ref, provider_status,
                     result, failure_reason, retry_count, cost_estimate_usd, acked_at_ms, metadata_json)
                    VALUES (?, ?, ?, ?, 'phone_call', ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, NULL, ?)
                    """,
                    (
                        att_id,
                        reminder_id,
                        job_id,
                        step_idx,
                        now_ms,
                        now_ms,
                        now_ms,
                        self.provider.provider_name,
                        provider_ref,
                        provider_status,
                        result,
                        failure_reason,
                        cost_estimate_usd,
                        json.dumps(metadata or {}, ensure_ascii=False, default=str),
                    ),
                )
                conn.commit()
            finally:
                conn.close()
        return att_id

    def _check_eligibility_conn(
        self,
        conn: Any,
        reminder: dict[str, Any] | None,
        *,
        settings: dict[str, Any],
        is_test_ring: bool,
        ts: int,
    ) -> tuple[bool, str | None, str | None, str | None]:
        """Run all pre-dial checks on an open SQLite connection (safe inside BEGIN IMMEDIATE)."""
        if not self._is_env_enabled():
            return False, "telephony_kill_switch_off", None, None
        if not settings.get("phone_verified"):
            return False, "phone_number_unverified", None, None
        if not is_test_ring and not settings.get("phone_call_enabled"):
            return False, "phone_call_globally_disabled", None, None

        row_phone = conn.execute(
            "SELECT verified_phone_e164_enc, verified_phone_masked, phone_verified_at_ms FROM pos_reminder_settings WHERE owner_key = 'owner'"
        ).fetchone()
        if not row_phone or not row_phone[2] or not row_phone[0]:
            return False, "phone_number_unverified", None, None
        try:
            e164 = self._decrypt_phone(str(row_phone[0]))
            masked = str(row_phone[1] or "")
        except Exception:
            return False, "verified_phone_decrypt_failed", None, None

        provider_ok, provider_err = self.provider.is_configured()
        if not provider_ok:
            return False, provider_err or "provider_unconfigured", None, None

        if not is_test_ring and reminder is None:
            return False, "missing_reminder_context", None, None

        # Persisted test-ring cooldown & hourly cap (survives restarts & multi-worker)
        if is_test_ring:
            test_rows = conn.execute(
                """
                SELECT attempted_at_ms FROM pos_reminder_attempts
                WHERE reminder_id = '__test_ring__' AND channel = 'phone_call'
                  AND attempted_at_ms >= ?
                  AND result NOT IN ('blocked_policy', 'suppressed_quiet_hours')
                ORDER BY attempted_at_ms DESC
                """,
                (ts - 3_600_000,),
            ).fetchall()
            if test_rows and (ts - int(test_rows[0][0])) < 60_000:
                return False, "test_ring_cooldown_60s", None, None
            if len(test_rows) >= 3:
                return False, "test_ring_hourly_limit_reached", None, None

        # Global daily & monthly caps (counts active 'dialing' rows too!)
        daily_used = int(
            conn.execute(
                """
                SELECT COUNT(*) FROM pos_reminder_attempts
                WHERE channel = 'phone_call' AND attempted_at_ms >= ?
                  AND result NOT IN ('blocked_policy', 'suppressed_quiet_hours')
                """,
                (ts - 86_400_000,),
            ).fetchone()[0]
            or 0
        )
        monthly_used = int(
            conn.execute(
                """
                SELECT COUNT(*) FROM pos_reminder_attempts
                WHERE channel = 'phone_call' AND attempted_at_ms >= ?
                  AND result NOT IN ('blocked_policy', 'suppressed_quiet_hours')
                """,
                (ts - 30 * 86_400_000,),
            ).fetchone()[0]
            or 0
        )
        if daily_used >= int(settings.get("daily_call_cap") or 3):
            return False, "daily_call_cap_reached", None, None
        if monthly_used >= int(settings.get("monthly_call_cap") or 30):
            return False, "monthly_call_cap_reached", None, None

        if not is_test_ring and reminder is not None:
            rid = str(reminder.get("id") or "")
            live_state = str(reminder.get("lifecycle_state") or "scheduled")
            live_muted = bool(reminder.get("muted"))
            live_allow_call = bool(reminder.get("allow_phone_call"))
            prio = str(reminder.get("priority") or "normal").lower()
            cat = str(reminder.get("category") or "personal").lower()
            # Re-read live DB row to defeat stale reminder snapshots across concurrent ack/cancel
            if rid:
                live_row = conn.execute(
                    "SELECT lifecycle_state, muted, allow_phone_call, priority, category FROM pos_reminders WHERE id = ?",
                    (rid,),
                ).fetchone()
                if live_row:
                    live_state = str(live_row[0] or live_state)
                    live_muted = bool(live_row[1])
                    live_allow_call = bool(live_row[2])
                    prio = str(live_row[3] or prio).lower()
                    cat = str(live_row[4] or cat).lower()

            if live_muted or live_state in ("acknowledged", "completed", "cancelled", "expired"):
                return False, "reminder_already_resolved", None, None

            allowed_prios = {str(p).lower() for p in (settings.get("allowed_call_priorities") or ["urgent", "critical"])}
            if not live_allow_call:
                if prio not in allowed_prios:
                    return False, "reminder_priority_not_allowed_for_call", None, None
                return False, "per_reminder_phone_call_disabled", None, None

            qh = settings.get("quiet_hours") or {}
            if _in_quiet_hours(qh, now_ms=ts):
                q_pol = str(settings.get("call_quiet_hours_policy") or "block_unless_wakeup")
                if q_pol == "block_all":
                    return False, "blocked_by_quiet_hours", None, None
                if q_pol == "block_unless_wakeup" and cat != "wake_up" and prio != "critical":
                    return False, "blocked_by_quiet_hours", None, None
                if q_pol == "allow_urgent" and cat != "wake_up" and prio not in ("urgent", "critical"):
                    return False, "blocked_by_quiet_hours", None, None

            if rid:
                rows = conn.execute(
                    """
                    SELECT attempted_at_ms FROM pos_reminder_attempts
                    WHERE reminder_id = ? AND channel = 'phone_call'
                      AND result NOT IN ('blocked_policy', 'suppressed_quiet_hours')
                    ORDER BY attempted_at_ms DESC
                    """,
                    (rid,),
                ).fetchall()
                max_att = max(1, min(3, int(settings.get("max_call_attempts") or 2)))
                retry_sec = max(120, int(settings.get("retry_interval_sec") or 180))
                if len(rows) >= max_att:
                    return False, "max_call_attempts_reached", None, None
                if rows and (ts - int(rows[0][0])) < retry_sec * 1000:
                    return False, "retry_interval_not_elapsed", None, None

        # Persisted cross-worker in-flight lease check
        lease_row = conn.execute(
            "SELECT call_sid, expires_at_ms FROM pos_telephony_in_flight WHERE slot = 'global'"
        ).fetchone()
        if lease_row and int(lease_row[1] or 0) > ts:
            return False, "call_already_in_flight", None, None
        with self._lock:
            if time.monotonic() < self._in_flight_until:
                return False, "call_already_in_flight", None, None

        return True, None, e164, masked

    def check_call_eligibility(
        self,
        reminder: dict[str, Any] | None = None,
        *,
        is_test_ring: bool = False,
        now_ms: int | None = None,
    ) -> tuple[bool, str | None]:
        """Verify every opt-in, quiet-hour, cap, retry-interval, and concurrency safeguard."""
        self.ensure_schema()
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        settings = self.reminders.get_settings()
        with self.reminders._lock:
            conn = self.reminders._connect()
            try:
                ok, reason, _, _ = self._check_eligibility_conn(
                    conn,
                    reminder,
                    settings=settings,
                    is_test_ring=is_test_ring,
                    ts=ts,
                )
                return ok, reason
            finally:
                conn.close()

    def trigger_wake_ring(
        self,
        *,
        reminder: dict[str, Any] | None = None,
        ring_duration_sec: int | None = None,
        job_id: str | None = None,
        step_idx: int = 0,
        is_test_ring: bool = False,
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        """Atomically verify safeguards, reserve call slot/attempt, and initiate a short-ring wake-up call."""
        self.ensure_schema()
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        rid = str(reminder["id"]) if reminder and reminder.get("id") else "__test_ring__"
        settings = self.reminders.get_settings()
        eff_ring_sec = max(6, min(30, int(ring_duration_sec or settings.get("ring_duration_sec") or 15)))

        att_id = f"att-{uuid.uuid4().hex[:10]}"
        e164: str | None = None
        masked: str | None = None
        block_reason: str | None = None

        # Atomic check + slot lease + 'dialing' attempt reservation inside ONE BEGIN IMMEDIATE transaction
        with self.reminders._lock:
            conn = self.reminders._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                eligible, block_reason, e164, masked = self._check_eligibility_conn(
                    conn,
                    reminder,
                    settings=settings,
                    is_test_ring=is_test_ring,
                    ts=ts,
                )
                if not eligible or not e164:
                    res_kind = "suppressed_quiet_hours" if block_reason == "blocked_by_quiet_hours" else "blocked_policy"
                    conn.execute(
                        """
                        INSERT INTO pos_reminder_attempts
                        (id, reminder_id, job_id, escalation_step_idx, channel, scheduled_at_ms,
                         attempted_at_ms, completed_at_ms, provider, provider_ref, provider_status,
                         result, failure_reason, retry_count, cost_estimate_usd, acked_at_ms, metadata_json)
                        VALUES (?, ?, ?, ?, 'phone_call', ?, ?, ?, ?, NULL, 'blocked', ?, ?, 0, NULL, NULL, ?)
                        """,
                        (
                            att_id,
                            rid,
                            job_id,
                            step_idx,
                            ts,
                            ts,
                            ts,
                            self.provider.provider_name,
                            res_kind,
                            block_reason or "policy_blocked",
                            json.dumps({"is_test_ring": is_test_ring}, ensure_ascii=False),
                        ),
                    )
                    conn.commit()
                    no_fallback_reasons = {"reminder_already_resolved", "blocked_by_quiet_hours"}
                    return {
                        "ok": False,
                        "accepted": False,
                        "delivered": False,
                        "retryable": False,
                        "attempt_id": att_id,
                        "provider": self.provider.provider_name,
                        "status": res_kind,
                        "error": block_reason or "policy_blocked",
                        "fallback_required": (block_reason not in no_fallback_reasons),
                        "live_carrier_verified": False,
                        "carrier_limitation_note": CARRIER_LIMITATION_NOTE,
                    }

                lease_exp_ms = ts + (eff_ring_sec + 15) * 1000
                conn.execute(
                    """
                    INSERT OR REPLACE INTO pos_telephony_in_flight
                    (slot, call_sid, reminder_id, acquired_at_ms, expires_at_ms)
                    VALUES ('global', NULL, ?, ?, ?)
                    """,
                    (rid, ts, lease_exp_ms),
                )
                conn.execute(
                    """
                    INSERT INTO pos_reminder_attempts
                    (id, reminder_id, job_id, escalation_step_idx, channel, scheduled_at_ms,
                     attempted_at_ms, completed_at_ms, provider, provider_ref, provider_status,
                     result, failure_reason, retry_count, cost_estimate_usd, acked_at_ms, metadata_json)
                    VALUES (?, ?, ?, ?, 'phone_call', ?, ?, NULL, ?, NULL, 'dialing',
                            'dialing', NULL, 0, NULL, NULL, ?)
                    """,
                    (
                        att_id,
                        rid,
                        job_id,
                        step_idx,
                        ts,
                        ts,
                        self.provider.provider_name,
                        json.dumps(
                            {
                                "to_masked": masked,
                                "ring_duration_sec": eff_ring_sec,
                                "is_test_ring": is_test_ring,
                                "audio_or_tts": False,
                                "recorded": False,
                            },
                            ensure_ascii=False,
                        ),
                    ),
                )
                conn.commit()
            except Exception:
                try:
                    conn.rollback()
                except Exception:
                    pass
                raise
            finally:
                conn.close()

        with self._lock:
            self._in_flight_until = time.monotonic() + eff_ring_sec + 15.0

        try:
            call_res = self.provider.initiate_ring(
                to_e164=e164,
                ring_duration_sec=eff_ring_sec,
                status_callback_url=self._status_callback_url(),
                metadata={"reminder_id": rid, "is_test_ring": is_test_ring},
            )
        except Exception as exc:
            call_res = {
                "ok": False,
                "provider": self.provider.provider_name,
                "status": "provider_unreachable",
                "error": f"provider_exc:{type(exc).__name__}",
                "live_carrier_verified": False,
            }

        if call_res.get("ok"):
            call_sid = str(call_res.get("call_sid") or "")
            prov_status = str(call_res.get("status") or "queued")
            with self._lock:
                self._in_flight_call_sid = call_sid
            with self.reminders._lock:
                conn = self.reminders._connect()
                try:
                    conn.execute(
                        "UPDATE pos_telephony_in_flight SET call_sid = ? WHERE slot = 'global' AND reminder_id = ?",
                        (call_sid, rid),
                    )
                    conn.execute(
                        """
                        UPDATE pos_reminder_attempts
                        SET provider_ref = ?, provider_status = ?, result = 'initiated',
                            cost_estimate_usd = 0.0, completed_at_ms = ?
                        WHERE id = ?
                        """,
                        (call_sid, prov_status, ts, att_id),
                    )
                    conn.commit()
                finally:
                    conn.close()
            return {
                "ok": True,
                "accepted": True,
                "delivered": False,
                "attempt_id": att_id,
                "provider": self.provider.provider_name,
                "call_sid": call_sid,
                "status": prov_status,
                "to_masked": masked,
                "ring_duration_sec": eff_ring_sec,
                "audio_or_tts": False,
                "recorded": False,
                "live_carrier_verified": False,
                "carrier_limitation_note": CARRIER_LIMITATION_NOTE,
            }

        with self._lock:
            self._in_flight_until = 0.0
            self._in_flight_call_sid = None

        err_code = str(call_res.get("error") or call_res.get("status") or "provider_error")
        err_detail = _scrub_phone_numbers(str(call_res.get("error_detail") or "")) or None
        with self.reminders._lock:
            conn = self.reminders._connect()
            try:
                conn.execute("DELETE FROM pos_telephony_in_flight WHERE slot = 'global'")
                conn.execute(
                    """
                    UPDATE pos_reminder_attempts
                    SET provider_status = ?, result = 'failed', failure_reason = ?,
                        completed_at_ms = ?, metadata_json = ?
                    WHERE id = ?
                    """,
                    (
                        str(call_res.get("status") or "failed"),
                        err_code,
                        ts,
                        json.dumps({"error_detail": err_detail, "twilio_code": call_res.get("twilio_code")}, ensure_ascii=False),
                        att_id,
                    ),
                )
                conn.commit()
            finally:
                conn.close()
        return {
            "ok": False,
            "accepted": False,
            "delivered": False,
            "attempt_id": att_id,
            "provider": self.provider.provider_name,
            "status": str(call_res.get("status") or "failed"),
            "error": err_code,
            "error_detail": err_detail,
            "fallback_required": True,
            "live_carrier_verified": False,
            "carrier_limitation_note": CARRIER_LIMITATION_NOTE,
        }

    # ── Webhook Handler (Ringing -> Timed Cancel, Answered -> Ack, Failed -> Fallback) ──

    def _cancel_ring_timer(self, call_sid: str) -> None:
        with self._lock:
            t = self._active_timers.pop(call_sid, None)
            if t is not None:
                t.cancel()

    def _clear_in_flight(self, call_sid: str | None = None) -> None:
        with self._lock:
            if call_sid is None or self._in_flight_call_sid == call_sid:
                self._in_flight_call_sid = None
                self._in_flight_until = 0.0
        with self.reminders._lock:
            conn = self.reminders._connect()
            try:
                if call_sid:
                    conn.execute(
                        "DELETE FROM pos_telephony_in_flight WHERE slot = 'global' AND (call_sid = ? OR call_sid IS NULL)",
                        (call_sid,),
                    )
                else:
                    conn.execute("DELETE FROM pos_telephony_in_flight WHERE slot = 'global'")
                conn.commit()
            finally:
                conn.close()

    def cancel_active_call_for_reminder(self, reminder_id: str) -> None:
        """Immediately cancel any active in-flight phone ring belonging to a resolved reminder."""
        self.ensure_schema()
        call_sid: str | None = None
        with self.reminders._lock:
            conn = self.reminders._connect()
            try:
                row = conn.execute(
                    "SELECT call_sid FROM pos_telephony_in_flight WHERE slot = 'global' AND reminder_id = ?",
                    (reminder_id,),
                ).fetchone()
                if row and row[0]:
                    call_sid = str(row[0])
            finally:
                conn.close()
        if call_sid:
            self._cancel_ring_timer(call_sid)
            try:
                self.provider.cancel_call(call_sid)
            except Exception:
                pass
            self._clear_in_flight(call_sid)

    def handle_twilio_status_callback(
        self,
        params: dict[str, Any],
        *,
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        """Process verified Twilio StatusCallback lifecycle updates with monotonic replay protection."""
        self.ensure_schema()
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        call_sid = str(params.get("CallSid") or "").strip()
        call_status = str(params.get("CallStatus") or "").strip().lower()
        call_duration_raw = params.get("CallDuration")
        call_duration = int(call_duration_raw) if str(call_duration_raw or "").isdigit() else 0
        seq_raw = params.get("SequenceNumber")
        seq_num = int(seq_raw) if str(seq_raw or "").isdigit() else None

        if not call_sid:
            return {"ok": False, "error": "missing_call_sid"}

        with self.reminders._lock:
            conn = self.reminders._connect()
            try:
                row = conn.execute(
                    """
                    SELECT id, reminder_id, provider_status, result, metadata_json FROM pos_reminder_attempts
                    WHERE provider_ref = ? ORDER BY attempted_at_ms DESC LIMIT 1
                    """,
                    (call_sid,),
                ).fetchone()
            finally:
                conn.close()

        if not row:
            return {"ok": True, "ignored": True, "reason": "unknown_call_sid", "call_sid": call_sid}

        att_id, rid, prev_prov_status, prev_result, meta_json = row
        try:
            meta = json.loads(meta_json) if meta_json else {}
        except Exception:
            meta = {}

        # Monotonic SequenceNumber & terminal-state replay guard
        prev_seq = meta.get("last_sequence_number")
        if seq_num is not None and isinstance(prev_seq, int) and seq_num <= prev_seq:
            return {"ok": True, "ignored": True, "reason": "stale_sequence_number", "call_sid": call_sid}

        terminal_twilio_statuses = {"completed", "no-answer", "canceled", "busy", "failed"}
        if str(prev_prov_status or "").lower() in terminal_twilio_statuses and call_status not in terminal_twilio_statuses:
            return {"ok": True, "ignored": True, "reason": "already_terminal", "call_sid": call_sid}

        ring_sec = max(6, min(30, int(meta.get("ring_duration_sec") or 15)))
        settings = self.reminders.get_settings()

        result_state = prev_result or "initiated"
        failure_reason: str | None = None
        cost_est: float | None = None
        fallback_required = False
        acked_via_answer = False
        scheduled_cancel_sec: int | None = None

        def _maybe_ack_on_answer() -> bool:
            if rid == "__test_ring__" or not bool(settings.get("answer_counts_as_ack", True)):
                return False
            live_rem = self.reminders.get_reminder(rid)
            if not live_rem:
                return False
            if live_rem.get("lifecycle_state") in ("snoozed", "acknowledged", "completed", "cancelled", "expired"):
                return False
            try:
                self.reminders.acknowledge_reminder(rid, via="phone_call", now_ms=ts)
                return True
            except KeyError:
                return False

        if call_status == "ringing":
            result_state = "ringing"
            meta["live_carrier_verified"] = True
            if self._auto_schedule_cancel_timer:
                self._cancel_ring_timer(call_sid)
                timer = threading.Timer(float(ring_sec), self.provider.cancel_call, args=(call_sid,))
                timer.daemon = True
                with self._lock:
                    self._active_timers[call_sid] = timer
                timer.start()
                scheduled_cancel_sec = ring_sec
        elif call_status in ("in-progress", "answered"):
            self._cancel_ring_timer(call_sid)
            self._clear_in_flight(call_sid)
            result_state = "answered_and_hung_up"
            meta["live_carrier_verified"] = True
            cost_est = 0.1066  # Honest estimate for 1-min answered ID mobile leg
            acked_via_answer = _maybe_ack_on_answer()
        elif call_status in ("no-answer", "canceled"):
            self._cancel_ring_timer(call_sid)
            self._clear_in_flight(call_sid)
            result_state = "ring_completed_unanswered"
            if call_status == "no-answer":
                meta["live_carrier_verified"] = True
            cost_est = 0.0
        elif call_status == "completed":
            self._cancel_ring_timer(call_sid)
            self._clear_in_flight(call_sid)
            meta["live_carrier_verified"] = True
            if call_duration > 0:
                result_state = "answered_and_hung_up"
                cost_est = 0.1066
                acked_via_answer = _maybe_ack_on_answer()
            else:
                result_state = "ring_completed_unanswered"
                cost_est = 0.0
        elif call_status in ("busy", "failed"):
            self._cancel_ring_timer(call_sid)
            self._clear_in_flight(call_sid)
            result_state = "carrier_rejected" if call_status == "busy" else "failed"
            if call_status == "busy":
                meta["live_carrier_verified"] = True
            failure_reason = f"twilio_call_{call_status}"
            fallback_required = True
            cost_est = 0.0
        else:
            result_state = call_status or "unknown"

        meta["last_twilio_status"] = call_status
        meta["call_duration_sec"] = call_duration
        if seq_num is not None:
            meta["last_sequence_number"] = seq_num

        emit_ev: dict[str, Any] | None = None
        with self.reminders._lock:
            conn = self.reminders._connect()
            try:
                conn.execute(
                    """
                    UPDATE pos_reminder_attempts
                    SET provider_status = ?, result = ?, failure_reason = COALESCE(?, failure_reason),
                        cost_estimate_usd = COALESCE(?, cost_estimate_usd),
                        completed_at_ms = ?, metadata_json = ?
                    WHERE id = ?
                    """,
                    (
                        call_status,
                        result_state,
                        failure_reason,
                        cost_est,
                        ts,
                        json.dumps(meta, ensure_ascii=False, default=str),
                        att_id,
                    ),
                )
                if call_status in ("busy", "failed") and rid != "__test_ring__":
                    rem_row = conn.execute(
                        "SELECT lifecycle_state, revision FROM pos_reminders WHERE id = ?",
                        (rid,),
                    ).fetchone()
                    if rem_row and str(rem_row[0]) not in ("acknowledged", "completed", "cancelled", "expired"):
                        new_rev = int(rem_row[1] or 1) + 1
                        conn.execute(
                            "UPDATE pos_reminders SET delivery_status = 'failed', revision = ?, updated_at_ms = ? WHERE id = ?",
                            (new_rev, ts, rid),
                        )
                        emit_ev = self.reminders._emit_event(
                            conn,
                            reminder_id=rid,
                            event_type="delivery_updated",
                            source_interface="phone_call",
                            actor="system",
                            revision=new_rev,
                            payload={"call_sid": call_sid, "provider_status": call_status, "result": result_state},
                            ts_ms=ts,
                        )
                conn.commit()
            finally:
                conn.close()
        if emit_ev is not None:
            self.reminders._notify_listeners(emit_ev)

        return {
            "ok": True,
            "call_sid": call_sid,
            "reminder_id": rid,
            "provider_status": call_status,
            "result": result_state,
            "live_carrier_verified": bool(meta.get("live_carrier_verified", False)),
            "acked_via_answer": acked_via_answer,
            "fallback_required": fallback_required,
            "scheduled_cancel_sec": scheduled_cancel_sec,
            "cost_estimate_usd": cost_est,
        }
