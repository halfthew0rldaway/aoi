"""Regression tests for the Conversation Lifecycle, Context Isolation & Personality Overhaul."""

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
    ConversationInterpreter,
    PlanStep,
    TaskPlan,
    TaskPlanner,
)
from dialogue_policy import ResponseVariationManager


def _make_coord(tmp_path: Path) -> ConversationCoordinator:
    db = tmp_path / "conv_overhaul.db"
    return ConversationCoordinator(
        connect_fn=lambda: sqlite3.connect(str(db), check_same_thread=False),
        db_lock=threading.RLock(),
    )


def test_repeated_asr_open_spotify_hits_fast_path_without_word_collision(tmp_path: Path) -> None:
    async def _run() -> None:
        coord = _make_coord(tmp_path)
        cid = "conv-overhaul-sp"
        st = coord.get_or_create_state(cid)

        # Simulate previous Word session (exact setup from user's screenshot!)
        st.app_context.record_launched("Microsoft Word")
        st.workflow_context.record_document(app="Microsoft Word", name="Notes.docx")

        for phrase in (
            "Spotify. Open Spotify.",
            "Okay. Open Spotify.",
            "Spotify — open it.",
            "Word, open Word.",
        ):
            norm = ConversationInterpreter.normalize_repeated_command(phrase)
            assert norm.lower().startswith("open "), f"failed to normalize {phrase!r} -> {norm!r}"

        r = await coord.handle_utterance(
            conversation_id=cid,
            raw_transcript="Spotify. Open Spotify.",
            client_id="notch-1",
            surface="desktop_notch",
            client_capabilities=["desktop_local"],
            origin_device_id="DESKTOP-BLEU",
            operating_system="windows",
        )
        task = r["task"]
        assert task is not None
        assert task["domain"] == "simple_action"
        assert task["target_app"] == "Spotify"
        assert task["steps"][0]["capability"] == "local.launch_app"
        assert task["lifecycle_state"] == "DISPATCHED"
        assert "Analyze request" not in task["steps"][0]["title"]
        # Word document preserved separately!
        assert st.workflow_context.active_document_name == "Notes.docx"

        # Duplicate submission within 1.2s reuses the exact same task (no duplicate task spam!)
        r_dup = await coord.handle_utterance(
            conversation_id=cid,
            raw_transcript="Spotify. Open Spotify.",
            client_id="notch-1",
            surface="desktop_notch",
            client_capabilities=["desktop_local"],
            origin_device_id="DESKTOP-BLEU",
            operating_system="windows",
        )
        assert r_dup["task"]["task_id"] == task["task_id"]

    asyncio.run(_run())


def test_general_task_uses_bounded_timeout_plain_title_and_app_inference(tmp_path: Path) -> None:
    coord = _make_coord(tmp_path)
    st = coord.get_or_create_state("conv-gen")
    interp = ConversationInterpreter.interpret("Could you explain why Spotify keeps stuttering?", st)
    plan = TaskPlanner.build_plan("conv-gen", interp, owner_client_id="notch-1")
    assert plan.target_app == "Spotify"
    assert plan.steps[0].timeout_s == 15.0
    assert plan.steps[0].title == "Thinking through your request"


def test_lifecycle_states_and_dialogue_variation_pools() -> None:
    base = TaskPlan(
        task_id="t1", conversation_id="c1", goal="Open Spotify", required_outcome="Open",
        domain="simple_action", status="planned",
        steps=[PlanStep("s1", "Open Spotify", "local.launch_app", "desktop_local", status="planned")],
    )
    assert base.lifecycle_state() == "PLANNING"
    base.steps[0].status = "awaiting_client"
    assert base.lifecycle_state() == "DISPATCHED"
    base.steps[0].status = "running"
    assert base.lifecycle_state() == "RUNNING"
    base.steps[0].status = "awaiting_approval"
    assert base.lifecycle_state() == "AWAITING_INPUT"
    base.steps[0].status = "failed"
    base.steps[0].error = "timed_out_waiting_for_device"
    assert base.lifecycle_state() == "TIMED_OUT"
    base.status = "cancelled"
    assert base.lifecycle_state() == "CANCELLED"
    base.status = "verified"
    assert base.lifecycle_state() == "COMPLETED"

    mgr = ResponseVariationManager()
    for pool_key in ("task_acknowledgement", "completion", "failure", "interruption", "attention", "recovery", "presence_return"):
        p1 = mgr._pick_from_pool("c1", pool_key, mgr._pools[pool_key])
        p2 = mgr._pick_from_pool("c1", pool_key, mgr._pools[pool_key])
        assert p1 and p2 and p1 != p2, f"immediate repeat in pool {pool_key}"
