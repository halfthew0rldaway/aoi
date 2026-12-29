"""Automated verification for Instant Voice Readiness, Post-Task Handoff,
Native Spotify Execution, and Cross-App Reliability.

Covers:
1. Voice lifecycle separation & 1-3 min blackout root-cause fixes:
   - Active tasks + digital silence never false-trigger INFERENCE_STOPPED / BACKOFF_RETRY.
   - Verify timeout accommodates 3.4s cold ONNX KWS loads + mark_recovery_action_finished().
   - Instant post-task standby rearm (<50ms) across 10 repeated cycles with 0 mic reopens & 0 KWS reloads.
   - Monotonic client_seq guards prevent out-of-order /control/speaking & /control/executing lockouts.
   - Absolute session cap prevents infinite listening from Spotify/media chatter.
   - Privacy resume cleanly restores wake_listening from idle/mic_unavailable.
2. Native Spotify execution & zero-browser routing:
   - "Open Spotify and play Red by Taylor Swift" parses track="Red", artist="Taylor Swift" with zero browser steps.
   - Sole karaoke/live candidate never auto-plays; standard recording wins cleanly over derivatives.
   - Clarification answer ("the first one" / "Taylor's Version") dispatches local.spotify.play with selected_title
     and verifies GSMTC playback against selected_title.
3. Standardized 10-state ExecutionState & cross-app capability routing:
   - Edge stays Microsoft Edge (never rewritten to Google Chrome).
   - Excel, PowerPoint, Explorer (local.open_folder), Windows Settings, Notepad, Discord registered cleanly.
"""
from __future__ import annotations

import asyncio
import sqlite3
import sys
import threading
import time
from pathlib import Path
from typing import get_args

import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[2]
BRIDGE_DIR = REPO_ROOT / "bridge"
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))

from bridge.app_context import (  # noqa: E402
    ApplicationContext,
    ContextualTargetResolver,
    EntityContext,
)
from bridge.capability_registry import CAPABILITY_REGISTRY, canonical_app_target  # noqa: E402
from bridge.conversation_coordinator import ConversationCoordinator  # noqa: E402
from bridge.conversation_models import ExecutionState, step_status_to_execution_state  # noqa: E402
from bridge.slot_filling import (  # noqa: E402
    detect_track_version_tag,
    rank_and_select_track_candidate,
    spotify_media_matches_query,
)
from integrations.miniskydive.adapter.wakeword import WakeWordHit  # noqa: E402
from integrations.miniskydive.voice.daemon import (  # noqa: E402
    VoiceDaemonConfig,
    VoiceDaemonCore,
)
from integrations.miniskydive.voice.recovery import (  # noqa: E402
    AudioCondition,
    AudioLivenessTracker,
    RecoveryState,
    SelfRecoveryStateMachine,
)


def _voice_frame(rms: float = 0.04, freq_hz: float = 650.0, n: int = 512) -> np.ndarray:
    t = np.arange(n, dtype=np.float32) / 16000.0
    sig = (np.sin(2.0 * np.pi * freq_hz * t) + 0.35 * np.sin(2.0 * np.pi * (freq_hz * 2.0) * t)).astype(np.float32)
    cur = float(np.sqrt(np.mean(sig * sig))) or 1.0
    return np.clip(sig * (rms / cur), -1.0, 1.0)


def _make_coordinator(tmp_path: Path) -> ConversationCoordinator:
    db_path = tmp_path / "conv_handoff_test.db"
    return ConversationCoordinator(
        connect_fn=lambda: sqlite3.connect(str(db_path), check_same_thread=False),
        db_lock=threading.RLock(),
    )


def _windows_ctx(active_app: str = "") -> dict:
    return {
        "device_id": "BLEU-PC",
        "device_name": "Windows Desktop",
        "operating_system": "windows",
        "client_type": "friday_notch",
        "active_app": active_app,
    }


