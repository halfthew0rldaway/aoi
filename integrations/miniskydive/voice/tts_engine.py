"""Canonical Gemini Aoede TTS proxy for the MiniSkydive local voice daemon.

Enforces Friday's single unified voice identity:
- Delegates strictly to AOI's centralized Gemini TTS service (`/api/voice/tts`) using `Aoede` (`en-GB`).
- NEVER uses Edge TTS, Windows SAPI5 (`pyttsx3`), or alternate voices as a silent fallback.
- Never stores or requires Gemini API keys locally; authenticates only to AOI Bridge.
"""
from __future__ import annotations

import os
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any

import httpx

CANONICAL_VOICE_ID = "gemini:Aoede"
CANONICAL_VOICE_NAME = "Aoede"
CANONICAL_LANGUAGE = "en-GB"


@dataclass(frozen=True)
class TTSResult:
    audio_bytes: bytes
    media_type: str
    engine: str
    voice_id: str
    elapsed_ms: float
    cached: bool = False
    error: str | None = None


class LocalEnglishTTSEngine:
    """Routes daemon TTS requests exclusively through AOI's centralized Gemini Aoede service."""

    def __init__(
        self,
        *,
        default_voice: str = CANONICAL_VOICE_ID,
        cache_size: int = 32,
        aoi_base_url: str | None = None,
        aoi_token: str | None = None,
    ) -> None:
        _ = default_voice
        self.default_voice = CANONICAL_VOICE_ID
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
        self._cache: OrderedDict[str, tuple[bytes, str]] = OrderedDict()
        self._cache_size = max(4, cache_size)
        self._cancel_event = threading.Event()

    def configure_aoi(self, base_url: str | None = None, token: str | None = None) -> None:
        if base_url and base_url.strip():
            self._aoi_base_url = base_url.strip().rstrip("/")
        if token is not None:
            self._aoi_token = token.strip()

    def cancel(self) -> None:
        self._cancel_event.set()

    def reset_cancel(self) -> None:
        self._cancel_event.clear()

    async def synthesize(
        self,
        text: str,
        *,
        voice_id: str | None = None,
        rate: float = 1.0,
        response_id: str = "",
    ) -> TTSResult:
        _ = voice_id
        t0 = time.perf_counter()
        self._cancel_event.clear()
        clean = " ".join((text or "").split()).strip()[:1200]
        if not clean:
            return TTSResult(b"", "audio/wav", "none", CANONICAL_VOICE_ID, 0.0, False)

        cached = self._cache.get(clean)
        if cached is not None:
            self._cache.move_to_end(clean)
            return TTSResult(
                cached[0],
                cached[1],
                "gemini",
                CANONICAL_VOICE_ID,
                round((time.perf_counter() - t0) * 1000.0, 1),
                True,
            )

        headers: dict[str, str] = {"Content-Type": "application/json"}
        if self._aoi_token:
            headers["Authorization"] = f"Bearer {self._aoi_token}"

        payload = {
            "text": clean,
            "lang": CANONICAL_LANGUAGE,
            "voice_id": CANONICAL_VOICE_ID,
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
                    CANONICAL_VOICE_ID,
                    round((time.perf_counter() - t0) * 1000.0, 1),
                    False,
                )
            if resp.status_code == 200 and len(resp.content) > 64:
                mime = (resp.headers.get("content-type") or "audio/wav").split(";")[0].strip()
                self._cache_put(clean, (resp.content, mime))
                return TTSResult(
                    resp.content,
                    mime,
                    "gemini",
                    CANONICAL_VOICE_ID,
                    round((time.perf_counter() - t0) * 1000.0, 1),
                    False,
                )
            return TTSResult(
                b"",
                "audio/wav",
                "unavailable",
                CANONICAL_VOICE_ID,
                round((time.perf_counter() - t0) * 1000.0, 1),
                False,
                error=f"Gemini Aoede TTS unavailable (HTTP {resp.status_code})",
            )
        except Exception as exc:
            return TTSResult(
                b"",
                "audio/wav",
                "unavailable",
                CANONICAL_VOICE_ID,
                round((time.perf_counter() - t0) * 1000.0, 1),
                False,
                error=f"AOI Gemini Aoede TTS unreachable ({type(exc).__name__})",
            )

    def _cache_put(self, key: str, val: tuple[bytes, str]) -> None:
        self._cache[key] = val
        if len(self._cache) > self._cache_size:
            self._cache.popitem(last=False)

    def status(self) -> dict[str, Any]:
        return {
            "primary": "gemini",
            "provider": "gemini",
            "voice_name": CANONICAL_VOICE_NAME,
            "default_voice": CANONICAL_VOICE_ID,
            "language": CANONICAL_LANGUAGE,
            "fallback_voice": "none",
            "edge_tts_installed": False,
            "sapi5_installed": False,
            "aoi_base_url": self._aoi_base_url,
            "cache_entries": len(self._cache),
        }
