"""Unit tests for Friday Always-Available Wake-Word Runtime reliability, multi-channel downmix,
adaptive standby VAD CPU gating, 6-stage health telemetry, recovery logging, and diagnostic test."""

from __future__ import annotations

import time
from types import SimpleNamespace

import numpy as np
from starlette.testclient import TestClient

from integrations.miniskydive.voice.daemon import (
    DAEMON_PROTOCOL_VERSION,
    FRAME_SAMPLES,
    VoiceDaemonConfig,
    VoiceDaemonCore,
    build_voice_daemon_app,
    downmix_active_channels,
    preprocess_frame_for_kws,
    select_capture_format,
)
from integrations.miniskydive.voice.kws_engine import default_wake_phrases


def test_select_capture_format_falls_back_to_8ch_wasapi_voicemeeter() -> None:
    class FakeSD:
        def query_devices(self, device, kind):
            return {
                "index": 25,
                "name": "MAIN VOICEMEETER INPUT (VB-Audio Voicemeeter VAIO)",
                "max_input_channels": 8,
                "default_samplerate": 44100.0,
            }

        def check_input_settings(self, *, device, samplerate, channels, dtype):
            if channels != 8 or samplerate != 44100:
                raise RuntimeError("Invalid number of channels [PaErrorCode -9998]")

    sr, ch, name, idx = select_capture_format(FakeSD(), 25)
    assert sr == 44100
    assert ch == 8
    assert idx == 25
    assert "VOICEMEETER" in name


def test_downmix_active_channels_preserves_voicemeeter_snr_over_8_channels() -> None:
    sr = 44100
    n = 1411  # ~32ms at 44.1kHz
    t = np.arange(n, dtype=np.float32) / sr
    tone = 0.25 * np.sin(2.0 * np.pi * 600.0 * t)
    mat = np.zeros((n, 8), dtype=np.float32)
    mat[:, 0] = tone
    mat[:, 1] = tone
    # Channels 2..7 near-silent (as observed on Bleu's real Voicemeeter 8ch stream)
    mat[:, 2:] = 0.00001
    pcm16 = np.clip(mat * 32767.0, -32768, 32767).astype(np.int16).tobytes()

    mono, active = downmix_active_channels(pcm16, sr, 8)
    assert active == [0, 1]
    assert mono.size == int(round(n * 16000 / sr))
    # Active-channel downmix preserves full ~0.177 RMS (naive 8ch average would dilute 4x to ~0.044!)
    rms = float(np.sqrt(np.mean(mono * mono)))
    assert rms > 0.14


def test_adaptive_standby_vad_gates_steady_voicemeeter_floor_and_resets_kws() -> None:
    cfg = VoiceDaemonConfig(wake_enabled=True, mic_enabled=True)
    core = VoiceDaemonCore(cfg)
    core._runtime_initialized = True
    core._stream_open = True
    core._state = "wake_listening"

    kws_calls = {"decode": 0, "reset": 0}
    should_match = {"flag": False}

    def fake_kws(samples: np.ndarray, **kw):
        kws_calls["decode"] += 1
        if should_match["flag"]:
            return SimpleNamespace(matched=True, phrase="hey friday", confidence=0.96)
        return None

    def fake_reset():
        kws_calls["reset"] += 1

    core.kws.process_float32 = fake_kws  # type: ignore[method-assign]
    core.kws.reset = fake_reset  # type: ignore[method-assign]

    # Simulate Bleu's steady -26.2 dB Voicemeeter idle bed (rms ~0.049) for 160 frames (~5s)
    rng = np.random.default_rng(42)
    t = np.arange(FRAME_SAMPLES, dtype=np.float32) / 16000.0
    steady_bed = (0.049 * np.sqrt(2.0) * np.sin(2.0 * np.pi * 120.0 * t)).astype(np.float32)

    for _ in range(160):
        core.process_audio_frame(steady_bed)

    # Adaptive floor must catch up to ~0.049 and start skipping KWS decoding to save CPU!
    assert core._noise_floor_rms > 0.035
    assert core._kws_frames_skipped > 25

    # Simulate 2.2s standby silence -> automatic idle KWS reset clears stale decoder state
    core._kws_idle_since = time.monotonic() - 2.5
    core._kws_needs_reset = True
    core.process_audio_frame(steady_bed)
    assert kws_calls["reset"] >= 1

    # Now speak "Hey Friday" above the Voicemeeter bed -> triggers immediately and records last_wake_event
    should_match["flag"] = True
    speech_burst = (0.16 * np.sin(2.0 * np.pi * 440.0 * t) + rng.normal(0, 0.01, FRAME_SAMPLES)).astype(np.float32)
    evts = core.process_audio_frame(speech_burst)
    assert any(e.get("type") == "wake_detected" for e in evts)
    assert core._last_wake_event is not None
    assert core._last_wake_event["phrase"] == "hey friday"