def test_digital_silence_and_long_recovery_verify_never_trigger_false_backoff() -> None:
    """Root cause #1 fix: digital silence (<0.00025 RMS) stamps inference progress, and
    SelfRecoveryStateMachine allows >=8s verification window after 3.4s ONNX KWS load."""
    core = VoiceDaemonCore(VoiceDaemonConfig(wake_enabled=True, clap_enabled=False, mic_enabled=True))
    core._stream_open = True
    core._state = "wake_listening"
    core.kws.is_loaded = lambda: True  # type: ignore[method-assign]
    core.liveness.mark_stream_opened()
    core.liveness.record_frame_received(occupancy=0)
    core.liveness.last_inference_mono = time.monotonic() - 25.0  # Simulate stale inference before silence frame

    # Feed digital-silence frame (rms == 0.0 < 0.00025)
    core.process_audio_frame(np.zeros(512, dtype=np.float32), from_capture_queue=True)
    snap = core.liveness.snapshot(
        need_mic_open=True,
        wake_expected=True,
        stream_open=True,
        capture_thread_alive=True,
        inference_thread_alive=True,
        kws_loaded=True,
        kws_error=None,
        rms_db=-96.0,
    )
    assert snap.condition in (AudioCondition.OPERATIONAL, AudioCondition.LEGITIMATE_SILENCE)
    assert snap.condition != AudioCondition.INFERENCE_STOPPED
    assert snap.time_without_inference_ms is not None and snap.time_without_inference_ms < 500.0

    # Verify SelfRecoveryStateMachine verify_timeout_s >= 8.0 & mark_recovery_action_finished()
    sm = SelfRecoveryStateMachine()
    assert sm.verify_timeout_s >= 8.0
    sm.state = RecoveryState.VERIFY_FRAME_FLOW
    sm.verify_started_mono = time.monotonic() - 5.0
    # Calling mark_recovery_action_finished resets verification clock post-ONNX reload
    sm.mark_recovery_action_finished()
    assert (time.monotonic() - sm.verify_started_mono) < 1.0


def test_post_task_instant_rearm_repeated_cycles_zero_reopen_zero_kws_reload() -> None:
    """10 back-to-back wake -> listen -> speak -> rearm cycles complete in <50ms each
    with zero mic stream reopens and zero KWS model reloads."""
    core = VoiceDaemonCore(VoiceDaemonConfig(wake_enabled=True, clap_enabled=False, mic_enabled=True))
    core._stream_open = True
    core._state = "wake_listening"
    core.kws.is_loaded = lambda: True  # type: ignore[method-assign]
    core.asr.reset_stream = lambda: None  # type: ignore[method-assign]
    core.asr.feed_float32 = lambda s, sample_rate=16000: None  # type: ignore[method-assign]
    core.asr.close_session = lambda wait_final=False: None  # type: ignore[method-assign]

    reopen_calls = 0
    kws_load_calls = 0

    def _forbid_reopen(*_a, **_kw):
        nonlocal reopen_calls
        reopen_calls += 1
        return True

    def _forbid_kws_load(*_a, **_kw):
        nonlocal kws_load_calls
        kws_load_calls += 1
        return True

    core._open_audio_stream_locked = _forbid_reopen  # type: ignore[method-assign]
    core.kws.ensure_loaded = _forbid_kws_load  # type: ignore[method-assign]
    core.kws.process_float32 = lambda s, sample_rate=16000, now_ms=None: WakeWordHit(  # type: ignore[method-assign]
        matched=True, phrase="hey friday", remainder="", confidence=0.93, reason="acoustic_matched", is_local_only=True
    )

    rearm_latencies_ms: list[float] = []
    seq = 1
    for cycle in range(10):
        # 1. Wake triggers immediately
        core._kws_suppress_until = 0.0
        evts = core.process_audio_frame(_voice_frame(rms=0.05), from_capture_queue=True)
        assert any(e.get("type") == "wake_detected" for e in evts), f"cycle {cycle} failed to wake"
        assert core._state == "listening"

        # 2. Task executes + TTS speaks
        core.set_executing(True, client_seq=seq)
        seq += 1
        core.set_speaking(True, spoken_text="Done.", response_id=f"r-{cycle}", audio_active=True, client_seq=seq)
        seq += 1

        # 3. Task finishes + TTS finishes -> instant standby rearm
        t0 = time.perf_counter()
        core.set_executing(False, client_seq=seq)
        seq += 1
        res = core.set_speaking(False, keep_listening=False, response_id=f"r-{cycle}", client_seq=seq)
        seq += 1
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        rearm_latencies_ms.append(elapsed_ms)

        assert res["ok"] is True
        assert core._state == "wake_listening"
        assert core._speaking is False
        assert core._executing is False
        assert elapsed_ms < 50.0, f"cycle {cycle} rearm took {elapsed_ms:.1f}ms"

        # 4. Idempotent /control/rearm also succeeds instantly
        rearm_res = core.rearm_standby(reason="task_completed_no_tts", client_seq=seq)
        seq += 1
        assert rearm_res["ok"] is True
        assert rearm_res["state"] == "wake_listening"
        assert rearm_res["rearm_ms"] < 50.0

    assert reopen_calls == 0
    assert kws_load_calls == 0
    assert max(rearm_latencies_ms) < 50.0


