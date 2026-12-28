"""Tests for Native Spotify Resolution (8-state machine + 10 reliability scenarios),
lifecycle-managed HTTP client, task lifecycle concurrency, and Hybrid Computer Use.
"""

from __future__ import annotations

import asyncio
import sqlite3
import sys
import threading
import time
from pathlib import Path

BRIDGE_DIR = Path(__file__).resolve().parents[1]
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))

from conversation_coordinator import (
    ConversationCoordinator,
    ExecutionObserver,
    PlanStep,
    TaskPlan,
)
from device_routing import DeviceRecord
from hybrid_computer_use import (
    FrameObservation,
    HybridExecutionController,
    InputOwnershipManager,
    get_hybrid_compatibility_report,
    physical_to_preview_norm,
    preview_norm_to_physical,
    requires_sensitive_confirmation,
    select_execution_strategy,
    validate_action_grounding,
)
import slot_filling


def _make_coord(tmp_path: Path) -> ConversationCoordinator:
    db = tmp_path / "native_hybrid.db"
    return ConversationCoordinator(
        connect_fn=lambda: sqlite3.connect(str(db), check_same_thread=False),
        db_lock=threading.RLock(),
    )


def _register_win(coord: ConversationCoordinator, cid: str) -> DeviceRecord:
    win = DeviceRecord(
        device_id="DESKTOP-BLEU",
        device_name="Windows Desktop",
        operating_system="windows",
        client_type="friday_notch",
        connection_status="connected",
        available_capabilities=["desktop_local"],
    )
    coord.register_device(cid, win)
    return win


# ── Phase 1 & 2: Music 8-state machine & 10 reliability scenarios ────────────


def test_music_playback_8_states_and_stopword_guard() -> None:
    assert slot_filling.MUSIC_PLAYBACK_STATES == (
        "searching",
        "candidates_ready",
        "awaiting_selection",
        "resolving_spotify_item",
        "playback_dispatched",
        "playing",
        "playback_verified",
        "failed",
    )
    # 1. searching
    assert slot_filling.classify_music_playback_state() == "searching"
    # 2. single candidate -> candidates_ready (never playback_verified!)
    assert slot_filling.classify_music_playback_state(candidates=[{"track_name": "Red"}]) == "candidates_ready"
    # 3. multiple candidates without selection -> awaiting_selection
    assert slot_filling.classify_music_playback_state(candidates=[{"track_name": "Red"}, {"track_name": "Red (TV)"}]) == "awaiting_selection"
    # 4. selected spotify URI -> resolving_spotify_item
    assert slot_filling.classify_music_playback_state(explicit_selection=True, spotify_uri="spotify:track:123") == "resolving_spotify_item"
    # 5. dispatched without playing
    assert slot_filling.classify_music_playback_state(dispatched=True) == "playback_dispatched"
    # 6. playing unverified
    assert slot_filling.classify_music_playback_state(playing=True, playback_verified=False) == "playing"
    # 7. playing + verified
    assert slot_filling.classify_music_playback_state(playing=True, playback_verified=True) == "playback_verified"
    # 8. failed
    assert slot_filling.classify_music_playback_state(failed=True) == "failed"

    # Stopword, whole-word, and version-tag compatibility guard
    assert slot_filling.spotify_media_matches_query("Taylor Swift Red", "Red", "Taylor Swift")
    assert not slot_filling.spotify_media_matches_query("Taylor Swift Red", "Red (Taylor's Version)", "Taylor Swift")
    assert slot_filling.spotify_media_matches_query("Taylor Swift Red (Taylor's Version)", "Red (Taylor's Version)", "Taylor Swift")
    assert slot_filling.spotify_media_matches_query("The Black Dog", "The Black Dog", "Taylor Swift")
    assert not slot_filling.spotify_media_matches_query("The Black Dog", "The Alchemy", "Taylor Swift")
    assert not slot_filling.spotify_media_matches_query("Taylor Swift Red", "Cruel Summer", "Taylor Swift")
    assert not slot_filling.spotify_media_matches_query("play the song", "Red", "Taylor Swift")


