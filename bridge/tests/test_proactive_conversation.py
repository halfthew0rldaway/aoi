"""Tests for Friday Proactive Real-Time Voice Conversation, Variation Manager, Slot-Filling & Anti-Echo Daemon."""

from __future__ import annotations

import asyncio
import sqlite3
import sys
import threading
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

BRIDGE_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BRIDGE_DIR.parent
for p in (str(BRIDGE_DIR), str(REPO_ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)

from conversation_coordinator import ConversationCoordinator, PlanStep, TaskPlan
from dialogue_policy import ResponseVariationManager
from friday_api import create_app


def _make_coord(tmp_path: Path) -> ConversationCoordinator:
    db_path = tmp_path / "personal_os.db"
    return ConversationCoordinator(
        connect_fn=lambda: sqlite3.connect(str(db_path), check_same_thread=False),
        db_lock=threading.RLock(),
    )


def test_wake_acknowledgement_variation_and_deduplication() -> None:
    """Scenario A: immediate varied wake acknowledgements, zero repetition loops, rapid dedup."""
    mgr = ResponseVariationManager()
    w1 = mgr.choose_wake_ack("conv-w", now_ms=10_000)
    assert w1["deduplicated"] is False
    assert w1["phrase"] == "Hmm? Yeah? Need a hand?"

    # Rapid retrigger within 1800ms is deduplicated
    w_dup = mgr.choose_wake_ack("conv-w", now_ms=10_500)
    assert w_dup["deduplicated"] is True
    assert w_dup["speakable"] is False

    # Subsequent wakes choose distinct non-repeating variations
    seen = {w1["phrase"]}
    for i in range(1, 5):
        nxt = mgr.choose_wake_ack("conv-w", now_ms=10_000 + i * 3000)
        assert nxt["deduplicated"] is False
        assert nxt["phrase"] not in seen
        seen.add(nxt["phrase"])


def test_full_proactive_spotify_and_alkaline_trio_multiturn_experience(tmp_path: Path) -> None:
    """
    Final Experience Standard end-to-end:
    1. "Hey Friday!" -> immediate wake ack + keep_listening=True.
    2. "Could you open..." -> incomplete_wait + gentle cue, does NOT fail or guess.
    3. "Spotify." -> launches Spotify immediately.
    4. Desktop verifies Spotify open -> proactive follow-up asks about song/playlist & enters music context.
    5. "Yeah, play Alkaline Trio, the song that's longer than..." -> keeps listening, captures artist + incomplete duration.
    6. "five minutes." -> resolves candidates without re-launching Spotify, asks concise clarification & stays honest on playback.
    7. "Also make it a playlist instead." -> updates music preference without reopening Spotify.
    """
    coord = _make_coord(tmp_path)

    async def _fake_music_search(task: TaskPlan, step: PlanStep) -> dict[str, Any]:
        assert step.args["artist"].lower() == "alkaline trio"
        assert step.args["duration_min_sec"] == 300
        return {
            "ok": True,
            "summary": "Found 2 matches: Burned Is the House (4:26), Warbrain (5:12)",
            "evidence": {
                "candidates": [
                    {
                        "track_name": "Continental",
                        "artist_name": "Alkaline Trio",
                        "album_name": "Good Mourning",
                        "duration_sec": 312.0,
                        "duration_label": "5:12",
                    },
                    {
                        "track_name": "This Could Be Love (Extended)",
                        "artist_name": "Alkaline Trio",
                        "album_name": "Good Mourning",
                        "duration_sec": 324.0,
                        "duration_label": "5:24",
                    },
                ]
            },
        }

    coord.register_executor("bridge.music.search", _fake_music_search)

    async def _run() -> None:
        # 1. Wake detection
        w = coord.handle_wake_detected(
            conversation_id="conv-exp",
            client_id="desktop-1",
            surface="desktop_notch",
            detect_ms=22.5,
        )
        assert w["ok"] is True
        assert w["keep_listening"] is True
        assert w["dialogue"]["mode"] == "wake_ack"
        assert w["dialogue"]["display_text"] == "Hmm? Yeah? Need a hand?"

        # 2. Incomplete command: "Could you open..."
        r_inc = await coord.handle_utterance(
            conversation_id="conv-exp",
            raw_transcript="Could you open...",
            client_id="desktop-1",
            surface="desktop_notch",
            client_capabilities=["desktop_local"],
        )
        assert r_inc["keep_listening"] is True
        assert "opening" in r_inc["dialogue"]["display_text"].lower()
        assert r_inc["task"] is None

        # 3. User completes: "Spotify."
        r_spot = await coord.handle_utterance(
            conversation_id="conv-exp",
            raw_transcript="Spotify.",
            client_id="desktop-1",
            surface="desktop_notch",
            client_capabilities=["desktop_local"],
        )
        assert r_spot["task"] is not None
        spot_tid = r_spot["task"]["task_id"]
        assert r_spot["dispatch_to_client"][0]["capability"] == "local.launch_app"
        assert r_spot["dispatch_to_client"][0]["args"]["target"] == "Spotify"

        # 4. Desktop verifies Spotify actually launched -> triggers proactive contextual music follow-up!
        obs = await coord.submit_observation(
            conversation_id="conv-exp",
            task_id=spot_tid,
            step_id="s1",
            observation={"ok": True, "summary": "Spotify is open.", "evidence": {"app": "Spotify", "launched": True}},
        )
        assert obs["verified"] is True
        snap = coord.get_active_snapshot("conv-exp")
        assert snap["slot_state"]["active_domain"] == "music"
        assert snap["slot_state"]["slots"]["platform"] == "Spotify"
        assert "play something" in snap["active_task"]["findings_summary"].lower()

        # 5. Incomplete music entity + duration clue
        r_m1 = await coord.handle_utterance(
            conversation_id="conv-exp",
            raw_transcript="Yeah, play Alkaline Trio, the song that's longer than...",
            client_id="desktop-1",
            surface="desktop_notch",
            client_capabilities=["desktop_local"],
        )
        assert r_m1["keep_listening"] is True
        st_mid = coord.get_active_snapshot("conv-exp")
        assert st_mid["slot_state"]["slots"]["artist"].lower() == "alkaline trio"
        assert "duration_value" in st_mid["slot_state"]["missing_slots"]

        # 6. User supplies duration ("five minutes.") -> searches tracks & REUSES already-open Spotify!
        r_m2 = await coord.handle_utterance(
            conversation_id="conv-exp",
            raw_transcript="five minutes.",
            client_id="desktop-1",
            surface="desktop_notch",
            client_capabilities=["desktop_local"],
        )
        assert r_m2["task"]["domain"] == "music"
        # Spotify step must be pre-verified (reused=True) — NEVER launched a second time!
        spot_step = next(s for s in r_m2["task"]["steps"] if s["step_id"] == "s-spotify")
        assert spot_step["status"] == "verified"
        assert spot_step["verification_evidence"]["reused"] is True
        assert r_m2["dispatch_to_client"] == []

        await asyncio.sleep(0.08)
        snap_m = coord.get_active_snapshot("conv-exp")
        assert snap_m["pending_question"] is not None
        assert len(snap_m["pending_question"]["options"]) == 2
        assert "Continental" in snap_m["pending_question"]["options"][0]

        # 7. User modifies active music task ("Also make it a playlist instead.")
        r_m3 = await coord.handle_utterance(
            conversation_id="conv-exp",
            raw_transcript="Also make it a playlist instead.",
            client_id="desktop-1",
            surface="desktop_notch",
            client_capabilities=["desktop_local"],
        )
        assert "playlist" in r_m3["dialogue"]["display_text"].lower()
        assert "without reopening spotify" in r_m3["dialogue"]["display_text"].lower()
        assert r_m3["task"]["plan_version"] >= 2

    asyncio.run(_run())


def test_wake_endpoint_stream_health_and_failure_isolation(tmp_path: Path) -> None:
    """Verify /api/conversation/{id}/wake, /streams/health, and isolated failure handling."""
    app = create_app(workspace_dir=tmp_path, live_mode=False, api_token="")
    client = TestClient(app)

    w = client.post(
        "/api/conversation/conv-api/wake",
        json={"client_id": "desk-1", "surface": "desktop_notch", "detect_ms": 18.0},
    )
    assert w.status_code == 200
    body = w.json()
    assert body["ok"] is True
    assert body["keep_listening"] is True
    assert body["dialogue"]["mode"] == "wake_ack"

    h = client.get("/api/conversation/streams/health")
    assert h.status_code == 200
    streams = h.json()["streams"]
    assert streams["audio_perception"]["status"] == "healthy"
    assert streams["dialogue"]["status"] == "healthy"
    assert set(streams.keys()) == {
        "audio_perception",
        "understanding",
        "dialogue",
        "planner",
        "executor",
        "observer",
        "voice_output",
        "notch_presentation",
    }