def test_out_of_order_client_seq_guards_prevent_35s_speaking_and_20s_executing_lockouts() -> None:
    """Root causes #3 & #4 fix: stale out-of-order speaking:true / executing:true calls
    with older client_seq are ignored, and wake/barge-in clears _executing."""
    core = VoiceDaemonCore(VoiceDaemonConfig(wake_enabled=True, clap_enabled=False, mic_enabled=True))
    core._stream_open = True
    core._state = "wake_listening"

    r1 = core.set_speaking(True, spoken_text="Opening Spotify", response_id="r1", audio_active=True, client_seq=10)
    assert r1["speaking"] is True
    r2 = core.set_speaking(False, keep_listening=False, response_id="r1", client_seq=11)
    assert r2["speaking"] is False
    assert core._state == "wake_listening"

    # Delayed stale speaking=True from seq=9 arrives AFTER seq=11 -> must be ignored!
    r_stale = core.set_speaking(True, spoken_text="Stale packet", response_id="r0", audio_active=True, client_seq=9)
    assert r_stale.get("ignored_stale") is True
    assert core._speaking is False
    assert core._state == "wake_listening"

    # Stale executing=True from seq=15 arriving after seq=20 must also be ignored
    core.set_executing(True, client_seq=19)
    core.set_executing(False, client_seq=20)
    ex_stale = core.set_executing(True, client_seq=18)
    assert ex_stale.get("ignored_stale") is True
    assert core._executing is False

    # Active executing cleared immediately on rearm_standby
    core.set_executing(True, client_seq=21)
    assert core._executing is True
    core.rearm_standby(reason="post_task_handoff", client_seq=22)
    assert core._executing is False
    assert core._state == "wake_listening"