def test_spotify_10_reliability_scenarios(tmp_path: Path) -> None:
    async def _run() -> None:
        coord = _make_coord(tmp_path)
        cid = "conv-sp10"
        _register_win(coord, cid)
        st = coord.get_or_create_state(cid)

        # Scenario 1 & 7: Spotify already running + explicit artist/track -> verified
        step_play = PlanStep(
            "s-play", "Play Red", "local.spotify.play", "desktop_local",
            args={"target_app": "Spotify", "entity": "Taylor Swift Red"},
        )
        ok, _msg, ev = ExecutionObserver.verify_observation(
            step_play,
            {"ok": True, "summary": "Already playing Red.", "evidence": {"opened_in_app": True, "playing": True, "playback_verified": True, "observed_title": "Red", "observed_artist": "Taylor Swift", "status": "already_playing_verified"}},
        )
        assert ok is True and ev["playback_state"] == "playback_verified"

        # Scenario 2 & 3: Not running / minimized -> launch succeeds then play verifies
        step_launch = PlanStep("s-sp", "Launch Spotify", "local.launch_app", "desktop_local", args={"target": "Spotify"})
        ok_l, _, _ = ExecutionObserver.verify_observation(step_launch, {"ok": True, "summary": "Restored minimized Spotify.", "evidence": {"app": "Spotify", "restored_from_minimized": True}})
        assert ok_l is True

        # Scenario 4: Temporarily unresponsive -> sweep times out cleanly
        now = int(time.time() * 1000)
        t_hang = TaskPlan(
            task_id="tsk-sp-hang", conversation_id=cid, goal="Play Red", required_outcome="Playing",
            target_app="Spotify", domain="music", status="running",
            steps=[PlanStep("s-play", "Play Red", "local.spotify.play", "desktop_local", status="awaiting_client", started_at_ms=now - 30_000, timeout_s=10.0)],
        )
        st.tasks[t_hang.task_id] = t_hang
        assert ("tsk-sp-hang", "s-play") in coord.sweep_expired_steps(st, now_ms=now)
        assert t_hang.status == "failed"

        # Scenario 5: Search returns no candidates -> local.music.verify returns failed state
        t_empty = TaskPlan(
            task_id="tsk-sp-empty", conversation_id=cid, goal="Search zzz", required_outcome="Match",
            target_app="Spotify", domain="music", status="running",
            steps=[
                PlanStep("s-music-search", "Search zzz", "bridge.music.search", "bridge", status="verified", verification_evidence={"candidates": []}),
                PlanStep("s-verify", "Verify", "local.music.verify", "bridge", args={"playback_preference": "song"}),
            ],
        )
        res_empty = await coord._default_bridge_execute(t_empty, t_empty.get_step("s-verify"))
        assert res_empty["evidence"]["playback_state"] == "failed"
        assert res_empty["evidence"]["playback_verified"] is False

        # Scenario 6: Multiple similar tracks -> awaiting_selection (does NOT silently auto-play!)
        t_ambig = TaskPlan(
            task_id="tsk-sp-ambig", conversation_id=cid, goal="Search Red", required_outcome="Match",
            target_app="Spotify", domain="music", status="running",
            steps=[
                PlanStep("s-music-search", "Search Red", "bridge.music.search", "bridge", status="verified", verification_evidence={"candidates": [{"track_name": "Red", "artist_name": "Taylor Swift"}, {"track_name": "Red (Taylor's Version)", "artist_name": "Taylor Swift"}]}),
                PlanStep("s-verify", "Verify", "local.music.verify", "bridge", args={"playback_preference": "song"}),
            ],
        )
        res_ambig = await coord._default_bridge_execute(t_ambig, t_ambig.get_step("s-verify"))
        assert res_ambig["evidence"]["playback_state"] == "awaiting_selection"
        assert res_ambig["evidence"]["playback_verified"] is False
        assert "Which version" in res_ambig["summary"]

        # Scenario 8: Command accepted (opened_in_app) but playback state NOT changed -> NOT verified!
        ok_disp, msg_disp, ev_disp = ExecutionObserver.verify_observation(
            step_play,
            {"ok": True, "summary": "Opened Taylor Swift Red in Spotify.", "evidence": {"opened_in_app": True, "playing": False, "playback_verified": False}},
        )
        assert ok_disp is False
        assert ev_disp["playback_state"] == "playback_dispatched"
        assert ev_disp["playback_verified"] is False
        assert "Spotify" in msg_disp

        # Wrong track currently playing -> playing, NOT playback_verified!
        ok_wrong, _, ev_wrong = ExecutionObserver.verify_observation(
            step_play,
            {"ok": True, "evidence": {"opened_in_app": True, "playing": True, "playback_verified": True, "observed_title": "Cruel Summer", "observed_artist": "Taylor Swift"}},
        )
        assert ok_wrong is False
        assert ev_wrong["playback_state"] == "playing"
        assert ev_wrong["playback_verified"] is False

        # Scenario 9: Spotify closes during execution -> failed
        ok_closed, _, ev_closed = ExecutionObserver.verify_observation(
            step_play,
            {"ok": False, "error": "spotify_window_closed"},
        )
        assert ok_closed is False and ev_closed["ok"] is False

        # Scenario 10: Delayed GSMTC ack arrives within step window -> transitions cleanly to verified
        t_delay = TaskPlan(
            task_id="tsk-sp-delay", conversation_id=cid, goal="Play Red", required_outcome="Playing",
            target_app="Spotify", domain="music", status="running", target_device_id="DESKTOP-BLEU",
            steps=[PlanStep("s-play", "Play Red", "local.spotify.play", "desktop_local", status="awaiting_client", started_at_ms=now, timeout_s=14.0, args={"target_app": "Spotify", "entity": "Taylor Swift Red"})],
        )
        st.tasks[t_delay.task_id] = t_delay
        obs_late_ok = await coord.submit_observation(
            conversation_id=cid, task_id=t_delay.task_id, step_id="s-play",
            device_id="DESKTOP-BLEU",
            observation={"ok": True, "summary": "Playing Red on Spotify.", "evidence": {"opened_in_app": True, "playing": True, "playback_verified": True, "observed_title": "Red", "observed_artist": "Taylor Swift"}},
        )
        assert obs_late_ok["ok"] is True
        assert t_delay.get_step("s-play").status == "verified"

    asyncio.run(_run())