def test_preprocess_frame_for_kws_handles_dc_clipping_and_quiet_voice() -> None:
    t = np.arange(FRAME_SAMPLES, dtype=np.float32) / 16000.0
    # 1) DC offset stripped
    dc_frame = (0.18 + 0.04 * np.sin(2.0 * np.pi * 300.0 * t)).astype(np.float32)
    clean_dc = preprocess_frame_for_kws(dc_frame)
    assert abs(float(np.mean(clean_dc))) < 1e-4

    # 2) Hot USB mic soft clipping guard stays within [-1, 1]
    hot_frame = (0.97 * np.sin(2.0 * np.pi * 300.0 * t)).astype(np.float32)
    clean_hot = preprocess_frame_for_kws(hot_frame)
    assert float(np.max(np.abs(clean_hot))) <= 1.0

    # 3) Normal/quiet speech preserves envelope without per-frame distortion
    quiet_frame = (0.012 * np.sin(2.0 * np.pi * 300.0 * t)).astype(np.float32)
    clean_quiet = preprocess_frame_for_kws(quiet_frame)
    assert abs(float(np.sqrt(np.mean(clean_quiet * clean_quiet))) - float(np.sqrt(np.mean(quiet_frame * quiet_frame)))) < 1e-4


def test_six_stage_health_recovery_ring_and_authenticated_diagnostic_endpoints() -> None:
    cfg = VoiceDaemonConfig(wake_enabled=True, mic_enabled=True)
    core = VoiceDaemonCore(cfg)
    core._runtime_initialized = True
    core._stream_open = True
    core._state = "wake_listening"
    core._device_name = "MAIN VOICEMEETER INPUT"
    core._capture_channels = 8
    core._active_channels = [0, 1]
    core.kws.status = lambda: SimpleNamespace(  # type: ignore[method-assign]
        model_ready=True,
        to_dict=lambda: {"model_ready": True, "enabled": True},
    )
    core.process_audio_frame(np.zeros(FRAME_SAMPLES, dtype=np.float32))

    # Recovery event ring caps at 12 entries
    for i in range(16):
        core.record_recovery_event("default_device_changed", "recovered", f"switch-{i}", recovery_ms=120.5)
    assert len(core._recovery_events) == 12
    assert core._recovery_events[-1]["detail"] == "switch-15"

    app = build_voice_daemon_app(core, auth_token="test-token-12345678901234567890")
    client = TestClient(app)

    # /health exposes 6-stage honesty + version without auth or secret leakage
    rh = client.get("/health")
    assert rh.status_code == 200
    hd = rh.json()
    assert hd["daemon_version"] == DAEMON_PROTOCOL_VERSION
    assert hd["runtime_initialized"] is True
    assert hd["mic_connected"] is True
    assert hd["audio_frames_arriving"] is True
    assert hd["wake_model_initialized"] is True
    assert hd["wake_detection_operational"] is True
    assert hd["capture_channels"] == 8
    assert hd["active_channels"] == [0, 1]

    # /control/diagnostic-test requires auth & never retains audio
    assert client.post("/control/diagnostic-test", json={"duration_s": 0.3}).status_code == 401
    rd = client.post(
        "/control/diagnostic-test",
        headers={"Authorization": "Bearer test-token-12345678901234567890"},
        json={"duration_s": 0.3},
    )
    assert rd.status_code == 200
    dd = rd.json()
    assert dd["ok"] is True
    assert dd["audio_retained"] is False
    assert dd["wake_detection_operational"] is True

    # /control/shutdown requires auth and sets shutdown flag
    assert client.post("/control/shutdown").status_code == 401
    rs = client.post(
        "/control/shutdown",
        headers={"Authorization": "Bearer test-token-12345678901234567890"},
    )
    assert rs.status_code == 200
    assert rs.json()["stopping"] is True
    assert core._shutdown_requested is True


def test_calibrated_default_wake_phrases_exclude_false_positive_variant() -> None:
    phrases = default_wake_phrases("hey friday")
    assert phrases == ("hey friday", "hei friday", "hay friday")
    assert "a friday" not in phrases
