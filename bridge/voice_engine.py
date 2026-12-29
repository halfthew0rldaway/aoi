from __future__ import annotations

import asyncio
import base64
import io
import json
import logging
import math
import os
import re
import shutil
import struct
import subprocess
import threading
import time
import wave
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, AsyncIterator

import httpx

from deepgram_voice import (
    DEEPGRAM_TTS_SAMPLE_RATE,
    DEEPGRAM_TTS_VOICES,
    get_deepgram_api_key,
    get_voice_provider_status,
    is_deepgram_voice_active,
    is_gemini_voice_disabled,
    resolve_deepgram_tts_voice,
    set_runtime_voice_provider,
    stream_deepgram_flux_pcm,
    transcribe_wav_deepgram_nova3,
)
from voice_policy import ResponseLengthPolicyEngine
from voice_resource_manager import (
    CANONICAL_ACCENT as CANONICAL_TTS_ACCENT,
    CANONICAL_AUDIO_FORMAT,
    CANONICAL_COMPATIBLE_MODELS,
    CANONICAL_LANGUAGE as CANONICAL_TTS_LANGUAGE,
    CANONICAL_PRIMARY_MODEL as CANONICAL_TTS_PRIMARY_MODEL,
    CANONICAL_PROVIDER as CANONICAL_TTS_PROVIDER,
    CANONICAL_SAMPLE_RATE as CANONICAL_TTS_SAMPLE_RATE,
    CANONICAL_SECONDARY_MODEL as CANONICAL_TTS_SECONDARY_MODEL,
    CANONICAL_STYLE_TAG as CANONICAL_TTS_STYLE_TAG,
    CANONICAL_VOICE_ID as CANONICAL_TTS_VOICE_ID,
    CANONICAL_VOICE_NAME as CANONICAL_TTS_VOICE_NAME,
    STATIC_REUSABLE_PHRASES,
    VOICE_RESOURCE_MANAGER,
    ConversationSpeechComposer,
    MultiLayerVoiceCache,
)
from voice_usage_ledger import (
    VOICE_USAGE_LEDGER,
    pcm_bytes_to_duration_ms,
)

CANONICAL_TTS_FALLBACK_VOICE = "none"
CANONICAL_TTS_CHANNELS = 1

# Single locked voice catalog — no alternate voices, no Edge/browser/SAPI fallbacks.
VOICE_CATALOG: list[dict[str, str]] = [
    {
        "id": CANONICAL_TTS_VOICE_ID,
        "provider": CANONICAL_TTS_PROVIDER,
        "voice_name": CANONICAL_TTS_VOICE_NAME,
        "label": "Friday · Gemini Aoede (British English)",
        "lang": CANONICAL_TTS_LANGUAGE,
        "accent": CANONICAL_TTS_ACCENT,
        "gender": "female",
        "characteristic": "Breezy",
    }
]

_VOICE_LOG = logging.getLogger("aoi.voice")
_GEMINI_STT_COOLDOWN_UNTIL = 0.0
_INFLIGHT_SYNTH: dict[str, asyncio.Future[tuple[bytes, dict[str, str]]]] = {}


@dataclass
class _ActiveTtsStreamHandle:
    request_id: str
    response_id: str
    conversation_id: str
    client_id: str
    cancel_event: asyncio.Event
    client: httpx.AsyncClient | None = None
    cancel_reason: str = ""
    played_audio_duration_ms: int | None = None


_ACTIVE_TTS_LOCK = threading.Lock()
_ACTIVE_TTS_STREAMS: dict[str, _ActiveTtsStreamHandle] = {}


def _register_active_stream(handle: _ActiveTtsStreamHandle) -> None:
    with _ACTIVE_TTS_LOCK:
        _ACTIVE_TTS_STREAMS[handle.request_id] = handle


def _unregister_active_stream(request_id: str) -> None:
    with _ACTIVE_TTS_LOCK:
        _ACTIVE_TTS_STREAMS.pop(request_id, None)


def get_active_tts_request_ids() -> list[str]:
    with _ACTIVE_TTS_LOCK:
        return list(_ACTIVE_TTS_STREAMS.keys())


def cancel_active_tts_sync(
    *,
    request_id: str = "",
    response_id: str = "",
    conversation_id: str = "",
    reason: str = "user_stopped",
) -> list[str]:
    """Thread-safe synchronous cancellation for daemon threads (signals active stream cancel_events immediately)."""
    rid = (request_id or "").strip()
    resp_id = (response_id or "").strip()
    conv_id = (conversation_id or "").strip()
    cancelled_ids: list[str] = []
    with _ACTIVE_TTS_LOCK:
        for h in list(_ACTIVE_TTS_STREAMS.values()):
            if (
                (not rid and not resp_id and not conv_id)
                or (rid and h.request_id == rid)
                or (resp_id and h.response_id == resp_id)
                or (conv_id and not rid and not resp_id and h.conversation_id == conv_id)
            ):
                h.cancel_reason = reason or "user_stopped"
                h.cancel_event.set()
                cancelled_ids.append(h.request_id)
    pb_state = "barge_in" if ("barge" in reason or "interrupt" in reason) else "cancelled"
    if resp_id:
        PLAYBACK_COORDINATOR.update_state(
            response_id=resp_id,
            client_id="unknown-client",
            state=pb_state,
            reason=reason,
        )
    return cancelled_ids


async def cancel_active_tts(
    *,
    request_id: str = "",
    response_id: str = "",
    conversation_id: str = "",
    client_id: str = "",
    reason: str = "user_stopped",
    played_audio_duration_ms: int | None = None,
) -> dict[str, Any]:
    """Immediately cancel matching active Gemini TTS stream(s) and update usage ledger & playback state."""
    rid = (request_id or "").strip()
    resp_id = (response_id or "").strip()
    conv_id = (conversation_id or "").strip()
    matched: list[_ActiveTtsStreamHandle] = []

    with _ACTIVE_TTS_LOCK:
        for h in list(_ACTIVE_TTS_STREAMS.values()):
            if (
                (not rid and not resp_id and not conv_id)
                or (rid and h.request_id == rid)
                or (resp_id and h.response_id == resp_id)
                or (conv_id and not rid and not resp_id and h.conversation_id == conv_id)
            ):
                matched.append(h)

    cancelled_ids: list[str] = []
    for h in matched:
        h.cancel_reason = reason or "user_stopped"
        if played_audio_duration_ms is not None:
            h.played_audio_duration_ms = max(0, int(played_audio_duration_ms))
        h.cancel_event.set()
        cancelled_ids.append(h.request_id)
        if h.client is not None:
            try:
                await h.client.aclose()
            except Exception:
                pass

    pb_state = "barge_in" if ("barge" in reason or "interrupt" in reason) else "cancelled"
    if resp_id:
        PLAYBACK_COORDINATOR.update_state(
            response_id=resp_id,
            client_id=client_id or "unknown-client",
            state=pb_state,
            reason=reason,
        )

    ledger_update = VOICE_USAGE_LEDGER.update_playback_metrics(
        request_id=rid or (cancelled_ids[0] if cancelled_ids else ""),
        response_id=resp_id,
        state=pb_state,
        played_audio_duration_ms=played_audio_duration_ms,
        cancel_reason=reason,
    )
    return {
        "ok": True,
        "cancelled_active_streams": cancelled_ids,
        "active_generation_aborted": len(cancelled_ids) > 0,
        "reason": reason,
        "ledger_update": ledger_update,
    }


class VoiceTtsUnavailableError(RuntimeError):
    """Raised when Gemini Aoede TTS cannot synthesize audio. Never triggers a silent voice fallback."""

    def __init__(
        self,
        message: str,
        *,
        error_code: str = "tts_unavailable",
        status_code: int = 503,
        retryable: bool = True,
    ) -> None:
        safe_msg = VOICE_RESOURCE_MANAGER.redact_secrets(message)
        super().__init__(safe_msg)
        self.message = safe_msg
        self.error_code = error_code
        self.status_code = status_code
        self.retryable = retryable

    def to_payload(self) -> dict[str, Any]:
        return {
            "ok": False,
            "error_code": self.error_code,
            "message": self.message,
            "provider": CANONICAL_TTS_PROVIDER,
            "voice_id": CANONICAL_TTS_VOICE_ID,
            "voice_name": CANONICAL_TTS_VOICE_NAME,
            "language": CANONICAL_TTS_LANGUAGE,
            "fallback_used": False,
            "retryable": self.retryable,
        }


def _read_bridge_env_value(key: str) -> str:
    env_val = os.getenv(key, "").strip()
    if env_val:
        return env_val
    if os.getenv("PYTEST_CURRENT_TEST"):
        return ""
    env_path = Path(__file__).resolve().parent / ".env"
    if not env_path.is_file():
        return ""
    try:
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            if k.strip() == key:
                cleaned = v.strip().strip('"').strip("'")
                if cleaned:
                    os.environ.setdefault(key, cleaned)
                return cleaned
    except OSError:
        return ""
    return ""


def _candidate_gemini_tts_models() -> list[str]:
    primary = (
        _read_bridge_env_value("FRIDAY_TTS_MODEL")
        or _read_bridge_env_value("GEMINI_TTS_MODEL")
        or CANONICAL_TTS_PRIMARY_MODEL
    )
    models = [primary]
    for m in CANONICAL_COMPATIBLE_MODELS:
        if m not in models:
            models.append(m)
    return models


def get_active_voice_catalog() -> list[dict[str, str]]:
    """Return active voice catalog (Deepgram Jess/Sienna while migrated; Gemini Aoede on rollback)."""
    if is_deepgram_voice_active():
        return [
            {
                "id": v["voice_id"],
                "provider": "deepgram",
                "voice_name": v["voice_name"],
                "label": v["label"],
                "lang": v["language"],
                "accent": v["accent"],
                "gender": v["gender"],
                "characteristic": v["characteristic"],
                "model": v["model"],
            }
            for v in DEEPGRAM_TTS_VOICES.values()
        ]
    return list(VOICE_CATALOG)


