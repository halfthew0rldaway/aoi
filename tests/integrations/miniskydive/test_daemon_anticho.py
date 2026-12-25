"""Tests for VoiceDaemonCore full-duplex wake/short acknowledgements, echo discrimination & KWS anti-echo."""

from __future__ import annotations

import time
from types import SimpleNamespace

import numpy as np

from integrations.miniskydive.voice.daemon import (
    FRAME_SAMPLES,
    VoiceDaemonConfig,
    VoiceDaemonCore,
)


def test_wake_ack_keeps_asr_hot_and_suppresses_kws_self_echo() -> None:
    cfg = VoiceDaemonConfig(wake_enabled=True, mic_enabled=True)
    core = VoiceDaemonCore(cfg)

    counts = {"kws": 0, "asr": 0}

    def spy_kws(samples: np.ndarray, **kw):
        counts["kws"] += 1
        return SimpleNamespace(matched=True, phrase="hey friday", confidence=0.99)

    def spy_asr(samples: np.ndarray, **kw):
        counts["asr"] += 1
        return None

    core.kws.process_float32 = spy_kws  # type: ignore[method-assign]
    core.asr.feed_float32 = spy_asr  # type: ignore[method-assign]

    frame = np.full(FRAME_SAMPLES, 0.04, dtype=np.float32)

    # 1) During wake_ack, daemon stays in "listening" state, ASR receives frames after 120ms settle,
    # and KWS is strictly suppressed so Aoede's voice never retriggers "Hey Friday".
    res1 = core.set_speaking(True, mode="wake_ack", spoken_text="Hmm? Yeah? Need a hand?")
    assert res1["ok"] is True
    assert res1["state"] == "listening"
    assert res1["mode"] == "wake_ack"
    assert res1["full_duplex_mode"] == "full_duplex"

    core._speaking_started_at = time.perf_counter() - 0.25
    for _ in range(5):
        core.process_audio_frame(frame)

    assert counts["kws"] == 0
    assert counts["asr"] == 5

    # 2) Once wake_ack audio ends, 400ms acoustic-tail cooldown keeps KWS suppressed.
    res2 = core.set_speaking(False)
    assert res2["ok"] is True
    assert core._kws_suppress_until > time.perf_counter()

    core._state = "wake_listening"
    for _ in range(3):
        core.process_audio_frame(frame)
    assert counts["kws"] == 0

    # 3) Once cooldown expires, KWS accepts audio again and emits wake_detected.
    core._kws_suppress_until = time.perf_counter() - 0.01
    evts = core.process_audio_frame(frame)
    assert counts["kws"] == 1
    assert any(e.get("type") == "wake_detected" for e in evts)


def test_short_ack_filters_friday_self_echo_while_preserving_user_speech() -> None:
    cfg = VoiceDaemonConfig(wake_enabled=True, mic_enabled=True, barge_in_enabled=True)
    core = VoiceDaemonCore(cfg)
    frame = np.full(FRAME_SAMPLES, 0.025, dtype=np.float32)

    # Friday plays a short acknowledgement ("Sure! Need a hand?")
    r = core.set_speaking(True, mode="short_ack", spoken_text="Sure! Need a hand?")
    assert r["state"] == "listening"
    assert r["mode"] == "short_ack"
    core._speaking_started_at = time.perf_counter() - 0.20

    # First frame: ASR hears acoustic bleed of Friday's own voice ("Need a hand") -> MUST be suppressed!
    core.asr.feed_float32 = lambda s, **kw: SimpleNamespace(  # type: ignore[method-assign]
        text="Need a hand",
        raw_text="NEED A HAND",
        is_final=False,
        elapsed_ms=22.0,
    )
    evts_echo = core.process_audio_frame(frame)
    assert evts_echo == []
    assert core.metrics.echo_suppressed == 1
    assert core._speaking is True  # Did NOT falsely interrupt itself!

    # Second frame: user speaks genuinely ("Could you open Spotify") -> MUST pass through & cancel ack!
    core.asr.feed_float32 = lambda s, **kw: SimpleNamespace(  # type: ignore[method-assign]
        text="Could you open Spotify",
        raw_text="COULD YOU OPEN SPOTIFY",
        is_final=False,
        elapsed_ms=48.0,
    )
    evts_user = core.process_audio_frame(frame)
    assert any(e.get("type") == "partial_transcription" and e.get("during_ack") is True for e in evts_user)
    assert core._speaking is False
    assert core._state == "listening"


def test_honest_degraded_half_duplex_mode_when_barge_in_disabled() -> None:
    cfg = VoiceDaemonConfig(wake_enabled=True, mic_enabled=True, barge_in_enabled=False)
    core = VoiceDaemonCore(cfg)
    h = core.health_dict()
    assert h["full_duplex_mode"] == "degraded_half_duplex"
