"""Zero-browser Spotify routing & native desktop execution regression suite (Tests A-H).

Instruments browser adapter invocations and verifies that Spotify-targeted requests
never silently invoke browser search, Google, YouTube, Deezer, or iTunes catalogs.
"""

from __future__ import annotations

import asyncio
import sqlite3
import sys
import threading
from pathlib import Path
from typing import Any

BRIDGE_DIR = Path(__file__).resolve().parents[1]
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))

from conversation_coordinator import (
    BROWSER_CAPABILITIES,
    ConversationCoordinator,
    ExecutionObserver,
    PlanStep,
    TaskPlan,
)
from slot_filling import rank_and_select_track_candidate


def _make_coord(tmp_path: Path) -> ConversationCoordinator:
    db = tmp_path / "zero_browser_spotify.db"
    return ConversationCoordinator(
        connect_fn=lambda: sqlite3.connect(str(db), check_same_thread=False),
        db_lock=threading.RLock(),
    )


def _count_browser_caps(task_dict: dict[str, Any]) -> int:
    return sum(
        1 for s in (task_dict.get("steps") or []) if s.get("capability") in BROWSER_CAPABILITIES
    )


def test_case_a_open_spotify_native_only(tmp_path: Path) -> None:
    async def _run() -> None:
        coord = _make_coord(tmp_path)
        res = await coord.handle_utterance(
            conversation_id="conv-a",
            raw_transcript="Open Spotify.",
            client_id="notch-win",
            surface="desktop_notch",
            client_capabilities=["desktop_local"],
            origin_device_id="DESKTOP-WIN",
            operating_system="windows",
        )
        task = res["task"]
        assert task["target_app"] == "Spotify"
        assert task["steps"][0]["capability"] == "local.launch_app"
        assert task["browser_adapter_invocations"] == 0
        assert _count_browser_caps(task) == 0

    asyncio.run(_run())


def test_case_b_play_red_by_taylor_swift_zero_browser(tmp_path: Path) -> None:
    async def _run() -> None:
        coord = _make_coord(tmp_path)
        res = await coord.handle_utterance(
            conversation_id="conv-b",
            raw_transcript="Play Red by Taylor Swift on Spotify.",
            client_id="notch-win",
            surface="desktop_notch",
            client_capabilities=["desktop_local"],
            origin_device_id="DESKTOP-WIN",
            operating_system="windows",
        )
        task = res["task"]
        assert task["target_app"] == "Spotify"
        assert task["browser_adapter_invocations"] == 0
        assert _count_browser_caps(task) == 0
        caps = [s["capability"] for s in task["steps"]]
        assert "local.spotify.play" in caps
        assert "bridge.media.resolve_uri" not in caps
        assert "bridge.web.search" not in caps
        assert "local.open_url" not in caps
        assert task["routing_telemetry"]["requested_application"] == "Spotify"
        assert task["routing_telemetry"]["resolved_application"] == "Spotify"
        assert task["routing_telemetry"]["execution_method"] == "spotify_desktop_uia_search"
        assert task["routing_telemetry"]["browser_adapter_invocations"] == 0

    asyncio.run(_run())


def test_case_c_find_taylor_swift_in_spotify_uses_native_search(tmp_path: Path) -> None:
    async def _run() -> None:
        coord = _make_coord(tmp_path)
        res = await coord.handle_utterance(
            conversation_id="conv-c",
            raw_transcript="Find Taylor Swift in Spotify.",
            client_id="notch-win",
            surface="desktop_notch",
            client_capabilities=["desktop_local"],
            origin_device_id="DESKTOP-WIN",
            operating_system="windows",
        )
        task = res["task"]
        assert task["target_app"] == "Spotify"
        assert task["browser_adapter_invocations"] == 0
        assert _count_browser_caps(task) == 0
        assert task["steps"][0]["capability"] == "local.spotify.search"
        assert task["steps"][0]["executor_target"] == "desktop_local"
        assert task["steps"][0]["args"]["execution_mode"] == "native_desktop"
        assert task["steps"][0]["args"]["query"] == "Taylor Swift"

    asyncio.run(_run())


