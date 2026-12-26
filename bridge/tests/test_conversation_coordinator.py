"""Tests for Friday 3.0 — ConversationCoordinator, Parallel Planner/Executor, Observer & Multi-Client API."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

BRIDGE_DIR = Path(__file__).resolve().parents[1]
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))

from conversation_coordinator import ConversationCoordinator, PlanStep, TaskPlan
from event_fabric import AOIEventFabric
from friday_api import create_app


def _make_sqlite_coord(tmp_path: Path, max_concurrent: int = 2) -> tuple[ConversationCoordinator, AOIEventFabric]:
    db_path = tmp_path / "personal_os.db"

    def _connect() -> sqlite3.Connection:
        return sqlite3.connect(str(db_path), check_same_thread=False)

    lock = threading.RLock()
    ef = AOIEventFabric(connect_fn=_connect, lock=lock, auto_init=True)
    coord = ConversationCoordinator(
        connect_fn=_connect,
        db_lock=lock,
        event_fabric=ef,
        max_concurrent_steps=max_concurrent,
    )
    return coord, ef


def test_final_acceptance_scenario_pc_slowness_live_replan_and_no_modify(tmp_path: Path) -> None:
    """
    End-to-end verification of the exact Final Acceptance Scenario:
    1. "Hey Friday, can you investigate why my PC is running slowly?" -> parallel DAG plan + immediate ack.
    2. While running: "Also check whether Chrome is consuming too much memory." -> replan v2, adds Chrome without restarting.
    3. Partial observations arrive -> "What's the most likely cause so far?" -> honest interim answer from real evidence.
    4. "Don't change anything yet. Just tell me what you found." -> cancels pending modifications, preserves verified checks.
    5. Final check finishes -> synthesis verifies & emits completion summary with next step.
    """
    coord, ef = _make_sqlite_coord(tmp_path, max_concurrent=4)

    async def _run() -> None:
        # 1. Start investigation with desktop_local capability so we control exact observation timing
        r1 = await coord.handle_utterance(
            conversation_id="conv-accept",
            raw_transcript="Hey Friday, can you investigate why my PC is running slowly and fix it?",
            client_id="desktop-1",
            surface="desktop_notch",
            client_capabilities=["desktop_local"],
        )
        assert r1["ok"] is True
        assert r1["interpreted"]["turn_kind"] == "new_request"
        assert "check" in r1["dialogue"]["display_text"].lower()
        task = r1["task"]
        task_id = task["task_id"]
        assert task["plan_version"] == 1
        assert task["status"] == "running"
        dispatched_caps = {s["capability"] for s in r1["dispatch_to_client"]}
        assert {"local.diag.cpu_ram", "local.diag.disk", "local.diag.processes"}.issubset(dispatched_caps)
        # Destructive remediation step must be gated behind approval, never dispatched immediately!
        remed = next(s for s in task["steps"] if s["capability"] == "local.remediate.apply")
        assert remed["requires_approval"] is True
        assert remed["status"] == "planned"

        # 2. CPU/RAM completes while Disk & Processes are still running
        obs1 = await coord.submit_observation(
            conversation_id="conv-accept",
            task_id=task_id,
            step_id="s-cpu-ram",
            observation={
                "ok": True,
                "summary": "CPU 22%, RAM 89% (14.2/16 GB)",
                "evidence": {"cpu_percent": 22.0, "ram_percent": 89.0, "ram_used_gb": 14.2, "ram_total_gb": 16.0},
            },
        )
        assert obs1["verified"] is True

        # 3. User adds Chrome mid-execution -> must preserve verified CPU/RAM & running Disk/Processes!
        r2 = await coord.handle_utterance(
            conversation_id="conv-accept",
            raw_transcript="Also check whether Chrome is consuming too much memory.",
            client_id="desktop-1",
            surface="desktop_notch",
            client_capabilities=["desktop_local"],
        )
        assert r2["interpreted"]["turn_kind"] == "addition_to_task"
        assert r2["task"]["task_id"] == task_id
        assert r2["task"]["plan_version"] == 2
        assert "chrome" in r2["dialogue"]["display_text"].lower()
        # Earlier verified CPU/RAM step was NOT restarted!
        cpu_step = next(s for s in r2["task"]["steps"] if s["step_id"] == "s-cpu-ram")
        assert cpu_step["status"] == "verified"
        chrome_step = next(s for s in r2["task"]["steps"] if s["capability"] == "local.diag.process_group")
        assert chrome_step["status"] == "awaiting_client"

        # Adding Chrome a second time deduplicates cleanly
        r2_dup = await coord.handle_utterance(
            conversation_id="conv-accept",
            raw_transcript="Also check Chrome memory too.",
            client_id="desktop-1",
            surface="desktop_notch",
            client_capabilities=["desktop_local"],
        )
        assert coord.metrics.steps_deduplicated >= 1
        assert "already included" in r2_dup["dialogue"]["display_text"].lower()

        # 4. Chrome observation arrives while Disk & Processes are still running
        await coord.submit_observation(
            conversation_id="conv-accept",
            task_id=task_id,
            step_id=chrome_step["step_id"],
            observation={
                "ok": True,
                "summary": "Google Chrome is using 4350 MB across 18 processes",
                "evidence": {"label": "Google Chrome", "memory_mb": 4350.0, "process_count": 18, "cpu_percent": 11.4},
            },
        )

        # 5. User asks interim question while remaining checks run
        r3 = await coord.handle_utterance(
            conversation_id="conv-accept",
            raw_transcript="What's the most likely cause so far?",
            client_id="desktop-1",
            surface="desktop_notch",
        )
        assert r3["interpreted"]["turn_kind"] == "interim_question"
        assert r3["dialogue"]["preempt_progress"] is True
        assert "google chrome" in r3["dialogue"]["display_text"].lower()
        assert "still finishing" in r3["dialogue"]["spoken_text"].lower()

        # 6. User constrains: "Don't change anything yet. Just tell me what you found."
        r4 = await coord.handle_utterance(
            conversation_id="conv-accept",
            raw_transcript="Don't change anything yet. Just tell me what you found.",
            client_id="desktop-1",
            surface="desktop_notch",
        )
        assert r4["interpreted"]["turn_kind"] == "constraint_no_modify"
        assert r4["task"]["no_modify_constraint"] is True
        remed_after = next(s for s in r4["task"]["steps"] if s["capability"] == "local.remediate.apply")
        assert remed_after["status"] == "cancelled"
        assert "won't make any changes" in r4["dialogue"]["display_text"].lower()

        # 7. Remaining read-only checks finish -> bridge.diag.synthesize completes automatically
        await coord.submit_observation(
            conversation_id="conv-accept",
            task_id=task_id,
            step_id="s-disk",
            observation={
                "ok": True,
                "summary": "C: drive is 64% full",
                "evidence": {"disks": [{"mount": "C:\\", "used_gb": 320.0, "total_gb": 500.0, "percent": 64.0}]},
            },
        )
        await coord.submit_observation(
            conversation_id="conv-accept",
            task_id=task_id,
            step_id="s-processes",
            observation={
                "ok": True,
                "summary": "Top process: chrome.exe (4350 MB)",
                "evidence": {"top_memory": [{"name": "chrome.exe", "memory_mb": 4350.0, "count": 18}]},
            },
        )
        # Allow async bridge synthesis task to complete
        await asyncio.sleep(0.08)

        snap = coord.get_active_snapshot("conv-accept")
        final_task = snap["active_task"]
        assert final_task["status"] == "verified"
        assert "google chrome" in final_task["findings_summary"].lower()
        assert final_task["recommended_next_step"]
        # Event fabric persisted key lifecycle milestones into personal_os.db
        fabric_events = ef.list_events(limit=20)
        fabric_types = {e["event_type"] for e in fabric_events}
        assert "plan.created" in fabric_types
        assert "task.started" in fabric_types
        assert "task.completed" in fabric_types

    asyncio.run(_run())


def test_parallel_bounded_execution_dependency_timeout_and_failure(tmp_path: Path) -> None:
    """Verify bounded concurrency (<=2), genuine parallel overlap, timeout isolation & prerequisite blocking."""
    coord, _ = _make_sqlite_coord(tmp_path, max_concurrent=2)
    in_flight = 0
    max_seen = 0

    async def _slow_ok(task: TaskPlan, step: PlanStep) -> dict[str, Any]:
        nonlocal in_flight, max_seen
        in_flight += 1
        max_seen = max(max_seen, in_flight)
        try:
            await asyncio.sleep(0.06)
            return {"ok": True, "summary": f"{step.step_id} ok", "evidence": {"cpu_percent": 31.0, "ram_percent": 52.0}}
        finally:
            in_flight -= 1

    async def _hang_forever(task: TaskPlan, step: PlanStep) -> dict[str, Any]:
        await asyncio.sleep(5.0)
        return {"ok": True, "summary": "never", "evidence": {"never": True}}

    coord.register_executor("local.diag.cpu_ram", _slow_ok)
    coord.register_executor("local.diag.disk", _slow_ok)
    coord.register_executor("local.diag.processes", _slow_ok)

    async def _run() -> None:
        await coord.handle_utterance(
            conversation_id="conv-par",
            raw_transcript="Check CPU, RAM, disk and background processes on my slow PC",
            client_id="web-1",
            surface="aoi_web",
        )
        await asyncio.sleep(0.24)
        assert max_seen == 2  # Ran in parallel AND strictly bounded by max_concurrent=2!
        assert coord.metrics.peak_workers == 2

        # Verify timeout handling on a dedicated task where step 1 hangs and step 2 depends on step 1
        coord.register_executor("local.diag.disk", _hang_forever)
        t2 = TaskPlan(
            task_id="tsk-timeout",
            conversation_id="conv-par",
            goal="Timeout check",
            required_outcome="Verify timeout & dependent block",
            steps=[
                PlanStep(step_id="s1", title="Hanging disk", capability="local.diag.disk", timeout_s=0.05),
                PlanStep(step_id="s2", title="Dependent action", capability="local.diag.processes", depends_on=["s1"]),
            ],
        )
        st = coord.get_or_create_state("conv-par")
        st.tasks[t2.task_id] = t2
        st.active_task_id = t2.task_id
        await coord._advance_task(t2)
        await asyncio.sleep(0.15)
        assert t2.get_step("s1").status == "failed"
        assert "timeout" in (t2.get_step("s1").error or "")
        # Dependent step must be blocked (never executed when prerequisite failed!)
        assert t2.get_step("s2").status == "blocked"
        assert t2.status == "failed"

    asyncio.run(_run())


def test_conversational_understanding_clarification_correction_approval_and_resume(tmp_path: Path) -> None:
    """Verify ambiguity clarification, ordinal correction, strict approval gating, and checkpoint resume."""
    coord, _ = _make_sqlite_coord(tmp_path, max_concurrent=3)

    async def _run() -> None:
        # 1. Ambiguous reference -> must ask clarification, never guess!
        r_amb = await coord.handle_utterance(
            conversation_id="conv-ux",
            raw_transcript="Find the best one",
            client_id="desktop-1",
            surface="desktop_notch",
            recent_options=["Option A: Cloudflare 1.1.1.1", "Option B: Quad9 9.9.9.9"],
        )
        assert r_amb["interpreted"]["turn_kind"] == "clarification_needed"
        assert r_amb["pending_question"] is not None
        assert "Option A" in r_amb["dialogue"]["display_text"]

        # 2. User answers with ordinal reference ("the second option")
        r_ans = await coord.handle_utterance(
            conversation_id="conv-ux",
            raw_transcript="the second option",
            client_id="desktop-1",
            surface="desktop_notch",
        )
        assert r_ans["interpreted"]["turn_kind"] == "clarification_answer"
        assert "Option B" in r_ans["dialogue"]["display_text"]
        assert r_ans["pending_question"] is None

        # 3. Network investigation + mid-flight packet loss & router additions
        r_net = await coord.handle_utterance(
            conversation_id="conv-ux",
            raw_transcript="Friday, can you figure out why my network is unstable and fix it?",
            client_id="desktop-1",
            surface="desktop_notch",
            client_capabilities=["desktop_local"],
        )
        net_tid = r_net["task"]["task_id"]
        r_add = await coord.handle_utterance(
            conversation_id="conv-ux",
            raw_transcript="Also check packet loss.",
            client_id="desktop-1",
            surface="desktop_notch",
            client_capabilities=["desktop_local"],
        )
        assert r_add["interpreted"]["turn_kind"] == "addition_to_task"
        assert any(s["capability"] == "local.diag.packet_loss" for s in r_add["task"]["steps"])

        # Complete read-only network checks -> remediation step enters awaiting_approval!
        for step in list(r_add["task"]["steps"]):
            if step["status"] == "awaiting_client":
                await coord.submit_observation(
                    conversation_id="conv-ux",
                    task_id=net_tid,
                    step_id=step["step_id"],
                    observation={"ok": True, "summary": "DNS failing", "evidence": {"dns_ok": False, "packet_loss_pct": 0.0}},
                )
        await asyncio.sleep(0.08)
        snap = coord.get_active_snapshot("conv-ux")
        assert snap["active_task"]["status"] == "awaiting_approval"

        # Barge-in interruption MUST NOT auto-approve consequential step!
        intr = coord.notify_interrupt("conv-ux", client_id="desktop-1", barge_in_ms=28.4)
        assert intr["task_preserved"] is True
        assert coord.metrics.last_barge_in_ms == 28.4
        assert coord.get_active_snapshot("conv-ux")["active_task"]["status"] == "awaiting_approval"

        # Explicit denial skips remediation cleanly
        r_deny = await coord.handle_utterance(
            conversation_id="conv-ux",
            raw_transcript="no",
            client_id="desktop-1",
            surface="desktop_notch",
        )
        assert r_deny["interpreted"]["turn_kind"] == "approval_deny"
        rem = next(s for s in r_deny["task"]["steps"] if s["capability"] == "local.remediate.network")
        assert rem["status"] == "cancelled"

        # 4. Restart coordinator on same SQLite DB -> "continue where we left off" recovers task!
        db_path = tmp_path / "personal_os.db"
        coord2 = ConversationCoordinator(
            connect_fn=lambda: sqlite3.connect(str(db_path), check_same_thread=False),
            db_lock=threading.RLock(),
        )
        r_res = await coord2.handle_utterance(
            conversation_id="conv-ux",
            raw_transcript="Continue where we left off",
            client_id="web-2",
            surface="aoi_web",
        )
        assert r_res["interpreted"]["turn_kind"] == "resume_previous"
        assert r_res["task"] is not None
        assert r_res["task"]["task_id"] == net_tid

    asyncio.run(_run())


def test_conversation_api_multiclient_playback_ownership_and_reconnect_replay(tmp_path: Path) -> None:
    """Verify FastAPI /api/conversation endpoints, playback owner switch, and reconnect state."""
    app = create_app(workspace_dir=tmp_path, live_mode=False, api_token="")
    client = TestClient(app)

    # Desktop initiates utterance
    r1 = client.post(
        "/api/conversation/utterance",
        json={
            "conversation_id": "conv-sync",
            "raw_transcript": "Hey Friday, open Spotify",
            "client_id": "desktop-a",
            "surface": "desktop_notch",
            "client_capabilities": ["desktop_local"],
        },
    )
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["ok"] is True
    assert d1["task"]["fast_path"] is True
    assert d1["dialogue"]["playback_owner_client_id"] == "desktop-a"

    # Web client checks active state and sees identical task & Desktop playback owner
    st = client.get("/api/conversation/conv-sync/state").json()
    assert st["active_task"]["task_id"] == d1["task"]["task_id"]
    assert st["playback_owner_client_id"] == "desktop-a"

    # Explicit playback owner transfer to Web App without losing conversation context
    sw = client.post(
        "/api/conversation/conv-sync/playback-owner",
        json={"client_id": "web-b", "surface": "aoi_web"},
    )
    assert sw.status_code == 200
    assert sw.json()["playback_owner_client_id"] == "web-b"

    # Desktop reports verified launch observation
    obs = client.post(
        f"/api/conversation/conv-sync/task/{d1['task']['task_id']}/observation",
        json={
            "step_id": "s1",
            "ok": True,
            "summary": "Spotify is open.",
            "evidence": {"launched": True, "app": "Spotify"},
            "source": "desktop_notch",
        },
    )
    assert obs.status_code == 200
    assert obs.json()["verified"] is True
    assert obs.json()["task"]["status"] == "verified"

    # Stale duplicate observation is safely ignored
    stale = client.post(
        f"/api/conversation/conv-sync/task/{d1['task']['task_id']}/observation",
        json={"step_id": "s1", "ok": False, "error": "stale", "evidence": {}},
    )
    assert stale.status_code == 200
    assert stale.json().get("stale_ignored") is True
    assert stale.json()["task"]["status"] == "verified"

    # Metrics endpoint returns real measured latencies
    m = client.get("/api/conversation/metrics").json()
    assert m["ok"] is True
    assert m["metrics"]["utterances_total"] >= 1
    assert m["metrics"]["last_time_to_first_ack_ms"] is not None


def test_multi_instruction_priority_conflict_lock_and_milestone_progress(tmp_path: Path) -> None:
    """Verify multi-instruction planning, priority changes, conflicting-op serialization, ledger, and milestone progress."""
    coord, _ = _make_sqlite_coord(tmp_path, max_concurrent=4)
    gui_active = 0
    gui_peak = 0

    async def _gui_op(task: TaskPlan, step: PlanStep) -> dict[str, Any]:
        nonlocal gui_active, gui_peak
        gui_active += 1
        gui_peak = max(gui_peak, gui_active)
        try:
            await asyncio.sleep(0.04)
            return {"ok": True, "summary": f"{step.step_id} ok", "evidence": {"done": True}}
        finally:
            gui_active -= 1

    coord.register_executor("local.launch_app", _gui_op)

    async def _run() -> None:
        # 1. Multi-instruction single utterance (PC slowness + router + packet loss!)
        r1 = await coord.handle_utterance(
            conversation_id="conv-multi",
            raw_transcript="Check why my PC is slow and also check whether my router is dropping packets.",
            client_id="desktop-1",
            surface="desktop_notch",
            client_capabilities=["desktop_local"],
        )
        caps = {s["capability"] for s in r1["task"]["steps"]}
        assert {"local.diag.cpu_ram", "local.diag.disk", "local.diag.processes", "local.diag.router_check", "local.diag.packet_loss"}.issubset(caps)

        # 2. Priority change mid-flight ("Prioritize DNS first") adds DNS at priority 10 without restarting existing checks
        r_prio = await coord.handle_utterance(
            conversation_id="conv-multi",
            raw_transcript="Prioritize DNS first.",
            client_id="desktop-1",
            surface="desktop_notch",
            client_capabilities=["desktop_local"],
        )
        assert r_prio["interpreted"]["turn_kind"] == "priority_change"
        dns_step = next(s for s in r_prio["task"]["steps"] if s["capability"] == "local.diag.dns_check")
        assert dns_step["priority"] == 10

        # 3. High-severity observation emits a milestone progress_update while other checks still run + records execution_ledger
        sub_id, _, q = coord.subscribe(conversation_id="conv-multi", since_seq=coord._seq)
        try:
            await coord.submit_observation(
                conversation_id="conv-multi",
                task_id=r1["task"]["task_id"],
                step_id="s-cpu-ram",
                observation={
                    "ok": True,
                    "summary": "RAM is at 92% (14.7/16 GB)",
                    "evidence": {"cpu_percent": 30.0, "ram_percent": 92.0},
                },
            )
            emitted = []
            while not q.empty():
                emitted.append(q.get_nowait())
            prog_dialogues = [
                e for e in emitted
                if e.event_type == "dialogue.response_ready" and e.payload.get("category") == "progress_update"
            ]
            assert len(prog_dialogues) == 1
            assert prog_dialogues[0].payload.get("priority") == "background"

            # Partial failure while others still run emits important_warning
            await coord.submit_observation(
                conversation_id="conv-multi",
                task_id=r1["task"]["task_id"],
                step_id="s-disk",
                observation={"ok": False, "error": "disk_probe_denied"},
            )
            emitted2 = []
            while not q.empty():
                emitted2.append(q.get_nowait())
            warn_dialogues = [
                e for e in emitted2
                if e.event_type == "dialogue.response_ready" and e.payload.get("category") == "important_warning"
            ]
            assert len(warn_dialogues) == 1
            snap = coord.get_active_snapshot("conv-multi")
            assert len(snap["active_task"]["execution_ledger"]) >= 2
        finally:
            coord.unsubscribe(sub_id)

        # 4. Conflicting GUI steps sharing resource_lock_key="gui" are strictly serialized (gui_peak == 1)!
        t_gui = TaskPlan(
            task_id="tsk-gui-lock",
            conversation_id="conv-multi",
            goal="Launch two apps cleanly",
            required_outcome="Serialized GUI launches",
            steps=[
                PlanStep(step_id="g1", title="Open Spotify", capability="local.launch_app", args={"target": "Spotify"}),
                PlanStep(step_id="g2", title="Open Discord", capability="local.launch_app", args={"target": "Discord"}),
            ],
        )
        st = coord.get_or_create_state("conv-multi")
        st.tasks[t_gui.task_id] = t_gui
        st.active_task_id = t_gui.task_id
        await coord._advance_task(t_gui)
        deadline = asyncio.get_running_loop().time() + 2.0
        while t_gui.status != "verified" and asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep(0.05)
        assert gui_peak == 1
        assert t_gui.status == "verified"

    asyncio.run(_run())