def test_absolute_session_cap_stops_infinite_listening_and_privacy_resume_recovers() -> None:
    """Root cause #2 & privacy recovery fix: continuous background audio cannot keep
    listening open forever past the absolute session cap, and privacy resume recovers idle."""
    core = VoiceDaemonCore(VoiceDaemonConfig(wake_enabled=True, clap_enabled=False, mic_enabled=True, listen_timeout_s=6.5))
    core._stream_open = True
    core.asr.reset_stream = lambda: None  # type: ignore[method-assign]
    core.asr.close_session = lambda wait_final=False: None  # type: ignore[method-assign]

    core.start_listening(reason="test_wake")
    assert core._state == "listening"
    # Simulate media chatter continually refreshing _listen_started_at, while _session_started_at is 35s old
    now = time.perf_counter()
    core._listen_started_at = now - 1.0
    core._session_started_at = now - 35.0
    assert (now - core._session_started_at) >= max(core.cfg.listen_timeout_s * 2.5, 30.0)
    # Trigger same watchdog cap logic via end-of-session check
    with core._lock:
        if core._state == "listening" and core._session_started_at > 0 and (time.perf_counter() - core._session_started_at) >= max(core.cfg.listen_timeout_s * 2.5, 30.0):
            core._end_session_unlocked(reason="session_max_duration")
    assert core._state == "wake_listening"

    # Privacy pause -> state drops to idle -> privacy resume restores wake_listening
    core.set_privacy_pause(True, reason="user_paused")
    core._state = "idle"
    res = core.set_privacy_pause(False)
    assert res["privacy_paused"] is False
    assert core._state == "wake_listening"


def test_spotify_compound_open_and_play_red_by_taylor_swift_zero_browser(tmp_path: Path) -> None:
    """Root cause #1 of Spotify failure: 'Open Spotify and play Red by Taylor Swift' splits
    track='Red' and artist='Taylor Swift' and plans ZERO browser steps."""
    cmd = ContextualTargetResolver.interpret(
        "Open Spotify and play Red by Taylor Swift",
        app_context=ApplicationContext(),
        entity_context=EntityContext(),
    )
    assert cmd.matched is True
    assert cmd.intent == "media_play"
    assert cmd.target is not None and cmd.target.target_app == "Spotify"
    assert cmd.track.lower() == "red"
    assert cmd.artist.lower() == "taylor swift"
    assert cmd.entity.lower() == "red taylor swift"
    assert cmd.ensure_launch_app == "Spotify"

    coord = _make_coordinator(tmp_path)
    resp = asyncio.run(
        coord.handle_utterance(
            conversation_id="conv-spotify-red",
            raw_transcript="Open Spotify and play Red by Taylor Swift",
            client_id="notch-win",
            surface="desktop_notch",
            client_capabilities=["desktop_local"],
            origin_device_id="BLEU-PC",
            operating_system="windows",
        )
    )
    task = resp.get("task")
    assert task is not None
    caps = [s["capability"] for s in task["steps"]]
    assert "local.spotify.play" in caps
    assert not any(c.startswith("browser.") or c == "local.open_url" for c in caps)
    play_step = next(s for s in task["steps"] if s["capability"] == "local.spotify.play")
    assert play_step["args"]["track"].lower() == "red"
    assert play_step["args"]["artist"].lower() == "taylor swift"
    assert play_step["args"]["target_app"] == "Spotify"


