"""Comprehensive verification suite for Temporary Gemini Voice Shutdown & Deepgram Voice Migration.

Covers Phases 2, 3, 4, 5, 6, 9, and 11:
- Reversible provider switch (`deepgram` <-> `gemini`, `jess` <-> `sienna`)
- Hard Gemini voice disablement (`disabled_temporarily`, zero Gemini HTTP calls or silent fallback)
- Deepgram Nova-3 transcript reconstruction across pauses (`is_final` + `speech_final` + `UtteranceEnd`)
- Bounded plain-text Nova-3 keyterm generation
- Separated STT vs TTS usage accounting in `VoiceUsageLedger`
- Local wake-word standby guarantee (zero paid Deepgram WS open while idle)
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

BRIDGE_DIR = Path(__file__).resolve().parents[1]
REPO_DIR = BRIDGE_DIR.parent
for p in (str(BRIDGE_DIR), str(REPO_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from deepgram_voice import (
    DeepgramNova3TranscriptAccumulator,
    build_deepgram_keyterms,
    build_deepgram_listen_params,
    clear_runtime_voice_overrides,
    get_deepgram_endpointing_ms,
    get_voice_provider_status,
    is_deepgram_voice_active,
    is_gemini_voice_disabled,
    resolve_deepgram_tts_voice,
    set_runtime_voice_provider,
)
from stt_providers import CloudSttRouter
from voice_engine import (
    VoiceTtsUnavailableError,
    _transcribe_with_gemini,
    get_canonical_voice_config,
    stream_active_tts_pcm,
    stream_gemini_tts_pcm,
)
from voice_usage_ledger import VoiceUsageLedger


@pytest.fixture(autouse=True)
def _clean_runtime_overrides():
    clear_runtime_voice_overrides()
    yield
    clear_runtime_voice_overrides()


def test_provider_status_switch_and_temporary_gemini_disablement(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FRIDAY_VOICE_PROVIDER", "deepgram")
    monkeypatch.setenv("FRIDAY_DEEPGRAM_TTS_VOICE", "jess")
    monkeypatch.setenv("FRIDAY_DEEPGRAM_ENDPOINTING_MS", "350")
    monkeypatch.setenv("DEEPGRAM_API_KEY", "dg-test-key-never-logged-12345")

    st = get_voice_provider_status()
    assert st["voice_provider"] == "deepgram"
    assert st["stt_provider"] == "deepgram_nova3"
    assert st["tts_provider"] == "deepgram_jess"
    assert st["gemini_voice_status"] == "disabled_temporarily"
    assert st["deepgram_tts_model"] == "flux-jess-en"
    assert st["deepgram_tts_endpoint"] == "/v2/speak"
    assert st["deepgram_endpointing_ms"] == 350
    assert st["allow_silent_gemini_fallback"] is False
    assert is_deepgram_voice_active() is True
    assert is_gemini_voice_disabled() is True

    # Guardrail: never allow Playground's 10ms endpointing setting
    monkeypatch.setenv("FRIDAY_DEEPGRAM_ENDPOINTING_MS", "10")
    assert get_deepgram_endpointing_ms() >= 150

    # Jess <-> Sienna comparison switch without touching dialogue architecture
    st_sienna = set_runtime_voice_provider(deepgram_voice="sienna", endpointing_ms=420)
    assert st_sienna["tts_provider"] == "deepgram_sienna"
    assert st_sienna["deepgram_tts_model"] == "flux-sienna-en"
    assert st_sienna["deepgram_endpointing_ms"] == 420

    # Canonical config reflects Deepgram Jess/Sienna
    cfg = get_canonical_voice_config()
    assert cfg["provider"] == "deepgram"
    assert cfg["voice_id"] == "deepgram:sienna"
    assert cfg["gemini_voice_status"] == "disabled_temporarily"

    # Hard Gemini shutdown: direct Gemini TTS & Gemini STT refuse execution immediately!
    async def _check_blocked() -> None:
        with pytest.raises(VoiceTtsUnavailableError) as exc_info:
            await stream_gemini_tts_pcm("Hello from Gemini.")
        assert exc_info.value.error_code == "gemini_voice_disabled_temporarily"

        gem_stt = await _transcribe_with_gemini(b"RIFF\x00\x00\x00\x00WAVE", "AIzaSyFakeNeverCalled123456")
        assert gem_stt is None

        # Active TTS entrypoint dispatches cleanly to Deepgram (not Gemini!)
        stream, meta = await stream_active_tts_pcm("Opening Spotify.", response_id="dg-test-1")
        out = bytearray()
        async for ch in stream:
            out.extend(ch)
        assert len(out) >= 64
        assert meta["provider"] == "deepgram"
        assert meta["voice_id"] == "deepgram:sienna"

    asyncio.run(_check_blocked())

    # CloudSttRouter prioritizes Deepgram Nova-3 and blocks Gemini Flash STT
    router = CloudSttRouter()
    chain, skipped = router._ordered_chain(preferred="auto")
    assert len(chain) >= 1 and chain[0].provider_id == "deepgram_nova3"
    assert any("gemini_flash:disabled_temporarily" in s for s in skipped)

    # Phase 11 Reversibility: instant rollback to Gemini Aoede without deleting code or keys
    st_rb = set_runtime_voice_provider(voice_provider="gemini")
    assert st_rb["voice_provider"] == "gemini"
    assert st_rb["tts_provider"] == "gemini_aoede"
    assert st_rb["gemini_voice_status"] == "enabled"
    assert get_canonical_voice_config()["voice_id"] == "gemini:Aoede"


def test_nova3_transcript_accumulator_reconstructs_full_utterance_across_pauses() -> None:
    acc = DeepgramNova3TranscriptAccumulator()

    # 1. VAD speech started
    ev0 = acc.feed_message({"type": "SpeechStarted", "timestamp": 0.12, "channel": [0, 1]})
    assert ev0 is not None and ev0.event_kind == "vad_speech_started"

    # 2. Interim transcript -> NEVER treated as final!
    ev1 = acc.feed_message(
        {
            "type": "Results",
            "is_final": False,
            "speech_final": False,
            "channel": {
                "alternatives": [
                    {
                        "transcript": "open chrome",
                        "confidence": 0.87,
                        "words": [{"word": "open", "start": 0.1, "end": 0.3, "confidence": 0.9}],
                    }
                ]
            },
        }
    )
    assert ev1 is not None
    assert ev1.event_kind == "interim"
    assert ev1.is_final is False and ev1.speech_final is False
    assert ev1.full_utterance == ""
    assert ev1.interim_transcript == "open chrome"

    # 3. First finalized segment while user pauses briefly (is_final=True, speech_final=False)
    ev2 = acc.feed_message(
        {
            "type": "Results",
            "is_final": True,
            "speech_final": False,
            "channel": {
                "alternatives": [
                    {
                        "transcript": "Open Chrome and",
                        "confidence": 0.96,
                        "words": [
                            {"word": "open", "punctuated_word": "Open", "start": 0.1, "end": 0.3, "confidence": 0.97},
                            {"word": "chrome", "punctuated_word": "Chrome", "start": 0.31, "end": 0.6, "confidence": 0.96},
                            {"word": "and", "punctuated_word": "and", "start": 0.61, "end": 0.75, "confidence": 0.95},
                        ],
                    }
                ]
            },
        }
    )
    assert ev2 is not None
    assert ev2.event_kind == "segment_final"
    assert ev2.speech_final is False
    assert ev2.finalized_segments == ["Open Chrome and"]

    # 4. Second segment arrives with speech_final=True -> MUST combine ALL prior finalized segments!
    ev3 = acc.feed_message(
        {
            "type": "Results",
            "is_final": True,
            "speech_final": True,
            "channel": {
                "alternatives": [
                    {
                        "transcript": "search for Alkaline Trio.",
                        "confidence": 0.94,
                        "words": [
                            {"word": "search", "start": 1.1, "end": 1.3, "confidence": 0.94},
                            {"word": "for", "start": 1.31, "end": 1.4, "confidence": 0.94},
                            {"word": "alkaline", "start": 1.41, "end": 1.75, "confidence": 0.93},
                            {"word": "trio", "start": 1.76, "end": 2.0, "confidence": 0.95},
                        ],
                    }
                ]
            },
        }
    )
    assert ev3 is not None
    assert ev3.event_kind == "utterance_final"
    assert ev3.speech_final is True
    assert ev3.full_utterance == "Open Chrome and search for Alkaline Trio."
    assert ev3.finalized_segments == ["Open Chrome and", "search for Alkaline Trio."]
    assert len(ev3.words) == 7
    assert ev3.confidence is not None and 0.94 <= ev3.confidence <= 0.96


def test_bounded_dynamic_keyterms_and_nova3_query_params() -> None:
    huge_app_list = [f"AppNumber{i}.exe" for i in range(400)]
    terms = build_deepgram_keyterms(
        app_names=["Spotify.exe", "Google Chrome", "Visual Studio Code"] + huge_app_list,
        aliases=["Alkaline Trio", "VS Code", "Deepgram"],
        max_terms=40,
    )
    assert len(terms) <= 40
    assert "Alkaline Trio" in terms
    assert "Spotify" in terms
    assert all(not t.lower().endswith(".exe") for t in terms)
    assert all(":" not in t for t in terms)  # Nova-3 keyterm prohibits legacy Nova-2 `:weight`

    params = build_deepgram_listen_params(language="en-US", endpointing_ms=350, streaming=True, keyterms=terms[:10])
    param_dict = dict(params)
    assert param_dict["model"] == "nova-3"
    assert param_dict["language"] == "en-US"
    assert param_dict["interim_results"] == "true"
    assert param_dict["smart_format"] == "true"
    assert param_dict["punctuate"] == "true"
    assert param_dict["vad_events"] == "true"
    assert param_dict["endpointing"] == "350"
    assert "keywords" not in param_dict
    assert sum(1 for k, _ in params if k == "keyterm") == 10


def test_separated_stt_and_tts_usage_accounting_in_ledger(tmp_path: Path) -> None:
    ledger = VoiceUsageLedger(db_path=tmp_path / "token_usage.db")

    # Record Deepgram Flux TTS request (cancelled mid-playback)
    rid = ledger.record_start(
        request_id="vreq-dg-001",
        provider="deepgram",
        model_id="flux-jess-en",
        voice_id="deepgram:jess",
        project_id="02260ee1-9b04-48a3-8e6b-b06bbb4875fb",
        credential_reference="deepgram:02260ee1-9b0",
        input_text="Sure thing, opening Spotify right now.",
        response_id="resp-dg-1",
    )
    fin = ledger.finalize_generation(
        request_id=rid,
        provider="deepgram",
        status="interrupted",
        model_id="flux-jess-en",
        generated_audio_duration_ms=2400,
        ttfa_ms=340.0,
        generation_duration_ms=890.0,
        billable_characters=38,
        connection_duration_ms=910.0,
        provider_request_id="dg-tts-req-1",
        cancel_reason="user_barge_in",
    )
    assert fin["billable_characters"] == 38
    assert fin["estimated_cost_usd"] is not None and fin["estimated_cost_usd"] > 0
    ledger.update_playback_metrics(request_id=rid, state="barge_in", played_audio_duration_ms=900, cancel_reason="user_barge_in")

    # Record separated Deepgram Nova-3 STT session
    stt_res = ledger.record_stt_session(
        provider="deepgram_nova3",
        model_id="nova-3",
        project_id="02260ee1-9b04-48a3-8e6b-b06bbb4875fb",
        language="en-US",
        streaming=True,
        connection_duration_ms=4200.0,
        audio_duration_ms=3600,
        transcript_chars=42,
        first_partial_ms=280.0,
        latency_ms=4200.0,
        status="completed",
        provider_request_id="dg-stt-req-1",
    )
    assert stt_res["ok"] is True
    assert stt_res["confirmed_cost_usd"] is None  # Never falsely marked confirmed invoice

    summary = ledger.summary_and_recent(limit=10)
    assert summary["daily"]["requests_total"] == 1
    assert summary["daily"]["billable_characters"] == 38
    assert summary["daily"]["played_audio_ms"] == 900
    assert summary["daily"]["discarded_audio_ms"] == 1500
    assert summary["daily"]["confirmed_cost_usd"] is None
    assert summary["daily_stt"]["sessions_total"] == 1
    assert summary["daily_stt"]["audio_duration_ms"] == 3600
    assert summary["daily_stt"]["connection_duration_ms"] == 4200.0
    assert summary["daily_stt"]["avg_first_partial_ms"] == 280.0
    assert summary["daily_stt"]["confirmed_cost_usd"] is None


def test_local_daemon_holds_zero_deepgram_connections_during_idle_standby(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FRIDAY_VOICE_PROVIDER", "deepgram")
    monkeypatch.setenv("DEEPGRAM_API_KEY", "dg-fake-standby-test-key")
    from integrations.miniskydive.voice.daemon import VoiceDaemonConfig, VoiceDaemonCore

    core = VoiceDaemonCore(VoiceDaemonConfig(wake_enabled=True, mic_enabled=True))
    h = core.health_dict()
    assert h["voice_provider"] == "deepgram"
    assert h["stt_provider"] == "deepgram_nova3"
    assert h["tts_provider"] == "deepgram_jess"
    assert h["gemini_voice_status"] == "disabled_temporarily"
    # Idle standby MUST NOT open a paid Deepgram WebSocket!
    assert core.deepgram_asr.is_session_active() is False
    assert core.deepgram_asr.is_connected() is False
    assert core.deepgram_asr.stats.sessions_opened == 0


def test_punctuated_nova3_mid_utterance_correction_detected() -> None:
    from integrations.miniskydive.adapter.speculative import detect_correction

    res = detect_correction("Open Chrome. Actually, no. Open Spotify instead.")
    assert res.is_correction is True
    assert res.cancelled_target == "Google Chrome"
    assert res.replacement is not None and res.replacement.target == "Spotify"


def test_recovery_boot_grace_prevents_false_startup_disconnect_alarm() -> None:
    import time
    from integrations.miniskydive.voice.recovery import (
        AudioCondition,
        AudioLivenessTracker,
        RecoveryState,
        SelfRecoveryStateMachine,
    )

    sm = SelfRecoveryStateMachine(boot_grace_s=8.0)
    tracker = AudioLivenessTracker()
    now = time.monotonic() + 2.0
    snap = tracker.snapshot(
        now_mono=now,
        need_mic_open=True,
        wake_expected=True,
        stream_open=False,
        capture_thread_alive=False,
        inference_thread_alive=False,
        kws_loaded=False,
        kws_error=None,
        rms_db=-96.0,
    )
    assert snap.condition == AudioCondition.MICROPHONE_DISCONNECTED
    d_grace = sm.tick(snap, now_mono=now)
    assert d_grace.state == RecoveryState.HEALTHY
    assert d_grace.action == "none"
    assert d_grace.diagnosis == "boot_initializing"

    d_after = sm.tick(snap, now_mono=sm.boot_mono + 11.0)
    assert d_after.action == "reinitialize_capture"
    assert d_after.state == RecoveryState.REINITIALIZE_CAPTURE

    # Even if frames already arrived during KWS model preload, boot grace suppresses restart_detector
    sm2 = SelfRecoveryStateMachine(boot_grace_s=10.0)
    tracker2 = AudioLivenessTracker()
    tracker2.record_frame_received(now_mono=sm2.boot_mono + 1.0)
    snap2 = tracker2.snapshot(
        now_mono=sm2.boot_mono + 2.0,
        need_mic_open=True,
        wake_expected=True,
        stream_open=True,
        capture_thread_alive=True,
        inference_thread_alive=True,
        kws_loaded=False,
        kws_error=None,
        rms_db=-45.0,
    )
    assert snap2.condition == AudioCondition.WAKE_DETECTOR_STALLED
    assert sm2.tick(snap2, now_mono=sm2.boot_mono + 2.0).action == "none"


def test_stop_listening_releases_lock_during_deepgram_close(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FRIDAY_VOICE_PROVIDER", "deepgram")
    monkeypatch.setenv("DEEPGRAM_API_KEY", "dg-fake-lock-test-key")
    from integrations.miniskydive.voice.daemon import VoiceDaemonConfig, VoiceDaemonCore

    core = VoiceDaemonCore(VoiceDaemonConfig(wake_enabled=True, mic_enabled=True))
    core._using_deepgram_session = True
    core._state = "listening"
    lock_held_by_call: list[tuple[bool, bool]] = []

    def _fake_close(*, reason: str = "", cancel: bool = False, wait: bool = False) -> None:
        acquired = core._lock.acquire(blocking=False)
        lock_held_by_call.append((wait, not acquired))
        if acquired:
            core._lock.release()

    monkeypatch.setattr(core.deepgram_asr, "close_session", _fake_close)
    out = core.stop_listening()
    assert out["ok"] is True
    assert lock_held_by_call[0] == (True, False)


def test_ptt_deepgram_final_closes_session_immediately(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FRIDAY_VOICE_PROVIDER", "deepgram")
    monkeypatch.setenv("DEEPGRAM_API_KEY", "dg-fake-ptt-test-key")
    from integrations.miniskydive.voice.daemon import VoiceDaemonConfig, VoiceDaemonCore

    core = VoiceDaemonCore(VoiceDaemonConfig(wake_enabled=True, mic_enabled=True))
    core._state = "listening"
    core._ptt_active = True
    core._privacy_paused = False
    core._session_id = "sess-ptt-1"
    monkeypatch.setattr(core.deepgram_asr, "close_session", lambda **kw: None)

    core._on_deepgram_asr_event({"type": "deepgram_final", "text": "Open Spotify."})
    assert core._session_id is None
    assert core._state == "wake_listening"


def test_set_executing_tracks_and_clears_ttl_timestamp() -> None:
    from integrations.miniskydive.voice.daemon import VoiceDaemonConfig, VoiceDaemonCore

    core = VoiceDaemonCore(VoiceDaemonConfig(wake_enabled=True, mic_enabled=True))
    core.set_executing(True)
    assert core._executing is True
    assert core._executing_started_at > 0.0
    core.set_executing(False)
    assert core._executing is False
    assert core._executing_started_at == 0.0


def test_room_noise_and_single_click_do_not_prevent_silence_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    import time
    import numpy as np
    from integrations.miniskydive.voice.daemon import VoiceDaemonConfig, VoiceDaemonCore

    core = VoiceDaemonCore(VoiceDaemonConfig(wake_enabled=True, mic_enabled=True, silence_timeout_s=3.0))
    core._state = "listening"
    core._noise_floor_rms = 0.004  # -48 dB ambient floor
    core._using_deepgram_session = True
    monkeypatch.setattr(core.deepgram_asr, "is_session_active", lambda: True)
    monkeypatch.setattr(core.deepgram_asr, "feed_float32", lambda *a, **kw: True)
    monkeypatch.setattr(core.deepgram_asr, "close_session", lambda **kw: None)
    now = time.perf_counter()
    core._listen_started_at = now - 3.5
    core._last_voice_activity_at = now - 3.1

    # Single-frame -37 dB noise / bump must NOT hold session open forever
    room_noise = np.full(512, 0.014, dtype=np.float32)  # ~ -37.1 dB
    evts = core.process_audio_frame(room_noise, from_capture_queue=True)
    assert any(e["type"] == "session_ended" and e["reason"] == "silence_timeout" for e in evts)
    assert core._state == "wake_listening"


def test_boot_grace_suppresses_audio_buffer_stalled_and_kws_skips_while_loading() -> None:
    import numpy as np
    from integrations.miniskydive.voice.daemon import VoiceDaemonConfig, VoiceDaemonCore
    from integrations.miniskydive.voice.recovery import (
        AudioCondition,
        AudioLivenessTracker,
        SelfRecoveryStateMachine,
    )

    sm = SelfRecoveryStateMachine(boot_grace_s=15.0)
    tracker = AudioLivenessTracker()
    tracker.mark_stream_opened(now_mono=sm.boot_mono + 0.5)
    for i in range(10):
        tracker.record_frame_received(now_mono=sm.boot_mono + 4.0 + i * 0.05, occupancy=12)
    snap = tracker.snapshot(
        now_mono=sm.boot_mono + 5.0,
        need_mic_open=True,
        wake_expected=True,
        stream_open=True,
        capture_thread_alive=True,
        inference_thread_alive=True,
        kws_loaded=False,
        kws_error=None,
        rms_db=-45.0,
    )
    assert snap.condition == AudioCondition.AUDIO_BUFFER_STALLED
    assert sm.tick(snap, now_mono=sm.boot_mono + 5.0).action == "none"

    core = VoiceDaemonCore(VoiceDaemonConfig(wake_enabled=True, mic_enabled=True))
    core._state = "wake_listening"
    assert core.kws.is_loaded() is False
    # Must return cleanly without blocking on kws._lock to load ONNX
    assert core.process_audio_frame(np.full(512, 0.02, dtype=np.float32), from_capture_queue=True) == []


def test_backend_phonetic_resolver_preserves_youtube_over_unity_hub() -> None:
    from bridge.phonetic_resolver import ContextualPhoneticResolver

    res = ContextualPhoneticResolver()
    out = res.resolve(
        "Open YouTube.",
        asr_confidence=1.0,
        installed_apps=["Unity Hub"],
    )
    assert out.action_tier == "preserve_raw"
    assert out.clarification_prompt is None


def test_double_clap_detector_fires_on_pair_and_ignores_noise_or_single() -> None:
    from integrations.miniskydive.voice.daemon import detect_double_clap

    # Quiet typing ignored
    fired, lc, lf = detect_double_clap(rms=0.03, peak=0.22, now_mono=1.0, last_clap_mono=0.0, last_fire_mono=0.0)
    assert (fired, lc, lf) == (False, 0.0, 0.0)

    # Sustained loud music (low crest) ignored
    fired, lc, lf = detect_double_clap(rms=0.45, peak=0.80, now_mono=1.2, last_clap_mono=0.0, last_fire_mono=0.0)
    assert (fired, lc, lf) == (False, 0.0, 0.0)

    # First sharp clap arms window without firing
    fired, lc, lf = detect_double_clap(rms=0.08, peak=0.72, now_mono=2.0, last_clap_mono=0.0, last_fire_mono=0.0)
    assert fired is False and lc == 2.0

    # Immediate echo frame (<120ms refractory) does not self-trigger
    fired, lc, lf = detect_double_clap(rms=0.08, peak=0.70, now_mono=2.05, last_clap_mono=lc, last_fire_mono=lf)
    assert fired is False and lc == 2.0

    # Second clap 300ms later fires and sets cooldown
    fired, lc, lf = detect_double_clap(rms=0.08, peak=0.74, now_mono=2.30, last_clap_mono=lc, last_fire_mono=lf)
    assert fired is True and lc == 0.0 and lf == 2.30

    # Clap during 2.5s cooldown ignored
    fired, lc, lf = detect_double_clap(rms=0.08, peak=0.74, now_mono=3.0, last_clap_mono=lc, last_fire_mono=lf)
    assert fired is False and lc == 0.0 and lf == 2.30


def test_response_style_varies_and_voice_policy_keeps_natural_sentences() -> None:
    from bridge.response_style import ResponseStylePolicy, _LAST_PICK_INDEX
    from bridge.voice_policy import _CATEGORY_SPEECH_BUDGETS

    _LAST_PICK_INDEX.pop("app_opened", None)
    r1 = ResponseStylePolicy.format_app_opened("Chrome").spoken_text
    r2 = ResponseStylePolicy.format_app_opened("Chrome").spoken_text
    r3 = ResponseStylePolicy.format_app_opened("Chrome").spoken_text
    assert r1 == "Chrome is open."
    assert len({r1, r2, r3}) == 3

    assert _CATEGORY_SPEECH_BUDGETS["casual_conversation"][0] >= 240
    assert _CATEGORY_SPEECH_BUDGETS["contextual_followup"][0] >= 260
    assert _CATEGORY_SPEECH_BUDGETS["simple_command"][0] >= 180


def test_overhaul_invariants_incomplete_utterance_lifecycle_spotify_and_ocr() -> None:
    import asyncio
    from bridge.deepgram_voice import DeepgramNova3TranscriptAccumulator, is_incomplete_utterance
    from bridge.phonetic_resolver import ContextualPhoneticResolver
    from bridge.slot_filling import spotify_media_matches_query
    from bridge.ocr_engine import extract_ocr_boxes
    from bridge.conversation_coordinator import ConversationCoordinator, ExecutionObserver, PlanStep, TaskPlan

    # 1) Trailing conjunction holds Deepgram speech_final open instead of firing prematurely
    assert is_incomplete_utterance("Open Chrome and") is True
    assert is_incomplete_utterance("Open Chrome.") is False
    acc = DeepgramNova3TranscriptAccumulator()
    u = acc.feed_message({
        "type": "Results",
        "is_final": True,
        "speech_final": True,
        "channel": {"alternatives": [{"transcript": "Open Chrome and", "confidence": 0.91}]},
    })
    assert u is not None and u.event_kind == "segment_final" and u.speech_final is False

    # 2) Phonetic resolver never turns "Open Chrome and" into Google Chrome vs Google Calendar
    pr = ContextualPhoneticResolver().resolve(
        "Open Chrome and",
        asr_confidence=0.91,
        installed_apps=["Google Chrome", "Google Calendar"],
    )
    assert pr.action_tier != "ambiguous"

    # 3) Whole-word & version-tag Spotify matching
    assert spotify_media_matches_query("Red Taylor Swift", "Red", "Taylor Swift") is True
    assert spotify_media_matches_query("Red", "Tired", "Somebody") is False
    assert spotify_media_matches_query("Red Taylor Swift", "Red (Taylor's Version)", "Taylor Swift") is False
    assert spotify_media_matches_query("Red Taylor's Version", "Red (Taylor's Version)", "Taylor Swift") is True

    # 4) ExecutionObserver never certifies playback_verified without playing=True + matched title
    step = PlanStep(step_id="s1", title="Play Red", capability="local.spotify.play", args={"entity": "Red Taylor Swift"})
    ok, _, ev = ExecutionObserver.verify_observation(step, {"evidence": {"playback_verified": True}})
    assert ok is False and ev["playback_verified"] is False

    # 5) OCR enforces require_roi=True
    ocr_res = extract_ocr_boxes(b"fake-bytes", require_roi=True)
    assert ocr_res["ok"] is False and ocr_res["error"] == "roi_required_for_grounding"

    # 6) cancel_task cannot overwrite an already-verified task
    coord = ConversationCoordinator()
    st = coord.get_or_create_state("conv-immut")
    t = TaskPlan(task_id="t-done", conversation_id="conv-immut", goal="Open Chrome", required_outcome="Chrome is open", status="verified", steps=[])
    st.tasks[t.task_id] = t
    out = coord.cancel_task("conv-immut", "t-done")
    assert out["stale_ignored"] is True and out["task"]["status"] == "verified"

    # 7) cancel_active_tts with all-empty IDs is a safe no-op (never cancels all streams globally)
    from bridge.voice_engine import cancel_active_tts
    res = asyncio.run(cancel_active_tts())
    assert res["cancelled_active_streams"] == []


def _synth_broadband_clap(peak: float = 0.78, n: int = 512, seed: int = 7) -> Any:
    import numpy as np
    rng = np.random.default_rng(seed)
    t = np.arange(n, dtype=np.float32) / 16000.0
    # Percussive broadband hand clap: fast attack + ~6ms exponential decay concentrated in 1–6 kHz
    noise = rng.standard_normal(n).astype(np.float32)
    # High-pass difference emphasizes 1.5–6.5 kHz hand-clap snap
    hp = np.diff(noise, prepend=noise[0])
    env = np.zeros(n, dtype=np.float32)
    env[40:] = np.exp(-(t[40:] - t[40]) / 0.0045)
    sig = hp * env
    sig = sig / (float(np.max(np.abs(sig))) + 1e-9) * peak
    return sig.astype(np.float32)


def test_acoustic_clap_detector_single_double_and_false_positive_rejection() -> None:
    import numpy as np
    from integrations.miniskydive.voice.daemon import AcousticClapDetector

    t = np.arange(512, dtype=np.float32) / 16000.0
    quiet = np.full(512, 0.002, dtype=np.float32)
    clap1 = _synth_broadband_clap(peak=0.80, seed=11)
    clap2 = _synth_broadband_clap(peak=0.82, seed=29)
    # Desk thump: strong 110 Hz low-frequency impulse
    thump = (np.sin(2.0 * np.pi * 110.0 * t) * np.exp(-t / 0.008)).astype(np.float32)
    thump = thump / (float(np.max(np.abs(thump))) + 1e-9) * 0.88
    # Tonal notification chime: 1800 Hz pure sine burst
    chime = (np.sin(2.0 * np.pi * 1800.0 * t) * np.exp(-t / 0.010)).astype(np.float32)
    chime = chime / (float(np.max(np.abs(chime))) + 1e-9) * 0.80
    # Sustained loud music (continuous high RMS, low crest)
    music = (0.35 * np.sin(2.0 * np.pi * 220.0 * t) + 0.25 * np.sin(2.0 * np.pi * 1600.0 * t)).astype(np.float32)

    def _run(det: AcousticClapDetector, sig: np.ndarray, ts: float, *, during_tts: bool = False):
        rms = float(np.sqrt(np.mean(sig * sig)))
        peak = float(np.max(np.abs(sig)))
        return det.process_frame(sig, rms=rms, peak=peak, noise_floor_rms=0.004, now_mono=ts, during_tts=during_tts)

    # 1) Reject desk thump, chime, sustained music in both single & double modes
    for mode in ("double", "single", "either"):
        det = AcousticClapDetector(mode=mode, sensitivity=0.65)
        _run(det, quiet, 0.5)
        assert _run(det, thump, 1.0) is None
        _run(det, quiet, 1.1)
        assert _run(det, thump, 1.35) is None
        _run(det, quiet, 1.6)
        assert _run(det, chime, 2.0) is None
        _run(det, quiet, 2.1)
        assert _run(det, chime, 2.35) is None
        assert _run(det, music, 3.0) is None
        assert _run(det, music, 3.30) is None

    # 2) Double-clap mode: single clap arms without firing; second clap 280ms later fires; cooldown blocks immediate refire
    det_dbl = AcousticClapDetector(mode="double", sensitivity=0.65)
    _run(det_dbl, quiet, 0.5)
    assert _run(det_dbl, clap1, 1.00) is None
    _run(det_dbl, quiet, 1.15)
    ev = _run(det_dbl, clap2, 1.28)
    assert ev is not None and ev.fired is True and ev.mode == "double"
    _run(det_dbl, quiet, 1.50)
    assert _run(det_dbl, clap1, 1.80) is None  # inside 2.2s cooldown

    # 3) Single-clap mode: one clean broadband clap activates immediately
    det_sgl = AcousticClapDetector(mode="single", sensitivity=0.65)
    _run(det_sgl, quiet, 0.5)
    ev_s = _run(det_sgl, clap1, 1.00)
    assert ev_s is not None and ev_s.fired is True and ev_s.mode == "single"


def test_always_on_tts_barge_in_preroll_buffering_and_quiet_kws_lift(monkeypatch: pytest.MonkeyPatch) -> None:
    import time
    import numpy as np
    from integrations.miniskydive.voice.daemon import (
        VoiceDaemonConfig,
        VoiceDaemonCore,
        preprocess_frame_for_kws,
    )

    # 1) Quiet speech lifted cleanly while ambient fan hum stays untouched
    quiet_speech = np.sin(2.0 * np.pi * 440.0 * np.arange(512, dtype=np.float32) / 16000.0) * 0.04
    lifted = preprocess_frame_for_kws(quiet_speech, noise_floor_rms=0.004)
    assert float(np.max(np.abs(lifted))) > float(np.max(np.abs(quiet_speech))) * 1.8
    fan_hum = np.full(512, 0.003, dtype=np.float32)
    assert float(np.max(np.abs(preprocess_frame_for_kws(fan_hum, noise_floor_rms=0.004)))) <= 0.004

    # 2) set_speaking keeps KWS hot during normal TTS, only guards when spoken text contains "friday"
    core = VoiceDaemonCore(VoiceDaemonConfig(wake_enabled=True, clap_enabled=True, clap_mode="single", mic_enabled=True))
    now_before = time.perf_counter()
    core.set_speaking(True, mode="normal", spoken_text="Opening Chrome now.")
    assert (core._kws_suppress_until - now_before) < 0.6
    core.set_speaking(True, mode="normal", spoken_text="Hey, I am Friday and I am here.")
    assert (core._kws_suppress_until - time.perf_counter()) >= 1.0

    # 3) Clap during TTS triggers barge_in (via='clap'), stops speaking, and enters listening with pre-roll
    fed_chunks: list[int] = []
    monkeypatch.setattr(core.deepgram_asr, "is_enabled_and_configured", lambda: True)
    monkeypatch.setattr(core.deepgram_asr, "is_session_active", lambda: False)
    monkeypatch.setattr(core.deepgram_asr, "open_session", lambda **kw: True)
    monkeypatch.setattr(core.deepgram_asr, "feed_float32", lambda s, **kw: (fed_chunks.append(int(s.size)) or True))

    core.set_speaking(True, mode="normal", spoken_text="Opening Chrome now.")
    core._speaking_started_at = time.perf_counter() - 0.5
    core.process_audio_frame(np.full(512, 0.002, dtype=np.float32), from_capture_queue=True)
    clap = _synth_broadband_clap(peak=0.88, seed=42)
    evts = core.process_audio_frame(clap, from_capture_queue=True)
    assert any(e.get("type") == "barge_in" and e.get("via") == "clap" for e in evts)
    assert core._speaking is False
    assert core._state == "listening"
    assert len(fed_chunks) >= 2  # pre-roll frames preserved immediately into Deepgram queue!

    # 4) update_config updates clap_mode & clap_sensitivity live
    core.update_config({"clap_mode": "either", "clap_sensitivity": 0.8})
    assert core.cfg.clap_mode == "either" and core.clap_detector.mode == "either"
    assert abs(core.clap_detector.sensitivity - 0.8) < 1e-6


def test_daemon_post_tts_followup_reopens_listening_and_preserves_barge_in(monkeypatch: pytest.MonkeyPatch) -> None:
    from integrations.miniskydive.voice.daemon import VoiceDaemonConfig, VoiceDaemonCore

    core = VoiceDaemonCore(VoiceDaemonConfig(wake_enabled=True, mic_enabled=True))
    monkeypatch.setattr(core.deepgram_asr, "is_enabled_and_configured", lambda: False)

    # 1) Even if _session_id expired during slow LLM thinking, set_speaking(False, keep_listening=True)
    #    recreates a session and enters `listening` so the user can reply immediately without re-waking!
    core._session_id = None
    core._state = "speaking"
    out = core.set_speaking(False, keep_listening=True)
    assert out["state"] == "listening"
    assert core._session_id is not None

    # 2) Explicit keep_listening=False returns cleanly to standby
    core._state = "speaking"
    out2 = core.set_speaking(False, keep_listening=False)
    assert out2["state"] == "wake_listening"

    # 3) If daemon already transitioned to `listening` (e.g. wake/clap barge-in), a late
    #    set_speaking(False, keep_listening=None) must NOT reset or kill the live listening session!
    core._state = "listening"
    core._session_id = "sess-live-bargein"
    out3 = core.set_speaking(False)
    assert out3["state"] == "listening"
    assert core._session_id == "sess-live-bargein"


def test_friday_chat_casual_voice_greeting_strips_wake_and_enforces_short_spoken_reply(tmp_path: Path) -> None:
    from friday_chat import _build_system_prompt
    from snapshot_store import SnapshotStore

    store = SnapshotStore(workspace_dir=tmp_path, live_mode=False)
    prompt, meta = _build_system_prompt(
        store=store,
        last_user_message="Hey Friday, how's it going?",
        include_memory=False,
        include_pulse=False,
        include_graph=False,
        include_tasks=False,
        voice_mode=True,
    )
    assert meta["recall_mode"] == "progressive_casual"
    assert "VOICE MODE ACTIVE" in prompt
    assert "CASUAL CHECK-IN" in prompt






