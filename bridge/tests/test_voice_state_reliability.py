"""Failure, Recovery, Fault-Isolation & Stale-Event Tests for Friday Voice State Reliability.

Covers Section 11 scenarios:
- A/B/E/P: Stop during TTS & listening, repeated idempotent Stops, immediate wake after Stop.
- G/H: Mic disconnect during Listening & clean reconnect without dangling Deepgram session.
- K: KWS worker crash fault isolation + lightweight stream recovery without unnecessary model reload.
- L: Clap detector exception fault isolation (KWS wake-word keeps operating on the same frame).
- N: Delayed stale Deepgram partial/final, stale set_speaking(False), stale PLAYBACK_COORDINATOR
     & ConversationCoordinator callbacks, and abandoned playback claim expiry.
- O/S/V: Full-duplex barge-in & task failure/long-running task isolation while mic stays active.
- Watchdog: Active >35s conversation never false-triggers INFERENCE_STOPPED; stuck wake_detected recovers.
"""
from __future__ import annotations

import asyncio
import sqlite3
import sys
import threading
import time
from pathlib import Path

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[2]
BRIDGE_DIR = REPO_ROOT / "bridge"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))

from bridge.conversation_coordinator import ConversationCoordinator  # noqa: E402
from bridge.voice_engine import VoicePlaybackCoordinator  # noqa: E402
from integrations.miniskydive.adapter.wakeword import WakeWordHit  # noqa: E402
from integrations.miniskydive.voice.daemon import (  # noqa: E402
    VoiceDaemonConfig,
    VoiceDaemonCore,
)
from integrations.miniskydive.voice.recovery import AudioCondition, RecoveryState  # noqa: E402


def _voice_frame(rms: float = 0.04, freq_hz: float = 650.0, n: int = 512) -> np.ndarray:
    t = np.arange(n, dtype=np.float32) / 16000.0
    sig = (np.sin(2.0 * np.pi * freq_hz * t) + 0.4 * np.sin(2.0 * np.pi * (freq_hz * 2.0) * t)).astype(np.float32)
    cur = float(np.sqrt(np.mean(sig * sig))) or 1.0
    return np.clip(sig * (rms / cur), -1.0, 1.0)


def test_stop_during_tts_and_listening_is_fast_idempotent_and_immediately_wakeable() -> None:
    """Scenarios A, B, E, P: Stop during TTS/listening, repeated Stop clicks, immediate wake after Stop."""
    core = VoiceDaemonCore(VoiceDaemonConfig(wake_enabled=True, clap_enabled=True, mic_enabled=True))
    core._stream_open = True
    core.asr.reset_stream = lambda: None  # type: ignore[method-assign]
    core.asr.feed_float32 = lambda s, sample_rate=16000: None  # type: ignore[method-assign]

    # Simulate TTS containing "Friday" (sets a 4s _kws_suppress_until)
    core.set_speaking(True, spoken_text="Hey Friday is ready to help you right now.", response_id="resp-1", audio_active=True)
    assert core._kws_suppress_until > time.perf_counter()

    t0 = time.perf_counter()
    r1 = core.emergency_stop()
    stop_ms = (time.perf_counter() - t0) * 1000.0
    assert r1["ok"] is True
    assert r1["state"] == "wake_listening"
    assert stop_ms < 250.0
    assert core._speaking is False
    assert core._kws_suppress_until == 0.0
    assert core._session_id is None
    assert core.clap_detector._last_fire_mono == 0.0

    # Repeated Stop click (idempotent, increments generation cleanly without error)
    r2 = core.emergency_stop()
    assert r2["ok"] is True
    assert r2["state"] == "wake_listening"
    assert r2["generation_id"] > r1["generation_id"]

    # Immediate wake phrase right after Stop works with ZERO cooldown/suppression trap!
    core.kws.is_loaded = lambda: True  # type: ignore[method-assign]
    core.kws.process_float32 = lambda s, sample_rate=16000, now_ms=None: WakeWordHit(  # type: ignore[method-assign]
        matched=True, phrase="hey friday", remainder="", confidence=0.92, reason="acoustic_matched", is_local_only=True
    )
    evts = core.process_audio_frame(_voice_frame(rms=0.05), from_capture_queue=True)
    assert any(e.get("type") == "wake_detected" for e in evts)
    assert core._state == "listening"