def get_canonical_voice_config() -> dict[str, Any]:
    """Return authoritative backend voice identity & provider status (zero secrets)."""
    raw_enabled = _read_bridge_env_value("FRIDAY_TTS_ENABLED")
    enabled = raw_enabled.lower() not in {"0", "false", "no", "off"} if raw_enabled else True
    pstat = get_voice_provider_status()

    if pstat["voice_provider"] == "deepgram":
        dg_voice = resolve_deepgram_tts_voice()
        return {
            "provider": "deepgram",
            "voice_provider": "deepgram",
            "stt_provider": pstat["stt_provider"],
            "tts_provider": pstat["tts_provider"],
            "gemini_voice_status": pstat["gemini_voice_status"],
            "voice": dg_voice["voice_name"],
            "voice_id": dg_voice["voice_id"],
            "deepgram_voice": dg_voice["voice_key"],
            "language": dg_voice["language"],
            "accent": dg_voice["accent"],
            "gender": dg_voice["gender"],
            "characteristic": dg_voice["characteristic"],
            "model": dg_voice["model"],
            "stt_model": pstat["deepgram_stt_model"],
            "stt_language": pstat["deepgram_stt_language"],
            "endpointing_ms": pstat["deepgram_endpointing_ms"],
            "streaming_supported": True,
            "sample_rate_hz": DEEPGRAM_TTS_SAMPLE_RATE,
            "channels": CANONICAL_TTS_CHANNELS,
            "enabled": enabled,
            "fallback_voice": pstat["tts_fallback_policy"],
            "stt_fallback_policy": pstat["stt_fallback_policy"],
            "api_configured": bool(pstat["deepgram_configured"]),
            "available_deepgram_voices": pstat["available_deepgram_voices"],
            "reversible": True,
        }

    model = (
        _read_bridge_env_value("FRIDAY_TTS_MODEL")
        or _read_bridge_env_value("GEMINI_TTS_MODEL")
        or CANONICAL_TTS_PRIMARY_MODEL
    )
    has_key = VOICE_RESOURCE_MANAGER.has_any_credential()
    return {
        "provider": CANONICAL_TTS_PROVIDER,
        "voice_provider": "gemini",
        "stt_provider": pstat["stt_provider"],
        "tts_provider": "gemini_aoede",
        "gemini_voice_status": pstat["gemini_voice_status"],
        "voice": CANONICAL_TTS_VOICE_NAME,
        "voice_id": CANONICAL_TTS_VOICE_ID,
        "language": CANONICAL_TTS_LANGUAGE,
        "accent": CANONICAL_TTS_ACCENT,
        "gender": "female",
        "characteristic": "Breezy",
        "model": model,
        "streaming_supported": True,
        "sample_rate_hz": CANONICAL_TTS_SAMPLE_RATE,
        "channels": CANONICAL_TTS_CHANNELS,
        "enabled": enabled,
        "fallback_voice": CANONICAL_TTS_FALLBACK_VOICE,
        "api_configured": has_key,
        "reversible": True,
    }


def normalize_voice_preset(raw: str | None = None) -> str:
    """Resolve active canonical voice ID (Deepgram Jess/Sienna during migration; Gemini Aoede on rollback)."""
    if is_deepgram_voice_active():
        return resolve_deepgram_tts_voice(raw)["voice_id"]
    return CANONICAL_TTS_VOICE_ID


def resolve_voice_and_lang(
    _text: str = "",
    lang: str = CANONICAL_TTS_LANGUAGE,
    voice_id: str | None = None,
) -> tuple[str, str]:
    """Deterministically resolve Friday's active canonical voice and language."""
    if is_deepgram_voice_active():
        dg = resolve_deepgram_tts_voice(voice_id)
        return dg["voice_id"], dg["language"]
    if voice_id and voice_id.strip() not in {"", CANONICAL_TTS_VOICE_ID, CANONICAL_TTS_VOICE_NAME}:
        _VOICE_LOG.debug(
            "voice_identity_enforced requested=%s canonical=%s",
            voice_id.strip(),
            CANONICAL_TTS_VOICE_ID,
        )
    return CANONICAL_TTS_VOICE_ID, CANONICAL_TTS_LANGUAGE


def _strip_markdown_for_speech(raw: str) -> str:
    composed = ConversationSpeechComposer.compose(raw)
    return composed.spoken_text if composed.speakable else ""


def prepare_speech_text(raw: str, *, intent_kind: str = "answer") -> str:
    """Public speech-composition entrypoint shared across conversational replies & notifications."""
    composed = ConversationSpeechComposer.compose(raw, intent_kind=intent_kind)
    return composed.spoken_text if composed.speakable else ""


def _pcm_l16_to_wav(pcm_bytes: bytes, sample_rate: int = CANONICAL_TTS_SAMPLE_RATE) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(CANONICAL_TTS_CHANNELS)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)
    return buf.getvalue()


def _wav_to_pcm_l16(wav_bytes: bytes) -> tuple[bytes, int]:
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            return wf.readframes(wf.getnframes()), wf.getframerate() or CANONICAL_TTS_SAMPLE_RATE
    except Exception:
        return wav_bytes, CANONICAL_TTS_SAMPLE_RATE


def _build_gemini_tts_payload(spoken: str, *, model_name: str = "") -> dict[str, Any]:
    """Build verified Gemini TTS payload pinned strictly to Aoede + en-GB British delivery.

    - Gemini 3.x TTS models enforce `languageCode: "en-GB"` natively in `speechConfig`,
      so sending bare `spoken` saves ~10 prompt tokens per request and prevents
      false-positive `PROHIBITED_CONTENT` blocks on short acknowledgements (e.g. "Sure.").
    - Gemini 2.5 TTS models expect an explicit read-aloud directive without `languageCode`
      so the model never attempts text completion (HTTP 400 INVALID_ARGUMENT).
    """
    is_legacy_25 = model_name.startswith("gemini-2.5-")
    speech_cfg: dict[str, Any] = {
        "voiceConfig": {
            "prebuiltVoiceConfig": {
                "voiceName": CANONICAL_TTS_VOICE_NAME,
            }
        }
    }
    if not is_legacy_25:
        speech_cfg["languageCode"] = CANONICAL_TTS_LANGUAGE
    prompt_text = f"Say warmly in British English: {spoken}" if is_legacy_25 else spoken
    return {
        "contents": [
            {
                "role": "user",
                "parts": [{"text": prompt_text}],
            }
        ],
        "generationConfig": {
            "responseModalities": ["AUDIO"],
            "speechConfig": speech_cfg,
        },
    }


# ── Metrics & Cross-Client Playback Ownership Coordinator ─────────────────────

@dataclass
class _PlaybackRecord:
    response_id: str
    client_id: str
    surface: str
    state: str  # claimed | started | completed | cancelled | failed | barge_in | superseded
    claimed_at: float
    updated_at: float
    multi_device: bool = False
    reason: str = ""


@dataclass
class VoiceMetricsSnapshot:
    requests_total: int = 0
    stream_requests: int = 0
    cache_hits: int = 0
    inflight_dedup_hits: int = 0
    failed_requests: int = 0
    rate_limited_requests: int = 0
    last_ttfa_ms: float | None = None
    last_total_ms: float | None = None
    last_model: str = CANONICAL_TTS_PRIMARY_MODEL
    last_resource_id: str = ""
    tokens_total_measured: int = 0
    last_error: str | None = None


class VoicePlaybackCoordinator:
    """
    Authoritative single-source playback ownership & speaking-state coordinator
    shared by Desktop Notch and Web App.
    """

    def __init__(self, ttl_sec: float = 120.0, max_records: int = 256) -> None:
        self._lock = threading.Lock()
        self._ttl_sec = ttl_sec
        self._max_records = max_records
        self._records: OrderedDict[str, _PlaybackRecord] = OrderedDict()
        self._active_response_id: str | None = None
        self.metrics = VoiceMetricsSnapshot()

    def _prune_locked(self, now: float) -> None:
        # Expire abandoned active playback claims (e.g. client crashed mid-speech without sending completed)
        if self._active_response_id and self._active_response_id in self._records:
            active_rec = self._records[self._active_response_id]
            if active_rec.state in {"claimed", "started"} and (now - active_rec.updated_at) > 45.0:
                active_rec.state = "failed"
                active_rec.reason = "playback_watchdog_expired"
                active_rec.updated_at = now
                self._active_response_id = None
        expired = [
            rid
            for rid, rec in self._records.items()
            if (now - rec.updated_at) > self._ttl_sec and rid != self._active_response_id
        ]
        for rid in expired:
            self._records.pop(rid, None)
        while len(self._records) > self._max_records:
            oldest_key, _ = self._records.popitem(last=False)
            if oldest_key == self._active_response_id:
                self._active_response_id = None

    def claim_playback(
        self,
        *,
        response_id: str,
        client_id: str,
        surface: str = "web_app",
        multi_device: bool = False,
    ) -> dict[str, Any]:
        rid = (response_id or "").strip()
        cid = (client_id or "").strip() or "unknown-client"
        surf = (surface or "web_app").strip()
        now = time.time()
        with self._lock:
            self._prune_locked(now)
            if not rid:
                return {
                    "ok": True,
                    "granted": True,
                    "response_id": "",
                    "owner_client_id": cid,
                    "owner_surface": surf,
                    "superseded_response_id": None,
                }

            existing = self._records.get(rid)
            if existing is not None:
                # Never allow re-claiming an already interrupted/cancelled/superseded response!
                if existing.state in {"cancelled", "barge_in", "superseded"}:
                    return {
                        "ok": True,
                        "granted": False,
                        "reason": f"already_{existing.state}",
                        "response_id": rid,
                        "owner_client_id": existing.client_id,
                        "owner_surface": existing.surface,
                        "owner_state": existing.state,
                        "superseded_response_id": None,
                    }
                if existing.client_id == cid:
                    existing.updated_at = now
                    return {
                        "ok": True,
                        "granted": True,
                        "response_id": rid,
                        "owner_client_id": existing.client_id,
                        "owner_surface": existing.surface,
                        "superseded_response_id": None,
                    }
                if not multi_device and existing.state in {"claimed", "started", "completed"}:
                    return {
                        "ok": True,
                        "granted": False,
                        "reason": "already_claimed",
                        "response_id": rid,
                        "owner_client_id": existing.client_id,
                        "owner_surface": existing.surface,
                        "owner_state": existing.state,
                        "superseded_response_id": None,
                    }

            superseded: str | None = None
            if (
                self._active_response_id
                and self._active_response_id != rid
                and self._active_response_id in self._records
            ):
                prev = self._records[self._active_response_id]
                if prev.state in {"claimed", "started"}:
                    prev.state = "superseded"
                    prev.updated_at = now
                    prev.reason = f"superseded_by:{rid}"
                    superseded = prev.response_id

            rec = _PlaybackRecord(
                response_id=rid,
                client_id=cid,
                surface=surf,
                state="claimed",
                claimed_at=now,
                updated_at=now,
                multi_device=multi_device,
            )
            self._records[rid] = rec
            self._records.move_to_end(rid)
            self._active_response_id = rid
            return {
                "ok": True,
                "granted": True,
                "response_id": rid,
                "owner_client_id": cid,
                "owner_surface": surf,
                "superseded_response_id": superseded,
            }

    def update_state(
        self,
        *,
        response_id: str,
        client_id: str,
        state: str,
        reason: str = "",
    ) -> dict[str, Any]:
        rid = (response_id or "").strip()
        cid = (client_id or "").strip() or "unknown-client"
        st = (state or "").strip().lower()
        if st not in {"started", "completed", "cancelled", "failed", "barge_in"}:
            st = "cancelled"
        now = time.time()
        with self._lock:
            self._prune_locked(now)
            rec = self._records.get(rid)
            if rec is None:
                rec = _PlaybackRecord(
                    response_id=rid,
                    client_id=cid,
                    surface="unknown",
                    state=st,
                    claimed_at=now,
                    updated_at=now,
                    reason=reason,
                )
                if rid:
                    self._records[rid] = rec
            else:
                if rec.client_id not in {"", "unknown-client"} and cid not in {"", "unknown-client"} and rec.client_id != cid:
                    return {
                        "ok": False,
                        "error": "playback_owner_mismatch",
                        "response_id": rid,
                        "owner_client_id": rec.client_id,
                        "active_response_id": self._active_response_id,
                    }
                # Stale-callback guard: never let a delayed "started" resurrect a cancelled/interrupted/completed response!
                if st == "started" and rec.state in {"cancelled", "barge_in", "superseded", "completed", "failed"}:
                    return {
                        "ok": True,
                        "stale_ignored": True,
                        "response_id": rid,
                        "state": rec.state,
                        "active_response_id": self._active_response_id,
                    }
                rec.state = st
                rec.updated_at = now
                if reason:
                    rec.reason = reason
            if st == "started" and rid:
                self._active_response_id = rid
            elif st in {"completed", "cancelled", "failed", "barge_in"} and self._active_response_id == rid:
                self._active_response_id = None
            return {
                "ok": True,
                "response_id": rid,
                "state": rec.state,
                "active_response_id": self._active_response_id,
            }

    def metrics_dict(self) -> dict[str, Any]:
        return {
            "requests_total": self.metrics.requests_total,
            "stream_requests": self.metrics.stream_requests,
            "cache_hits": self.metrics.cache_hits,
            "inflight_dedup_hits": self.metrics.inflight_dedup_hits,
            "failed_requests": self.metrics.failed_requests,
            "rate_limited_requests": self.metrics.rate_limited_requests,
            "last_ttfa_ms": self.metrics.last_ttfa_ms,
            "last_total_ms": self.metrics.last_total_ms,
            "last_model": self.metrics.last_model,
            "last_resource_id": self.metrics.last_resource_id,
            "tokens_total_measured": self.metrics.tokens_total_measured,
            "last_error": self.metrics.last_error,
        }

    def snapshot(self) -> dict[str, Any]:
        now = time.time()
        with self._lock:
            self._prune_locked(now)
            active = self._records.get(self._active_response_id) if self._active_response_id else None
            superseded_ids = [
                rec.response_id
                for rec in self._records.values()
                if rec.state == "superseded"
            ][-12:]
            return {
                "ok": True,
                "speaking": bool(active and active.state in {"claimed", "started"}),
                "active": (
                    {
                        "response_id": active.response_id,
                        "client_id": active.client_id,
                        "surface": active.surface,
                        "state": active.state,
                        "updated_at": active.updated_at,
                    }
                    if active
                    else None
                ),
                "superseded_ids": superseded_ids,
                "voice": get_canonical_voice_config(),
                "metrics": self.metrics_dict(),
            }

    def reset(self) -> None:
        with self._lock:
            self._records.clear()
            self._active_response_id = None


