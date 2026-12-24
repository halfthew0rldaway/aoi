"""Natural English TTS engine reusing edge-tts with in-memory LRU cache and Windows SAPI5 offline fallback."""
from __future__ import annotations

import asyncio
import os
import tempfile
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class TTSResult:
    audio_bytes: bytes
    media_type: str
    engine: str
    voice_id: str
    elapsed_ms: float
    cached: bool = False


class LocalEnglishTTSEngine:
    """Synthesizes English sentences cleanly with instant cancel & zero persistent temp audio."""

    def __init__(
        self,
        *,
        default_voice: str = "en-US-EmmaMultilingualNeural",
        cache_size: int = 32,
    ) -> None:
        self.default_voice = default_voice
        self._cache: OrderedDict[tuple[str, float, str], tuple[bytes, str, str]] = OrderedDict()
        self._cache_size = max(4, cache_size)
        self._sapi_lock = threading.Lock()
        self._cancel_event = threading.Event()

    def cancel(self) -> None:
        self._cancel_event.set()

    def reset_cancel(self) -> None:
        self._cancel_event.clear()

    async def synthesize(
        self,
        text: str,
        *,
        voice_id: str | None = None,
        rate: float = 1.04,
    ) -> TTSResult:
        t0 = time.perf_counter()
        self._cancel_event.clear()
        clean = " ".join((text or "").split()).strip()[:1200]
        if not clean:
            return TTSResult(b"", "audio/wav", "none", "none", 0.0, False)

        eff_voice = (voice_id or self.default_voice).strip()
        if eff_voice.startswith("gemini:"):
            eff_voice = self.default_voice
        clamped_rate = round(max(0.75, min(1.5, float(rate))), 2)
        key = (eff_voice, clamped_rate, clean)
        cached = self._cache.get(key)
        if cached is not None:
            self._cache.move_to_end(key)
            return TTSResult(
                cached[0],
                cached[1],
                cached[2],
                eff_voice,
                round((time.perf_counter() - t0) * 1000.0, 1),
                True,
            )

        # Primary: edge-tts neural English streaming chunks with voice fallback on transient close
        fallback_voices = [eff_voice]
        for v in ("en-US-JennyNeural", "en-US-GuyNeural", "en-US-AriaNeural"):
            if v not in fallback_voices:
                fallback_voices.append(v)
        for cand_voice in fallback_voices[:2]:
            try:
                import edge_tts  # type: ignore[import-not-found]

                pct = int(round((clamped_rate - 1.0) * 100))
                comm = edge_tts.Communicate(clean, cand_voice, rate=f"{pct:+d}%")
                buf = bytearray()
                async for chunk in comm.stream():
                    if self._cancel_event.is_set():
                        return TTSResult(
                            b"",
                            "audio/mpeg",
                            "cancelled",
                            cand_voice,
                            round((time.perf_counter() - t0) * 1000.0, 1),
                            False,
                        )
                    if chunk.get("type") == "audio":
                        buf.extend(chunk["data"])
                if len(buf) > 128:
                    audio = bytes(buf)
                    self._cache_put(key, (audio, "audio/mpeg", "edge_tts"))
                    return TTSResult(
                        audio,
                        "audio/mpeg",
                        "edge_tts",
                        cand_voice,
                        round((time.perf_counter() - t0) * 1000.0, 1),
                        False,
                    )
            except Exception:
                continue

        if self._cancel_event.is_set():
            return TTSResult(b"", "audio/wav", "cancelled", eff_voice, 0.0, False)

        # Fallback: Windows SAPI5 offline synthesis via pyttsx3 (temp file deleted immediately)
        wav = await asyncio.to_thread(self._synth_sapi5_wav, clean, clamped_rate)
        if wav:
            self._cache_put(key, (wav, "audio/wav", "sapi5_pyttsx3"))
            return TTSResult(
                wav,
                "audio/wav",
                "sapi5_pyttsx3",
                "windows_sapi5",
                round((time.perf_counter() - t0) * 1000.0, 1),
                False,
            )

        return TTSResult(
            b"",
            "audio/wav",
            "unavailable",
            eff_voice,
            round((time.perf_counter() - t0) * 1000.0, 1),
            False,
        )

    def _cache_put(self, key: tuple[str, float, str], val: tuple[bytes, str, str]) -> None:
        self._cache[key] = val
        if len(self._cache) > self._cache_size:
            self._cache.popitem(last=False)

    def _synth_sapi5_wav(self, text: str, rate: float) -> bytes:
        with self._sapi_lock:
            fd, path_str = tempfile.mkstemp(prefix="friday_tts_", suffix=".wav")
            os.close(fd)
            tmp = Path(path_str)
            try:
                import pyttsx3  # type: ignore[import-not-found]

                eng = pyttsx3.init()
                eng.setProperty("rate", int(175 * rate))
                eng.save_to_file(text, str(tmp))
                eng.runAndWait()
                eng.stop()
                if tmp.is_file() and tmp.stat().st_size > 44:
                    return tmp.read_bytes()
            except Exception:
                return b""
            finally:
                tmp.unlink(missing_ok=True)
        return b""

    def status(self) -> dict[str, Any]:
        has_edge = False
        has_pyttsx3 = False
        try:
            import edge_tts  # noqa: F401

            has_edge = True
        except ImportError:
            pass
        try:
            import pyttsx3  # noqa: F401

            has_pyttsx3 = True
        except ImportError:
            pass
        return {
            "primary": "edge_tts" if has_edge else ("sapi5_pyttsx3" if has_pyttsx3 else "none"),
            "edge_tts_installed": has_edge,
            "sapi5_installed": has_pyttsx3,
            "default_voice": self.default_voice,
            "cache_entries": len(self._cache),
        }
