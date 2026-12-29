"""Comprehensive verification suite for Friday Full-Duplex Voice, Instant Barge-In & Natural Follow-Up Commands."""

from __future__ import annotations

import asyncio
import sqlite3
import sys
import threading
import time
from pathlib import Path

import numpy as np
import pytest

BRIDGE_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BRIDGE_DIR.parent
for p in (str(BRIDGE_DIR), str(REPO_ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from conversation_coordinator import ConversationCoordinator
from integrations.miniskydive.adapter.speculative import (
    classify_interruption_intent,
    detect_cancellation,
)
from integrations.miniskydive.voice.daemon import (
    SAMPLE_RATE,
    VoiceDaemonConfig,
    VoiceDaemonCore,
    compute_speech_band_ratio,
)


def _synth_voice_frame(rms: float = 0.035, freq_hz: float = 620.0, n: int = 512) -> np.ndarray:
    t = np.arange(n, dtype=np.float32) / float(SAMPLE_RATE)
    # Multi-harmonic vocal-band signal (620 Hz + 1240 Hz + 1860 Hz)
    sig = 0.6 * np.sin(2.0 * np.pi * freq_hz * t) + 0.3 * np.sin(2.0 * np.pi * (freq_hz * 2) * t) + 0.1 * np.sin(2.0 * np.pi * (freq_hz * 3) * t)
    cur_rms = float(np.sqrt(np.mean(sig * sig))) + 1e-9
    return (sig * (rms / cur_rms)).astype(np.float32)


def _synth_low_rumble_frame(rms: float = 0.045, freq_hz: float = 80.0, n: int = 512) -> np.ndarray:
    t = np.arange(n, dtype=np.float32) / float(SAMPLE_RATE)
    sig = np.sin(2.0 * np.pi * freq_hz * t)
    cur_rms = float(np.sqrt(np.mean(sig * sig))) + 1e-9
    return (sig * (rms / cur_rms)).astype(np.float32)


def test_speech_interruption_strictly_separated_from_task_cancellation() -> None:
    # Speech pause / hold phrases MUST NOT cancel active desktop tasks!
    for pause_phrase in (
        "Wait.",
        "Wait, wait, wait.",
        "Hold on.",
        "Hang on.",
        "Stop talking.",
        "Stop for a second.",
        "Let me explain.",
        "No, that's not what I meant.",
        "Actually.",
    ):
        assert classify_interruption_intent(pause_phrase) == "speech_pause", f"misclassified {pause_phrase!r}"
        assert detect_cancellation(pause_phrase) is False, f"must not cancel task: {pause_phrase!r}"

    # Explicit task cancellations MUST classify as task_cancel
    for cancel_phrase in (
        "Stop what you're doing.",
        "Never mind, cancel that.",
        "Cancel that.",
        "Cancel the task.",
        "Don't do that.",
        "Wait, don't do that.",
        "Actually, never mind.",
        "Abort.",
    ):
        assert classify_interruption_intent(cancel_phrase) == "task_cancel", f"missed cancel: {cancel_phrase!r}"
        assert detect_cancellation(cancel_phrase) is True

    # Follow-up commands with preambles are neither speech_pause nor task_cancel
    for cmd in (
        "Wait, wait, wait. Open Chrome instead.",
        "Actually, open Chrome instead.",
        "Okay, now open Chrome and search for React documentation.",
    ):
        assert classify_interruption_intent(cmd) == "none"
        assert detect_cancellation(cmd) is False


def test_speech_band_vad_rejects_low_rumble_and_triggers_fast_barge_in_with_preroll(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1) Vocal band ratio cleanly separates speech from desk thump / AC rumble
    voice_f = _synth_voice_frame(rms=0.032)
    rumble_f = _synth_low_rumble_frame(rms=0.045)
    assert compute_speech_band_ratio(voice_f) > 0.85
    assert compute_speech_band_ratio(rumble_f) < 0.15

    # 2) Barge-in during TTS_GENERATING (audio_active=False) triggers at normal speaking volume in 2 frames
    core = VoiceDaemonCore(VoiceDaemonConfig(wake_enabled=True, clap_enabled=True, mic_enabled=True, barge_in_enabled=True))
    fed_frames: list[int] = []
    monkeypatch.setattr(core.deepgram_asr, "is_enabled_and_configured", lambda: True)
    monkeypatch.setattr(core.deepgram_asr, "is_session_active", lambda: False)
    monkeypatch.setattr(core.deepgram_asr, "open_session", lambda **kw: True)
    monkeypatch.setattr(core.deepgram_asr, "feed_float32", lambda s, **kw: (fed_frames.append(int(s.size)) or True))

    core.set_speaking(True, mode="normal", spoken_text="Spotify is open and ready.", response_id="resp-tts-1", audio_active=False)
    core._speaking_started_at = time.perf_counter() - 0.20

    # Prime pre-roll with ambient + onset frames
    ambient = np.full(512, 0.003, dtype=np.float32)
    for _ in range(10):
        core.process_audio_frame(ambient, from_capture_queue=True)

    # Low-frequency rumble does NOT trigger barge-in
    assert core.process_audio_frame(rumble_f, from_capture_queue=True) == []
    assert core.process_audio_frame(rumble_f, from_capture_queue=True) == []
    assert core._speaking is True

    # Normal conversational voice (0.030 RMS, -30 dB) triggers barge-in cleanly in 2 frames (~64ms)
    ev1 = core.process_audio_frame(voice_f, from_capture_queue=True)
    assert ev1 == []
    ev2 = core.process_audio_frame(voice_f, from_capture_queue=True)
    barge = next((e for e in ev2 if e.get("type") == "barge_in"), None)
    assert barge is not None
    assert barge["via"] == "speech_vad"
    assert barge["response_id"] == "resp-tts-1"
    assert barge["utterance_id"].startswith("utt-")
    assert barge["speech_onset_to_vad_ms"] >= 0.0
    assert barge["vad_to_cancel_ms"] >= 0.0
    assert barge["speech_onset_to_listening_ms"] >= 0.0
    assert core._speaking is False
    assert core._state == "listening"
    # Pre-roll preserves onset frames so the first syllable ("Wait...") is never clipped!
    assert len(fed_frames) >= 10


def test_adaptive_echo_envelope_ignores_steady_speaker_bleed_but_catches_louder_user_speech(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    core = VoiceDaemonCore(VoiceDaemonConfig(wake_enabled=True, clap_enabled=False, mic_enabled=True, barge_in_enabled=True))
    monkeypatch.setattr(core.deepgram_asr, "is_enabled_and_configured", lambda: False)

    core.set_speaking(True, mode="normal", spoken_text="Here is a long explanation about your system.", response_id="resp-long-1", audio_active=True)
    core._speaking_started_at = time.perf_counter() - 0.30

    # Steady speaker echo bleeding into mic at 0.024 RMS (6 frames -> echo floor adapts!)
    echo_frame = _synth_voice_frame(rms=0.024, freq_hz=500.0)
    for _ in range(8):
        evts = core.process_audio_frame(echo_frame, from_capture_queue=True)
        assert not any(e.get("type") == "barge_in" for e in evts)
    assert core._speaking is True
    assert core._tts_echo_rms >= 0.018

    # User starts talking over the speaker at 0.060 RMS -> triggers barge-in immediately!
    user_over_speaker = _synth_voice_frame(rms=0.060, freq_hz=720.0)
    core.process_audio_frame(user_over_speaker, from_capture_queue=True)
    evts = core.process_audio_frame(user_over_speaker, from_capture_queue=True)
    assert any(e.get("type") == "barge_in" and e.get("via") == "speech_vad" for e in evts)
    assert core._speaking is False
    assert core._state == "listening"


def test_self_echo_prefix_stripping_preserves_user_barge_in_command() -> None:
    core = VoiceDaemonCore(VoiceDaemonConfig(wake_enabled=True, mic_enabled=True))
    now = time.perf_counter()
    core._recent_spoken_text = "Spotify is open and ready to play your music."
    core._recent_spoken_until = now + 1.4

    # Pure echo -> suppressed
    assert core._is_self_echo_transcript("Spotify is open and ready", now) is True
    # Echo tail prepended to genuine user command -> prefix stripped, command preserved intact!
    cleaned = core._strip_self_echo_prefix("Spotify is open wait open Chrome instead.", now)
    assert cleaned == "wait open Chrome instead."
    # Unrelated user utterance -> untouched
    assert core._strip_self_echo_prefix("Open Chrome and search for React documentation.", now) == (
        "Open Chrome and search for React documentation."
    )


def test_coordinator_interrupt_preserves_active_task_and_deduplicates_rapid_repeats(tmp_path: Path) -> None:
    db_path = tmp_path / "barge_coord.db"
    coord = ConversationCoordinator(
        connect_fn=lambda: sqlite3.connect(str(db_path), check_same_thread=False),
        db_lock=threading.RLock(),
    )

    async def _run() -> None:
        r1 = await coord.handle_utterance(
            conversation_id="conv-barge",
            raw_transcript="Open Spotify.",
            client_id="desk-1",
            surface="desktop_notch",
            client_capabilities=["desktop_local"],
        )
        tid = r1["task"]["task_id"]
        st = coord.get_or_create_state("conv-barge")
        st.speaking_active = True
        st.speaking_response_id = "resp-sp-1"

        # 1) Speech interruption preserves the active Spotify task!
        i1 = coord.notify_interrupt(
            conversation_id="conv-barge",
            client_id="desk-1",
            surface="desktop_notch",
            reason="barge_in",
            barge_in_ms=4.2,
            cancel_task=False,
        )
        assert i1["ok"] is True
        assert i1["task_preserved"] is True
        assert i1["interrupted_response_id"] == "resp-sp-1"
        assert st.speaking_active is False
        assert st.tasks[tid].status not in {"cancelled", "failed"}

        # 2) Rapid duplicate interrupt within 250ms is deduplicated
        i2 = coord.notify_interrupt(
            conversation_id="conv-barge",
            client_id="desk-1",
            surface="desktop_notch",
            reason="barge_in",
            barge_in_ms=5.0,
            cancel_task=False,
        )
        assert i2.get("deduplicated") is True

        # 3) Explicit cancel_task=True cancels the active task
        i3 = coord.notify_interrupt(
            conversation_id="conv-barge",
            client_id="desk-1",
            surface="desktop_notch",
            reason="user_cancelled",
            cancel_task=True,
        )
        assert i3["task_preserved"] is False
        assert st.tasks[tid].status == "cancelled"

    asyncio.run(_run())
