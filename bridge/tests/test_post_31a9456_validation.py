"""Post-31a9456 validation: timeout matrix, failure recovery, context isolation, cross-surface continuity."""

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

from conversation_coordinator import ConversationCoordinator, PlanStep, TaskPlan
from device_routing import DeviceRecord, resolve_execution_target
import slot_filling


def _make_coord(tmp_path: Path) -> ConversationCoordinator:
    db = tmp_path / "post_31a9456.db"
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


def test_timeout_matrix_missing_spotify_search_and_verify(tmp_path: Path) -> None:
    async def _run() -> None:
        coord = _make_coord(tmp_path)
        cid = "conv-matrix"
        st = coord.get_or_create_state(cid)
        now = int(time.time() * 1000)

        # Case 1: Missing s-spotify -> blocks s-playback-verify, late obs rejected
        t1 = TaskPlan(
            task_id="tsk-miss-sp",
            conversation_id=cid,
            goal="Music request · Taylor Swift red",
            required_outcome="Play",
            target_app="Spotify",
            domain="music",
            status="running",
            steps=[
                PlanStep("s-spotify", "Launch Spotify", "local.launch_app", "desktop_local", status="awaiting_client", started_at_ms=now - 30_000, timeout_s=10.0),
                PlanStep("s-music-search", "Search Taylor Swift red", "bridge.music.search", "bridge", status="verified"),
                PlanStep("s-playback-verify", "Playback verification", "local.music.verify", "bridge", depends_on=["s-spotify", "s-music-search"], status="planned"),
            ],
        )
        st.tasks[t1.task_id] = t1
        exp = coord.sweep_expired_steps(st, now_ms=now)
        assert ("tsk-miss-sp", "s-spotify") in exp
        assert t1.get_step("s-spotify").status == "failed"
        assert t1.get_step("s-playback-verify").status == "blocked"
        assert t1.status == "partially_completed"
        late = await coord.submit_observation(
            conversation_id=cid, task_id=t1.task_id, step_id="s-spotify", observation={"ok": True, "summary": "too late"}
        )
        assert late.get("stale_ignored") is True
        assert t1.get_step("s-spotify").status == "failed"

        # Case 2: Missing s-music-search -> blocks s-playback-verify
        t2 = TaskPlan(
            task_id="tsk-miss-srch",
            conversation_id=cid,
            goal="Music request · Red",
            required_outcome="Play",
            target_app="Spotify",
            domain="music",
            status="running",
            steps=[
                PlanStep("s-spotify", "Spotify ready", "local.launch_app", "desktop_local", status="verified"),
                PlanStep("s-music-search", "Search Red", "bridge.music.search", "bridge", status="running", started_at_ms=now - 30_000, timeout_s=8.0),
                PlanStep("s-playback-verify", "Playback verification", "local.music.verify", "bridge", depends_on=["s-spotify", "s-music-search"], status="planned"),
            ],
        )
        st.tasks[t2.task_id] = t2
        coord.sweep_expired_steps(st, now_ms=now)
        assert t2.get_step("s-music-search").status == "failed"
        assert t2.get_step("s-playback-verify").status == "blocked"
        assert t2.status == "partially_completed"

        # Case 3: Missing s-playback-verify -> ends cleanly as partially_completed
        t3 = TaskPlan(
            task_id="tsk-miss-ver",
            conversation_id=cid,
            goal="Music request · Red",
            required_outcome="Play",
            target_app="Spotify",
            domain="music",
            status="running",
            steps=[
                PlanStep("s-spotify", "Spotify ready", "local.launch_app", "desktop_local", status="verified"),
                PlanStep("s-music-search", "Search Red", "bridge.music.search", "bridge", status="verified"),
                PlanStep("s-playback-verify", "Playback verification", "local.music.verify", "bridge", status="running", started_at_ms=now - 30_000, timeout_s=6.0),
            ],
        )
        st.tasks[t3.task_id] = t3
        coord.sweep_expired_steps(st, now_ms=now)
        assert t3.get_step("s-playback-verify").status == "failed"
        assert t3.status == "partially_completed"

    asyncio.run(_run())