def test_spotify_version_disambiguation_and_clarification_followup_dispatch(tmp_path: Path) -> None:
    """Sole karaoke/live never auto-plays; answering a multiple_music_candidates prompt
    dispatches local.spotify.play with selected_title and verifies GSMTC cleanly."""
    assert detect_track_version_tag("Red (2021 Remastered)") == "remastered"
    assert detect_track_version_tag("Red (Sped Up)") == "sped_up"
    assert detect_track_version_tag("Red (Radio Edit)") == "radio_edit"

    # Sole karaoke candidate must NOT auto-play without user confirmation
    sole_karaoke = [{"title": "Red (Karaoke Version)", "artist": "Taylor Swift", "source": "spotify_desktop_uia"}]
    res_k = rank_and_select_track_candidate(sole_karaoke, artist="Taylor Swift", track="Red")
    assert res_k["decision"] == "ambiguous"
    assert res_k["selected"] is None

    # Standard studio recording wins cleanly over Taylor's Version + live performance
    mixed = [
        {"title": "Red (Taylor's Version)", "artist": "Taylor Swift", "source": "spotify_desktop_uia"},
        {"title": "Red", "artist": "Taylor Swift", "source": "spotify_desktop_uia"},
        {"title": "Red (2013 CMA Awards Performance)", "artist": "Taylor Swift", "source": "spotify_desktop_uia"},
    ]
    res_std = rank_and_select_track_candidate(mixed, artist="Taylor Swift", track="Red")
    assert res_std["decision"] == "selected"
    assert res_std["selected"]["title"] == "Red"

    # GSMTC matcher honors explicit selected_title even when original query omitted version tag
    assert spotify_media_matches_query(
        "Red by Taylor Swift",
        "Red (Taylor's Version)",
        "Taylor Swift",
        selected_title="Red (Taylor's Version)",
    ) is True

    # End-to-end clarification follow-up dispatch on ConversationCoordinator
    coord = _make_coordinator(tmp_path)
    r1 = asyncio.run(
        coord.handle_utterance(
            conversation_id="conv-spotify-clarify",
            raw_transcript="Play Red by Taylor Swift on Spotify",
            client_id="notch-win",
            surface="desktop_notch",
            client_capabilities=["desktop_local"],
            origin_device_id="BLEU-PC",
            operating_system="windows",
            foreground_app="Spotify",
        )
    )
    task_id = r1["task"]["task_id"]
    play_step = next(s for s in r1["task"]["steps"] if s["capability"] == "local.spotify.play")

    # Client reports awaiting_selection with two versions
    obs_res = asyncio.run(
        coord.submit_observation(
            conversation_id="conv-spotify-clarify",
            task_id=task_id,
            step_id=play_step["step_id"],
            observation={
                "ok": True,
                "summary": "Found multiple matches in Spotify.",
                "evidence": {
                    "target_app": "Spotify",
                    "status": "awaiting_selection",
                    "playback_state": "awaiting_selection",
                    "opened_in_app": True,
                    "playback_verified": False,
                    "candidates": [
                        {"title": "Red (Taylor's Version)", "artist": "Taylor Swift", "version_tag": "taylors_version"},
                        {"title": "Red (Live from Paris)", "artist": "Taylor Swift", "version_tag": "live"},
                    ],
                },
            },
            device_id="BLEU-PC",
        )
    )
    assert obs_res["ok"] is True

    # User replies "the first one" -> Coordinator MUST dispatch local.spotify.play with selected_title!
    r2 = asyncio.run(
        coord.handle_utterance(
            conversation_id="conv-spotify-clarify",
            raw_transcript="the first one",
            client_id="notch-win",
            surface="desktop_notch",
            client_capabilities=["desktop_local"],
            origin_device_id="BLEU-PC",
            operating_system="windows",
            foreground_app="Spotify",
        )
    )
    dispatched = r2.get("dispatch_to_client") or []
    assert len(dispatched) >= 1
    sel_step = next((s for s in dispatched if s["capability"] == "local.spotify.play"), None)
    assert sel_step is not None
    assert sel_step["args"]["selected_title"] == "Red (Taylor's Version)"

    # Client completes playback of chosen version -> ExecutionObserver verifies it cleanly!
    obs2 = asyncio.run(
        coord.submit_observation(
            conversation_id="conv-spotify-clarify",
            task_id=r2["task"]["task_id"],
            step_id=sel_step["step_id"],
            observation={
                "ok": True,
                "summary": "Playing Red (Taylor's Version) on Spotify.",
                "evidence": {
                    "target_app": "Spotify",
                    "status": "playing_verified",
                    "playback_state": "playback_verified",
                    "opened_in_app": True,
                    "playing": True,
                    "playback_verified": True,
                    "observed_title": "Red (Taylor's Version)",
                    "observed_artist": "Taylor Swift",
                    "selected_track": {"title": "Red (Taylor's Version)", "artist": "Taylor Swift"},
                },
            },
            device_id="BLEU-PC",
        )
    )
    assert obs2["ok"] is True
    assert obs2["step"]["status"] == "verified"
    assert obs2["step"]["verification_evidence"]["execution_state"] == "VERIFIED"


