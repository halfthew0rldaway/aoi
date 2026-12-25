"""
Provider-Abstracted Cloud-First Real-Time STT Layer for AOI / Friday.

Implements a uniform `SttProvider` contract across:
- Deepgram Nova-3 (persistent WebSocket streaming + HTTP batch fallback, ID/EN multilingual)
- Groq Whisper Large V3 Turbo (ultra-fast HTTP final transcription, ~$0.04/hr, 0% local GPU)
- Gemini Flash STT (already configured via GEMINI_API_KEY, strong ID-EN code-switching)

Security & Privacy:
- All provider API keys remain strictly server-side in AOI Bridge `.env` (never exposed to desktop UI).
- Respects `privacy_mode` (`cloud_first`, `hybrid`, `local_only`, `offline_only`).
- Silence / low-energy WAV pre-check prevents hallucinated transcripts and wasted cloud billing.
"""

from __future__ import annotations

import abc
import asyncio
import json
import os
import time
import urllib.parse
from dataclasses import asdict, dataclass, field
from typing import Any, AsyncIterator

import httpx

from deepgram_voice import (
    DeepgramNova3TranscriptAccumulator,
    build_deepgram_keyterms,
    build_deepgram_listen_params,
    get_deepgram_api_key,
    get_deepgram_project_id,
    is_deepgram_voice_active,
    is_gemini_voice_disabled,
)
from voice_engine import (
    _analyze_wav_energy,
    _clean_stt_transcript,
    _read_bridge_env_value,
    _transcribe_with_gemini,
)
from voice_usage_ledger import VOICE_USAGE_LEDGER


@dataclass
class SttCapabilities:
    provider_id: str
    display_name: str
    model: str
    supports_streaming: bool
    supports_interim: bool
    supports_multilingual_id_en: bool
    requires_local_gpu: bool
    estimated_cost_per_hour_usd: float
    configured: bool
    tier_kind: str = "sustainable_free_tier"  # "sustainable_free_tier" | "promotional_credit" | "paid"
    max_rpd_free: int | None = None
    max_audio_sec_per_day_free: int | None = None


class SttQuotaTracker:
    """In-memory per-day request, audio-duration, latency & HTTP 429 cooldown tracker."""

    def __init__(self) -> None:
        self._day = time.strftime("%Y-%m-%d", time.gmtime())
        self._stats: dict[str, dict[str, Any]] = {}

    def _roll_day(self) -> None:
        today = time.strftime("%Y-%m-%d", time.gmtime())
        if today != self._day:
            self._day = today
            self._stats.clear()

    def _bucket(self, provider_id: str) -> dict[str, Any]:
        self._roll_day()
        return self._stats.setdefault(
            provider_id,
            {
                "requests_today": 0,
                "audio_seconds_today": 0.0,
                "cooldown_until": 0.0,
                "rate_limit_hits": 0,
                "last_latency_ms": None,
                "disabled": False,
            },
        )

    def set_disabled(self, provider_id: str, disabled: bool) -> None:
        self._bucket(provider_id)["disabled"] = bool(disabled)

    def can_use(self, caps: SttCapabilities, *, now_mono: float | None = None) -> tuple[bool, str | None]:
        b = self._bucket(caps.provider_id)
        if b["disabled"]:
            return False, "provider_disabled"
        now = time.monotonic() if now_mono is None else now_mono
        if now < float(b["cooldown_until"]):
            return False, "rate_limited_cooldown"
        if caps.max_rpd_free is not None and int(b["requests_today"]) >= caps.max_rpd_free:
            return False, "daily_request_quota_exhausted"
        if caps.max_audio_sec_per_day_free is not None and float(b["audio_seconds_today"]) >= caps.max_audio_sec_per_day_free:
            return False, "daily_audio_quota_exhausted"
        return True, None

    def record_result(
        self,
        provider_id: str,
        *,
        audio_duration_ms: int = 0,
        latency_ms: int = 0,
        rate_limited: bool = False,
        cooldown_sec: float = 90.0,
    ) -> None:
        b = self._bucket(provider_id)
        b["requests_today"] = int(b["requests_today"]) + 1
        b["audio_seconds_today"] = round(float(b["audio_seconds_today"]) + max(0.0, audio_duration_ms / 1000.0), 2)
        if latency_ms > 0:
            b["last_latency_ms"] = int(latency_ms)
        if rate_limited:
            b["rate_limit_hits"] = int(b["rate_limit_hits"]) + 1
            b["cooldown_until"] = time.monotonic() + max(5.0, cooldown_sec)

    def snapshot(self, caps: SttCapabilities) -> dict[str, Any]:
        b = self._bucket(caps.provider_id)
        usable, reason = self.can_use(caps)
        return {
            "requests_today": b["requests_today"],
            "audio_seconds_today": b["audio_seconds_today"],
            "rate_limit_hits": b["rate_limit_hits"],
            "last_latency_ms": b["last_latency_ms"],
            "disabled": b["disabled"],
            "usable": usable,
            "unavailable_reason": reason,
        }


