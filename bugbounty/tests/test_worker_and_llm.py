"""Tests for BugBountyWorker (scheduler, lease recovery, notifications) and ControlledLLMAdapter."""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
BRIDGE_DIR = REPO_ROOT / "bridge"
for p in (str(REPO_ROOT), str(BRIDGE_DIR)):
    if p not in sys.path:
        sys.path.insert(0, p)

from bugbounty.core.llm_adapter import ControlledLLMAdapter
from bugbounty.core.orchestrator import BugBountyEngine
from bugbounty.core.worker import BugBountyWorker


def test_worker_schedules_executes_and_deduplicates_jobs(tmp_path: Path) -> None:
    eng = BugBountyEngine(workspace_dir=tmp_path)
    worker = BugBountyWorker(engine=eng)

    res1 = worker.run_once(max_jobs=10)
    # Only the pipeline ENTRY stage is scheduled initially; remaining 6 stages chain automatically!
    assert res1["scheduled"] == 1
    stages = [p["status"] for p in res1["processed"]]
    assert len(stages) == 7
    assert all(s == "completed" for s in stages)

    # Running again in the same hour bucket must NOT schedule duplicate jobs
    eng_sched = worker.enqueue_scheduled_jobs()
    assert eng_sched == []

    status = worker.get_status()
    assert status["queue_counts"].get("completed") == 7
    assert status["last_stage"] == "report_readiness"
    assert status["assets_processed"] >= 1
    assert status["idle_reason"]
    # Zero fabricated findings and quiet on routine success
    assert eng.validation.list_findings() == []
    assert status["notifications"] == []


def test_worker_recovers_expired_lease_and_gates_active_testing(tmp_path: Path) -> None:
    eng = BugBountyEngine(workspace_dir=tmp_path)
    eng.get_overview()
    prog = eng.programs.list_programs()[0]
    worker = BugBountyWorker(engine=eng)

    # Active test request MUST pause for human approval and emit actionable alert
    job, _ = eng.enqueue_job(
        program_id=prog.id,
        job_type="active_test_request",
        idempotency_key="active-001",
    )
    out = worker.run_once(max_jobs=5)
    assert any(p["id"] == job["id"] and p["status"] == "needs_review" for p in out["processed"])
    notes = worker.list_notifications(only_unacked=True)
    assert len(notes) == 1 and notes[0]["category"] == "approval_required"
    assert worker.acknowledge_notification(notes[0]["id"]) is True
    assert worker.list_notifications(only_unacked=True) == []

    # Simulate crashed worker holding expired lease -> recovered back to queued
    stale_job, _ = eng.enqueue_job(
        program_id=prog.id,
        job_type="passive_inventory",
        idempotency_key="stale-001",
    )
    past = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
    with eng.store.connect() as conn:
        conn.execute(
            "UPDATE research_jobs SET status='running', lease_owner='dead', lease_expires_at=?, attempts=1 WHERE id=?",
            (past, stale_job["id"]),
        )
        conn.commit()

    recovered = worker.recover_stale_leases()
    assert recovered == 1
    jobs = {j["id"]: j for j in eng.list_jobs()}
    assert jobs[stale_job["id"]]["status"] == "queued"


def test_worker_detects_expired_authorization(tmp_path: Path) -> None:
    eng = BugBountyEngine(workspace_dir=tmp_path)
    eng.get_overview()
    prog = eng.programs.list_programs()[0]
    eng.programs.set_authorization(
        program_id=prog.id,
        authorized=True,
        expires_at="2020-01-01T00:00:00+00:00",
    )
    worker = BugBountyWorker(engine=eng)
    job, _ = eng.enqueue_job(program_id=prog.id, job_type="policy_monitor", idempotency_key="exp-pol-1")
    out = worker.run_once(max_jobs=5)
    assert any(p["id"] == job["id"] and p["status"] == "blocked" for p in out["processed"])
    notes = worker.list_notifications(only_unacked=True)
    assert any(n["category"] == "authorization_expired" for n in notes)


def test_llm_adapter_reuses_aoi_router_respects_budget_and_caches(tmp_path: Path) -> None:
    eng = BugBountyEngine(workspace_dir=tmp_path)
    eng.get_overview()
    adapter = ControlledLLMAdapter(
        store=eng.store,
        config_resolver=lambda: {"configured": False, "source": "environment", "models": ["aoi-configured-model"]},
    )
    summary = adapter.get_routing_summary()
    assert summary["uses_aoi_router"] is True
    assert summary["hardcoded_deepseek"] is False
    assert summary["model"] == "aoi-configured-model"

    # Unconfigured LLM fails gracefully without raising
    res = adapter.summarize_with_guard(task="policy_summary", untrusted_content="Safe Harbor applies.")
    assert res["ok"] is False and res["reason"] == "aoi_llm_not_configured"

    # Cache hit works even with zero live provider calls
    req_hash, _ = adapter.check_cache("policy_summary", "Safe Harbor applies.")
    adapter._record(
        task="policy_summary",
        req_hash=req_hash,
        model="aoi-configured-model",
        source="environment",
        prompt_tokens=100,
        completion_tokens=50,
        latency_ms=120,
        cached=False,
        ok=True,
        error="",
        response_text="Cached policy summary.",
        day_b=datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        month_b=datetime.now(timezone.utc).strftime("%Y-%m"),
    )
    hit = adapter.summarize_with_guard(task="policy_summary", untrusted_content="Safe Harbor applies.")
    assert hit["ok"] is True and hit["cached"] is True and hit["text"] == "Cached policy summary."