# ── Phase 3: Cache normalization, eviction & shared HTTP client lifecycle ────


def test_music_cache_normalization_isolation_and_http_lifecycle(monkeypatch) -> None:
    calls = {"n": 0}

    class _FakeResp:
        status_code = 200

        def json(self):
            return {"results": [{"trackName": "Red", "artistName": "Taylor Swift", "collectionName": "Red", "trackTimeMillis": 223000}]}

    class _FakeClient:
        def __init__(self, **_kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_a):
            return None

        async def get(self, *_a, **_kw):
            calls["n"] += 1
            return _FakeResp()

    slot_filling.clear_music_cache()
    monkeypatch.setattr(slot_filling.httpx, "AsyncClient", _FakeClient)

    async def _run() -> None:
        r1 = await slot_filling.search_music_candidates(artist="Taylor  Swift", track_hint="red")
        r2 = await slot_filling.search_music_candidates(artist="taylor swift", track_hint="Red")
        assert r1["ok"] is True and r2["ok"] is True
        assert r1["cache_hit"] is False and r2["cache_hit"] is True
        assert calls["n"] == 1
        assert r1["candidates"][0]["is_spotify_id"] is False
        assert r1["playback_state"] == "candidates_ready"
        # Different query/artist isolation
        await slot_filling.search_music_candidates(artist="", track_hint="Taylor Swift red")
        assert calls["n"] == 2
        stats = slot_filling.get_music_cache_stats()
        assert stats["hits"] == 1 and stats["misses"] == 2 and stats["entries"] == 2

    asyncio.run(_run())

    # Real httpx.AsyncClient lifecycle test (no network call made)
    async def _lifecycle() -> None:
        c1 = await slot_filling.init_music_http_client()
        c2 = await slot_filling.init_music_http_client()
        assert c1 is c2
        assert not c1.is_closed
        await slot_filling.close_music_http_client()
        assert c1.is_closed
        assert len(slot_filling._MUSIC_HTTP_CLIENTS) == 0

    monkeypatch.undo()
    asyncio.run(_lifecycle())