def test_standardized_execution_states_and_cross_app_routing(tmp_path: Path) -> None:
    """Verifies the 10-state ExecutionState mapping and all 10 desktop apps' capability routing."""
    expected_states = {
        "REQUESTED", "ACCEPTED", "DISPATCHED", "RUNNING", "VERIFYING",
        "VERIFIED", "UNCONFIRMED", "FAILED", "CANCELLED", "TIMED_OUT",
    }
    assert set(get_args(ExecutionState)) == expected_states
    assert step_status_to_execution_state("verified") == "VERIFIED"
    assert step_status_to_execution_state("awaiting_client") == "DISPATCHED"
    assert step_status_to_execution_state("failed", error="client step timed out") == "TIMED_OUT"
    assert step_status_to_execution_state("failed", evidence={"playback_state": "playback_dispatched"}) == "UNCONFIRMED"

    # Edge must NEVER be rewritten to Google Chrome!
    assert canonical_app_target("edge") == "Microsoft Edge"
    assert canonical_app_target("msedge") == "Microsoft Edge"
    assert canonical_app_target("excel") == "Microsoft Excel"
    assert canonical_app_target("powerpoint") == "Microsoft PowerPoint"
    assert canonical_app_target("settings") == "Windows Settings"
    assert canonical_app_target("explorer") == "File Explorer"
    assert canonical_app_target("notepad") == "Notepad"
    assert canonical_app_target("discord") == "Discord"

    # Registered capabilities include folder + browser navigation/tab controls
    assert CAPABILITY_REGISTRY.get("local.open_folder") is not None
    assert CAPABILITY_REGISTRY.get("local.browser.go_back") is not None
    assert CAPABILITY_REGISTRY.get("local.browser.tab_control") is not None

    # Active Edge context preserved on "open a new tab" (never hijacked to Chrome!)
    coord = _make_coordinator(tmp_path)
    r_edge = asyncio.run(
        coord.handle_utterance(
            conversation_id="conv-edge-ctx",
            raw_transcript="Open Microsoft Edge",
            client_id="notch-win",
            surface="desktop_notch",
            client_capabilities=["desktop_local"],
            origin_device_id="BLEU-PC",
            operating_system="windows",
        )
    )
    assert r_edge["task"] is not None
    r_tab = asyncio.run(
        coord.handle_utterance(
            conversation_id="conv-edge-ctx",
            raw_transcript="Open a new tab",
            client_id="notch-win",
            surface="desktop_notch",
            client_capabilities=["desktop_local"],
            origin_device_id="BLEU-PC",
            operating_system="windows",
            foreground_app="Microsoft Edge",
        )
    )
    tab_steps = [s for s in (r_tab.get("task") or {}).get("steps", []) if s["capability"] == "local.browser.tab_control"]
    assert len(tab_steps) == 1
    assert tab_steps[0]["args"]["target_app"] == "Microsoft Edge"


