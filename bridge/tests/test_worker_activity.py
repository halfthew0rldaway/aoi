from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

import ops_engine as ops_module
from intel_engine import IntelEngine
from ops_engine import OpsEngine
from api.session import SESSION_COOKIE, issue_session
from friday_api import create_app
from personal_os_runtime import run_autonomous_personal_os_cycle
from web_intelligence import WebIntelligenceEngine


def test_automation_run_moves_from_running_to_terminal_without_new_row(tmp_path: Path) -> None:
    engine = OpsEngine(tmp_path)

    run = engine.start_automation_run("test_job", "scheduled")
    assert run is not None
    assert run["status"] == "running"
    assert run["source"] == "scheduled"

    engine.finish_automation_run(run["id"], "ok", "Finished 4 records")
    history = engine.get_automations_overview()["recent_runs"]

    assert len(history) == 1
    assert history[0]["id"] == run["id"]
    assert history[0]["status"] == "ok"
    assert history[0]["summary"] == "Finished 4 records"
    assert history[0]["duration_ms"] >= 0


def test_only_one_active_run_per_job_can_be_claimed(tmp_path: Path) -> None:
    engine = OpsEngine(tmp_path)

    first = engine.start_automation_run("same_job", "manual")
    second = engine.start_automation_run("same_job", "scheduled")

    assert first is not None
    assert second is None


def test_startup_recovers_running_automation_as_interrupted(tmp_path: Path) -> None:
    first_process = OpsEngine(tmp_path)
    started = first_process.start_automation_run("restart_job", "scheduled")
    assert started is not None

    restarted_process = OpsEngine(tmp_path)
    history = restarted_process.get_automations_overview()["recent_runs"]

    assert history[0]["id"] == started["id"]
    assert history[0]["status"] == "interrupted"


def test_activity_day_uses_asia_jakarta_for_utc_boundary(
    tmp_path: Path,
    monkeypatch,
) -> None:
    # 18:30 UTC on Dec 1 is 01:30 WIB on Dec 2.
    monkeypatch.setattr(
        ops_module,
        "_now_wib",
        lambda: datetime(2026, 12, 1, 18, 30, tzinfo=timezone.utc),
    )
    engine = OpsEngine(tmp_path)
    engine.record_automation_run("night_job", "ok", "done", 12)

    snapshot = engine.get_worker_activity(intel_engine=None)

    assert snapshot["activity_days"][0]["date"] == "2026-12-02"
    assert snapshot["activity_days"][0]["automations"] == 1


def test_activity_totals_do_not_stop_at_recent_run_history_limit(tmp_path: Path) -> None:
    engine = OpsEngine(tmp_path)
    for index in range(205):
        engine.record_automation_run("busy_job", "ok", f"run {index}", 1)

    snapshot = engine.get_worker_activity(intel_engine=None)

    assert len(snapshot["recent_runs"]) == 50
    assert snapshot["activity_days"][0]["automations"] == 205


def test_research_activity_counts_are_aggregated_beyond_live_session_window(tmp_path: Path) -> None:
    engine = WebIntelligenceEngine(tmp_path, auto_init=True)
    for index in range(45):
        engine._save_session(
            session_id=f"session-{index}",
            topic=f"topic {index}",
            mode="deep_research",
            status="completed",
            stage="completed",
            queries=[],
            sources=[],
            contradictions=[],
        )

    counts = engine.get_research_activity_counts(since_day="2026-12-01")

    assert counts[ops_module._now_wib().date().isoformat()] == 45


def test_worker_snapshot_keeps_unknown_progress_indeterminate(tmp_path: Path) -> None:
    engine = OpsEngine(tmp_path)
    run = engine.start_automation_run("unknown_job", "manual")
    assert run is not None

    snapshot = engine.get_worker_activity(intel_engine=None)
    worker = next(item for item in snapshot["workers"] if item["id"] == "unknown_job")

    assert worker["status"] == "running"
    assert worker["progress"] is None


def test_worker_snapshot_lists_scheduled_jobs_without_claiming_they_are_running(tmp_path: Path) -> None:
    snapshot = OpsEngine(tmp_path).get_worker_activity(intel_engine=None)
    morning_brief = next(item for item in snapshot["workers"] if item["id"] == "morning_brief")

    assert morning_brief["status"] == "scheduled"
    assert morning_brief["progress"] is None
    assert morning_brief["elapsed_ms"] is None


