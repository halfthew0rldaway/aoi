"""Provider-Aware TTS Engine for the Friday Local Voice Daemon (Deepgram Flux Jess/Sienna + Reversible Rollback).

- When `FRIDAY_VOICE_PROVIDER == "deepgram"` (temporary Gemini shutdown):
  * Uses Deepgram Flux TTS (`/v2/speak`: `flux-jess-en` or `flux-sienna-en`) via `bridge/voice_engine.py`
    (`stream_active_tts_pcm` / `synthesize_speech_with_meta` / `cancel_active_tts`) with ~340ms TTFA,
    24 kHz linear16 PCM streaming, native WebSocket `Interrupt` cancellation, separated caching, and
    `VOICE_USAGE_LEDGER` accounting.
  * NEVER invokes Gemini Aoede or falls back to Gemini, Edge TTS, or Windows SAPI.
- When rolled back (`FRIDAY_VOICE_PROVIDER == "gemini"`):
  * Delegates cleanly back to AOI's Gemini Aoede (`/api/voice/tts`) without code changes.
"""
from __future__ import annotations

import asyncio
import os
import sys
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, AsyncIterator

import httpx

_BRIDGE_DIR = Path(__file__).resolve().parents[3] / "bridge"
if str(_BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(_BRIDGE_DIR))

from deepgram_voice import (  # noqa: E402
    get_voice_provider_status,
    is_deepgram_voice_active,
    resolve_deepgram_tts_voice,
)
from voice_engine import (  # noqa: E402
    cancel_active_tts,
    stream_active_tts_pcm,
    synthesize_speech_with_meta,
)

CANONICAL_VOICE_ID = "deepgram:jess"
CANONICAL_VOICE_NAME = "Jess"
CANONICAL_LANGUAGE = "en-US"


@dataclass(frozen=True)
class TTSResult:
    audio_bytes: bytes
    media_type: str
    engine: str
    voice_id: str
    elapsed_ms: float
    cached: bool = False
    error: str | None = None
    provider: str = "deepgram"
    model: str = "flux-jess-en"
    request_id: str = ""