# ── Phase 4: Concurrent sweeps, multi-hop blocking, resume guard ─────────────


def test_concurrent_sweeps_multihop_blocking_and_resume_guard(tmp_path: Path) -> None:
    async def _run() -> None:
        coord = _make_coord(tmp_path)
        cid = "conv-conc"
        _register_win(coord, cid)
        st = coord.get_or_create_state(cid)
        now = int(time.time() * 1000)

        # Multi-hop chain A -> B -> C; A expires, both B and C MUST become blocked!
        t = TaskPlan(
            task_id="tsk-hop", conversation_id=cid, goal="Multi-hop", required_outcome="Done",
            target_app="Spotify", domain="music", status="running", target_device_id="DESKTOP-BLEU",
            steps=[
                PlanStep("A", "Step A", "local.launch_app", "desktop_local", status="awaiting_client", started_at_ms=now - 30_000, timeout_s=10.0, resource_lock_key="app:spotify"),
                PlanStep("B", "Step B", "bridge.music.search", "bridge", status="planned", depends_on=["A"]),
                PlanStep("C", "Step C", "local.music.verify", "bridge", status="planned", depends_on=["B"]),
            ],
        )
        st.tasks[t.task_id] = t
        coord.input_ownership.acquire(device_id="DESKTOP-BLEU", task_id=t.task_id)

        # Fire 6 concurrent sweep threads
        errors: list[Exception] = []

        def _worker() -> None:
            try:
                coord.sweep_expired_steps(st, now_ms=now)
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=_worker) for _ in range(6)]
        for th in threads:
            th.start()
        for th in threads:
            th.join()

        assert not errors
        assert t.get_step("A").status == "failed"
        assert t.get_step("B").status == "blocked"
        assert t.get_step("C").status == "blocked"
        assert t.status == "failed"
        # Input lease released automatically on timeout!
        assert coord.input_ownership.status("DESKTOP-BLEU")["locked"] is False

        # Duplicate / late observation rejected
        late = await coord.submit_observation(conversation_id=cid, task_id="tsk-hop", step_id="A", observation={"ok": True, "summary": "too late"})
        assert late.get("stale_ignored") is True

        # Resume guard refuses silently resurrecting terminal failed task steps into execution!
        r_res = await coord.handle_utterance(
            conversation_id=cid,
            raw_transcript="Continue where we left off",
            client_id="notch-1",
            surface="desktop_notch",
            client_capabilities=["desktop_local"],
            origin_device_id="DESKTOP-BLEU",
            operating_system="windows",
        )
        assert r_res["interpreted"]["turn_kind"] == "resume_previous"
        assert r_res.get("auto_resumed_execution") is False
        assert t.status == "failed"
        assert t.get_step("A").status == "failed"

        # Cancel task also releases input ownership lease immediately
        r_new = await coord.handle_utterance(
            conversation_id=cid,
            raw_transcript="Open Word.",
            client_id="notch-1",
            surface="desktop_notch",
            client_capabilities=["desktop_local"],
            origin_device_id="DESKTOP-BLEU",
            operating_system="windows",
        )
        tid_new = r_new["task"]["task_id"]
        coord.input_ownership.acquire(device_id="DESKTOP-BLEU", task_id=tid_new)
        assert coord.input_ownership.status("DESKTOP-BLEU")["locked"] is True
        coord.cancel_task(cid, tid_new)
        assert coord.input_ownership.status("DESKTOP-BLEU")["locked"] is False

    asyncio.run(_run())