_GLOBAL_STT_QUOTA = SttQuotaTracker()


@dataclass
class SttTranscriptEvent:
    ok: bool
    provider: str
    model: str
    raw_transcript: str = ""
    final_transcript: str = ""
    partial_transcript: str = ""
    is_final: bool = True
    language: str = "unknown"
    confidence: float | None = None
    words: list[dict[str, Any]] = field(default_factory=list)
    connection_state: str = "closed"
    error: str | None = None
    latency_ms: int = 0
    first_partial_ms: int | None = None
    audio_duration_ms: int = 0
    used_fallback: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class SttProvider(abc.ABC):
    """Unified STT provider contract."""

    provider_id: str = "base"
    display_name: str = "Base STT"
    model: str = ""

    @abc.abstractmethod
    async def connect(self, *, lang: str = "auto", hotwords: str = "") -> bool:
        ...

    @abc.abstractmethod
    async def disconnect(self) -> None:
        ...

    @abc.abstractmethod
    async def send_audio(self, audio_bytes: bytes) -> None:
        ...

    @abc.abstractmethod
    async def receive_partial(self) -> SttTranscriptEvent | None:
        ...

    @abc.abstractmethod
    async def receive_final(self) -> SttTranscriptEvent:
        ...

    @abc.abstractmethod
    async def cancel(self) -> None:
        ...

    @abc.abstractmethod
    async def health_check(self) -> dict[str, Any]:
        ...

    @abc.abstractmethod
    def get_capabilities(self) -> SttCapabilities:
        ...