def test_intel_snapshot_uses_live_stage_and_persisted_batch_units(tmp_path: Path) -> None:
    engine = IntelEngine(tmp_path)
    engine.live_progress.update(
        {"state": "crawling", "stage": "Crawling AI News", "processed": 3, "percent": 45}
    )
    conn = engine._connect()
    try:
        conn.execute(
            "INSERT INTO intel_batches (batch_id, started_at, categories_json, status, processed_count) VALUES (?, ?, '[]', 'running', ?)",
            ("active-batch", "2026-12-02T11:40:00+07:00", 3),
        )
        conn.commit()
    finally:
        conn.close()

    snapshot = OpsEngine(tmp_path).get_worker_activity(intel_engine=engine)
    worker = next(item for item in snapshot["workers"] if item["id"] == "intel_feed")

    assert worker["status"] == "running"
    assert worker["stage"] == "crawling"
    assert worker["completed_units"]["processed"] == 3
    assert worker["progress"] is None
    assert worker["batch_id"] == "active-batch"


def test_worker_snapshot_attributes_resource_deferral_to_the_job(tmp_path: Path) -> None:
    class DeferredResources:
        def get_stats(self):
            return {
                "active_workload": None,
                "last_decision": {
                    "allowed": False,
                    "workload": "dream_consolidation",
                    "reason": "memory_tight",
                },
            }

    engine = OpsEngine(tmp_path, resource_coordinator=DeferredResources())
    snapshot = engine.get_worker_activity(intel_engine=None)
    worker = next(item for item in snapshot["workers"] if item["id"] == "dream_consolidation")

    assert worker["status"] == "waiting_resources"
    assert worker["resource_deferral"] == "memory_tight"


def test_scheduled_intel_cycle_is_recorded_and_finishes_once(tmp_path: Path) -> None:
    ops = OpsEngine(tmp_path)
    intel = IntelEngine(tmp_path)
    intel.attach_ops_engine(ops)

    async def fake_cycle(**_kwargs):
        return {"ok": True, "processed": 4}

    intel.run_autonomous_cycle = fake_cycle
    result = asyncio.run(intel.run_scheduled_cycle())
    latest = ops.get_automations_overview()["recent_runs"][0]

    assert result["ok"] is True
    assert latest["job_id"] == "intel_crawl"
    assert latest["source"] == "scheduled"
    assert latest["status"] == "ok"


def test_scheduled_intel_cycle_does_not_start_when_job_is_already_claimed(tmp_path: Path) -> None:
    ops = OpsEngine(tmp_path)
    ops.start_automation_run("intel_crawl", "manual")
    intel = IntelEngine(tmp_path)
    intel.attach_ops_engine(ops)
    called = False

    async def fake_cycle(**_kwargs):
        nonlocal called
        called = True
        return {"ok": True}

    intel.run_autonomous_cycle = fake_cycle
    result = asyncio.run(intel.run_scheduled_cycle())

    assert result["ok"] is False
    assert result["error"] == "Crawl cycle already in progress"
    assert called is False


def test_personal_os_background_cycle_is_recorded_as_scheduled(tmp_path: Path, monkeypatch) -> None:
    ops = OpsEngine(tmp_path)
    calls: list[str] = []

    class PersonalOS:
        def refresh_world_state_from_sources(self, **_kwargs):
            calls.append("refresh")

        def evaluate_proactive_triggers(self, **_kwargs):
            calls.append("proactive")

        async def deliver_proactive_to_telegram(self, *_args, **_kwargs):
            calls.append("deliver")

    class Learning:
        def run_cognitive_cycle(self, **_kwargs):
            calls.append("cognitive")

    class Proactive:
        def queue_calendar_reminders(self, _personal_os):
            calls.append("reminders")
            return {"ok": True, "queued": 0}

    async def inline_to_thread(func, /, *args, **kwargs):
        return func(*args, **kwargs)

    monkeypatch.setattr(asyncio, "to_thread", inline_to_thread)

    ctx = SimpleNamespace(
        ops_engine=ops,
        proactive_engine=Proactive(),
        personal_os=PersonalOS(),
        learning_engine=Learning(),
        store=object(),
        compute_mesh=object(),
        intel_engine=object(),
        second_brain=object(),
        vector_engine=object(),
    )

    result = asyncio.run(
        run_autonomous_personal_os_cycle(
            ops_engine=ctx.ops_engine,
            personal_os=ctx.personal_os,
            proactive_engine=ctx.proactive_engine,
            learning_engine=ctx.learning_engine,
            store=ctx.store,
            compute_mesh=ctx.compute_mesh,
            intel_engine=ctx.intel_engine,
            second_brain=ctx.second_brain,
            vector_engine=ctx.vector_engine,
        )
    )
    latest = ops.get_automations_overview()["recent_runs"][0]

    assert result["ok"] is True
    assert calls == ["refresh", "reminders", "proactive", "deliver", "cognitive", "cognitive"]
    assert latest["job_id"] == "personal_os_cycle"
    assert latest["source"] == "scheduled"
    assert latest["status"] == "ok"