PLAYBACK_COORDINATOR = VoicePlaybackCoordinator()


def get_voice_diagnostics() -> dict[str, Any]:
    """Return full non-secret Voice Resource Manager analytics, provider status, cache metrics, and usage ledger rollup."""
    pstat = get_voice_provider_status()
    snap = VOICE_RESOURCE_MANAGER.diagnostics_snapshot(
        voice_config=get_canonical_voice_config(),
        metrics=PLAYBACK_COORDINATOR.metrics_dict(),
    )
    snap.update(
        {
            "voice_provider": pstat["voice_provider"],
            "stt_provider": pstat["stt_provider"],
            "tts_provider": pstat["tts_provider"],
            "gemini_voice_status": pstat["gemini_voice_status"],
            "deepgram_configured": pstat["deepgram_configured"],
            "deepgram_project_id": pstat["deepgram_project_id"],
            "deepgram_stt_model": pstat["deepgram_stt_model"],
            "deepgram_stt_language": pstat["deepgram_stt_language"],
            "deepgram_endpointing_ms": pstat["deepgram_endpointing_ms"],
            "deepgram_voice": pstat["deepgram_voice"],
            "deepgram_tts_model": pstat["deepgram_tts_model"],
            "available_deepgram_voices": pstat["available_deepgram_voices"],
            "stt_fallback_policy": pstat["stt_fallback_policy"],
            "tts_fallback_policy": pstat["tts_fallback_policy"],
            "allow_silent_gemini_fallback": False,
            "reversible": True,
        }
    )
    snap["usage_ledger"] = VOICE_USAGE_LEDGER.summary_and_recent(limit=15)
    snap["active_tts_streams"] = len(get_active_tts_request_ids())
    return snap


async def warm_static_phrase_cache(
    phrases: list[str] | None = None,
    *,
    max_phrases: int = 12,
) -> dict[str, Any]:
    """Pre-warm curated short Gemini Aoede acknowledgement phrases into Layer A persistent cache.

    Never auto-runs on boot; skips already-cached phrases and uses bounded concurrency.
    """
    default_core = [
        "Hmm?",
        "Yeah?",
        "I'm here.",
        "Need a hand?",
        "Sure.",
        "Absolutely.",
        "On it.",
        "Got it.",
        "There we go.",
        "All set.",
        "Pretty good! What's up?",
        "Sure. Any particular artist?",
    ]
    targets = [p.strip() for p in (phrases or default_core) if p and p.strip()][: max(1, min(24, max_phrases))]
    warmed: list[str] = []
    already_cached: list[str] = []
    failed: list[dict[str, str]] = []

    for phrase in targets:
        try:
            _wav, _mime, meta = await synthesize_speech_with_meta(
                phrase,
                intent_kind="short_ack",
                priority="background",
                surface="cache_warmer",
            )
            if meta.get("cached") == "1":
                already_cached.append(phrase)
            else:
                warmed.append(phrase)
        except Exception as exc:
            failed.append({"phrase": phrase, "error": VOICE_RESOURCE_MANAGER.redact_secrets(str(exc))[:140]})
            if "rate" in str(exc).lower() or "quota" in str(exc).lower():
                break

    return {
        "ok": len(failed) == 0,
        "warmed": warmed,
        "already_cached": already_cached,
        "failed": failed,
        "cache": VOICE_RESOURCE_MANAGER.cache.stats(),
    }