# ── Hybrid Computer Use Foundation (UFO² + MiniSkydive) ──────────────────────


def test_hybrid_coordinate_transforms_grounding_and_ownership() -> None:
    # Portrait secondary monitor at negative Y (1080x1920 at 1920, -150)
    obs = FrameObservation(
        frame_id=7,
        captured_at_ms=10_000,
        target_kind="monitor",
        target_id="display-2",
        monitor_id="mon-2",
        src_x=1920,
        src_y=-150,
        src_w=1080,
        src_h=1920,
        width=608,
        height=1080,
        scale_factor=1.25,
        rect_fingerprint="42:1920,-150,1080x1920",
        change_ratio=0.12,
        cursor_x=2460,
        cursor_y=810,
    )
    px, py = preview_norm_to_physical(obs, 0.5, 0.5)
    assert 2459 <= px <= 2461 and 809 <= py <= 811
    nx, ny = physical_to_preview_norm(obs, px, py)
    assert abs(nx - 0.5) < 0.01 and abs(ny - 0.5) < 0.01

    assert validate_action_grounding(obs, expected_rect_fingerprint=obs.rect_fingerprint, current_monitor_id="mon-2", now_ms=10_500) == (True, "grounded")
    assert validate_action_grounding(obs, max_age_ms=2000, now_ms=15_000)[0] is False
    assert validate_action_grounding(obs, expected_rect_fingerprint="42:0,0,1080x1920", now_ms=10_500) == (False, "stale_window_geometry")
    assert validate_action_grounding(obs, current_monitor_id="mon-1", now_ms=10_500) == (False, "monitor_changed")

    # Input ownership mutual exclusion, TTL expiry, and user cursor yield
    mgr = InputOwnershipManager(default_ttl_s=2.0)
    ok1, _, _ = mgr.acquire(device_id="win", task_id="t1", now_ms=1000)
    ok2, _, reason2 = mgr.acquire(device_id="win", task_id="t2", now_ms=1500)
    assert ok1 is True and ok2 is False and reason2 == "input_busy:t1"
    # After TTL expires, t2 can acquire cleanly
    ok3, _, _ = mgr.acquire(device_id="win", task_id="t2", now_ms=4000)
    assert ok3 is True
    # User cursor movement yields ownership immediately
    mgr.record_agent_cursor(device_id="win", task_id="t2", x=500, y=500)
    yielded, y_reason = mgr.check_user_yield(device_id="win", task_id="t2", current_cursor=(620, 500), tolerance_px=28)
    assert yielded is True and "user_cursor_delta" in y_reason
    assert mgr.status("win", now_ms=4100)["locked"] is False

    # Sensitive action gate
    assert requires_sensitive_confirmation("Click Buy Now", "checkout page")[0] is True
    assert requires_sensitive_confirmation("Send email", "to client")[0] is True
    assert requires_sensitive_confirmation("Click Play", "Spotify")[0] is False

    # Compatibility report confirms licenses & no mandatory cloud vision / OAuth
    rep = get_hybrid_compatibility_report()
    assert rep["components"]["ufo2_windows"]["license"] == "MIT"
    assert rep["components"]["miniskydive"]["license"] == "Apache-2.0"
    assert rep["mandatory_cloud_vision"] is False
    assert rep["spotify_oauth_required_for_gui"] is False


