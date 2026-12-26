"""Forensic regression tests for the Music hang, Context: Word collision, trace_id, and timeout sweep."""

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

from conversation_coordinator import ConversationCoordinator


def _make_coord(tmp_path: Path) -> ConversationCoordinator:
    db_path = tmp_path / "music_hang.db"
    return ConversationCoordinator(
        connect_fn=lambda: sqlite3.connect(str(db_path), check_same_thread=False),
        db_lock=threading.RLock(),
    )


def test_music_request_after_word_sets_spotify_target_device_and_trace(tmp_path: Path) -> None:
    async def _run() -> None:
        coord = _make_coord(tmp_path)
        cid = "conv-music-word"

        # 1. Word runs first (sets app_context.last_launched_app = "Microsoft Word")
        st = coord.get_or_create_state(cid)
        st.app_context.record_launched("Microsoft Word")
        st.workflow_context.record_document(app="Microsoft Word", name="Notes.docx")

        # 2. Stub bridge.music.search so test is deterministic & offline-safe
        async def _fake_search(_task, _step):
            return {
                "ok": True,
                "summary": "Found 2 matches: Red (3:43), Red (Taylor's Version) (3:43)",
                "evidence": {
                    "query": "Taylor Swift red",
                    "candidates": [
                        {"track_name": "Red", "artist_name": "Taylor Swift", "duration_label": "3:43"},
                        {"track_name": "Red (Taylor's Version)", "artist_name": "Taylor Swift", "duration_label": "3:43"},
                    ],
                },
            }

        coord._custom_executors["bridge.music.search"] = _fake_search

        # 3. Invoke _start_music_plan directly with explicit Windows device decision (reproducing "Find one for me.")
        from device_routing import DeviceRecord, resolve_execution_target

        win = DeviceRecord(
            device_id="DESKTOP-BLEU",
            device_name="Windows Desktop",
            operating_system="windows",
            client_type="friday_notch",
            connection_status="connected",
            available_capabilities=["desktop_local"],
        )
        coord.register_device(cid, win)
        dec = resolve_execution_target(
            utterance="Find one for me.",
            origin_device=win,
            registered_devices={"DESKTOP-BLEU": win},
            requires_desktop=True,
        )
        res = await coord._start_music_plan(
            st=st,
            raw_transcript="Find one for me.",
            slots={"artist": "Taylor Swift", "track": "red", "playback_preference": "song"},
            turn_id="turn-2",
            client_id="notch-win-1",
            desktop_connected=True,
            device_decision=dec,
            t_start=time.perf_counter(),
        )
        task = res["task"]
        assert task["target_app"] == "Spotify"
        assert task["target_device_id"] == "DESKTOP-BLEU"
        assert task["target_os"] == "windows"
        assert task["trace_id"].startswith("tr-")
        # Word document context MUST stay intact separately!
        assert st.workflow_context.active_document_name == "Notes.docx"

        # Wait briefly for bridge.music.search async step
        await asyncio.sleep(0.08)

        # Cross-surface continuity: Web inspects the exact same conversation & task without duplicating
        snap = coord.get_active_snapshot(cid)
        assert snap["active_task"]["task_id"] == task["task_id"]
        assert snap["active_task"]["target_app"] == "Spotify"
        assert snap["active_task"]["trace_id"] == task["trace_id"]

    asyncio.run(_run())


def test_stalled_awaiting_client_step_times_out_cleanly(tmp_path: Path) -> None:
    async def _run() -> None:
        coord = _make_coord(tmp_path)
        cid = "conv-timeout"

        r = await coord.handle_utterance(
            conversation_id=cid,
            raw_transcript="Open Spotify.",
            client_id="notch-win-1",
            surface="desktop_notch",
            client_capabilities=["desktop_local"],
            origin_device_id="DESKTOP-BLEU",
            operating_system="windows",
        )
        task_id = r["task"]["task_id"]
        st = coord.get_or_create_state(cid)
        task = st.tasks[task_id]
        step = task.steps[0]
        assert step.status == "awaiting_client"

        # Simulate >60s stall with no desktop observation ever arriving
        step.started_at_ms = int(time.time() * 1000) - 65_000
        expired = coord.sweep_expired_steps(st)
        assert (task_id, step.step_id) in expired
        assert step.status == "failed"
        assert step.error == "timed_out_waiting_for_device"
        assert task.status == "failed"
        assert "didn't respond in time" in task.findings_summary

        # Duplicate/late observation after timeout must be safely ignored (idempotent!)
        late = await coord.submit_observation(
            conversation_id=cid,
            task_id=task_id,
            step_id=step.step_id,
            observation={"ok": True, "summary": "Late arrival"},
            source="desktop_notch",
            device_id="DESKTOP-BLEU",
        )
        assert late.get("stale_ignored") is True
        assert step.status == "failed"

    asyncio.run(_run())


def test_music_verify_never_returns_legacy_web_api_stub(tmp_path: Path) -> None:
    async def _run() -> None:
        coord = _make_coord(tmp_path)
        st = coord.get_or_create_state("conv-stub")
        from conversation_coordinator import PlanStep, TaskPlan

        s_search = PlanStep(
            step_id="s-music-search",
            title="Search Taylor Swift red",
            capability="bridge.music.search",
            executor_target="bridge",
            status="verified",
            verification_evidence={
                "candidates": [{"track_name": "Red", "artist_name": "Taylor Swift", "duration_label": "3:43"}]
            },
        )
        s_verify = PlanStep(
            step_id="s-playback-verify",
            title="Playback verification",
            capability="local.music.verify",
            executor_target="bridge",
        )
        task = TaskPlan(
            task_id="tsk-stub",
            conversation_id="conv-stub",
            goal="Music request · Taylor Swift red",
            required_outcome="Verify",
            target_app="Spotify",
            domain="music",
            steps=[s_search, s_verify],
        )
        res = await coord._default_bridge_execute(task, s_verify)
        assert res["ok"] is True
        assert "isn't linked yet" not in res["summary"]
        assert "Red" in res["summary"]

    asyncio.run(_run())