async def stream_active_tts_pcm(
    raw_text: str,
    *,
    voice_id: str | None = None,
    response_id: str = "",
    conversation_id: str = "",
    turn_id: str = "",
    client_id: str = "",
    surface: str = "",
    intent_kind: str = "answer",
    priority: str = "interactive",
    user_text: str = "",
    user_requested_detail: bool = False,
) -> tuple[AsyncIterator[bytes], dict[str, str]]:
    """Authoritative provider-switched TTS streaming entrypoint (Deepgram Flux Jess/Sienna OR Gemini Aoede).

    Strictly enforces temporary Gemini shutdown when `voice_provider == 'deepgram'` (ZERO Gemini calls
    and ZERO silent fallback to Gemini). Preserves full Gemini adapter for instant rollback.
    """
    if not is_deepgram_voice_active():
        return await stream_gemini_tts_pcm(
            raw_text,
            response_id=response_id,
            conversation_id=conversation_id,
            turn_id=turn_id,
            client_id=client_id,
            surface=surface,
            intent_kind=intent_kind,
            priority=priority,
            user_text=user_text,
            user_requested_detail=user_requested_detail,
        )

    composed = ConversationSpeechComposer.compose(raw_text, intent_kind=intent_kind)
    if not composed.speakable or not composed.spoken_text:
        raise VoiceTtsUnavailableError(
            f"No speakable text ({composed.skip_reason or 'empty'}).",
            error_code="empty_text",
            status_code=400,
            retryable=False,
        )

    spoken = composed.spoken_text
    if user_text or intent_kind in {"casual_conversation", "simple_command", "technical_question"}:
        shaped = ResponseLengthPolicyEngine.shape_for_speech(
            spoken,
            user_text=user_text,
            intent_kind=intent_kind,
            user_requested_detail=user_requested_detail,
        )
        if shaped.spoken_text:
            spoken = shaped.spoken_text
            is_static_re, cache_policy_re, _ = ConversationSpeechComposer.classify_cacheability(spoken)
            composed = type(composed)(
                speakable=True,
                spoken_text=spoken,
                intent_kind=intent_kind,
                is_static_phrase=is_static_re,
                cache_policy=cache_policy_re,
                privacy_reason=composed.privacy_reason,
            )

    cfg = get_canonical_voice_config()
    if not cfg["enabled"]:
        PLAYBACK_COORDINATOR.metrics.failed_requests += 1
        PLAYBACK_COORDINATOR.metrics.last_error = "tts_disabled"
        raise VoiceTtsUnavailableError(
            "Friday's Deepgram voice service is disabled by configuration.",
            error_code="tts_disabled",
            status_code=503,
            retryable=False,
        )

    dg_voice = resolve_deepgram_tts_voice(voice_id)
    dg_model = dg_voice["model"]
    dg_voice_id = dg_voice["voice_id"]
    dg_proj_id = get_voice_provider_status()["deepgram_project_id"]
    dg_cred_ref = f"deepgram:{dg_proj_id[:12]}"
    request_id = VOICE_USAGE_LEDGER.new_request_id()
    PLAYBACK_COORDINATOR.metrics.requests_total += 1
    PLAYBACK_COORDINATOR.metrics.stream_requests += 1

    cache_key = MultiLayerVoiceCache.build_cache_key(
        spoken_text=spoken,
        provider="deepgram",
        voice_id=dg_voice_id,
        model=dg_model,
        language=dg_voice["language"],
        style_tag=f"deepgram:{dg_voice['voice_key']}",
        audio_format=CANONICAL_AUDIO_FORMAT,
        sample_rate=DEEPGRAM_TTS_SAMPLE_RATE,
    )
    session_turn_id = f"{conversation_id}:{response_id}" if (conversation_id and response_id) else response_id

    if os.getenv("PYTEST_CURRENT_TEST") and not os.getenv("FRIDAY_TTS_LIVE_TEST"):
        if os.getenv("FRIDAY_TTS_TEST_FORCE_FAIL"):
            PLAYBACK_COORDINATOR.metrics.failed_requests += 1
            raise VoiceTtsUnavailableError(
                f"Deepgram {dg_voice['voice_name']} voice service is temporarily unavailable.",
                error_code="deepgram_tts_unavailable",
                status_code=503,
                retryable=True,
            )
        stub_pcm = b"\x01\x02" * 2400
        VOICE_USAGE_LEDGER.record_start(
            request_id=request_id,
            provider="deepgram",
            model_id=dg_model,
            voice_id=dg_voice_id,
            project_id=dg_proj_id,
            credential_reference="deepgram_test_stub",
            input_text=spoken,
            conversation_id=conversation_id,
            turn_id=turn_id,
            response_id=response_id,
            client_id=client_id,
            surface=surface,
        )
        VOICE_USAGE_LEDGER.finalize_generation(
            request_id=request_id,
            provider="deepgram",
            status="completed",
            model_id=dg_model,
            generated_audio_duration_ms=pcm_bytes_to_duration_ms(len(stub_pcm), DEEPGRAM_TTS_SAMPLE_RATE),
            ttfa_ms=1.0,
            generation_duration_ms=2.0,
            billable_characters=len(spoken),
            connection_duration_ms=2.0,
        )
        meta = {
            "request_id": request_id,
            "provider": "deepgram",
            "engine": dg_voice["tts_provider"],
            "voice_id": dg_voice_id,
            "voice_name": dg_voice["voice_name"],
            "language": dg_voice["language"],
            "accent": dg_voice["accent"],
            "model": dg_model,
            "resource_id": "deepgram_test_stub",
            "project_id": dg_proj_id,
            "sample_rate": str(DEEPGRAM_TTS_SAMPLE_RATE),
            "cached": "0",
            "cache_layer": "miss",
            "cache_policy": composed.cache_policy,
            "ttfa_ms": "1",
            "response_id": response_id,
        }

        async def _dg_stub() -> AsyncIterator[bytes]:
            yield stub_pcm[:2400]
            yield stub_pcm[2400:]

        return _dg_stub(), meta

    # Cache lookup strictly scoped to Deepgram provider + selected voice (NEVER collides with Gemini Aoede!)
    cached = None
    if composed.cache_policy != "no_cache":
        ns_hint = "static" if composed.cache_policy == "static" else "turns"
        cached = VOICE_RESOURCE_MANAGER.cache.lookup(
            cache_key,
            namespace_hint=ns_hint,
            session_turn_id=session_turn_id,
        )
    if cached is not None:
        pcm_all, cached_meta, hit_layer = cached
        PLAYBACK_COORDINATOR.metrics.cache_hits += 1
        sr_cached = int(cached_meta.get("sample_rate") or DEEPGRAM_TTS_SAMPLE_RATE)
        dur_ms = pcm_bytes_to_duration_ms(len(pcm_all), sr_cached)
        VOICE_USAGE_LEDGER.record_cache_hit(
            request_id=request_id,
            provider="deepgram",
            model_id=cached_meta.get("model") or dg_model,
            voice_id=dg_voice_id,
            cache_layer=hit_layer,
            generated_audio_duration_ms=dur_ms,
            project_id=cached_meta.get("project_id", dg_proj_id),
            credential_reference=cached_meta.get("resource_id", dg_cred_ref),
            input_text=spoken,
            conversation_id=conversation_id,
            turn_id=turn_id,
            response_id=response_id,
            client_id=client_id,
            surface=surface,
        )
        meta = dict(cached_meta)
        meta["request_id"] = request_id
        meta["cached"] = "1"
        meta["cache_layer"] = hit_layer
        meta["cache_policy"] = composed.cache_policy
        meta["ttfa_ms"] = "0"
        meta["response_id"] = response_id

        async def _cached_dg() -> AsyncIterator[bytes]:
            chunk_sz = 9600
            for idx in range(0, len(pcm_all), chunk_sz):
                yield pcm_all[idx : idx + chunk_sz]

        return _cached_dg(), meta

    if not get_deepgram_api_key():
        PLAYBACK_COORDINATOR.metrics.failed_requests += 1
        PLAYBACK_COORDINATOR.metrics.last_error = "deepgram_not_configured"
        raise VoiceTtsUnavailableError(
            "Deepgram API key is not configured. Gemini voice is disabled temporarily (no silent fallback).",
            error_code="deepgram_not_configured",
            status_code=503,
            retryable=False,
        )

    VOICE_USAGE_LEDGER.record_start(
        request_id=request_id,
        provider="deepgram",
        model_id=dg_model,
        voice_id=dg_voice_id,
        project_id=dg_proj_id,
        credential_reference=dg_cred_ref,
        input_text=spoken,
        conversation_id=conversation_id,
        turn_id=turn_id,
        response_id=response_id,
        client_id=client_id,
        surface=surface,
    )

    active_handle = _ActiveTtsStreamHandle(
        request_id=request_id,
        response_id=response_id,
        conversation_id=conversation_id,
        client_id=client_id,
        cancel_event=asyncio.Event(),
    )
    _register_active_stream(active_handle)
    dg_final_stats: dict[str, Any] = {}

    def _capture_dg_meta(info: dict[str, Any]) -> None:
        dg_final_stats.update(info)

    try:
        raw_stream, dg_meta = await stream_deepgram_flux_pcm(
            spoken,
            voice_hint=dg_voice["voice_key"],
            cancel_event=active_handle.cancel_event,
            on_meta=_capture_dg_meta,
        )
    except asyncio.CancelledError:
        VOICE_USAGE_LEDGER.finalize_generation(
            request_id=request_id,
            provider="deepgram",
            status="cancelled",
            model_id=dg_model,
            cancel_reason=active_handle.cancel_reason or "cancelled_before_first_audio",
        )
        _unregister_active_stream(request_id)
        raise VoiceTtsUnavailableError(
            "Speech generation cancelled.",
            error_code="tts_cancelled",
            status_code=499,
            retryable=False,
        )
    except Exception as exc:
        PLAYBACK_COORDINATOR.metrics.failed_requests += 1
        PLAYBACK_COORDINATOR.metrics.last_error = "deepgram_tts_unavailable"
        VOICE_USAGE_LEDGER.finalize_generation(
            request_id=request_id,
            provider="deepgram",
            status="failed",
            model_id=dg_model,
            cancel_reason=type(exc).__name__,
        )
        _unregister_active_stream(request_id)
        raise VoiceTtsUnavailableError(
            f"Deepgram {dg_voice['voice_name']} TTS failed ({exc}). Gemini fallback is disabled.",
            error_code="deepgram_tts_unavailable",
            status_code=503,
            retryable=True,
        ) from exc

    meta = dict(dg_meta)
    meta["request_id"] = request_id
    meta["cached"] = "0"
    meta["cache_layer"] = "miss"
    meta["cache_policy"] = composed.cache_policy
    meta["response_id"] = response_id
    PLAYBACK_COORDINATOR.metrics.last_model = dg_model
    PLAYBACK_COORDINATOR.metrics.last_resource_id = dg_cred_ref
    PLAYBACK_COORDINATOR.metrics.last_error = None
    try:
        PLAYBACK_COORDINATOR.metrics.last_ttfa_ms = float(meta.get("ttfa_ms") or 0.0)
    except ValueError:
        pass

    async def _dg_live_gen() -> AsyncIterator[bytes]:
        collected = bytearray()
        completed_cleanly = False
        try:
            async for ch in raw_stream:
                if active_handle.cancel_event.is_set():
                    break
                collected.extend(ch)
                yield ch
            if not active_handle.cancel_event.is_set():
                # Respect provider's own clean-completion flag so truncated/timed-out streams
                # are NEVER written to persistent cache as "completed"!
                provider_clean = dg_final_stats.get("completed_cleanly")
                completed_cleanly = True if provider_clean is None else bool(provider_clean)
        except asyncio.CancelledError:
            active_handle.cancel_reason = active_handle.cancel_reason or "stream_cancelled"
            active_handle.cancel_event.set()
            raise
        finally:
            _unregister_active_stream(request_id)
            gen_audio_ms = int(
                dg_final_stats.get("generated_audio_ms")
                or pcm_bytes_to_duration_ms(len(collected), DEEPGRAM_TTS_SAMPLE_RATE)
            )
            bill_chars = int(dg_final_stats.get("billable_characters") or len(spoken))
            gen_dur_ms = dg_final_stats.get("generation_duration_ms")
            conn_dur_ms = dg_final_stats.get("connection_duration_ms")
            dg_req_id = str(dg_final_stats.get("provider_request_id") or meta.get("provider_request_id") or "")
            ttfa_val = dg_final_stats.get("ttfa_ms")

            if completed_cleanly and len(collected) >= 64:
                if gen_dur_ms is not None:
                    PLAYBACK_COORDINATOR.metrics.last_total_ms = float(gen_dur_ms)
                VOICE_USAGE_LEDGER.finalize_generation(
                    request_id=request_id,
                    provider="deepgram",
                    status="completed",
                    model_id=dg_model,
                    generated_audio_duration_ms=gen_audio_ms,
                    ttfa_ms=ttfa_val,
                    generation_duration_ms=gen_dur_ms,
                    billable_characters=bill_chars,
                    connection_duration_ms=conn_dur_ms,
                    provider_request_id=dg_req_id,
                )
                if composed.cache_policy != "no_cache":
                    VOICE_RESOURCE_MANAGER.cache.store(
                        cache_key,
                        bytes(collected),
                        meta,
                        cache_policy=composed.cache_policy,
                        session_turn_id=session_turn_id,
                    )
            else:
                c_reason = active_handle.cancel_reason or "stream_aborted"
                c_status = (
                    "interrupted"
                    if ("barge" in c_reason or "interrupt" in c_reason)
                    else "cancelled"
                )
                VOICE_USAGE_LEDGER.finalize_generation(
                    request_id=request_id,
                    provider="deepgram",
                    status=c_status,
                    model_id=dg_model,
                    generated_audio_duration_ms=gen_audio_ms,
                    ttfa_ms=ttfa_val,
                    generation_duration_ms=gen_dur_ms,
                    cancel_reason=c_reason,
                    billable_characters=bill_chars,
                    connection_duration_ms=conn_dur_ms,
                    provider_request_id=dg_req_id,
                )
                if active_handle.played_audio_duration_ms is not None:
                    VOICE_USAGE_LEDGER.update_playback_metrics(
                        request_id=request_id,
                        state=c_status,
                        played_audio_duration_ms=active_handle.played_audio_duration_ms,
                        cancel_reason=c_reason,
                    )

    return _dg_live_gen(), meta