class DeepgramNova3Provider(SttProvider):
    """Deepgram Nova-3 Multilingual adapter (persistent WebSocket streaming + HTTP batch)."""

    provider_id = "deepgram_nova3"
    display_name = "Deepgram Nova-3 (Streaming)"
    model = "nova-3"

    def __init__(self, api_key: str | None = None) -> None:
        self._api_key = (api_key if api_key is not None else get_deepgram_api_key()).strip()
        self._ws: Any = None
        self._state = "disconnected"
        self._lang = "en-US"
        self._hotwords = ""
        self._keyterms: list[str] = []
        self._buf = bytearray()
        self._connected_at = 0.0
        self._first_partial_ms: int | None = None
        self._last_partial = ""
        self._final_segments: list[str] = []
        self._last_confidence: float | None = None
        self._last_language = "en-US"
        self._last_words: list[dict[str, Any]] = []
        self._acc = DeepgramNova3TranscriptAccumulator()
        self._provider_request_id = ""
        self._provider_duration_ms = 0

    def get_capabilities(self) -> SttCapabilities:
        return SttCapabilities(
            provider_id=self.provider_id,
            display_name=self.display_name,
            model=self.model,
            supports_streaming=True,
            supports_interim=True,
            supports_multilingual_id_en=True,
            requires_local_gpu=False,
            estimated_cost_per_hour_usd=0.348,  # $0.0058/min multilingual streaming
            configured=bool(self._api_key),
            tier_kind="promotional_credit",  # $200 one-time credit — NOT a permanent free tier!
            max_rpd_free=None,
            max_audio_sec_per_day_free=None,
        )

    async def health_check(self) -> dict[str, Any]:
        return {
            "provider": self.provider_id,
            "configured": bool(self._api_key),
            "streaming": True,
            "state": self._state,
        }

    async def connect(self, *, lang: str = "en-US", hotwords: str = "") -> bool:
        self._buf.clear()
        self._final_segments.clear()
        self._acc.reset_utterance()
        self._last_partial = ""
        self._first_partial_ms = None
        self._provider_request_id = ""
        self._provider_duration_ms = 0
        self._hotwords = hotwords
        self._keyterms = build_deepgram_keyterms(hotwords_csv=hotwords)
        self._lang = "multi" if lang.startswith("id") else "en-US"
        self._last_language = self._lang
        self._connected_at = time.perf_counter()
        if not self._api_key:
            self._state = "unconfigured"
            return False
        try:
            import websockets  # type: ignore

            params = urllib.parse.urlencode(
                build_deepgram_listen_params(
                    model=self.model,
                    language=self._lang,
                    streaming=True,
                    keyterms=self._keyterms,
                )
            )
            url = f"wss://api.deepgram.com/v1/listen?{params}"
            self._ws = await websockets.connect(
                url,
                additional_headers={"Authorization": f"Token {self._api_key}"},
                open_timeout=5.0,
                ping_interval=10.0,
            )
            self._state = "connected"
            return True
        except Exception:
            self._ws = None
            self._state = "http_fallback"
            return True

    async def send_audio(self, audio_bytes: bytes) -> None:
        if not audio_bytes:
            return
        self._buf.extend(audio_bytes)
        if self._ws is not None:
            try:
                await self._ws.send(audio_bytes)
            except Exception:
                self._ws = None
                self._state = "http_fallback"

    async def receive_partial(self) -> SttTranscriptEvent | None:
        if self._ws is None:
            return None
        try:
            raw = await asyncio.wait_for(self._ws.recv(), timeout=0.05)
            data = json.loads(raw) if isinstance(raw, (str, bytes)) else {}
            upd = self._acc.feed_message(data)
            if upd is None:
                return None
            if upd.event_kind == "metadata":
                self._provider_request_id = str(upd.provider_metadata.get("request_id") or self._provider_request_id)
                dur_s = upd.provider_metadata.get("duration_sec")
                if isinstance(dur_s, (int, float)) and dur_s > 0:
                    self._provider_duration_ms = int(round(dur_s * 1000.0))
                return None
            if upd.event_kind == "vad_speech_started":
                return None
            if upd.confidence is not None:
                self._last_confidence = upd.confidence
            if upd.words:
                self._last_words = upd.words
            if upd.raw_transcript:
                if self._first_partial_ms is None:
                    self._first_partial_ms = int((time.perf_counter() - self._connected_at) * 1000)
                self._last_partial = upd.raw_transcript
                if upd.event_kind == "utterance_final":
                    self._final_segments.append(upd.full_utterance)
                return SttTranscriptEvent(
                    ok=True,
                    provider=self.provider_id,
                    model=self.model,
                    raw_transcript=upd.raw_transcript,
                    partial_transcript=upd.raw_transcript,
                    final_transcript=upd.full_utterance if upd.speech_final else "",
                    is_final=upd.speech_final,
                    language=self._last_language,
                    confidence=self._last_confidence,
                    words=self._last_words,
                    connection_state=self._state,
                    first_partial_ms=self._first_partial_ms,
                )
        except asyncio.TimeoutError:
            return None
        except Exception:
            return None
        return None

    async def receive_final(self) -> SttTranscriptEvent:
        t0 = time.perf_counter()
        if not self._api_key:
            return SttTranscriptEvent(
                ok=False,
                provider=self.provider_id,
                model=self.model,
                connection_state="unconfigured",
                error="DEEPGRAM_API_KEY not configured on AOI Bridge.",
            )

        # If streaming WebSocket is live, finalize cleanly
        if self._ws is not None:
            try:
                await self._ws.send(json.dumps({"type": "CloseStream"}))
                end_deadline = time.perf_counter() + 1.2
                while time.perf_counter() < end_deadline:
                    ev = await self.receive_partial()
                    if ev is None:
                        break
            except Exception:
                pass
            finally:
                await self.disconnect()
            final_text = _clean_stt_transcript(" ".join(self._final_segments) or self._last_partial)
            if final_text:
                return SttTranscriptEvent(
                    ok=True,
                    provider=self.provider_id,
                    model=self.model,
                    raw_transcript=final_text,
                    final_transcript=final_text,
                    partial_transcript=final_text,
                    is_final=True,
                    language=self._last_language,
                    confidence=self._last_confidence,
                    words=self._last_words,
                    connection_state="closed",
                    latency_ms=int((time.perf_counter() - t0) * 1000),
                    first_partial_ms=self._first_partial_ms,
                )

        # HTTP batch transcription fallback (WAV)
        wav = bytes(self._buf)
        if not wav:
            return SttTranscriptEvent(ok=False, provider=self.provider_id, model=self.model, error="Empty audio buffer.")
        has_speech, _rms, dur_ms = _analyze_wav_energy(wav)
        if not has_speech:
            return SttTranscriptEvent(
                ok=False,
                provider=self.provider_id,
                model=self.model,
                error="No speech detected in audio.",
                audio_duration_ms=dur_ms,
                latency_ms=int((time.perf_counter() - t0) * 1000),
            )

        params = urllib.parse.urlencode(
            build_deepgram_listen_params(
                model=self.model,
                language=self._lang,
                streaming=False,
                keyterms=self._keyterms or build_deepgram_keyterms(hotwords_csv=self._hotwords),
            )
        )
        try:
            async with httpx.AsyncClient(timeout=12.0) as client:
                resp = await client.post(
                    f"https://api.deepgram.com/v1/listen?{params}",
                    headers={
                        "Authorization": f"Token {self._api_key}",
                        "Content-Type": "audio/wav",
                    },
                    content=wav,
                )
            if resp.status_code != 200:
                VOICE_USAGE_LEDGER.record_stt_session(
                    provider=self.provider_id,
                    model_id=self.model,
                    project_id=resp.headers.get("dg-project-id") or get_deepgram_project_id(),
                    language=self._lang,
                    streaming=False,
                    connection_duration_ms=int((time.perf_counter() - t0) * 1000),
                    audio_duration_ms=dur_ms,
                    latency_ms=int((time.perf_counter() - t0) * 1000),
                    status="error",
                    error_code=f"http_{resp.status_code}",
                    provider_request_id=resp.headers.get("dg-request-id") or "",
                )
                return SttTranscriptEvent(
                    ok=False,
                    provider=self.provider_id,
                    model=self.model,
                    error=f"Deepgram HTTP {resp.status_code}",
                    latency_ms=int((time.perf_counter() - t0) * 1000),
                )
            data = resp.json()
            meta = data.get("metadata") or {}
            alt = ((((data.get("results") or {}).get("channels") or [{}])[0]).get("alternatives") or [{}])[0]
            txt = _clean_stt_transcript(str(alt.get("transcript") or ""))
            conf = float(alt["confidence"]) if isinstance(alt.get("confidence"), (int, float)) else None
            eff_dur_ms = int(round(float(meta.get("duration") or 0.0) * 1000.0)) or dur_ms
            lat_ms = int((time.perf_counter() - t0) * 1000)
            VOICE_USAGE_LEDGER.record_stt_session(
                provider=self.provider_id,
                model_id=self.model,
                project_id=resp.headers.get("dg-project-id") or get_deepgram_project_id(),
                language=self._lang,
                streaming=False,
                connection_duration_ms=lat_ms,
                audio_duration_ms=eff_dur_ms,
                transcript_chars=len(txt),
                latency_ms=lat_ms,
                status="completed" if txt else "empty",
                provider_request_id=resp.headers.get("dg-request-id") or str(meta.get("request_id") or ""),
            )
            return SttTranscriptEvent(
                ok=bool(txt),
                provider=self.provider_id,
                model=self.model,
                raw_transcript=txt,
                final_transcript=txt,
                partial_transcript=txt,
                is_final=True,
                language=self._lang,
                confidence=conf,
                words=alt.get("words") if isinstance(alt.get("words"), list) else [],
                connection_state="closed",
                error=None if txt else "Could not recognize clear speech.",
                latency_ms=lat_ms,
                audio_duration_ms=eff_dur_ms,
            )
        except Exception as exc:
            return SttTranscriptEvent(
                ok=False,
                provider=self.provider_id,
                model=self.model,
                error=f"Deepgram request failed: {type(exc).__name__}",
                latency_ms=int((time.perf_counter() - t0) * 1000),
            )

    async def cancel(self) -> None:
        self._buf.clear()
        await self.disconnect()

    async def disconnect(self) -> None:
        if self._ws is not None:
            try:
                await self._ws.close()
            except Exception:
                pass
            self._ws = None
        self._state = "disconnected"