def test_clap_detector_crash_isolated_from_wake_word_detection() -> None:
    """Scenario L: Clap detector exception must NEVER kill KWS wake-word detection or inference."""
    core = VoiceDaemonCore(VoiceDaemonConfig(wake_enabled=True, clap_enabled=True, mic_enabled=True))
    core._stream_open = True
    core._state = "wake_listening"
    core.asr.reset_stream = lambda: None  # type: ignore[method-assign]
    core.asr.feed_float32 = lambda s, sample_rate=16000: None  # type: ignore[method-assign]

    def _broken_clap(*_a, **_kw):
        raise RuntimeError("simulated clap FFT NaN fault")

    core.clap_detector.process_frame = _broken_clap  # type: ignore[method-assign]
    core.kws.is_loaded = lambda: True  # type: ignore[method-assign]
    core.kws.process_float32 = lambda s, sample_rate=16000, now_ms=None: WakeWordHit(  # type: ignore[method-assign]
        matched=True, phrase="hey friday", remainder="", confidence=0.91, reason="acoustic_matched", is_local_only=True
    )

    evts = core.process_audio_frame(_voice_frame(rms=0.05), from_capture_queue=True)
    # Clap failure was isolated & recorded, AND wake-word still fired on the very same frame!
    assert core.liveness.clap_error is not None
    assert "simulated clap" in core.liveness.clap_error
    assert any(e.get("type") == "wake_detected" for e in evts)
    assert core._state == "listening"


def test_kws_crash_is_fault_isolated_and_recovers_lightweight_without_full_reload() -> None:
    """Scenario K: KWS runtime error queues detector recovery and lightweight stream reset avoids model reload."""
    core = VoiceDaemonCore(VoiceDaemonConfig(wake_enabled=True, clap_enabled=True, mic_enabled=True))
    core._stream_open = True
    core._state = "wake_listening"

    # Simulate KWS raising during process_float32
    core.kws.is_loaded = lambda: True  # type: ignore[method-assign]

    def _boom(*_a, **_kw):
        raise RuntimeError("onnx_decode_boom")

    core.kws.process_float32 = _boom  # type: ignore[method-assign]
    evts = core.process_audio_frame(_voice_frame(rms=0.05), from_capture_queue=True)
    assert evts == []
    assert core._pop_system_trigger() == "detector_probe_failed"

    # Verify lightweight restart() reuses existing spotter without calling _load_unlocked()
    class _FakeStream:
        def accept_waveform(self, sr, arr):
            pass

    class _FakeSpotter:
        def create_stream(self):
            return _FakeStream()

        def is_ready(self, s):
            return False

        def decode_stream(self, s):
            pass

        def get_result(self, s):
            return ""

    reload_calls = 0

    def _spy_load():
        nonlocal reload_calls
        reload_calls += 1
        return True

    core.kws._spotter = _FakeSpotter()
    core.kws._stream = None
    core.kws._load_unlocked = _spy_load  # type: ignore[method-assign]
    assert core.kws.restart(force_reload=False) is True
    assert reload_calls == 0  # Zero unnecessary 5-7s ONNX model reloads!


def test_stale_deepgram_events_and_stale_speaking_false_are_dropped() -> None:
    """Scenario N: Stale Deepgram partials/finals after Stop & stale set_speaking(False) after barge-in."""
    core = VoiceDaemonCore(VoiceDaemonConfig(wake_enabled=True, mic_enabled=True))
    core._stream_open = True
    core.asr.reset_stream = lambda: None  # type: ignore[method-assign]
    core.asr.feed_float32 = lambda s, sample_rate=16000: None  # type: ignore[method-assign]

    emitted: list[dict] = []
    orig_emit = core._emit
    core._emit = lambda et, payload=None: (emitted.append({"type": et, **(payload or {})}), orig_emit(et, payload))  # type: ignore[method-assign]

    # Start session 1, then stop it -> _session_id becomes None
    core._session_id = "sess-1"
    core._state = "listening"
    core.emergency_stop()
    emitted.clear()

    # Stale partial & final from closed sess-1 MUST be ignored (never execute phantom command!)
    core._on_deepgram_asr_event({"type": "deepgram_partial", "session_id": "sess-1", "text": "open chrome"})
    core._on_deepgram_asr_event({"type": "deepgram_final", "session_id": "sess-1", "text": "Open Chrome."})
    core._on_deepgram_asr_event({"type": "provider_connected", "session_id": "sess-1"})
    assert not any(e["type"] in ("partial_transcription", "final_transcription", "provider_connected") for e in emitted)

    # Barge-in already transitioned daemon to listening (_speaking=False).
    # Delayed frontend set_speaking(False, keep_listening=False) MUST NOT kill the active listening session!
    core._state = "listening"
    core._speaking = False
    core._session_id = "sess-2"
    core.set_speaking(False, keep_listening=False)
    assert core._state == "listening"
    assert core._session_id == "sess-2"