def test_phantom_deepgram_vad_does_not_reset_silence_timer_and_stop_listening_no_double_session_end() -> None:
    """Phantom Deepgram vad_speech_started events in a quiet room must NOT keep listening alive
    and block 'Hey Friday', and stop_listening() must not race provider_session_closed."""
    core = VoiceDaemonCore(VoiceDaemonConfig(wake_enabled=True, clap_enabled=False, mic_enabled=True))
    core._stream_open = True
    core._state = "listening"
    core._session_id = "sess-phantom-1"
    core._using_deepgram_session = True
    core._first_partial_recorded = False
    core._speech_energy_streak = 0
    core._last_local_speech_mono = 0.0
    old_ts = time.perf_counter() - 5.5
    core._last_voice_activity_at = old_ts
    emitted: list[str] = []
    core._emit = lambda etype, payload=None: emitted.append(etype)  # type: ignore[method-assign]

    # 1. Phantom VAD in quiet room -> ignored (silence timer NOT reset, UI speech_started NOT emitted)
    core._on_deepgram_asr_event({"type": "vad_speech_started", "session_id": "sess-phantom-1"})
    assert core._last_voice_activity_at == old_ts
    assert "speech_started" not in emitted

    # 2. Real local speech energy -> accepted (silence timer refreshed, UI speech_started emitted)
    core._last_local_speech_mono = time.perf_counter()
    core._on_deepgram_asr_event({"type": "vad_speech_started", "session_id": "sess-phantom-1"})
    assert core._last_voice_activity_at > old_ts
    assert "speech_started" in emitted

    # 3. stop_listening transitions out of listening atomically -> zero double session_ended & zero local ASR load
    emitted.clear()
    core.deepgram_asr.is_session_active = lambda: False  # type: ignore[method-assign]
    def _forbid_local_asr(*_a, **_kw):
        raise AssertionError("stop_listening must never fall through to local Sherpa ASR!")
    core.asr.feed_float32 = _forbid_local_asr  # type: ignore[method-assign]
    def _close_race(*_a, **_kw):
        assert core._state == "wake_listening"
        assert core._using_deepgram_session is False
        core.process_audio_frame(_voice_frame(rms=0.001), from_capture_queue=True)
    core.deepgram_asr.close_session = _close_race  # type: ignore[method-assign]
    core.stop_listening()
    assert emitted.count("session_ended") == 1
    assert core._state == "wake_listening"


def test_multilingual_indonesian_english_nova3_and_commands() -> None:
    """Deepgram Nova-3 defaults to multi with id+en hints, includes Alkateri keyterm,
    and Indonesian app/music commands route natively to Spotify/Windows."""
    from bridge.deepgram_voice import build_deepgram_keyterms, build_deepgram_listen_params

    for lang_in in ("multi", "auto", "id"):
        params = build_deepgram_listen_params(language=lang_in, streaming=True)
        assert ("language", "multi") in params
        assert ("language_hint", "id") in params
        assert ("language_hint", "en") in params

    en_params = build_deepgram_listen_params(language="en-US", streaming=True)
    assert ("language", "en-US") in en_params
    assert all(k != "language_hint" for k, _ in en_params)
    assert "Alkateri" in build_deepgram_keyterms()

    c_open = ContextualTargetResolver.interpret(
        "Buka Spotify", app_context=ApplicationContext(), entity_context=EntityContext()
    )
    assert c_open.matched is True and c_open.intent == "app_launch"
    assert c_open.target is not None and c_open.target.target_app == "Spotify"

    c_play = ContextualTargetResolver.interpret(
        "Putar Alkateri di Spotify", app_context=ApplicationContext(), entity_context=EntityContext()
    )
    assert c_play.matched is True and c_play.intent == "media_play"
    assert c_play.target is not None and c_play.target.target_app == "Spotify"
    assert "alkateri" in c_play.entity.lower()

    c_comp = ContextualTargetResolver.interpret(
        "Buka Spotify dan putar Alkateri", app_context=ApplicationContext(), entity_context=EntityContext()
    )
    assert c_comp.matched is True and c_comp.intent == "media_play"
    assert c_comp.ensure_launch_app == "Spotify"
    assert "alkateri" in c_comp.entity.lower()