def test_hybrid_closed_loop_modes_system2_and_no_blind_retry() -> None:
    async def _run() -> None:
        now = int(time.time() * 1000)
        seq = {"n": 0}

        def _make_obs(changed: float = 0.0, cursor=(100, 100)) -> FrameObservation:
            seq["n"] += 1
            return FrameObservation(
                frame_id=seq["n"], captured_at_ms=now, target_kind="window", target_id="spotify",
                monitor_id="mon-1", src_x=0, src_y=0, src_w=1920, src_h=1080, width=960, height=540,
                rect_fingerprint="99:0,0,1920x1080", change_ratio=changed, cursor_x=cursor[0], cursor_y=cursor[1],
            )

        s2_calls = {"n": 0}

        async def _fake_s2(_obs, _label):
            s2_calls["n"] += 1
            return {"target": [0.5, 0.2]}

        ctrl = HybridExecutionController(system2_reasoner=_fake_s2)

        # Observe mode blocks input
        r_obs = await ctrl.execute_step(
            task_id="t1", device_id="win", mode="observe", operation="click_button",
            action_label="Click Search", uia_available=True,
            observe_fn=lambda: _async_val(_make_obs()),
            act_fn=lambda _o, _s: _async_val({"ok": True}),
            verify_fn=lambda _b, _a, _r: _async_val((True, "ok")),
        )
        assert r_obs.status == "blocked_mode"

        # Assist mode requests confirmation
        r_asst = await ctrl.execute_step(
            task_id="t1", device_id="win", mode="assist", operation="click_button",
            action_label="Click Search", uia_available=True,
            observe_fn=lambda: _async_val(_make_obs()),
            act_fn=lambda _o, _s: _async_val({"ok": True}),
            verify_fn=lambda _b, _a, _r: _async_val((True, "ok")),
        )
        assert r_asst.status == "needs_confirmation"

        # Ambiguous visual layout escalates to System 2 & stops on changed unverified screen (no blind retry!)
        act_count = {"n": 0}

        async def _act(_o, _s):
            act_count["n"] += 1
            return {"ok": True, "cursor": (400, 200)}

        frames = iter([_make_obs(0.0), _make_obs(0.25)])
        r_amb = await ctrl.execute_step(
            task_id="t2", device_id="win", mode="direct_control", operation="click_search",
            action_label="Click Spotify search", ambiguous_layout=True,
            observe_fn=lambda: _async_val(next(frames)),
            act_fn=_act,
            verify_fn=lambda _b, _a, _r: _async_val((False, "State unclear")),
        )
        assert r_amb.escalated_system2 is True and s2_calls["n"] == 1
        assert r_amb.status == "ambiguous_no_retry"
        assert act_count["n"] == 1  # NO blind retry!
        assert ctrl.ownership.status("win")["locked"] is False

        # Native failure + unchanged screen triggers single safe UIA recovery!
        frames2 = iter([_make_obs(0.0), _make_obs(0.0), _make_obs(0.1)])
        act2_tiers: list[str] = []

        async def _act2(_o, strat):
            act2_tiers.append(strat.tier)
            return {"ok": len(act2_tiers) == 2}

        async def _ver2(_b, _a, res):
            return (bool(res.get("ok")), "Verified via UIA fallback" if res.get("ok") else "Native failed")

        r_rec = await ctrl.execute_step(
            task_id="t3", device_id="win", mode="direct_control", operation="click_play",
            action_label="Play track", native_api_available=True, uia_available=True,
            observe_fn=lambda: _async_val(next(frames2)),
            act_fn=_act2,
            verify_fn=_ver2,
        )
        assert r_rec.ok is True and r_rec.verified is True and r_rec.attempts == 2
        assert act2_tiers == ["native_app_api_or_com", "windows_ui_automation"]

        # Strategy selection checks
        assert select_execution_strategy(operation="move_window").tier == "win32_window_management"
        assert select_execution_strategy(operation="browser_click", playwright_available=True).tier == "playwright_browser_dom"
        assert select_execution_strategy(operation="custom", visual_confidence=0.3).runtime == "system2"

    asyncio.run(_run())


async def _async_val(v):
    return v