def test_cancel_duplicate_obs_and_adapter_error_recovery(tmp_path: Path) -> None:
    async def _run() -> None:
        coord = _make_coord(tmp_path)
        cid = "conv-rec"
        _register_win(coord, cid)
        r = await coord.handle_utterance(
            conversation_id=cid,
            raw_transcript="Open Spotify.",
            client_id="notch-1",
            surface="desktop_notch",
            client_capabilities=["desktop_local"],
            origin_device_id="DESKTOP-BLEU",
            operating_system="windows",
        )
        tid = r["task"]["task_id"]
        sid = r["task"]["steps"][0]["step_id"]

        # Cancel mid-execution
        cancel_res = coord.cancel_task(cid, tid)
        assert cancel_res["ok"] is True
        st = coord.get_or_create_state(cid)
        assert st.tasks[tid].status == "cancelled"

        # Late/duplicate observation after cancel cannot revive task
        late = await coord.submit_observation(
            conversation_id=cid,
            task_id=tid,
            step_id=sid,
            observation={"ok": True, "summary": "Spotify opened"},
            source="desktop_notch",
            device_id="DESKTOP-BLEU",
        )
        assert late.get("stale_ignored") is True
        assert st.tasks[tid].status == "cancelled"

        # Adapter error cleanly transitions task to failed
        r2 = await coord.handle_utterance(
            conversation_id=cid,
            raw_transcript="Open Word.",
            client_id="notch-1",
            surface="desktop_notch",
            client_capabilities=["desktop_local"],
            origin_device_id="DESKTOP-BLEU",
            operating_system="windows",
        )
        tid2 = r2["task"]["task_id"]
        sid2 = r2["task"]["steps"][0]["step_id"]
        await coord.submit_observation(
            conversation_id=cid,
            task_id=tid2,
            step_id=sid2,
            observation={"ok": False, "error": "window_closed_during_execution", "summary": "Spotify closed."},
            source="desktop_notch",
            device_id="DESKTOP-BLEU",
        )
        assert st.tasks[tid2].status == "failed"

    asyncio.run(_run())


def test_context_isolation_and_bidirectional_notch_web_continuity(tmp_path: Path) -> None:
    async def _run() -> None:
        coord = _make_coord(tmp_path)
        cid = "conv-bidi"
        win = _register_win(coord, cid)
        st = coord.get_or_create_state(cid)

        # 1. Start Word task on Notch (keeps Notes.docx in workflow_context)
        st.app_context.record_launched("Microsoft Word")
        st.workflow_context.record_document(app="Microsoft Word", name="Notes.docx")

        # 2. Request Music on Notch while Word is active -> Spotify target, Notes.docx preserved!
        async def _fake_search(_task, _step):
            return {"ok": True, "summary": "Found Red", "evidence": {"candidates": [{"track_name": "Red", "artist_name": "Taylor Swift", "duration_label": "3:43"}]}}

        coord._custom_executors["bridge.music.search"] = _fake_search
        dec = resolve_execution_target(utterance="Find one for me.", origin_device=win, registered_devices={"DESKTOP-BLEU": win}, requires_desktop=True)
        r_m = await coord._start_music_plan(
            st=st, raw_transcript="Find one for me.", slots={"artist": "Taylor Swift", "track": "red"}, turn_id="t2", client_id="notch-1", desktop_connected=True, device_decision=dec, t_start=time.perf_counter()
        )
        assert r_m["task"]["target_app"] == "Spotify"
        assert st.workflow_context.active_document_name == "Notes.docx"
        await asyncio.sleep(0.05)

        # 3. Inspect exact same conversation & task from Web App (zero duplicate!)
        web_snap = coord.get_active_snapshot(cid)
        assert web_snap["active_task"]["task_id"] == r_m["task"]["task_id"]
        assert web_snap["active_task"]["trace_id"] == r_m["task"]["trace_id"]
        assert web_snap["active_task"]["target_device_id"] == "DESKTOP-BLEU"

        # 4. Web App requests Word while Spotify is active -> target is Word, NOT Spotify!
        r_w = await coord.handle_utterance(
            conversation_id=cid,
            raw_transcript="Open Word.",
            client_id="web-1",
            surface="web",
            client_capabilities=[],
            origin_device_id="DESKTOP-BLEU",
            operating_system="windows",
        )
        assert r_w["task"]["target_app"] == "Microsoft Word"
        assert "Spotify" in st.app_context.running_apps or st.app_context.last_requested_app in {"Spotify", "Microsoft Word"}
        # Notch reads exact same task & trace_id created from Web!
        notch_snap = coord.get_active_snapshot(cid)
        assert notch_snap["active_task"]["task_id"] == r_w["task"]["task_id"]
        assert notch_snap["active_task"]["trace_id"] == r_w["task"]["trace_id"]

    asyncio.run(_run())


def test_music_cache_avoids_duplicate_network_roundtrip(monkeypatch) -> None:
    calls = {"n": 0}

    class _FakeResp:
        status_code = 200

        def json(self):
            return {
                "results": [
                    {
                        "trackName": "Red",
                        "artistName": "Taylor Swift",
                        "collectionName": "Red",
                        "trackTimeMillis": 223000,
                    }
                ]
            }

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

    slot_filling._MUSIC_CACHE.clear()
    monkeypatch.setattr(slot_filling.httpx, "AsyncClient", _FakeClient)

    r1 = asyncio.run(slot_filling.search_music_candidates(artist="Taylor Swift", track_hint="red"))
    r2 = asyncio.run(slot_filling.search_music_candidates(artist="Taylor Swift", track_hint="red"))
    assert r1["ok"] is True and r2["ok"] is True
    assert r2.get("cache_hit") is True
    assert calls["n"] == 1