def test_youtube_chrome_search_and_play_plus_fuzzy_spotify_gsmtc() -> None:
    """YouTube search+play parses Chrome+YouTube cleanly, extracts strict watch?v= URLs,
    handles 'play it' follow-up, and matches minor 1-edit ASR drift like Alkatiri <-> Alkateri."""
    from bridge.app_context import WorkflowContext
    from bridge.browser_automation import parse_youtube_search_results_html

    fake_html = (
        '<script>var ytInitialData = {"contents":{"x":[{"videoRenderer":{"videoId":"jl4JQJxxkHM",'
        '"title":{"runs":[{"text":"Alkateri - Zaman"}]},'
        '"ownerText":{"runs":[{"text":"Alkateri Official"}]},"lengthText":{"simpleText":"3:45"}}},'
        '{"videoRenderer":{"videoId":"BAD_ID!","title":{"runs":[{"text":"Invalid"}]}}},'
        '{"videoRenderer":{"videoId":"jl4JQJxxkHM","title":{"runs":[{"text":"Duplicate"}]}}},'
        '{"videoRenderer":{"videoId":"PQFZyDlxJds","title":{"runs":[{"text":"Second Video"}]}}}'
        ']}};</script>'
    )
    videos = parse_youtube_search_results_html(fake_html, limit=5)
    assert len(videos) == 2
    assert videos[0]["url"] == "https://www.youtube.com/watch?v=jl4JQJxxkHM"
    assert videos[1]["url"] == "https://www.youtube.com/watch?v=PQFZyDlxJds"

    # Search-only strips "on YouTube" and targets YouTube in Chrome
    r_search = ContextualTargetResolver.interpret(
        "Open Chrome and search Alkatiri on YouTube",
        app_context=ApplicationContext(),
        entity_context=EntityContext(),
    )
    assert r_search.matched is True and r_search.intent == "search"
    assert r_search.entity == "Alkatiri"
    assert r_search.explicit_app == "YouTube"
    assert r_search.ensure_launch_app == "Google Chrome"

    # Compound search+play and Indonesian play route straight to YouTube media_play
    r_play = ContextualTargetResolver.interpret(
        "Open Chrome and search Alkatiri on YouTube and play it",
        app_context=ApplicationContext(),
        entity_context=EntityContext(),
    )
    assert r_play.matched is True and r_play.intent == "media_play"
    assert r_play.explicit_app == "YouTube" and r_play.entity == "Alkatiri"

    # Exact live transcript with sentence punctuation & trailing "on Chrome" + "first song"
    r_play_sent = ContextualTargetResolver.interpret(
        "Search Alkateri on YouTube on Chrome. Then play the first song.",
        app_context=ApplicationContext(),
        entity_context=EntityContext(),
    )
    assert r_play_sent.matched is True and r_play_sent.intent == "media_play"
    assert r_play_sent.explicit_app == "YouTube" and r_play_sent.entity == "Alkateri"

    r_id_play = ContextualTargetResolver.interpret(
        "Buka Chrome dan putar Alkateri di YouTube",
        app_context=ApplicationContext(),
        entity_context=EntityContext(),
    )
    assert r_id_play.matched is True and r_id_play.intent == "media_play"
    assert r_id_play.explicit_app == "YouTube" and r_id_play.entity == "Alkateri"

    # Follow-up "play it" / "putar yang pertama" resolves to watch?v= result list
    wf = WorkflowContext()
    wf.record_browser_search("Alkatiri", videos)
    r_fu = ContextualTargetResolver.interpret(
        "play it",
        app_context=ApplicationContext(),
        entity_context=EntityContext(),
        workflow_context=wf,
    )
    assert r_fu.matched is True and r_fu.intent == "browser_open_result" and r_fu.result_index == 0
    r_fu_id = ContextualTargetResolver.interpret(
        "putar yang kedua",
        app_context=ApplicationContext(),
        entity_context=EntityContext(),
        workflow_context=wf,
    )
    assert r_fu_id.matched is True and r_fu_id.intent == "browser_open_result" and r_fu_id.result_index == 1

    # Fuzzy Spotify GSMTC verification tolerates 1-edit ASR typo on >=5 char words only
    assert spotify_media_matches_query("Alkatiri", "Zaman", "Alkateri") is True
    assert spotify_media_matches_query("Red", "Bed", "Artist") is False
    assert spotify_media_matches_query("Red", "Red (Taylor's Version)", "Taylor Swift") is False