class GroqWhisperProvider(SttProvider):
    """Groq Whisper Large V3 Turbo HTTP adapter (ultra-fast final transcription, ~$0.04/hr)."""

    provider_id = "groq_whisper_turbo"
    display_name = "Groq Whisper Large V3 Turbo"
    model = "whisper-large-v3-turbo"

    def __init__(self, api_key: str | None = None) -> None:
        self._api_key = (api_key if api_key is not None else _read_bridge_env_value("GROQ_API_KEY")).strip()
        self._buf = bytearray()
        self._lang = "auto"
        self._hotwords = ""
        self._state = "disconnected"

    def get_capabilities(self) -> SttCapabilities:
        return SttCapabilities(
            provider_id=self.provider_id,
            display_name=self.display_name,
            model=self.model,
            supports_streaming=False,  # HTTP batch only — never falsely claim streaming!
            supports_interim=False,
            supports_multilingual_id_en=True,
            requires_local_gpu=False,
            estimated_cost_per_hour_usd=0.04,
            configured=bool(self._api_key),
            tier_kind="sustainable_free_tier",
            max_rpd_free=100,
            max_audio_sec_per_day_free=7200,  # 2 hrs/day free tier cap
        )

    async def health_check(self) -> dict[str, Any]:
        return {
            "provider": self.provider_id,
            "configured": bool(self._api_key),
            "streaming": False,
            "state": self._state,
        }

    async def connect(self, *, lang: str = "auto", hotwords: str = "") -> bool:
        self._buf.clear()
        self._lang = lang
        self._hotwords = hotwords
        self._state = "ready" if self._api_key else "unconfigured"
        return bool(self._api_key)

    async def send_audio(self, audio_bytes: bytes) -> None:
        if audio_bytes:
            self._buf.extend(audio_bytes)

    async def receive_partial(self) -> SttTranscriptEvent | None:
        return None  # Groq Whisper API is HTTP final-only

    async def receive_final(self) -> SttTranscriptEvent:
        t0 = time.perf_counter()
        if not self._api_key:
            return SttTranscriptEvent(
                ok=False,
                provider=self.provider_id,
                model=self.model,
                connection_state="unconfigured",
                error="GROQ_API_KEY not configured on AOI Bridge.",
            )
        wav = bytes(self._buf)
        if not wav:
            return SttTranscriptEvent(ok=False, provider=self.provider_id, model=self.model, error="Empty audio buffer.")
        has_speech, _rms, dur_ms = _analyze_wav_energy(wav)
        if not has_speech:
            return SttTranscriptEvent(
                ok=False,
                provider=self.provider_id,
                model=self.model,
                error="No speech detected in audio.",
                audio_duration_ms=dur_ms,
                latency_ms=int((time.perf_counter() - t0) * 1000),
            )

        form_data: dict[str, Any] = {
            "model": self.model,
            "response_format": "verbose_json",
            "temperature": "0",
        }
        if self._lang.startswith("id"):
            form_data["language"] = "id"
        elif self._lang.startswith("en"):
            form_data["language"] = "en"
        if self._hotwords:
            form_data["prompt"] = f"Terms: {self._hotwords[:220]}"

        try:
            async with httpx.AsyncClient(timeout=12.0) as client:
                resp = await client.post(
                    "https://api.groq.com/openai/v1/audio/transcriptions",
                    headers={"Authorization": f"Bearer {self._api_key}"},
                    data=form_data,
                    files={"file": ("speech.wav", wav, "audio/wav")},
                )
            if resp.status_code != 200:
                return SttTranscriptEvent(
                    ok=False,
                    provider=self.provider_id,
                    model=self.model,
                    error=f"Groq HTTP {resp.status_code}",
                    latency_ms=int((time.perf_counter() - t0) * 1000),
                )
            data = resp.json()
            txt = _clean_stt_transcript(str(data.get("text") or ""))
            lang_out = str(data.get("language") or self._lang)
            segs = data.get("segments") if isinstance(data.get("segments"), list) else []
            # Reject high no_speech_prob silence hallucinations
            if segs:
                avg_nsp = sum(float(s.get("no_speech_prob", 0.0)) for s in segs) / len(segs)
                if avg_nsp > 0.78 and len(txt.split()) <= 3:
                    txt = ""
            return SttTranscriptEvent(
                ok=bool(txt),
                provider=self.provider_id,
                model=self.model,
                raw_transcript=txt,
                final_transcript=txt,
                partial_transcript=txt,
                is_final=True,
                language=lang_out,
                confidence=0.92 if txt else 0.0,
                words=segs,
                connection_state="closed",
                error=None if txt else "Could not recognize clear speech.",
                latency_ms=int((time.perf_counter() - t0) * 1000),
                audio_duration_ms=dur_ms,
            )
        except Exception as exc:
            return SttTranscriptEvent(
                ok=False,
                provider=self.provider_id,
                model=self.model,
                error=f"Groq request failed: {type(exc).__name__}",
                latency_ms=int((time.perf_counter() - t0) * 1000),
            )

    async def cancel(self) -> None:
        self._buf.clear()
        self._state = "cancelled"

    async def disconnect(self) -> None:
        self._buf.clear()
        self._state = "disconnected"


