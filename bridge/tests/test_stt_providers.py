"""Unit & Routing Tests for AOI Cloud-First STT Provider Architecture."""

from __future__ import annotations

import asyncio
import io
import math
import struct
import sys
import wave
from pathlib import Path

BRIDGE_DIR = Path(__file__).resolve().parents[1]
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))

from stt_providers import (
    CloudSttRouter,
    DeepgramNova3Provider,
    GeminiFlashSttProvider,
    GroqWhisperProvider,
    SttQuotaTracker,
    SttTranscriptEvent,
)


def _make_wav(*, silent: bool = False, seconds: float = 0.6, sr: int = 16000) -> bytes:
    buf = io.BytesIO()
    n = int(sr * seconds)
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        if silent:
            wf.writeframes(b"\x00\x00" * n)
        else:
            samples = [int(12000 * math.sin(2 * math.pi * 440 * i / sr)) for i in range(n)]
            wf.writeframes(struct.pack(f"<{n}h", *samples))
    return buf.getvalue()


def test_provider_capabilities_honesty() -> None:
    dg = DeepgramNova3Provider(api_key="test-dg").get_capabilities()
    gq = GroqWhisperProvider(api_key="test-gq").get_capabilities()
    gm = GeminiFlashSttProvider(api_key="test-gm").get_capabilities()

    assert dg.supports_streaming is True and dg.supports_interim is True and dg.requires_local_gpu is False
    assert gq.supports_streaming is False and gq.estimated_cost_per_hour_usd == 0.04
    assert gm.supports_streaming is False and gm.supports_multilingual_id_en is True


def test_privacy_modes_block_cloud_and_silence_rejected() -> None:
    router = CloudSttRouter()
    wav_speech = _make_wav(silent=False)
    wav_silent = _make_wav(silent=True)

    async def run() -> None:
        # 1. local_only / offline_only MUST block cloud calls completely
        for mode in ("local_only", "offline_only"):
            ev = await router.transcribe_wav(wav_speech, privacy_mode=mode)
            assert ev.ok is False
            assert ev.provider == "blocked_by_privacy_mode"

        # 2. Silence WAV MUST be rejected before cloud HTTP call (zero hallucination, zero billing!)
        gq = GroqWhisperProvider(api_key="fake-key-never-called")
        await gq.connect(lang="auto")
        await gq.send_audio(wav_silent)
        ev_sil = await gq.receive_final()
        assert ev_sil.ok is False
        assert ev_sil.error == "No speech detected in audio."

    asyncio.run(run())


def test_cloud_router_fallback_order_without_leaking_keys() -> None:
    class FakeFailProvider(DeepgramNova3Provider):
        async def connect(self, *, lang: str = "auto", hotwords: str = "") -> bool:
            return True

        async def receive_final(self) -> SttTranscriptEvent:
            return SttTranscriptEvent(ok=False, provider=self.provider_id, model=self.model, error="timeout")

    class FakeOkProvider(GroqWhisperProvider):
        async def connect(self, *, lang: str = "auto", hotwords: str = "") -> bool:
            return True

        async def receive_final(self) -> SttTranscriptEvent:
            return SttTranscriptEvent(
                ok=True,
                provider=self.provider_id,
                model=self.model,
                raw_transcript="Buka Spotify",
                final_transcript="Buka Spotify",
                language="id",
                confidence=0.95,
                latency_ms=190,
            )

    router = CloudSttRouter()
    router.providers["deepgram_nova3"] = FakeFailProvider(api_key="secret-dg-key")
    router.providers["groq_whisper_turbo"] = FakeOkProvider(api_key="secret-gq-key")
    router.providers["gemini_flash"] = GeminiFlashSttProvider(api_key="")

    async def run() -> None:
        ev = await router.transcribe_wav(
            _make_wav(silent=False),
            preferred_provider="deepgram",
            privacy_mode="cloud_first",
            allow_promotional_credit=True,
        )
        assert ev.ok is True
        assert ev.provider == "groq_whisper_turbo"
        assert ev.used_fallback is True
        assert ev.final_transcript == "Buka Spotify"
        serialized = str(ev.to_dict())
        assert "secret-dg-key" not in serialized and "secret-gq-key" not in serialized

    asyncio.run(run())


def test_phase_d_free_tier_gating_429_cooldown_and_quota_exhaustion() -> None:
    """Verify sustainable free tiers run first, promotional credit is opt-in, and 429/quota caps fall back cleanly."""

    class Fake429Groq(GroqWhisperProvider):
        async def connect(self, *, lang: str = "auto", hotwords: str = "") -> bool:
            return True

        async def receive_final(self) -> SttTranscriptEvent:
            return SttTranscriptEvent(
                ok=False,
                provider=self.provider_id,
                model=self.model,
                error="Groq HTTP 429",
                latency_ms=120,
                audio_duration_ms=2500,
            )

    class FakeOkGemini(GeminiFlashSttProvider):
        async def connect(self, *, lang: str = "auto", hotwords: str = "") -> bool:
            return True

        async def receive_final(self) -> SttTranscriptEvent:
            return SttTranscriptEvent(
                ok=True,
                provider=self.provider_id,
                model=self.model,
                raw_transcript="Besok meeting jam delapan pagi",
                final_transcript="Besok meeting jam delapan pagi",
                language="id",
                confidence=0.91,
                latency_ms=650,
                audio_duration_ms=2500,
            )

    tracker = SttQuotaTracker()
    router = CloudSttRouter(quota_tracker=tracker)
    router.providers["groq_whisper_turbo"] = Fake429Groq(api_key="sk-groq-secret")
    router.providers["gemini_flash"] = FakeOkGemini(api_key="sk-gemini-secret")
    router.providers["deepgram_nova3"] = DeepgramNova3Provider(api_key="sk-dg-secret")

    async def run() -> None:
        wav = _make_wav(silent=False)

        # 1. Promotional credit provider (Deepgram) MUST be excluded by default!
        chain_default, skipped = router._ordered_chain("auto", allow_promotional_credit=False)
        assert [p.provider_id for p in chain_default] == ["groq_whisper_turbo", "gemini_flash"]
        assert any("deepgram_nova3" in s for s in skipped)

        # 2. Groq returns 429 -> enters cooldown & falls back cleanly to Gemini free tier!
        ev = await router.transcribe_wav(wav, preferred_provider="auto", privacy_mode="cloud_first")
        assert ev.ok is True
        assert ev.provider == "gemini_flash"
        assert ev.used_fallback is True

        # 3. Groq is now in cooldown so next call skips Groq without hitting it again
        chain_after_429, skipped2 = router._ordered_chain("auto")
        assert [p.provider_id for p in chain_after_429] == ["gemini_flash"]
        assert any("rate_limited_cooldown" in s for s in skipped2)

        # 4. Exhaust Gemini daily quota -> returns clear quota_exhausted (NEVER silently falls back to Deepgram credit!)
        tracker._bucket("gemini_flash")["requests_today"] = 500
        ev_ex = await router.transcribe_wav(wav, preferred_provider="auto", privacy_mode="cloud_first")
        assert ev_ex.ok is False
        assert ev_ex.provider == "quota_exhausted"
        assert "quota_exhausted" in str(ev_ex.error)

        # 5. Capability listing NEVER leaks API keys
        caps_json = str(router.list_capabilities())
        assert "sk-groq-secret" not in caps_json
        assert "sk-gemini-secret" not in caps_json
        assert "sk-dg-secret" not in caps_json

    asyncio.run(run())