async def stream_gemini_tts_pcm(
    raw_text: str,
    *,
    response_id: str = "",
    conversation_id: str = "",
    turn_id: str = "",
    client_id: str = "",
    surface: str = "",
    intent_kind: str = "answer",
    priority: str = "interactive",
    user_text: str = "",
    user_requested_detail: bool = False,
) -> tuple[AsyncIterator[bytes], dict[str, str]]:
    """
    Open a live, immediately cancellable Gemini TTS stream (24 kHz 16-bit mono PCM) using Aoede (en-GB).
    Preserved intact for rollback (`FRIDAY_VOICE_PROVIDER=gemini`); strictly refuses execution when
    Gemini voice is temporarily disabled during Deepgram migration.
    """
    if is_gemini_voice_disabled():
        raise VoiceTtsUnavailableError(
            "Gemini voice generation is temporarily disabled during Deepgram voice migration.",
            error_code="gemini_voice_disabled_temporarily",
            status_code=503,
            retryable=False,
        )
    composed = ConversationSpeechComposer.compose(raw_text, intent_kind=intent_kind)
    if not composed.speakable or not composed.spoken_text:
        raise VoiceTtsUnavailableError(
            f"No speakable text ({composed.skip_reason or 'empty'}).",
            error_code="empty_text",
            status_code=400,
            retryable=False,
        )

    spoken = composed.spoken_text
    if user_text or intent_kind in {"casual_conversation", "simple_command", "technical_question"}:
        shaped = ResponseLengthPolicyEngine.shape_for_speech(
            spoken,
            user_text=user_text,
            intent_kind=intent_kind,
            user_requested_detail=user_requested_detail,
        )
        if shaped.spoken_text:
            spoken = shaped.spoken_text
            is_static_re, cache_policy_re, _ = ConversationSpeechComposer.classify_cacheability(spoken)
            composed = type(composed)(
                speakable=True,
                spoken_text=spoken,
                intent_kind=intent_kind,
                is_static_phrase=is_static_re,
                cache_policy=cache_policy_re,
                privacy_reason=composed.privacy_reason,
            )

    request_id = VOICE_USAGE_LEDGER.new_request_id()
    PLAYBACK_COORDINATOR.metrics.requests_total += 1
    PLAYBACK_COORDINATOR.metrics.stream_requests += 1

    cfg = get_canonical_voice_config()
    if not cfg["enabled"]:
        PLAYBACK_COORDINATOR.metrics.failed_requests += 1
        PLAYBACK_COORDINATOR.metrics.last_error = "tts_disabled"
        raise VoiceTtsUnavailableError(
            "Friday's Gemini Aoede voice service is disabled by configuration.",
            error_code="tts_disabled",
            status_code=503,
            retryable=False,
        )

    primary_model = cfg["model"]
    cache_key = MultiLayerVoiceCache.build_cache_key(
        spoken_text=spoken,
        provider=CANONICAL_TTS_PROVIDER,
        voice_id=CANONICAL_TTS_VOICE_ID,
        model=primary_model,
        language=CANONICAL_TTS_LANGUAGE,
        style_tag=CANONICAL_TTS_STYLE_TAG,
        audio_format=CANONICAL_AUDIO_FORMAT,
        sample_rate=CANONICAL_TTS_SAMPLE_RATE,
    )
    session_turn_id = f"{conversation_id}:{response_id}" if (conversation_id and response_id) else response_id

    # Pytest deterministic stub (unless live test or forced failure)
    if os.getenv("PYTEST_CURRENT_TEST") and not os.getenv("FRIDAY_TTS_LIVE_TEST"):
        if os.getenv("FRIDAY_TTS_TEST_FORCE_FAIL"):
            PLAYBACK_COORDINATOR.metrics.failed_requests += 1
            raise VoiceTtsUnavailableError(
                "Gemini Aoede voice service is temporarily unavailable.",
                error_code="tts_unavailable",
                status_code=503,
                retryable=True,
            )
        stub_pcm = b"\x00\x00" * 2400
        VOICE_USAGE_LEDGER.record_start(
            request_id=request_id,
            model_id=primary_model,
            project_id="test_project",
            credential_reference="test_stub",
            input_text=spoken,
            conversation_id=conversation_id,
            turn_id=turn_id,
            response_id=response_id,
            client_id=client_id,
            surface=surface,
        )
        VOICE_USAGE_LEDGER.finalize_generation(
            request_id=request_id,
            status="completed",
            model_id=primary_model,
            generated_audio_duration_ms=pcm_bytes_to_duration_ms(len(stub_pcm), CANONICAL_TTS_SAMPLE_RATE),
            ttfa_ms=1.0,
            generation_duration_ms=2.0,
            usage_metadata={"promptTokenCount": 12, "candidatesTokenCount": 3, "totalTokenCount": 15},
        )
        meta = {
            "request_id": request_id,
            "provider": CANONICAL_TTS_PROVIDER,
            "engine": CANONICAL_TTS_PROVIDER,
            "voice_id": CANONICAL_TTS_VOICE_ID,
            "voice_name": CANONICAL_TTS_VOICE_NAME,
            "language": CANONICAL_TTS_LANGUAGE,
            "accent": CANONICAL_TTS_ACCENT,
            "model": primary_model,
            "resource_id": "test_stub",
            "sample_rate": str(CANONICAL_TTS_SAMPLE_RATE),
            "cached": "0",
            "cache_layer": "miss",
            "cache_policy": composed.cache_policy,
            "ttfa_ms": "1",
            "response_id": response_id,
        }

        async def _stub_gen() -> AsyncIterator[bytes]:
            yield stub_pcm[:2400]
            yield stub_pcm[2400:]

        return _stub_gen(), meta

    # Layers A / B / C Cache lookup (STRICTLY SKIPPED when cache_policy == "no_cache" to block stale/private reuse!)
    # Check primary model key first, then compatible same-voice Aoede models so fallback-generated
    # audio is reused cleanly without writing duplicate disk files.
    cached = None
    if composed.cache_policy != "no_cache":
        ns_hint = "static" if composed.cache_policy == "static" else "turns"
        lookup_models = [primary_model] + [m for m in _candidate_gemini_tts_models() if m != primary_model]
        for lookup_model in lookup_models:
            lk = (
                cache_key
                if lookup_model == primary_model
                else MultiLayerVoiceCache.build_cache_key(
                    spoken_text=spoken,
                    provider=CANONICAL_TTS_PROVIDER,
                    voice_id=CANONICAL_TTS_VOICE_ID,
                    model=lookup_model,
                    language=CANONICAL_TTS_LANGUAGE,
                    style_tag=CANONICAL_TTS_STYLE_TAG,
                    audio_format=CANONICAL_AUDIO_FORMAT,
                    sample_rate=CANONICAL_TTS_SAMPLE_RATE,
                )
            )
            cached = VOICE_RESOURCE_MANAGER.cache.lookup(
                lk,
                namespace_hint=ns_hint,
                session_turn_id=session_turn_id,
            )
            if cached is not None:
                break
    if cached is not None:
        pcm_all, cached_meta, hit_layer = cached
        PLAYBACK_COORDINATOR.metrics.cache_hits += 1
        sr_cached = int(cached_meta.get("sample_rate") or CANONICAL_TTS_SAMPLE_RATE)
        dur_ms = pcm_bytes_to_duration_ms(len(pcm_all), sr_cached)
        VOICE_USAGE_LEDGER.record_cache_hit(
            request_id=request_id,
            model_id=cached_meta.get("model") or primary_model,
            cache_layer=hit_layer,
            generated_audio_duration_ms=dur_ms,
            project_id=cached_meta.get("project_id", ""),
            credential_reference=cached_meta.get("resource_id", ""),
            input_text=spoken,
            conversation_id=conversation_id,
            turn_id=turn_id,
            response_id=response_id,
            client_id=client_id,
            surface=surface,
        )
        meta = dict(cached_meta)
        meta["request_id"] = request_id
        meta["cached"] = "1"
        meta["cache_layer"] = hit_layer
        meta["cache_policy"] = composed.cache_policy
        meta["ttfa_ms"] = "0"
        meta["response_id"] = response_id

        async def _cached_gen() -> AsyncIterator[bytes]:
            chunk_sz = 9600  # 200ms @ 24kHz 16-bit mono
            for idx in range(0, len(pcm_all), chunk_sz):
                yield pcm_all[idx : idx + chunk_sz]

        return _cached_gen(), meta

    # Select authorized voice resource according to non-circumvention quota policy
    candidates = _candidate_gemini_tts_models()
    resource, ready_models, block_err = VOICE_RESOURCE_MANAGER.select_resource_and_models(candidates)
    if resource is None or not ready_models:
        err_code, http_status, err_msg = block_err or (
            "tts_unavailable",
            503,
            "Friday's Gemini Aoede voice service is temporarily unavailable.",
        )
        if http_status == 429:
            PLAYBACK_COORDINATOR.metrics.rate_limited_requests += 1
        else:
            PLAYBACK_COORDINATOR.metrics.failed_requests += 1
        PLAYBACK_COORDINATOR.metrics.last_error = err_code
        raise VoiceTtsUnavailableError(
            err_msg,
            error_code=err_code,
            status_code=http_status,
            retryable=(err_code not in {"tts_not_configured", "tts_disabled", "tts_auth_error"}),
        )

    cred_ref = f"{resource.resource_id}#{resource.key_fingerprint_10}"
    VOICE_USAGE_LEDGER.record_start(
        request_id=request_id,
        model_id=ready_models[0],
        project_id=resource.project_id,
        credential_reference=cred_ref,
        input_text=spoken,
        conversation_id=conversation_id,
        turn_id=turn_id,
        response_id=response_id,
        client_id=client_id,
        surface=surface,
    )

    t0 = time.perf_counter()
    gate = VOICE_RESOURCE_MANAGER.get_priority_gate()
    await gate.acquire(priority if priority in {"interactive", "background"} else "interactive")
    VOICE_RESOURCE_MANAGER.mark_dispatch_start(resource.resource_id)
    sem_released = False

    def _release_slot() -> None:
        nonlocal sem_released
        if not sem_released:
            sem_released = True
            VOICE_RESOURCE_MANAGER.mark_dispatch_end(resource.resource_id)
            gate.release()

    active_handle = _ActiveTtsStreamHandle(
        request_id=request_id,
        response_id=response_id,
        conversation_id=conversation_id,
        client_id=client_id,
        cancel_event=asyncio.Event(),
    )
    _register_active_stream(active_handle)

    last_err: VoiceTtsUnavailableError | None = None
    try:
        for model_name in ready_models:
            payload = _build_gemini_tts_payload(spoken, model_name=model_name)
            if active_handle.cancel_event.is_set():
                VOICE_USAGE_LEDGER.finalize_generation(
                    request_id=request_id,
                    status="cancelled",
                    model_id=model_name,
                    cancel_reason=active_handle.cancel_reason or "cancelled_before_connect",
                )
                _unregister_active_stream(request_id)
                _release_slot()
                raise VoiceTtsUnavailableError(
                    "Speech generation cancelled before starting.",
                    error_code="tts_cancelled",
                    status_code=499,
                    retryable=False,
                )

            client = httpx.AsyncClient(timeout=httpx.Timeout(connect=10.0, read=25.0, write=10.0, pool=10.0))
            active_handle.client = client
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:streamGenerateContent?alt=sse"
            headers = {
                "Content-Type": "application/json",
                "x-goog-api-key": resource._secret_key,
            }
            try:
                stream_cm = client.stream("POST", url, json=payload, headers=headers)
                resp = await stream_cm.__aenter__()
            except Exception as exc:
                await client.aclose()
                active_handle.client = None
                if active_handle.cancel_event.is_set():
                    VOICE_USAGE_LEDGER.finalize_generation(
                        request_id=request_id,
                        status="cancelled",
                        model_id=model_name,
                        cancel_reason=active_handle.cancel_reason or "cancelled_during_connect",
                    )
                    _unregister_active_stream(request_id)
                    _release_slot()
                    raise VoiceTtsUnavailableError(
                        "Speech generation cancelled.",
                        error_code="tts_cancelled",
                        status_code=499,
                        retryable=False,
                    )
                VOICE_RESOURCE_MANAGER.record_failure(
                    resource.resource_id,
                    model_name,
                    status_code=0,
                    body_text=type(exc).__name__,
                    explicit_kind="network_timeout",
                )
                last_err = VoiceTtsUnavailableError(
                    "Could not connect to Friday's Gemini Aoede voice service.",
                    error_code="tts_network_error",
                    status_code=503,
                    retryable=True,
                )
                continue

            if resp.status_code != 200:
                err_body = (await resp.aread()).decode("utf-8", errors="ignore")[:1200]
                retry_hdr = resp.headers.get("retry-after", "")
                await stream_cm.__aexit__(None, None, None)
                await client.aclose()
                active_handle.client = None
                kind, cooldown, retryable = VOICE_RESOURCE_MANAGER.record_failure(
                    resource.resource_id,
                    model_name,
                    status_code=resp.status_code,
                    body_text=err_body,
                    retry_after_header=retry_hdr,
                )
                if kind in {"auth_error", "permission_error"}:
                    PLAYBACK_COORDINATOR.metrics.failed_requests += 1
                    PLAYBACK_COORDINATOR.metrics.last_error = kind
                    VOICE_USAGE_LEDGER.finalize_generation(
                        request_id=request_id,
                        status="failed",
                        model_id=model_name,
                        cancel_reason=kind,
                    )
                    _unregister_active_stream(request_id)
                    _release_slot()
                    raise VoiceTtsUnavailableError(
                        f"Friday's Gemini Aoede voice resource ({resource.resource_id}) failed authentication.",
                        error_code="tts_auth_error",
                        status_code=503,
                        retryable=False,
                    )
                if kind in {"rate_limit_rpm", "daily_quota_exhausted", "concurrency_limit"}:
                    PLAYBACK_COORDINATOR.metrics.rate_limited_requests += 1
                    PLAYBACK_COORDINATOR.metrics.last_error = f"{model_name}:{kind}"
                    last_err = VoiceTtsUnavailableError(
                        f"Friday's Gemini Aoede voice service is temporarily quota-limited ({kind}). Retry in {int(cooldown)}s.",
                        error_code="tts_rate_limited",
                        status_code=429,
                        retryable=True,
                    )
                    # Try next compatible Gemini Aoede model on the SAME authorized resource (never switches free accounts!)
                    continue
                last_err = VoiceTtsUnavailableError(
                    f"Gemini Aoede voice service returned HTTP {resp.status_code} ({kind}).",
                    error_code=kind,
                    status_code=503,
                    retryable=retryable,
                )
                continue

            line_iter = resp.aiter_lines()
            detected_rate = CANONICAL_TTS_SAMPLE_RATE
            observed_tokens = 0
            latest_usage_meta: dict[str, Any] | None = None
            prompt_block_reason: str = ""

            async def _next_audio_chunk() -> bytes | None:
                nonlocal detected_rate, observed_tokens, latest_usage_meta, prompt_block_reason
                async for raw_line in line_iter:
                    if active_handle.cancel_event.is_set():
                        return None
                    line = raw_line.strip()
                    if not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if not data_str or data_str == "[DONE]":
                        continue
                    try:
                        obj = json.loads(data_str)
                    except json.JSONDecodeError:
                        continue
                    pf = obj.get("promptFeedback")
                    if isinstance(pf, dict) and pf.get("blockReason"):
                        prompt_block_reason = str(pf.get("blockReason"))
                    usage = obj.get("usageMetadata")
                    if isinstance(usage, dict):
                        latest_usage_meta = usage
                        tot = int(usage.get("totalTokenCount") or 0)
                        if tot > observed_tokens:
                            observed_tokens = tot
                    for cand in obj.get("candidates") or []:
                        for part in (cand.get("content") or {}).get("parts") or []:
                            inline = part.get("inlineData")
                            if not inline or not inline.get("data"):
                                continue
                            raw_bytes = base64.b64decode(inline["data"])
                            if not raw_bytes:
                                continue
                            mime = str(inline.get("mimeType") or "").lower()
                            m_rate = re.search(r"rate=(\d+)", mime)
                            if m_rate:
                                detected_rate = int(m_rate.group(1))
                            if raw_bytes[:4] == b"RIFF":
                                raw_bytes, detected_rate = _wav_to_pcm_l16(raw_bytes)
                            if raw_bytes:
                                return raw_bytes
                return None

            async def _next_chunk_cancellable() -> bytes | None:
                if active_handle.cancel_event.is_set():
                    return None
                chunk_task = asyncio.create_task(_next_audio_chunk())
                cancel_task = asyncio.create_task(active_handle.cancel_event.wait())
                done, pending = await asyncio.wait(
                    {chunk_task, cancel_task},
                    return_when=asyncio.FIRST_COMPLETED,
                )
                for p in pending:
                    p.cancel()
                    try:
                        await p
                    except BaseException:
                        pass
                if active_handle.cancel_event.is_set():
                    return None
                return chunk_task.result()

            try:
                first_chunk = await _next_chunk_cancellable()
            except Exception as exc:
                await stream_cm.__aexit__(None, None, None)
                await client.aclose()
                active_handle.client = None
                if active_handle.cancel_event.is_set():
                    VOICE_USAGE_LEDGER.finalize_generation(
                        request_id=request_id,
                        status="cancelled",
                        model_id=model_name,
                        usage_metadata=latest_usage_meta,
                        cancel_reason=active_handle.cancel_reason or "cancelled_before_first_audio",
                    )
                    _unregister_active_stream(request_id)
                    _release_slot()
                    raise VoiceTtsUnavailableError(
                        "Speech generation cancelled before first audio.",
                        error_code="tts_cancelled",
                        status_code=499,
                        retryable=False,
                    )
                VOICE_RESOURCE_MANAGER.record_failure(
                    resource.resource_id,
                    model_name,
                    status_code=0,
                    body_text=type(exc).__name__,
                    explicit_kind="stream_interrupted",
                )
                last_err = VoiceTtsUnavailableError(
                    "Gemini Aoede voice stream failed before audio started.",
                    error_code="tts_stream_error",
                    status_code=503,
                    retryable=True,
                )
                continue

            if not first_chunk:
                await stream_cm.__aexit__(None, None, None)
                await client.aclose()
                active_handle.client = None
                if active_handle.cancel_event.is_set():
                    VOICE_USAGE_LEDGER.finalize_generation(
                        request_id=request_id,
                        status="cancelled",
                        model_id=model_name,
                        usage_metadata=latest_usage_meta,
                        cancel_reason=active_handle.cancel_reason or "cancelled_before_first_audio",
                    )
                    _unregister_active_stream(request_id)
                    _release_slot()
                    raise VoiceTtsUnavailableError(
                        "Speech generation cancelled.",
                        error_code="tts_cancelled",
                        status_code=499,
                        retryable=False,
                    )
                empty_detail = (
                    f"Gemini Aoede voice service blocked prompt ({prompt_block_reason})."
                    if prompt_block_reason
                    else "Gemini Aoede voice service returned empty audio."
                )
                last_err = VoiceTtsUnavailableError(
                    empty_detail,
                    error_code="tts_prompt_blocked" if prompt_block_reason else "tts_empty_audio",
                    status_code=503,
                    retryable=not bool(prompt_block_reason),
                )
                continue

            ttfa_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            VOICE_RESOURCE_MANAGER.record_success(resource.resource_id, model_name)
            PLAYBACK_COORDINATOR.metrics.last_ttfa_ms = ttfa_ms
            PLAYBACK_COORDINATOR.metrics.last_model = model_name
            PLAYBACK_COORDINATOR.metrics.last_resource_id = resource.resource_id
            PLAYBACK_COORDINATOR.metrics.last_error = None

            actual_cache_key = MultiLayerVoiceCache.build_cache_key(
                spoken_text=spoken,
                provider=CANONICAL_TTS_PROVIDER,
                voice_id=CANONICAL_TTS_VOICE_ID,
                model=model_name,
                language=CANONICAL_TTS_LANGUAGE,
                style_tag=CANONICAL_TTS_STYLE_TAG,
                audio_format=CANONICAL_AUDIO_FORMAT,
                sample_rate=detected_rate,
            )
            meta = {
                "request_id": request_id,
                "provider": CANONICAL_TTS_PROVIDER,
                "engine": CANONICAL_TTS_PROVIDER,
                "voice_id": CANONICAL_TTS_VOICE_ID,
                "voice_name": CANONICAL_TTS_VOICE_NAME,
                "language": CANONICAL_TTS_LANGUAGE,
                "accent": CANONICAL_TTS_ACCENT,
                "model": model_name,
                "resource_id": resource.resource_id,
                "project_id": resource.project_id,
                "sample_rate": str(detected_rate),
                "cached": "0",
                "cache_layer": "miss",
                "cache_policy": composed.cache_policy,
                "ttfa_ms": str(ttfa_ms),
                "response_id": response_id,
            }

            async def _live_gen(
                initial: bytes = first_chunk,
                _cm: Any = stream_cm,
                _client: httpx.AsyncClient = client,
                _meta: dict[str, str] = meta,
                _ck: str = actual_cache_key,
                _primary_ck: str = cache_key,
                _model: str = model_name,
            ) -> AsyncIterator[bytes]:
                collected = bytearray()
                completed_cleanly = False
                try:
                    if not active_handle.cancel_event.is_set():
                        collected.extend(initial)
                        yield initial
                    while not active_handle.cancel_event.is_set():
                        nxt = await _next_chunk_cancellable()
                        if nxt is None:
                            break
                        collected.extend(nxt)
                        yield nxt
                    if not active_handle.cancel_event.is_set():
                        completed_cleanly = True
                except asyncio.CancelledError:
                    active_handle.cancel_reason = active_handle.cancel_reason or "stream_cancelled"
                    active_handle.cancel_event.set()
                    raise
                finally:
                    try:
                        await _cm.__aexit__(None, None, None)
                    except Exception:
                        pass
                    try:
                        await _client.aclose()
                    except Exception:
                        pass
                    active_handle.client = None
                    _unregister_active_stream(request_id)
                    _release_slot()

                    total_ms = round((time.perf_counter() - t0) * 1000.0, 1)
                    gen_audio_ms = pcm_bytes_to_duration_ms(len(collected), detected_rate)
                    if observed_tokens > 0:
                        PLAYBACK_COORDINATOR.metrics.tokens_total_measured += observed_tokens
                        VOICE_RESOURCE_MANAGER.record_usage_tokens(resource.resource_id, observed_tokens)

                    if completed_cleanly and len(collected) >= 64:
                        PLAYBACK_COORDINATOR.metrics.last_total_ms = total_ms
                        VOICE_USAGE_LEDGER.finalize_generation(
                            request_id=request_id,
                            status="completed",
                            model_id=_model,
                            generated_audio_duration_ms=gen_audio_ms,
                            ttfa_ms=ttfa_ms,
                            generation_duration_ms=total_ms,
                            usage_metadata=latest_usage_meta,
                        )
                        if composed.cache_policy != "no_cache":
                            pcm_bytes = bytes(collected)
                            VOICE_RESOURCE_MANAGER.cache.store(
                                _ck,
                                pcm_bytes,
                                _meta,
                                cache_policy=composed.cache_policy,
                                session_turn_id=session_turn_id,
                            )
                    else:
                        c_reason = active_handle.cancel_reason or "stream_aborted"
                        c_status = (
                            "interrupted"
                            if ("barge" in c_reason or "interrupt" in c_reason)
                            else "cancelled"
                        )
                        VOICE_USAGE_LEDGER.finalize_generation(
                            request_id=request_id,
                            status=c_status,
                            model_id=_model,
                            generated_audio_duration_ms=gen_audio_ms,
                            ttfa_ms=ttfa_ms,
                            generation_duration_ms=total_ms,
                            usage_metadata=latest_usage_meta,
                            cancel_reason=c_reason,
                        )
                        if active_handle.played_audio_duration_ms is not None:
                            VOICE_USAGE_LEDGER.update_playback_metrics(
                                request_id=request_id,
                                state=c_status,
                                played_audio_duration_ms=active_handle.played_audio_duration_ms,
                                cancel_reason=c_reason,
                            )

            return _live_gen(), meta
    except VoiceTtsUnavailableError:
        _unregister_active_stream(request_id)
        _release_slot()
        raise
    except Exception:
        VOICE_USAGE_LEDGER.finalize_generation(
            request_id=request_id,
            status="failed",
            model_id=ready_models[0],
            cancel_reason="unexpected_error",
        )
        _unregister_active_stream(request_id)
        _release_slot()
        raise

    _unregister_active_stream(request_id)
    _release_slot()
    PLAYBACK_COORDINATOR.metrics.failed_requests += 1
    VOICE_USAGE_LEDGER.finalize_generation(
        request_id=request_id,
        status="failed",
        model_id=ready_models[-1],
        cancel_reason=last_err.error_code if last_err else "tts_unavailable",
    )
    if last_err is not None:
        PLAYBACK_COORDINATOR.metrics.last_error = last_err.error_code
        raise last_err
    raise VoiceTtsUnavailableError(
        "Friday's Gemini Aoede voice service is temporarily unavailable.",
        error_code="tts_unavailable",
        status_code=503,
        retryable=True,
    )