def test_scheduled_engine_operation_records_its_result(tmp_path: Path) -> None:
    ops = OpsEngine(tmp_path)
    intel = IntelEngine(tmp_path)
    intel.attach_ops_engine(ops)

    async def curation():
        return {"ok": True, "summary": "Reviewed 12 candidates"}

    result = asyncio.run(intel.run_tracked_operation("knowledge_curation", curation))
    latest = ops.get_automations_overview()["recent_runs"][0]

    assert result["ok"] is True
    assert latest["job_id"] == "knowledge_curation"
    assert latest["status"] == "ok"
    assert latest["summary"] == "Reviewed 12 candidates"
    assert latest["source"] == "scheduled"


def test_scheduled_engine_operation_records_failures_before_reraising(tmp_path: Path) -> None:
    ops = OpsEngine(tmp_path)
    intel = IntelEngine(tmp_path)
    intel.attach_ops_engine(ops)

    async def broken():
        raise RuntimeError("curation failed")

    with pytest.raises(RuntimeError, match="curation failed"):
        asyncio.run(intel.run_tracked_operation("knowledge_curation", broken))

    latest = ops.get_automations_overview()["recent_runs"][0]
    assert latest["status"] == "error"
    assert latest["summary"] == "curation failed"


def test_resource_deferred_engine_operation_is_persisted(tmp_path: Path) -> None:
    ops = OpsEngine(tmp_path)
    intel = IntelEngine(tmp_path)
    intel.attach_ops_engine(ops)

    recorded = intel.record_deferred_operation("knowledge_curation", "memory_tight")
    latest = ops.get_automations_overview()["recent_runs"][0]

    assert recorded is True
    assert latest["job_id"] == "knowledge_curation"
    assert latest["status"] == "deferred"
    assert "memory_tight" in latest["summary"]
    assert latest["source"] == "scheduled"


def test_worker_activity_route_is_authenticated_and_returns_real_snapshot(tmp_path: Path) -> None:
    app = create_app(
        workspace_dir=tmp_path / "workspace",
        live_mode=False,
        api_token="operator-token",
    )
    async def exercise():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
        ) as client:
            unauthenticated = await client.get("/api/ops/workers")
            authorized = await client.get(
                "/api/ops/workers",
                headers={"Authorization": "Bearer operator-token"},
            )
            return unauthenticated, authorized

    unauthenticated, authorized = asyncio.run(exercise())

    assert unauthenticated.status_code == 401
    assert authorized.status_code == 200
    assert authorized.json()["activity_days"]
    assert any(worker["id"] == "intel_feed" for worker in authorized.json()["workers"])


def test_owner_session_cannot_start_telegram_morning_brief(
    tmp_path: Path,
    monkeypatch,
) -> None:
    monkeypatch.setenv("AOI_SESSION_SIGNING_KEY", "worker-session-signing-key")
    attempted_send = False

    async def fake_send(*_args, **_kwargs):
        nonlocal attempted_send
        attempted_send = True
        return {"delivered": True}

    monkeypatch.setattr(OpsEngine, "send_telegram_message", fake_send)
    app = create_app(
        workspace_dir=tmp_path / "workspace",
        live_mode=False,
        api_token="operator-token",
    )
    owner_session = issue_session("bleu@example.com")
    assert owner_session is not None

    async def exercise():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
            cookies={SESSION_COOKIE: owner_session},
        ) as client:
            return await client.post("/api/ops/automations/morning_brief/run")

    response = asyncio.run(exercise())

    assert response.status_code == 401
    assert attempted_send is False