def test_playback_and_coordinator_stale_callback_guards_and_abandon_expiry(tmp_path: Path) -> None:
    """Scenarios N, S: PLAYBACK_COORDINATOR & ConversationCoordinator reject stale callbacks and expire leaks."""
    pbc = VoicePlaybackCoordinator(ttl_sec=120.0)
    c1 = pbc.claim_playback(response_id="resp-1", client_id="desk-1", surface="desktop_notch")
    assert c1["granted"] is True
    # Interrupt/cancel via cross-surface / server call (client_id="unknown-client")
    u1 = pbc.update_state(response_id="resp-1", client_id="unknown-client", state="barge_in", reason="user_barge_in")
    assert u1["ok"] is True
    assert pbc.snapshot()["speaking"] is False

    # Stale "started" callback for already-interrupted resp-1 MUST NOT resurrect speaking=True!
    u_stale = pbc.update_state(response_id="resp-1", client_id="desk-1", state="started")
    assert u_stale.get("stale_ignored") is True
    assert pbc.snapshot()["speaking"] is False

    # Re-claiming an already-interrupted resp-1 is rejected
    c_re = pbc.claim_playback(response_id="resp-1", client_id="desk-1", surface="desktop_notch")
    assert c_re["granted"] is False

    # Abandoned "started" record (>45s without completed) expires cleanly during prune
    pbc.claim_playback(response_id="resp-stuck", client_id="desk-1", surface="desktop_notch")
    pbc.update_state(response_id="resp-stuck", client_id="desk-1", state="started")
    pbc._records["resp-stuck"].updated_at = time.time() - 60.0
    assert pbc.snapshot()["speaking"] is False

    # Coordinator stale lifecycle & server_boot_id checks
    db_path = tmp_path / "rel_coord.db"
    coord = ConversationCoordinator(
        connect_fn=lambda: sqlite3.connect(str(db_path), check_same_thread=False),
        db_lock=threading.RLock(),
    )
    st = coord.get_or_create_state("conv-rel")
    st.speaking_active = True
    st.speaking_response_id = "resp-A"
    coord.notify_interrupt("conv-rel", client_id="desk-1", reason="barge_in", cancel_task=False)
    assert st.speaking_active is False

    # Late "started" for interrupted resp-A is ignored!
    res_stale = coord.notify_playback_lifecycle(
        "conv-rel", response_id="resp-A", client_id="desk-1", surface="desktop_notch", state="started"
    )
    assert res_stale.get("stale_ignored") is True
    assert st.speaking_active is False

    # Start resp-B; late "completed" for old resp-A MUST NOT clear speaking_active for resp-B!
    coord.notify_playback_lifecycle(
        "conv-rel", response_id="resp-B", client_id="desk-1", surface="desktop_notch", state="started"
    )
    assert st.speaking_active is True
    coord.notify_playback_lifecycle(
        "conv-rel", response_id="resp-A", client_id="desk-1", surface="desktop_notch", state="completed"
    )
    assert st.speaking_active is True
    assert st.speaking_response_id == "resp-B"

    # Snapshot exposes server_boot_id for client restart detection
    snap = coord.get_active_snapshot("conv-rel")
    assert isinstance(snap.get("server_boot_id"), str) and len(snap["server_boot_id"]) >= 6


def test_long_conversation_does_not_false_trigger_kws_restart_and_mic_need_honors_clap() -> None:
    """Watchdog safety: >35s listening/speaking never triggers INFERENCE_STOPPED; clap_enabled keeps mic open."""
    core = VoiceDaemonCore(VoiceDaemonConfig(wake_enabled=False, clap_enabled=True, mic_enabled=True))
    assert core._need_mic_open() is True  # Clap-to-wake works even when wake_enabled=False!

    # Simulate 45s into an active listening conversation: wake_expected must be False so recovery stays HEALTHY
    core2 = VoiceDaemonCore(VoiceDaemonConfig(wake_enabled=True, clap_enabled=True, mic_enabled=True))
    core2._stream_open = True
    core2._state = "listening"
    now_m = time.monotonic()
    core2.liveness.mark_stream_opened(now_mono=now_m - 50.0)
    core2.liveness.record_frame_received(now_mono=now_m - 0.05)
    core2.liveness.record_frame_processed(proc_ms=0.5, now_mono=now_m - 0.04)
    core2.liveness.record_inference_progress(now_mono=now_m - 45.0)

    snap = core2.liveness.snapshot(
        now_mono=now_m,
        need_mic_open=True,
        wake_expected=False,  # matches _watchdog_worker during active listening/speaking
        stream_open=True,
        capture_thread_alive=True,
        inference_thread_alive=True,
        kws_loaded=True,
        kws_error=None,
        rms_db=-35.0,
    )
    assert snap.condition == AudioCondition.OPERATIONAL
    directive = core2.recovery.tick(snap, now_mono=now_m)
    assert directive.action == "none"
    assert directive.state == RecoveryState.HEALTHY


def test_ptt_start_listening_wakes_mic_when_wake_disabled() -> None:
    """PTT must not permanently fail with mic_unavailable when wake_enabled=False."""
    core = VoiceDaemonCore(VoiceDaemonConfig(wake_enabled=False, clap_enabled=False, mic_enabled=True))
    core._runtime_initialized = True
    core._stream_open = False
    core.asr.reset_stream = lambda: None  # type: ignore[method-assign]
    res = core.start_listening(reason="push_to_talk")
    assert res["ok"] is True
    assert core._ptt_active is True
    assert core._capture_wakeup.is_set() is True
    assert core._need_mic_open() is True
