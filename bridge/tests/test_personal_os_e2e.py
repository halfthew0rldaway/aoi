"""End-to-end validation suite (Scenarios A-R) for AOI Personal OS Engine."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

BRIDGE_DIR = Path(__file__).resolve().parents[1]
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))

from friday_api import create_app
from friday_chat import route_intelligence_request
from personal_os import PersonalOSEngine


def _seed_workspace(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "SOUL.md").write_text("# Soul\nDirect, sharp, loyal.", encoding="utf-8")
    (ws / "IDENTITY.md").write_text("# Identity\nFRIDAY", encoding="utf-8")
    (ws / "USER.md").write_text("# User\nBleu", encoding="utf-8")
    (ws / "mood.json").write_text(json.dumps({"mood_key": "steady", "mood_name": "Steady", "vibe": "calm", "intelligence_index": "95"}), encoding="utf-8")
    return ws


def test_scenarios_a_through_m_unit_and_integration(tmp_path: Path) -> None:
    ws = _seed_workspace(tmp_path)
    pos = PersonalOSEngine(ws)

    # Scenario A: World State Engine domains + freshness + state_kind
    entry = pos.update_world_state("work", "shift", {"active": True}, source="calendar", state_kind="confirmed")
    assert entry["freshness"] == "fresh"
    assert entry["state_kind"] == "confirmed"
    ws_snap = pos.get_world_state()
    assert "work" in ws_snap["domains"]

    # Scenario B: Persistent Project Intelligence + Decisions + Handoff
    proj = pos.upsert_project(project_id="aoi", name="AOI", branch="main", summary="Personal OS upgrade", next_actions=["Deploy to VPS"])
    pos.record_project_decision("aoi", "Reuse ops_state.db", "Keep MemoryMax under 960M")
    handoff = pos.generate_project_handoff("aoi", active_tasks=[{"id": "t1"}])
    assert handoff["branch"] == "main"
    assert len(handoff["recent_decisions"]) == 1
    assert handoff["open_tasks_count"] == 1

    # Scenario C: Goal & Intent Engine
    goal = pos.upsert_goal(title="Finish AOI Personal OS", domain="dev", priority=1, progress_pct=75, linked_project_id="aoi")
    assert goal["priority"] == 1
    assert any(g["id"] == goal["id"] for g in pos.list_goals(status="active"))

    # Scenario D: Proactive Intelligence + dedup + feedback
    n1 = pos.emit_proactive_notification(
        topic="commute",
        title="Rain alert on Cikarang route",
        body="Light rain expected at 17:30 WIB.",
        urgency="high",
        dedup_hint="rain_1730",
        respect_quiet_hours=False,
    )
    assert not n1["suppressed"]
    n1_dup = pos.emit_proactive_notification(
        topic="commute",
        title="Rain alert on Cikarang route",
        body="Duplicate",
        urgency="high",
        dedup_hint="rain_1730",
        respect_quiet_hours=False,
    )
    assert n1_dup["suppressed"] and n1_dup["reason"] == "cooldown_dedup"
    fb = pos.submit_proactive_feedback(n1["id"], "mute_topic")
    assert fb["muted"] is True
    n2 = pos.emit_proactive_notification(topic="commute", title="Another rain", body="Muted", urgency="normal", respect_quiet_hours=False)
    assert n2["suppressed"] and n2["reason"] == "topic_muted"

    # Scenario E: Event-Driven Automation Engine (allowlist, dry_run, idempotency)
    with pytest.raises(ValueError):
        pos.upsert_automation_rule(name="Bad", event_type="test", action_type="rm_rf_shell")
    rule = pos.upsert_automation_rule(
        name="Notify on Kulon deadline",
        event_type="kulon_deadline",
        conditions={"course": "distributed"},
        action_type="emit_proactive_notice",
        action_payload={"topic": "academic", "title": "Kulon deadline", "body": "Submit before 23:59"},
    )
    dry = pos.evaluate_automation_event(event_type="kulon_deadline", payload={"course": "distributed"}, idempotency_key="k1", dry_run=True)
    assert dry["results"][0]["status"] == "dry_run"
    live1 = pos.evaluate_automation_event(event_type="kulon_deadline", payload={"course": "distributed"}, idempotency_key="k1", dry_run=False)
    assert live1["results"][0]["status"] == "executed"
    live2 = pos.evaluate_automation_event(event_type="kulon_deadline", payload={"course": "distributed"}, idempotency_key="k1", dry_run=False)
    assert live2["results"][0]["status"] == "skipped_idempotent"
    assert len(pos.get_automation_audit()) >= 2

    # Scenario F: Workflow Discovery & Approval
    wf1 = pos.record_task_pattern("Morning Sync", ["Check commute", "Review Kulon", "Check tasks"])
    assert wf1["status"] == "observed"
    wf2 = pos.record_task_pattern("Morning Sync", ["Check commute", "Review Kulon", "Check tasks"])
    assert wf2["status"] == "candidate" and wf2["occurrences"] == 2
    wf_app = pos.review_workflow_candidate(wf2["id"], "approve")
    assert wf_app["status"] == "approved"

    # Scenario G: Universal Inbox + Dedup
    in1 = pos.ingest_inbox_item(content="todo: Submit distributed systems report Friday")
    assert in1["classification"] == "task" and not in1["duplicate"]
    in1_dup = pos.ingest_inbox_item(content="todo: Submit distributed systems report Friday")
    assert in1_dup["duplicate"] is True

    # Scenario H: Research Dossier & Study Pack
    dos = pos.create_research_dossier(topic="Raft consensus", goal_id=goal["id"])
    assert dos["topic"] == "Raft consensus"
    study = pos.generate_study_pack("Raft consensus", mode="quiz")
    assert study["ok"] and len(study["items"]) >= 1

    # Scenario I: Opt-in Ambient Context + Secret Stripping + Revocation
    amb = pos.set_ambient_context(
        session_id="s1",
        device_label="fedora",
        opted_in=True,
        context={"active_app": "vscode", "api_token": "SECRET_SHOULD_STRIP"},
    )
    assert "api_token" not in amb["context"]
    assert len(pos.get_world_state()["ambient_sessions"]) == 1
    pos.set_ambient_context(session_id="s1", device_label="fedora", opted_in=False)
    assert len(pos.get_world_state()["ambient_sessions"]) == 0

    # Scenario J, K, L: Timeline, Capabilities, Action Preview
    assert len(pos.get_timeline()) >= 3
    caps = pos.get_capability_registry()
    assert caps["ok"] and len(caps["capabilities"]) >= 5
    prev = pos.preview_action("control_fedora", target="fedora", params={"action": "glass_restart"})
    assert prev["requires_confirmation"] is True

    # Scenario M: Unified Intelligence Router (casual never triggers council; strategic does)
    r_casual = route_intelligence_request("halo")
    assert r_casual["depth"] == "fast" and r_casual["invoke_council"] is False
    r_strat = route_intelligence_request("Analyze the architecture tradeoff for our distributed compute mesh roadmap and decision")
    assert r_strat["invoke_council"] is True and "skeptic" in r_strat["council_roles"]


def test_scenarios_n_through_r_api_e2e(tmp_path: Path) -> None:
    ws = _seed_workspace(tmp_path)
    app = create_app(workspace_dir=ws, live_mode=False)
    client = TestClient(app)

    assert client.get("/api/os/world-state?refresh=true").status_code == 200
    assert client.post("/api/os/goals", json={"title": "E2E Goal", "priority": 2}).status_code == 200
    assert client.post("/api/os/projects", json={"name": "AOI-E2E", "branch": "main"}).status_code == 200
    assert client.post("/api/os/projects/aoi-e2e/handoff").status_code == 200
    assert client.post("/api/os/inbox", json={"content": "research: https://example.com/raft"}).status_code == 200
    assert client.post("/api/os/dossiers", json={"topic": "SQLite WAL"}).status_code == 200
    assert client.post("/api/os/study-pack", json={"topic": "SQLite WAL", "mode": "flashcards"}).status_code == 200
    assert client.post("/api/os/ambient", json={"session_id": "web", "device_label": "web", "opted_in": True, "context": {"tab": "situation"}}).status_code == 200
    assert client.get("/api/os/timeline").status_code == 200
    assert client.get("/api/os/capabilities").status_code == 200
    assert client.post("/api/os/preview-action", json={"action_type": "control_fedora", "target": "fedora"}).status_code == 200
    route_res = client.post("/api/os/route", json={"message": "hi"}).json()
    assert route_res["route"]["invoke_council"] is False

    # Priority 1: Encrypted Cognitive Backup -> Verify -> Tamper Fail -> Restore
    bak = client.post("/api/os/backup/create", json={"passphrase": "strong-passphrase-123"})
    assert bak.status_code == 200
    bak_path = bak.json()["path"]
    assert client.post("/api/os/backup/verify", json={"path": bak_path, "passphrase": "strong-passphrase-123"}).status_code == 200
    assert client.post("/api/os/backup/verify", json={"path": bak_path, "passphrase": "wrong-passphrase"}).status_code == 422
    rest = client.post("/api/os/backup/restore", json={"path": bak_path, "passphrase": "strong-passphrase-123", "dry_run": True})
    assert rest.status_code == 200 and rest.json()["restored_count"] >= 1

    # Priority 3: Resumable Task Execution (partial run + resume without repeating step 0)
    ts = client.post(
        "/api/os/tasks/sessions",
        json={
            "title": "Multi-step E2E",
            "steps": [
                {"name": "Step 1", "action_type": "record_timeline", "params": {"title": "S1"}},
                {"name": "Step 2", "action_type": "emit_proactive_notice", "params": {"topic": "tasks", "title": "S2", "body": "Done"}},
            ],
        },
    )
    assert ts.status_code == 200
    sid = ts.json()["session"]["id"]
    r1 = client.post(f"/api/os/tasks/sessions/{sid}/resume?max_steps=1").json()["session"]
    assert r1["status"] == "paused" and r1["current_step"] == 1
    r2 = client.post(f"/api/os/tasks/sessions/{sid}/resume").json()["session"]
    assert r2["status"] == "completed" and r2["current_step"] == 2

    # Priority 4 & 5: Unified Search, Integration Health, Daily Briefing
    srch = client.get("/api/os/search?q=SQLite").json()
    assert srch["ok"] and srch["count"] >= 1
    hlth = client.get("/api/os/health").json()
    assert hlth["ok"] and len(hlth["checks"]) >= 3
    brf = client.get("/api/os/briefing").json()
    assert brf["ok"] and "active_goals" in brf