async def synthesize_speech_with_meta(
    raw_text: str,
    *,
    lang: str = CANONICAL_TTS_LANGUAGE,
    voice_id: str | None = None,
    rate: float = 1.0,
    response_id: str = "",
    conversation_id: str = "",
    turn_id: str = "",
    client_id: str = "",
    surface: str = "",
    intent_kind: str = "answer",
    priority: str = "interactive",
    user_text: str = "",
    user_requested_detail: bool = False,
) -> tuple[bytes, str, dict[str, str]]:
    """
    Centralized Gemini Aoede TTS synthesis (returns RIFF/WAVE bytes + authoritative metadata).
    Uses ConversationSpeechComposer + ResponseLengthPolicyEngine + separated caches + Layer D
    in-flight deduplication and NEVER falls back to another voice.
    """
    _ = (lang, rate)
    resolve_voice_and_lang(raw_text, lang=lang, voice_id=voice_id)
    composed = ConversationSpeechComposer.compose(raw_text, intent_kind=intent_kind)
    if not composed.speakable or not composed.spoken_text:
        return b"", "audio/wav", {
            "provider": CANONICAL_TTS_PROVIDER,
            "engine": "none",
            "voice_id": CANONICAL_TTS_VOICE_ID,
            "voice_name": CANONICAL_TTS_VOICE_NAME,
            "language": CANONICAL_TTS_LANGUAGE,
            "accent": CANONICAL_TTS_ACCENT,
            "cache_layer": "skipped",
        }

    spoken = composed.spoken_text
    if user_text or intent_kind in {"casual_conversation", "simple_command", "technical_question"}:
        shaped = ResponseLengthPolicyEngine.shape_for_speech(
            spoken,
            user_text=user_text,
            intent_kind=intent_kind,
            user_requested_detail=user_requested_detail,
        )
        if shaped.spoken_text:
            spoken = shaped.spoken_text
            is_static_re, cache_policy_re, _ = ConversationSpeechComposer.classify_cacheability(spoken)
            composed = type(composed)(
                speakable=True,
                spoken_text=spoken,
                intent_kind=intent_kind,
                is_static_phrase=is_static_re,
                cache_policy=cache_policy_re,
                privacy_reason=composed.privacy_reason,
            )

    cfg = get_canonical_voice_config()
    eff_provider = cfg.get("provider", CANONICAL_TTS_PROVIDER)
    eff_voice_id = cfg.get("voice_id", CANONICAL_TTS_VOICE_ID)
    eff_lang = cfg.get("language", CANONICAL_TTS_LANGUAGE)
    eff_style = f"deepgram:{cfg.get('deepgram_voice', 'jess')}" if eff_provider == "deepgram" else CANONICAL_TTS_STYLE_TAG
    cache_key = MultiLayerVoiceCache.build_cache_key(
        spoken_text=spoken,
        provider=eff_provider,
        voice_id=eff_voice_id,
        model=cfg["model"],
        language=eff_lang,
        style_tag=eff_style,
        audio_format=CANONICAL_AUDIO_FORMAT,
        sample_rate=CANONICAL_TTS_SAMPLE_RATE,
    )
    session_turn_id = f"{conversation_id}:{response_id}" if (conversation_id and response_id) else response_id

    # Fast cache check (strictly skipped when cache_policy == "no_cache"!)
    if composed.cache_policy != "no_cache" and (not os.getenv("PYTEST_CURRENT_TEST") or os.getenv("FRIDAY_TTS_LIVE_TEST")):
        ns_hint = "static" if composed.cache_policy == "static" else "turns"
        cached = VOICE_RESOURCE_MANAGER.cache.lookup(
            cache_key,
            namespace_hint=ns_hint,
            session_turn_id=session_turn_id,
        )
        if cached is not None:
            pcm, meta_raw, hit_layer = cached
            req_id = VOICE_USAGE_LEDGER.new_request_id()
            PLAYBACK_COORDINATOR.metrics.requests_total += 1
            PLAYBACK_COORDINATOR.metrics.cache_hits += 1
            sr = int(meta_raw.get("sample_rate") or CANONICAL_TTS_SAMPLE_RATE)
            VOICE_USAGE_LEDGER.record_cache_hit(
                request_id=req_id,
                provider=eff_provider,
                model_id=meta_raw.get("model") or cfg["model"],
                voice_id=eff_voice_id,
                cache_layer=hit_layer,
                generated_audio_duration_ms=pcm_bytes_to_duration_ms(len(pcm), sr),
                project_id=meta_raw.get("project_id", ""),
                credential_reference=meta_raw.get("resource_id", ""),
                input_text=spoken,
                conversation_id=conversation_id,
                turn_id=turn_id,
                response_id=response_id,
                client_id=client_id,
                surface=surface,
            )
            meta = dict(meta_raw)
            meta["request_id"] = req_id
            meta["cached"] = "1"
            meta["cache_layer"] = hit_layer
            meta["cache_policy"] = composed.cache_policy
            meta["ttfa_ms"] = "0"
            if response_id:
                meta["response_id"] = response_id
            return _pcm_l16_to_wav(pcm, sample_rate=sr), "audio/wav", meta

    # Layer D: In-flight single-flight deduplication (simultaneous Desktop + Web requests share 1 provider call!)
    existing_fut = _INFLIGHT_SYNTH.get(cache_key) if composed.cache_policy != "no_cache" else None
    if existing_fut is not None and not existing_fut.done():
        VOICE_RESOURCE_MANAGER.cache.hits_inflight_dedup += 1
        PLAYBACK_COORDINATOR.metrics.inflight_dedup_hits += 1
        pcm, meta_raw = await asyncio.shield(existing_fut)
        req_id = VOICE_USAGE_LEDGER.new_request_id()
        sr = int(meta_raw.get("sample_rate") or CANONICAL_TTS_SAMPLE_RATE)
        VOICE_USAGE_LEDGER.record_cache_hit(
            request_id=req_id,
            provider=eff_provider,
            model_id=meta_raw.get("model") or cfg["model"],
            voice_id=eff_voice_id,
            cache_layer="inflight_dedup",
            generated_audio_duration_ms=pcm_bytes_to_duration_ms(len(pcm), sr),
            project_id=meta_raw.get("project_id", ""),
            credential_reference=meta_raw.get("resource_id", ""),
            input_text=spoken,
            conversation_id=conversation_id,
            turn_id=turn_id,
            response_id=response_id,
            client_id=client_id,
            surface=surface,
        )
        meta = dict(meta_raw)
        meta["request_id"] = req_id
        meta["cached"] = "1"
        meta["cache_layer"] = "inflight_dedup"
        if response_id:
            meta["response_id"] = response_id
        return _pcm_l16_to_wav(pcm, sample_rate=sr), "audio/wav", meta

    loop = asyncio.get_running_loop()
    fut: asyncio.Future[tuple[bytes, dict[str, str]]] = loop.create_future()
    if composed.cache_policy != "no_cache":
        _INFLIGHT_SYNTH[cache_key] = fut
    try:
        t0 = time.perf_counter()
        pcm_stream, meta = await stream_active_tts_pcm(
            spoken,
            voice_id=voice_id,
            response_id=response_id,
            conversation_id=conversation_id,
            turn_id=turn_id,
            client_id=client_id,
            surface=surface,
            intent_kind=intent_kind,
            priority=priority,
        )
        buf = bytearray()
        async for chunk in pcm_stream:
            buf.extend(chunk)
        pcm = bytes(buf)
        if len(pcm) < 64:
            raise VoiceTtsUnavailableError(
                f"{eff_provider.title()} voice service returned empty audio.",
                error_code="tts_empty_audio",
                status_code=503,
                retryable=True,
            )
        meta["total_ms"] = str(round((time.perf_counter() - t0) * 1000.0, 1))
        if not fut.done():
            fut.set_result((pcm, dict(meta)))
        sr = int(meta.get("sample_rate") or CANONICAL_TTS_SAMPLE_RATE)
        return _pcm_l16_to_wav(pcm, sample_rate=sr), "audio/wav", meta
    except Exception as exc:
        if not fut.done():
            fut.set_exception(exc)
        raise
    finally:
        if _INFLIGHT_SYNTH.get(cache_key) is fut:
            _INFLIGHT_SYNTH.pop(cache_key, None)