class GeminiFlashSttProvider(SttProvider):
    """Gemini 2.5 Flash HTTP audio transcription adapter (reuses existing GEMINI_API_KEY)."""

    provider_id = "gemini_flash"
    display_name = "Gemini 2.5 Flash STT"
    model = "gemini-2.5-flash"

    def __init__(self, api_key: str | None = None) -> None:
        self._api_key = (api_key if api_key is not None else _read_bridge_env_value("GEMINI_API_KEY")).strip()
        self._buf = bytearray()
        self._lang = "auto"
        self._hotwords = ""
        self._state = "disconnected"

    def get_capabilities(self) -> SttCapabilities:
        return SttCapabilities(
            provider_id=self.provider_id,
            display_name=self.display_name,
            model=_read_bridge_env_value("GEMINI_STT_MODEL") or self.model,
            supports_streaming=False,
            supports_interim=False,
            supports_multilingual_id_en=True,
            requires_local_gpu=False,
            estimated_cost_per_hour_usd=0.072,  # ~32 audio tokens/sec * $0.60/1M audio input tokens
            configured=bool(self._api_key),
            tier_kind="sustainable_free_tier",
            max_rpd_free=500,  # conservative guard for dynamic AI Studio Flash free tier
            max_audio_sec_per_day_free=None,
        )

    async def health_check(self) -> dict[str, Any]:
        return {
            "provider": self.provider_id,
            "configured": bool(self._api_key),
            "streaming": False,
            "state": self._state,
        }

    async def connect(self, *, lang: str = "auto", hotwords: str = "") -> bool:
        self._buf.clear()
        self._lang = lang
        self._hotwords = hotwords
        self._state = "ready" if self._api_key else "unconfigured"
        return bool(self._api_key)

    async def send_audio(self, audio_bytes: bytes) -> None:
        if audio_bytes:
            self._buf.extend(audio_bytes)

    async def receive_partial(self) -> SttTranscriptEvent | None:
        return None

    async def receive_final(self) -> SttTranscriptEvent:
        t0 = time.perf_counter()
        if not self._api_key:
            return SttTranscriptEvent(
                ok=False,
                provider=self.provider_id,
                model=self.model,
                connection_state="unconfigured",
                error="GEMINI_API_KEY not configured on AOI Bridge.",
            )
        wav = bytes(self._buf)
        if not wav:
            return SttTranscriptEvent(ok=False, provider=self.provider_id, model=self.model, error="Empty audio buffer.")
        has_speech, _rms, dur_ms = _analyze_wav_energy(wav)
        if not has_speech:
            return SttTranscriptEvent(
                ok=False,
                provider=self.provider_id,
                model=self.model,
                error="No speech detected in audio.",
                audio_duration_ms=dur_ms,
                latency_ms=int((time.perf_counter() - t0) * 1000),
            )
        txt = await _transcribe_with_gemini(wav, self._api_key, lang=self._lang, hotwords=self._hotwords)
        return SttTranscriptEvent(
            ok=bool(txt),
            provider=self.provider_id,
            model=self.get_capabilities().model,
            raw_transcript=txt or "",
            final_transcript=txt or "",
            partial_transcript=txt or "",
            is_final=True,
            language=self._lang,
            confidence=0.88 if txt else 0.0,
            connection_state="closed",
            error=None if txt else "Could not recognize clear speech.",
            latency_ms=int((time.perf_counter() - t0) * 1000),
            audio_duration_ms=dur_ms,
        )

    async def cancel(self) -> None:
        self._buf.clear()
        self._state = "cancelled"

    async def disconnect(self) -> None:
        self._buf.clear()
        self._state = "disconnected"