class LocalEnglishTTSEngine:
    """Routes daemon TTS strictly through active canonical provider (Deepgram Flux Jess/Sienna or Gemini rollback)."""

    def __init__(
        self,
        *,
        default_voice: str = CANONICAL_VOICE_ID,
        cache_size: int = 32,
        aoi_base_url: str | None = None,
        aoi_token: str | None = None,
    ) -> None:
        self.default_voice = default_voice or CANONICAL_VOICE_ID
        self._aoi_base_url = (
            aoi_base_url
            or os.environ.get("FRIDAY_AOI_BASE_URL")
            or os.environ.get("AOI_BASE_URL")
            or "http://127.0.0.1:18890"
        ).rstrip("/")
        self._aoi_token = (
            aoi_token
            or os.environ.get("FRIDAY_API_TOKEN")
            or ""
        ).strip()
        self._cache: OrderedDict[str, tuple[bytes, str, str, str]] = OrderedDict()
        self._cache_size = max(4, cache_size)
        self._cancel_event = threading.Event()
        self._active_request_id: str = ""

    def configure_aoi(self, base_url: str | None = None, token: str | None = None) -> None:
        if base_url and base_url.strip():
            self._aoi_base_url = base_url.strip().rstrip("/")
        if token is not None:
            self._aoi_token = token.strip()

    def cancel(self) -> None:
        self._cancel_event.set()
        # Synchronously signal all active streaming TTS handles so daemon barge-in & Stop
        # abort active Deepgram/Gemini generation immediately (not just a no-op flag)!
        try:
            from voice_engine import cancel_active_tts_sync

            cancel_active_tts_sync(
                request_id=self._active_request_id,
                reason="daemon_barge_in_or_stop",
            )
        except Exception:
            pass

    async def cancel_async(
        self,
        *,
        request_id: str = "",
        response_id: str = "",
        reason: str = "user_interrupted",
        played_audio_duration_ms: int | None = None,
    ) -> dict[str, Any]:
        self._cancel_event.set()
        rid = request_id or self._active_request_id
        return await cancel_active_tts(
            request_id=rid,
            response_id=response_id,
            reason=reason,
            played_audio_duration_ms=played_audio_duration_ms,
        )

    def reset_cancel(self) -> None:
        self._cancel_event.clear()

    async def stream_pcm(
        self,
        text: str,
        *,
        voice_id: str | None = None,
        response_id: str = "",
        conversation_id: str = "",
        client_id: str = "desktop_daemon",
        intent_kind: str = "answer",
    ) -> tuple[AsyncIterator[bytes], dict[str, str]]:
        """Stream 24 kHz linear16 PCM directly via active provider (`deepgram` Flux Jess/Sienna)."""
        self._cancel_event.clear()
        pcm_stream, meta = await stream_active_tts_pcm(
            text,
            voice_id=voice_id or self.default_voice,
            response_id=response_id,
            conversation_id=conversation_id,
            client_id=client_id,
            surface="desktop_daemon",
            intent_kind=intent_kind,
        )
        self._active_request_id = meta.get("request_id", "")
        return pcm_stream, meta

    async def synthesize(
        self,
        text: str,
        *,
        voice_id: str | None = None,
        rate: float = 1.0,
        response_id: str = "",
    ) -> TTSResult:
        t0 = time.perf_counter()
        self._cancel_event.clear()
        clean = " ".join((text or "").split()).strip()[:1200]
        if not clean:
            return TTSResult(b"", "audio/wav", "none", self.default_voice, 0.0, False)

        # When Deepgram is active, synthesize directly via canonical Deepgram Flux TTS (ZERO Gemini calls!)
        if is_deepgram_voice_active():
            dg_voice = resolve_deepgram_tts_voice(voice_id or self.default_voice)
            try:
                wav_bytes, mime, meta = await synthesize_speech_with_meta(
                    clean,
                    voice_id=dg_voice["voice_id"],
                    rate=rate,
                    response_id=response_id,
                    surface="miniskydive_daemon",
                )
                if self._cancel_event.is_set():
                    return TTSResult(
                        b"",
                        "audio/wav",
                        "cancelled",
                        dg_voice["voice_id"],
                        round((time.perf_counter() - t0) * 1000.0, 1),
                        False,
                        provider="deepgram",
                        model=dg_voice["model"],
                        request_id=meta.get("request_id", ""),
                    )
                return TTSResult(
                    wav_bytes,
                    mime,
                    dg_voice["tts_provider"],
                    meta.get("voice_id") or dg_voice["voice_id"],
                    round((time.perf_counter() - t0) * 1000.0, 1),
                    meta.get("cached") == "1",
                    provider="deepgram",
                    model=meta.get("model") or dg_voice["model"],
                    request_id=meta.get("request_id", ""),
                )
            except Exception as exc:
                return TTSResult(
                    b"",
                    "audio/wav",
                    "unavailable",
                    dg_voice["voice_id"],
                    round((time.perf_counter() - t0) * 1000.0, 1),
                    False,
                    error=str(exc),
                    provider="deepgram",
                    model=dg_voice["model"],
                )

        # Rollback path (`FRIDAY_VOICE_PROVIDER=gemini`): delegate to AOI Gemini Aoede service
        cache_key = f"gemini:Aoede:{clean}"
        cached = self._cache.get(cache_key)
        if cached is not None:
            self._cache.move_to_end(cache_key)
            return TTSResult(
                cached[0],
                cached[1],
                "gemini",
                "gemini:Aoede",
                round((time.perf_counter() - t0) * 1000.0, 1),
                True,
                provider="gemini",
                model=cached[3],
            )

        headers: dict[str, str] = {"Content-Type": "application/json"}
        if self._aoi_token:
            headers["Authorization"] = f"Bearer {self._aoi_token}"

        payload = {
            "text": clean,
            "lang": "en-GB",
            "voice_id": "gemini:Aoede",
            "rate": round(max(0.75, min(1.5, float(rate))), 2),
            "response_id": response_id,
            "surface": "miniskydive_daemon",
        }
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                resp = await client.post(
                    f"{self._aoi_base_url}/api/voice/tts",
                    json=payload,
                    headers=headers,
                )
            if self._cancel_event.is_set():
                return TTSResult(
                    b"",
                    "audio/wav",
                    "cancelled",
                    "gemini:Aoede",
                    round((time.perf_counter() - t0) * 1000.0, 1),
                    False,
                    provider="gemini",
                )
            if resp.status_code == 200 and len(resp.content) > 64:
                mime = (resp.headers.get("content-type") or "audio/wav").split(";")[0].strip()
                mod = resp.headers.get("X-Friday-Voice-Model") or "gemini-3.8-flash-lite-tts"
                self._cache_put(cache_key, (resp.content, mime, "gemini", mod))
                return TTSResult(
                    resp.content,
                    mime,
                    "gemini",
                    "gemini:Aoede",
                    round((time.perf_counter() - t0) * 1000.0, 1),
                    False,
                    provider="gemini",
                    model=mod,
                )
            return TTSResult(
                b"",
                "audio/wav",
                "unavailable",
                "gemini:Aoede",
                round((time.perf_counter() - t0) * 1000.0, 1),
                False,
                error=f"Gemini Aoede TTS unavailable (HTTP {resp.status_code})",
                provider="gemini",
            )
        except Exception as exc:
            return TTSResult(
                b"",
                "audio/wav",
                "unavailable",
                "gemini:Aoede",
                round((time.perf_counter() - t0) * 1000.0, 1),
                False,
                error=f"AOI Gemini Aoede TTS unreachable ({type(exc).__name__})",
                provider="gemini",
            )

    def _cache_put(self, key: str, val: tuple[bytes, str, str, str]) -> None:
        self._cache[key] = val
        if len(self._cache) > self._cache_size:
            self._cache.popitem(last=False)

    def status(self) -> dict[str, Any]:
        pstat = get_voice_provider_status()
        if pstat["voice_provider"] == "deepgram":
            dg = resolve_deepgram_tts_voice(self.default_voice)
            return {
                "primary": dg["tts_provider"],
                "provider": "deepgram",
                "tts_provider": dg["tts_provider"],
                "voice_name": dg["voice_name"],
                "default_voice": dg["voice_id"],
                "model": dg["model"],
                "language": dg["language"],
                "fallback_voice": pstat["tts_fallback_policy"],
                "gemini_voice_status": pstat["gemini_voice_status"],
                "edge_tts_installed": False,
                "sapi5_installed": False,
                "aoi_base_url": self._aoi_base_url,
                "cache_entries": len(self._cache),
            }
        return {
            "primary": "gemini",
            "provider": "gemini",
            "tts_provider": "gemini_aoede",
            "voice_name": "Aoede",
            "default_voice": "gemini:Aoede",
            "language": "en-GB",
            "fallback_voice": "none",
            "gemini_voice_status": pstat["gemini_voice_status"],
            "edge_tts_installed": False,
            "sapi5_installed": False,
            "aoi_base_url": self._aoi_base_url,
            "cache_entries": len(self._cache),
        }