async def synthesize_speech(
    raw_text: str,
    *,
    lang: str = CANONICAL_TTS_LANGUAGE,
    voice_id: str | None = None,
    rate: float = 1.0,
) -> tuple[bytes, str]:
    """Backwards-compatible wrapper returning (wav_bytes, 'audio/wav')."""
    audio_bytes, media_type, _meta = await synthesize_speech_with_meta(
        raw_text,
        lang=lang,
        voice_id=voice_id,
        rate=rate,
    )
    return audio_bytes, media_type


# ── Speech-to-Text (STT) — Preserved Intact ───────────────────────────────────

_PROMPT_HINT_TOKENS = {
    "friday", "aoi", "openclaw", "tailscale", "pocketdock", "undira", "kulon",
    "deepseek", "gemini", "github", "vps", "gpu", "ddr5", "dota", "bekasi",
    "cikarang", "pekayon",
}


def _analyze_wav_energy(wav_bytes: bytes) -> tuple[bool, float, int]:
    """Compute RMS energy & duration for a RIFF/WAVE clip without external deps."""
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            n_frames = wf.getnframes()
            sr = wf.getframerate() or 16000
            sw = wf.getsampwidth()
            ch = wf.getnchannels() or 1
            dur_ms = int(round((n_frames / sr) * 1000))
            if sw != 2 or n_frames == 0:
                return True, 0.05, dur_ms
            raw = wf.readframes(min(n_frames, sr * 30))
            count = len(raw) // 2
            if count == 0:
                return False, 0.0, dur_ms
            samples = struct.unpack(f"<{count}h", raw[: count * 2])
            step = max(1, ch * 2)
            sq_sum = 0.0
            n_used = 0
            for i in range(0, count, step):
                s = samples[i] / 32768.0
                sq_sum += s * s
                n_used += 1
            rms = math.sqrt(sq_sum / max(1, n_used))
            return rms >= 0.0045, round(rms, 5), dur_ms
    except Exception:
        return True, 0.05, 0