def test_case_d_pause_it_reuses_spotify_context_without_search(tmp_path: Path) -> None:
    async def _run() -> None:
        coord = _make_coord(tmp_path)
        cid = "conv-d"
        st = coord.get_or_create_state(cid)
        st.app_context.record_launched("Spotify", verified=True)
        res = await coord.handle_utterance(
            conversation_id=cid,
            raw_transcript="Pause it.",
            client_id="notch-win",
            surface="desktop_notch",
            client_capabilities=["desktop_local"],
            origin_device_id="DESKTOP-WIN",
            operating_system="windows",
        )
        task = res["task"]
        assert task["target_app"] == "Spotify"
        assert task["steps"][0]["capability"] == "local.media_control"
        assert task["steps"][0]["args"]["media_action"] == "pause"
        assert task["browser_adapter_invocations"] == 0
        assert _count_browser_caps(task) == 0

    asyncio.run(_run())


def test_case_e_spotify_unavailable_never_falls_back_to_browser(tmp_path: Path) -> None:
    async def _run() -> None:
        coord = _make_coord(tmp_path)
        res_play = await coord.handle_utterance(
            conversation_id="conv-e",
            raw_transcript="Play Red by Taylor Swift on Spotify.",
            client_id="web-1",
            surface="web_app",
            client_capabilities=[],
        )
        assert res_play.get("task") is None
        play_msg = res_play["dialogue"]["display_text"].lower()
        assert "won't open a browser" in play_msg or "not been redirected" in play_msg

        res_find = await coord.handle_utterance(
            conversation_id="conv-e",
            raw_transcript="Find Taylor Swift in Spotify.",
            client_id="web-1",
            surface="web_app",
            client_capabilities=[],
        )
        assert res_find.get("task") is None
        find_msg = res_find["dialogue"]["display_text"].lower()
        assert "won't open a browser" in find_msg or "not been redirected" in find_msg

    asyncio.run(_run())


def test_case_f_explicit_google_request_uses_browser(tmp_path: Path) -> None:
    async def _run() -> None:
        coord = _make_coord(tmp_path)
        res = await coord.handle_utterance(
            conversation_id="conv-f",
            raw_transcript="Search Google for Taylor Swift.",
            client_id="notch-win",
            surface="desktop_notch",
            client_capabilities=["desktop_local"],
            origin_device_id="DESKTOP-WIN",
            operating_system="windows",
        )
        task = res["task"]
        assert task["target_app"] == "Google Chrome"
        assert _count_browser_caps(task) >= 1
        assert task["browser_adapter_invocations"] >= 1

    asyncio.run(_run())


def test_case_g_explicit_youtube_request_uses_youtube_route(tmp_path: Path) -> None:
    async def _run() -> None:
        coord = _make_coord(tmp_path)
        res = await coord.handle_utterance(
            conversation_id="conv-g",
            raw_transcript="Play Taylor Swift on YouTube.",
            client_id="notch-win",
            surface="desktop_notch",
            client_capabilities=["desktop_local"],
            origin_device_id="DESKTOP-WIN",
            operating_system="windows",
        )
        task = res["task"]
        assert task["target_app"] == "YouTube"
        caps = [s["capability"] for s in task["steps"]]
        assert "local.open_url" in caps

    asyncio.run(_run())


