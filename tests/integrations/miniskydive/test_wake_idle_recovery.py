"""Comprehensive unit tests for Friday Wake-Word Idle Stall, Audio-Frame Liveness,
Self-Recovery State Machine, Windows Device Preference Preservation, and Deepgram Isolation."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
from starlette.testclient import TestClient

from integrations.miniskydive.voice.daemon import (
    DAEMON_PROTOCOL_VERSION,
    FRAME_SAMPLES,
    VoiceDaemonConfig,
    VoiceDaemonCore,
    build_voice_daemon_app,
)
from integrations.miniskydive.voice.recovery import (
    AudioCondition,
    AudioLivenessTracker,
    RecoveryState,
    SelfRecoveryStateMachine,
)


def _snap_from_tracker(
    tracker: AudioLivenessTracker,
    *,
    now_mono: float,
    need_mic_open: bool = True,
    wake_expected: bool = True,
    stream_open: bool = True,
    capture_alive: bool = True,
    inference_alive: bool = True,
    kws_loaded: bool = True,
    kws_error: str | None = None,
    rms_db: float = -72.0,
):
    return tracker.snapshot(
        now_mono=now_mono,
        need_mic_open=need_mic_open,
        wake_expected=wake_expected,
        stream_open=stream_open,
        capture_thread_alive=capture_alive,
        inference_thread_alive=inference_alive,
        kws_loaded=kws_loaded,
        kws_error=kws_error,
        rms_db=rms_db,
    )


def test_legitimate_silence_is_never_treated_as_microphone_failure() -> None:
    tracker = AudioLivenessTracker()
    fsm = SelfRecoveryStateMachine()
    t0 = 100.0
    tracker.mark_stream_opened(now_mono=t0)
    tracker.record_inference_progress(now_mono=t0)

    # Simulate 5 minutes of legitimate digital silence (-96 dB) with healthy 32ms frames
    for step in range(1, 300):
        t = t0 + step * 1.0
        tracker.record_frame_received(now_mono=t)
        tracker.record_frame_processed(proc_ms=0.2, now_mono=t)
        if step % 12 == 0:
            tracker.record_inference_progress(now_mono=t)
        snap = _snap_from_tracker(tracker, now_mono=t, rms_db=-96.0)
        assert snap.condition == AudioCondition.LEGITIMATE_SILENCE
        d = fsm.tick(snap, now_mono=t)
        assert d.action == "none"
        assert d.state == RecoveryState.HEALTHY
        assert fsm.attempts == 0


def test_capture_stall_triggers_reinitialize_capture_and_verifies_frame_flow() -> None:
    tracker = AudioLivenessTracker()
    fsm = SelfRecoveryStateMachine(degraded_ms=1500.0, capture_stall_ms=3500.0, verify_timeout_s=4.0)
    t = 200.0
    tracker.mark_stream_opened(now_mono=t)
    tracker.record_frame_received(now_mono=t)
    tracker.record_frame_processed(proc_ms=0.3, now_mono=t)
    tracker.record_inference_progress(now_mono=t)

    # Healthy at t+0.5s
    d0 = fsm.tick(_snap_from_tracker(tracker, now_mono=t + 0.5), now_mono=t + 0.5)
    assert d0.state == RecoveryState.HEALTHY
    assert d0.action == "none"

    # Degraded at t+2.0s (no recovery yet)
    d1 = fsm.tick(_snap_from_tracker(tracker, now_mono=t + 2.0), now_mono=t + 2.0)
    assert d1.state == RecoveryState.DEGRADED
    assert d1.action == "none"

    # Stalled at t+4.0s -> diagnoses capture stall and requests REINITIALIZE_CAPTURE only
    d2 = fsm.tick(_snap_from_tracker(tracker, now_mono=t + 4.0), now_mono=t + 4.0)
    assert d2.action == "reinitialize_capture"
    assert d2.state == RecoveryState.REINITIALIZE_CAPTURE
    assert d2.target_subsystem == "capture"
    assert d2.attempts == 1

    # Next tick before frames arrive -> VERIFY_FRAME_FLOW (still NOT Ready/HEALTHY!)
    d3 = fsm.tick(_snap_from_tracker(tracker, now_mono=t + 5.0), now_mono=t + 5.0)
    assert d3.state == RecoveryState.VERIFY_FRAME_FLOW
    assert not d3.verified_recovery

    # Frames actually resume at t+5.5s -> VERIFY_FRAME_FLOW confirms real advance -> HEALTHY
    tracker.record_frame_received(now_mono=t + 5.5)
    tracker.record_frame_processed(proc_ms=0.25, now_mono=t + 5.5)
    d4 = fsm.tick(_snap_from_tracker(tracker, now_mono=t + 5.6), now_mono=t + 5.6)
    assert d4.state == RecoveryState.HEALTHY
    assert d4.verified_recovery is True
    assert fsm.attempts == 0
    assert fsm.total_recoveries == 1


def test_detector_stall_with_healthy_capture_restarts_detector_only() -> None:
    tracker = AudioLivenessTracker()
    fsm = SelfRecoveryStateMachine(inference_stall_ms=35000.0)
    t = 500.0
    tracker.mark_stream_opened(now_mono=t)
    tracker.record_inference_progress(now_mono=t)

    # Capture & frame processing stay completely healthy, but KWS inference freezes for 36s
    t_now = t + 36.0
    tracker.record_frame_received(now_mono=t_now)
    tracker.record_frame_processed(proc_ms=0.2, now_mono=t_now)
    snap = _snap_from_tracker(tracker, now_mono=t_now, rms_db=-32.0)
    assert snap.condition == AudioCondition.INFERENCE_STOPPED

    d = fsm.tick(snap, now_mono=t_now)
    assert d.action == "restart_detector"
    assert d.state == RecoveryState.RESTART_DETECTOR
    assert d.target_subsystem == "detector"

    # Detector restarts and produces fresh inference + frames -> HEALTHY without touching capture
    tracker.record_frame_received(now_mono=t_now + 0.5)
    tracker.record_frame_processed(proc_ms=0.2, now_mono=t_now + 0.5)
    tracker.record_inference_progress(now_mono=t_now + 0.5)
    d_ok = fsm.tick(_snap_from_tracker(tracker, now_mono=t_now + 0.6), now_mono=t_now + 0.6)
    assert d_ok.state == RecoveryState.HEALTHY
    assert d_ok.verified_recovery is True


def test_repeated_failures_use_bounded_exponential_backoff_without_restart_loop() -> None:
    tracker = AudioLivenessTracker()
    fsm = SelfRecoveryStateMachine(
        verify_timeout_s=2.0,
        max_consecutive_attempts=3,
        base_backoff_s=2.0,
        max_backoff_s=16.0,
        exhausted_probe_s=60.0,
    )
    t = 1000.0
    tracker.mark_stream_error("device disconnected", device_state="disconnected")

    # Attempt 1 -> fails verify -> 2s backoff
    d1 = fsm.tick(_snap_from_tracker(tracker, now_mono=t, stream_open=False), now_mono=t)
    assert d1.action == "reinitialize_capture"
    assert d1.attempts == 1
    d1_fail = fsm.tick(_snap_from_tracker(tracker, now_mono=t + 2.5, stream_open=False), now_mono=t + 2.5)
    assert d1_fail.state == RecoveryState.BACKOFF_RETRY
    assert d1_fail.next_retry_in_ms is not None and 1500 <= d1_fail.next_retry_in_ms <= 2100

    # During backoff -> NO recovery loop!
    d1_wait = fsm.tick(_snap_from_tracker(tracker, now_mono=t + 3.5, stream_open=False), now_mono=t + 3.5)
    assert d1_wait.action == "none"
    assert d1_wait.state == RecoveryState.BACKOFF_RETRY

    # Attempt 2 at t+5.0s -> fails verify -> 4s backoff
    d2 = fsm.tick(_snap_from_tracker(tracker, now_mono=t + 5.0, stream_open=False), now_mono=t + 5.0)
    assert d2.action == "reinitialize_capture"
    assert d2.attempts == 2
    d2_fail = fsm.tick(_snap_from_tracker(tracker, now_mono=t + 7.5, stream_open=False), now_mono=t + 7.5)
    assert d2_fail.state == RecoveryState.BACKOFF_RETRY
    assert d2_fail.next_retry_in_ms is not None and 3500 <= d2_fail.next_retry_in_ms <= 4100

    # Attempt 3 (reaches max_consecutive_attempts=3) -> fails verify -> long 60s exhausted probe
    d3 = fsm.tick(_snap_from_tracker(tracker, now_mono=t + 12.0, stream_open=False), now_mono=t + 12.0)
    assert d3.action == "reinitialize_capture"
    assert d3.attempts == 3
    d3_fail = fsm.tick(_snap_from_tracker(tracker, now_mono=t + 14.5, stream_open=False), now_mono=t + 14.5)
    assert d3_fail.state == RecoveryState.BACKOFF_RETRY
    assert d3_fail.next_retry_in_ms is not None and d3_fail.next_retry_in_ms >= 59000


def test_explicit_device_preference_is_preserved_and_not_silently_switched() -> None:
    cfg = VoiceDaemonConfig(
        wake_enabled=True,
        mic_enabled=True,
        mic_device="NON_EXISTENT_STUDIO_MIC_XYZ_9999",
    )
    core = VoiceDaemonCore(cfg)
    resolved, pref_missing, label = core._resolve_mic_device()
    assert resolved is None
    assert pref_missing is True
    assert "NON_EXISTENT_STUDIO_MIC_XYZ_9999" in label

    # Unrelated device change while explicit mic is healthy must be ignored without recreating stream
    core.cfg.mic_device = "MAIN VOICEMEETER INPUT"
    core._device_name = "MAIN VOICEMEETER INPUT (VB-Audio)"
    core._stream_open = True
    core._preferred_device_missing = False
    res_unrelated = core.handle_system_event(
        {"event_type": "device_added", "device_name": "USB Webcam Mic"}
    )
    assert res_unrelated["handled"] is False
    assert res_unrelated["ignored"] is True
    assert not core._reinit_capture_flag.is_set()

    # Matching preferred device change (e.g., Voicemeeter restart) triggers targeted capture recovery
    res_match = core.handle_system_event(
        {"event_type": "device_state_changed", "device_name": "MAIN VOICEMEETER INPUT (VB-Audio)"}
    )
    assert res_match["handled"] is True
    assert res_match["action"] == "reinitialize_capture"
    assert core._reinit_capture_flag.is_set()


def test_display_off_keeps_wake_active_and_sleep_resume_recovers() -> None:
    core = VoiceDaemonCore(VoiceDaemonConfig(wake_enabled=True, mic_enabled=True))
    core._stream_open = True
    core._state = "wake_listening"

    # Display off NEVER pauses or suspends microphone capture
    res_off = core.handle_system_event({"event_type": "display_off"})
    assert res_off["action"] == "kept_active"
    assert core._need_mic_open() is True
    assert core._system_suspended is False

    # System suspend releases capture cleanly; system resume restores it
    res_susp = core.handle_system_event({"event_type": "system_suspend"})
    assert res_susp["action"] == "suspended"
    assert core._need_mic_open() is False

    res_res = core.handle_system_event({"event_type": "system_resume"})
    assert res_res["action"] == "reinitialize_capture"
    assert core._system_suspended is False
    assert core._need_mic_open() is True
    assert core._reinit_capture_flag.is_set()


def test_deepgram_disconnect_and_session_end_never_disable_local_wake() -> None:
    core = VoiceDaemonCore(VoiceDaemonConfig(wake_enabled=True, mic_enabled=True))
    core._runtime_initialized = True
    core._stream_open = True
    core._state = "listening"
    core._using_deepgram_session = True
    core.kws.reset = lambda: True  # type: ignore[method-assign]

    # Simulate Deepgram disconnect with fallback_policy=none -> must return cleanly to wake_listening!
    core._on_deepgram_asr_event(
        {
            "type": "provider_disconnected",
            "error": "ws_closed_1006",
            "fallback_policy": "none",
        }
    )
    assert core._using_deepgram_session is False
    assert core._state == "wake_listening"
    assert core._need_mic_open() is True
    assert core.cfg.wake_enabled is True
    assert core.cfg.mic_enabled is True

    # Simulate normal session end (silence timeout) -> zero Deepgram WS left open, mic & wake remain active
    core._state = "listening"
    core._end_session_unlocked(reason="silence_timeout")
    assert core._state == "wake_listening"
    assert core._need_mic_open() is True
    assert core.deepgram_asr.is_session_active() is False


def test_health_never_claims_ready_during_recovery_and_exposes_system_event_endpoint() -> None:
    core = VoiceDaemonCore(VoiceDaemonConfig(wake_enabled=True, mic_enabled=True))
    core._runtime_initialized = True
    core._stream_open = True
    core._state = "wake_listening"
    core.kws.status = lambda: SimpleNamespace(  # type: ignore[method-assign]
        installed=True,
        model_ready=True,
        loaded=True,
        enabled=True,
        mic_enabled=True,
        error=None,
        to_dict=lambda: {"model_ready": True, "loaded": True, "enabled": True, "error": None},
    )
    core.process_audio_frame(np.zeros(FRAME_SAMPLES, dtype=np.float32))

    # Healthy baseline
    h1 = core.health_dict()
    assert h1["daemon_version"] == DAEMON_PROTOCOL_VERSION
    assert h1["recovery_state"] == RecoveryState.HEALTHY
    assert h1["wake_detection_operational"] is True

    # Force recovery state -> wake_detection_operational MUST become False (never show Ready prematurely!)
    core.recovery.state = RecoveryState.REINITIALIZE_CAPTURE
    h2 = core.health_dict()
    assert h2["recovery_state"] == RecoveryState.REINITIALIZE_CAPTURE
    assert h2["wake_detection_operational"] is False
    assert h2["wake_inference_active"] is False

    # Authenticated /control/system-event endpoint
    tok = "test-recovery-token-12345678901234567890"
    app = build_voice_daemon_app(core, auth_token=tok)
    client = TestClient(app)
    assert client.post("/control/system-event", json={"event_type": "display_off"}).status_code == 401
    r = client.post(
        "/control/system-event",
        headers={"Authorization": f"Bearer {tok}"},
        json={"event_type": "display_off"},
    )
    assert r.status_code == 200
    assert r.json()["action"] == "kept_active"