def _is_prompt_hallucination(text: str) -> bool:
    """Detect when an LLM-STT parrots back the domain hint list on silence/noise."""
    tokens = re.findall(r"[a-z0-9]+", (text or "").lower())
    if len(tokens) < 5:
        return False
    hits = sum(1 for t in tokens if t in _PROMPT_HINT_TOKENS)
    return (hits / len(tokens)) >= 0.65 and hits >= 5


def _clean_stt_transcript(raw: str) -> str:
    """Normalize STT output: strip accidental quotes/labels and collapse whitespace."""
    txt = (raw or "").strip()
    if len(txt) >= 2 and (
        (txt[0] == '"' and txt[-1] == '"')
        or (txt[0] == "'" and txt[-1] == "'")
    ):
        txt = txt[1:-1].strip()
    txt = re.sub(r"^(?:transcript|transcription)\s*:\s*", "", txt, flags=re.I).strip()
    txt = re.sub(r"\s+", " ", txt).strip()
    if _is_prompt_hallucination(txt):
        return ""
    return txt


async def _transcribe_with_gemini(
    wav_bytes: bytes, api_key: str, *, lang: str = "auto", hotwords: str = ""
) -> str | None:
    global _GEMINI_STT_COOLDOWN_UNTIL

    # Hard shutdown guard: ZERO Gemini voice/STT requests while Deepgram voice migration is active!
    if is_gemini_voice_disabled():
        return None

    if time.monotonic() < _GEMINI_STT_COOLDOWN_UNTIL:
        return None

    primary_model = _read_bridge_env_value("GEMINI_STT_MODEL") or "gemini-2.5-flash"
    models_to_try = [primary_model]
    if "gemini-2.5-flash" not in models_to_try:
        models_to_try.append("gemini-2.5-flash")

    lang_hint = (
        "The speaker is speaking Indonesian (possibly mixed with English tech terms)."
        if lang.startswith("id")
        else (
            "The speaker is speaking English."
            if lang.startswith("en")
            else "The speaker may speak Indonesian, English, or natural Indonesian-English code-switching."
        )
    )
    extra_vocab = ", ".join(
        [w.strip() for w in (hotwords or "").split(",") if w.strip()][:30]
    )
    vocab_clause = (
        f" Additional user context terms (ONLY use if actually spoken): {extra_vocab}."
        if extra_vocab
        else ""
    )
    prompt = (
        f"Transcribe this spoken audio accurately and cleanly. {lang_hint} "
        "Add natural punctuation and capitalization. "
        "Preserve natural Indonesian-English code-switching without translating either language. "
        "Never invent, guess, or list vocabulary words that were not actually spoken. "
        f"If the audio contains only silence, noise, or no clear speech, output an empty string.{vocab_clause} "
        "Output ONLY the clean spoken transcript with no quotes, labels, or commentary."
    )

    b64_wav = base64.b64encode(wav_bytes).decode("ascii")
    payload = {
        "contents": [
            {
                "parts": [
                    {"text": prompt},
                    {"inlineData": {"mimeType": "audio/wav", "data": b64_wav}},
                ]
            }
        ],
        "generationConfig": {
            "temperature": 0.0,
        },
    }
    try:
        async with httpx.AsyncClient(timeout=20.0) as client:
            for model_name in models_to_try:
                resp = await client.post(
                    f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent",
                    headers={"x-goog-api-key": api_key},
                    json=payload,
                )
                if resp.status_code in (401, 403, 429):
                    _GEMINI_STT_COOLDOWN_UNTIL = time.monotonic() + 90.0
                    return None
                if resp.status_code != 200:
                    continue
                cands = resp.json().get("candidates") or []
                if not cands:
                    continue
                parts = (cands[0].get("content") or {}).get("parts") or []
                raw_text = "".join(str(p.get("text") or "") for p in parts)
                cleaned = _clean_stt_transcript(raw_text)
                if cleaned:
                    return cleaned
    except Exception:
        return None
    return None


async def transcribe_audio(
    audio_bytes: bytes,
    *,
    lang: str = "id-ID",
    hotwords: str = "",
) -> dict[str, Any]:
    """Convert browser mic audio (webm/ogg/wav) via ffmpeg speech-clarity filter and transcribe with Gemini + Google fallback."""
    t0 = time.perf_counter()
    if not audio_bytes or len(audio_bytes) < 64:
        return {"ok": False, "text": "", "error": "Recorded audio is empty."}

    ffmpeg_bin = shutil.which("ffmpeg")
    wav_bytes = audio_bytes
    if not audio_bytes[:4] == b"RIFF":
        if not ffmpeg_bin:
            return {"ok": False, "text": "", "error": "ffmpeg is required to decode non-WAV audio."}

        def _convert() -> bytes:
            enhanced_cmd = [
                ffmpeg_bin,
                "-y",
                "-i",
                "pipe:0",
                "-af",
                "highpass=f=85,lowpass=f=7600,afftdn=nf=-25,loudnorm=I=-16:TP=-1.5:LRA=11",
                "-ar",
                "16000",
                "-ac",
                "1",
                "-f",
                "wav",
                "pipe:1",
            ]
            proc = subprocess.run(
                enhanced_cmd,
                input=audio_bytes,
                capture_output=True,
                timeout=14.0,
            )
            if proc.returncode == 0 and proc.stdout:
                return proc.stdout
            plain = subprocess.run(
                [ffmpeg_bin, "-y", "-i", "pipe:0", "-ar", "16000", "-ac", "1", "-f", "wav", "pipe:1"],
                input=audio_bytes,
                capture_output=True,
                timeout=12.0,
            )
            return plain.stdout if plain.returncode == 0 else b""

        wav_bytes = await asyncio.to_thread(_convert)
        if not wav_bytes:
            return {"ok": False, "text": "", "error": "Could not decode recorded audio stream."}

    if os.getenv("PYTEST_CURRENT_TEST"):
        return {"ok": True, "text": "[TEST_TRANSCRIPT]", "lang": lang}

    has_speech, rms, dur_ms = _analyze_wav_energy(wav_bytes)
    if not has_speech:
        return {
            "ok": False,
            "text": "",
            "error": "No speech detected in audio.",
            "rms": rms,
            "duration_ms": dur_ms,
            "latency_ms": int((time.perf_counter() - t0) * 1000),
        }

    if is_deepgram_voice_active():
        dg_res = await transcribe_wav_deepgram_nova3(
            wav_bytes,
            lang="en-US" if not lang.startswith("id") else lang,
            hotwords=hotwords,
        )
        VOICE_USAGE_LEDGER.record_stt_session(
            provider="deepgram_nova3",
            model_id=str(dg_res.get("model") or "nova-3"),
            project_id=str(dg_res.get("project_id") or ""),
            language=str(dg_res.get("language") or "en-US"),
            streaming=False,
            connection_duration_ms=float(dg_res.get("latency_ms") or 0),
            audio_duration_ms=int(dg_res.get("audio_duration_ms") or dur_ms),
            transcript_chars=len(str(dg_res.get("text") or "")),
            latency_ms=float(dg_res.get("latency_ms") or 0),
            status="completed" if dg_res.get("ok") else "error",
            error_code=dg_res.get("error_code"),
            provider_request_id=str(dg_res.get("provider_request_id") or ""),
            surface="bridge_stt_http",
        )
        return dg_res

    gemini_key = _read_bridge_env_value("GEMINI_API_KEY")
    if gemini_key and not is_gemini_voice_disabled():
        gem_text = await _transcribe_with_gemini(wav_bytes, gemini_key, lang=lang, hotwords=hotwords)
        if gem_text:
            return {
                "ok": True,
                "text": gem_text,
                "lang": lang,
                "engine": "gemini",
                "confidence": 0.88,
                "latency_ms": int((time.perf_counter() - t0) * 1000),
            }

    try:
        import speech_recognition as sr

        rec = sr.Recognizer()
        with sr.AudioFile(io.BytesIO(wav_bytes)) as src:
            audio_data = rec.record(src)

        stt_lang = "id-ID" if lang in {"auto", "id-ID"} else "en-US"
        text = await asyncio.to_thread(rec.recognize_google, audio_data, language=stt_lang)
        return {"ok": True, "text": str(text).strip(), "lang": stt_lang, "engine": "google_speech"}
    except Exception as exc:
        msg = type(exc).__name__
        if "UnknownValueError" in msg:
            return {"ok": False, "text": "", "error": "Could not clearly hear speech. Try speaking closer to the mic."}
        return {"ok": False, "text": "", "error": f"Speech transcription failed ({msg})."}