class CloudSttRouter:
    """Routes cloud STT requests across approved free-tier providers with hard quota protection."""

    def __init__(self, quota_tracker: SttQuotaTracker | None = None) -> None:
        self.quota = quota_tracker or _GLOBAL_STT_QUOTA
        self.providers: dict[str, SttProvider] = {
            "groq_whisper_turbo": GroqWhisperProvider(),
            "gemini_flash": GeminiFlashSttProvider(),
            "deepgram_nova3": DeepgramNova3Provider(),
        }

    def list_capabilities(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for p in self.providers.values():
            caps = p.get_capabilities()
            out.append({**asdict(caps), "quota": self.quota.snapshot(caps)})
        return out

    def _ordered_chain(
        self,
        preferred: str = "auto",
        *,
        allow_promotional_credit: bool = False,
    ) -> tuple[list[SttProvider], list[str]]:
        pref = (preferred or "auto").strip().lower()
        aliases = {
            "groq": "groq_whisper_turbo",
            "groq_whisper_turbo": "groq_whisper_turbo",
            "gemini": "gemini_flash",
            "gemini_flash": "gemini_flash",
            "deepgram": "deepgram_nova3",
            "deepgram_nova3": "deepgram_nova3",
        }
        dg_active = is_deepgram_voice_active()
        gem_disabled = is_gemini_voice_disabled()

        # When Deepgram migration is active: Deepgram Nova-3 is primary and Gemini STT is disabled!
        if dg_active:
            order = ["deepgram_nova3", "groq_whisper_turbo"]
        else:
            order = ["groq_whisper_turbo", "gemini_flash", "deepgram_nova3"]
        if pref in aliases:
            chosen = aliases[pref]
            if not (chosen == "gemini_flash" and gem_disabled):
                order = [chosen] + [k for k in order if k != chosen]

        selected: list[SttProvider] = []
        skipped_reasons: list[str] = []
        if gem_disabled:
            skipped_reasons.append("gemini_flash:disabled_temporarily")
        for key in order:
            if key == "gemini_flash" and gem_disabled:
                continue
            prov = self.providers[key]
            caps = prov.get_capabilities()
            if not caps.configured:
                continue
            if (
                caps.tier_kind != "sustainable_free_tier"
                and not allow_promotional_credit
                and not (dg_active and key == "deepgram_nova3")
            ):
                skipped_reasons.append(f"{key}:requires_explicit_promotional_or_paid_approval")
                continue
            usable, reason = self.quota.can_use(caps)
            if not usable:
                skipped_reasons.append(f"{key}:{reason}")
                continue
            selected.append(prov)
        return selected, skipped_reasons

    async def transcribe_wav(
        self,
        wav_bytes: bytes,
        *,
        lang: str = "auto",
        hotwords: str = "",
        preferred_provider: str = "auto",
        privacy_mode: str = "cloud_first",
        allow_promotional_credit: bool = False,
    ) -> SttTranscriptEvent:
        mode = (privacy_mode or "cloud_first").strip().lower()
        if mode in ("local_only", "offline_only"):
            return SttTranscriptEvent(
                ok=False,
                provider="blocked_by_privacy_mode",
                model="",
                error=f"Cloud STT disabled by privacy_mode='{mode}'.",
            )
        chain, skipped = self._ordered_chain(
            preferred_provider,
            allow_promotional_credit=allow_promotional_credit,
        )
        if not chain:
            is_quota = any("quota" in r or "rate_limited" in r for r in skipped)
            return SttTranscriptEvent(
                ok=False,
                provider="quota_exhausted" if is_quota else "none",
                model="",
                error=(
                    f"quota_exhausted: {'; '.join(skipped)}"
                    if is_quota
                    else "No approved free-tier cloud STT provider is configured on AOI Bridge."
                ),
            )

        last_err: SttTranscriptEvent | None = None
        for idx, prov in enumerate(chain):
            await prov.connect(lang=lang, hotwords=hotwords)
            await prov.send_audio(wav_bytes)
            ev = await prov.receive_final()
            await prov.disconnect()
            is_429 = "429" in str(ev.error or "") or "rate" in str(ev.error or "").lower()
            if ev.error != "No speech detected in audio.":
                self.quota.record_result(
                    prov.provider_id,
                    audio_duration_ms=ev.audio_duration_ms,
                    latency_ms=ev.latency_ms,
                    rate_limited=is_429,
                )
            if ev.ok:
                ev.used_fallback = idx > 0
                return ev
            last_err = ev
            # Do not retry silence across multiple cloud providers!
            if ev.error == "No speech detected in audio.":
                return ev
        return last_err or SttTranscriptEvent(ok=False, provider="none", model="", error="All cloud STT providers failed.")
