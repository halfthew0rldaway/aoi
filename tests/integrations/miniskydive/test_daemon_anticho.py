"""Tests for VoiceDaemonCore full-duplex wake acknowledgement & anti-echo KWS suppression."""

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

    # 1) During wake_ack, daemon stays in "listening" state, ASR receives frames after 160ms settle,
    # and KWS is strictly suppressed so Aoede's voice never retriggers "Hey Friday".
    res1 = core.set_speaking(True, mode="wake_ack")
    assert res1["ok"] is True
    assert res1["state"] == "listening"
    assert res1["mode"] == "wake_ack"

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