def test_case_h_version_selection_and_honest_states(tmp_path: Path) -> None:
    cands = [
        {"track_name": "Red (Taylor's Version)", "artist_name": "Taylor Swift", "duration_label": "3:43"},
        {"track_name": "Red", "artist_name": "Taylor Swift", "duration_label": "3:43"},
        {"track_name": "Red (2013 CMA Awards Performance)", "artist_name": "Taylor Swift", "duration_label": "3:51"},
    ]
    sel = rank_and_select_track_candidate(cands, artist="Taylor Swift", track="Red")
    assert sel["decision"] == "selected"
    assert sel["selected"]["track_name"] == "Red"

    tie = rank_and_select_track_candidate(
        [
            {"track_name": "Red (Live in Tokyo)", "artist_name": "Taylor Swift"},
            {"track_name": "Red (Live in London)", "artist_name": "Taylor Swift"},
        ],
        artist="Taylor Swift",
        track="Red",
    )
    assert tie["decision"] == "ambiguous"
    assert tie["selected"] is None

    async def _run() -> None:
        coord = _make_coord(tmp_path)
        cid = "conv-h"
        st = coord.get_or_create_state(cid)
        step = PlanStep("s-media-play", "Play Red", "local.spotify.play", "desktop_local", args={"target_app": "Spotify", "entity": "Red Taylor Swift"})
        task = TaskPlan(
            task_id="tsk-h-ambig",
            conversation_id=cid,
            goal="Play Red on Spotify",
            required_outcome="Playing",
            target_app="Spotify",
            domain="media_playback",
            steps=[step],
        )
        st.tasks[task.task_id] = task
        await coord.submit_observation(
            conversation_id=cid,
            task_id=task.task_id,
            step_id=step.step_id,
            observation={
                "ok": True,
                "summary": "Found multiple matches in Spotify. Which version do you want?",
                "evidence": {
                    "opened_in_app": True,
                    "playback_verified": False,
                    "playback_state": "awaiting_selection",
                    "candidates": [
                        {"title": "Red (Live in Tokyo)", "artist": "Taylor Swift"},
                        {"title": "Red (Live in London)", "artist": "Taylor Swift"},
                    ],
                    "window_identity": "hwnd:1234:Spotify",
                    "search_query": "Red Taylor Swift",
                    "execution_method": "spotify_uia_search",
                },
            },
            source="desktop_notch",
        )
        assert task.status == "awaiting_approval"
        assert task.lifecycle_state() == "AWAITING_INPUT"
        assert "Found multiple matches" in task.findings_summary
        assert task.routing_telemetry["spotify_window_identity"] == "hwnd:1234:Spotify"
        assert task.routing_telemetry["browser_adapter_invocations"] == 0

        # Dispatched without GSMTC confirm -> NOT verified!
        step2 = PlanStep("s-media-play", "Play Red", "local.spotify.play", "desktop_local", args={"target_app": "Spotify", "entity": "Red Taylor Swift"})
        ok, msg, ev = ExecutionObserver.verify_observation(
            step2,
            {"ok": True, "evidence": {"opened_in_app": True, "playing": False, "playback_verified": False}},
        )
        assert ok is False
        assert ev["playback_state"] == "playback_dispatched"
        assert "couldn't confirm playback" in msg

    asyncio.run(_run())


def test_multiturn_spotify_continuity_and_browser_guard(tmp_path: Path) -> None:
    async def _run() -> None:
        coord = _make_coord(tmp_path)
        cid = "conv-multi"
        st = coord.get_or_create_state(cid)
        st.app_context.record_launched("Microsoft Word", verified=True)
        st.app_context.record_launched("Spotify", verified=True)

        # 1. "Find Taylor Swift." inherits Spotify (no Word leak, no web search!)
        r_find = await coord.handle_utterance(
            conversation_id=cid,
            raw_transcript="Find Taylor Swift.",
            client_id="notch-win",
            surface="desktop_notch",
            client_capabilities=["desktop_local"],
            origin_device_id="DESKTOP-WIN",
            operating_system="windows",
        )
        assert r_find["task"]["target_app"] == "Spotify"
        assert r_find["task"]["steps"][0]["capability"] == "local.spotify.search"
        assert r_find["task"]["browser_adapter_invocations"] == 0

        # 2. "What's playing?" uses local.media.status on Spotify
        r_status = await coord.handle_utterance(
            conversation_id=cid,
            raw_transcript="What's playing?",
            client_id="notch-win",
            surface="desktop_notch",
            client_capabilities=["desktop_local"],
            origin_device_id="DESKTOP-WIN",
            operating_system="windows",
        )
        assert r_status["task"]["target_app"] == "Spotify"
        assert r_status["task"]["steps"][0]["capability"] == "local.media.status"

        # 3. Runtime safeguard blocks ANY browser step forced onto a Spotify task
        bad_task = TaskPlan(
            task_id="tsk-guard",
            conversation_id=cid,
            goal="Spotify bad fallback",
            required_outcome="Blocked",
            target_app="Spotify",
            domain="media_playback",
            steps=[PlanStep("s-bad", "Open Google", "local.open_url", "desktop_local", args={"url": "https://google.com"})],
        )
        st.tasks[bad_task.task_id] = bad_task
        await coord._advance_task(bad_task)
        assert bad_task.steps[0].status == "failed"
        assert bad_task.steps[0].error == "browser_fallback_forbidden_for_spotify"
        assert bad_task.browser_adapter_invocations == 0

    asyncio.run(_run())
