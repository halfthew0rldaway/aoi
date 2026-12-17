"""
Phase 6 & 7 — Typed Action Plan Orchestration, Dependency Halting, Confirmation Checkpoints
& Durable Conditional Proactive Automation Tests.
"""

from __future__ import annotations

import asyncio
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

BRIDGE_DIR = Path(__file__).resolve().parents[1]
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))

from brain_notes import SecondBrainStore  # noqa: E402
from nlp_engine import DEFAULT_TZ  # noqa: E402
from personal_os import PersonalOSEngine  # noqa: E402
from unified_pos import UnifiedPersonalOS  # noqa: E402

REF_NOW = datetime(2026, 12, 17, 10, 0, 0, tzinfo=DEFAULT_TZ)


class _FakePocketDockRepo:
    def __init__(self) -> None:
        self.tasks: list[dict[str, Any]] = []

    async def list_tasks(self) -> dict[str, Any]:
        return {"reachable": True, "source": "pocketdock", "tasks": list(self.tasks)}

    async def push_tasks(self, incoming: list[dict[str, Any]]) -> dict[str, Any]:
        by_id = {str(t["id"]): t for t in self.tasks}
        for item in incoming:
            by_id[str(item["id"])] = item
        self.tasks = list(by_id.values())
        return {"reachable": True, "source": "pocketdock", "applied": len(incoming), "tasks": list(self.tasks)}


def _build_upos(tmp_path: Path) -> tuple[UnifiedPersonalOS, _FakePocketDockRepo]:
    pos = PersonalOSEngine(tmp_path)
    brain = SecondBrainStore(tmp_path)
    repo = _FakePocketDockRepo()
    upos = UnifiedPersonalOS(pocketdock_repository=repo, personal_os=pos, second_brain=brain, tz=DEFAULT_TZ)
    return upos, repo


def _ms(y: int, m: int, d: int, hh: int, mm: int = 0) -> int:
    return int(datetime(y, m, d, hh, mm, 0, tzinfo=DEFAULT_TZ).astimezone(timezone.utc).timestamp() * 1000)


def test_action_plan_dependency_dag_idempotency_and_partial_halt(tmp_path: Path) -> None:
    async def run() -> None:
        upos, repo = _build_upos(tmp_path)

        # 1. Valid dependent plan: create task -> attach reminder using "$ref:s1"
        plan = [
            {"step_id": "s1", "entity": "task", "action": "create", "data": {"title": "Bawa laptop ke kampus"}},
            {
                "step_id": "s2",
                "entity": "reminder",
                "action": "create",
                "depends_on": ["s1"],
                "data": {"task_id": "$ref:s1", "scheduled_at_ms": _ms(2026, 12, 18, 8, 30)},
            },
        ]
        res = await upos.orchestrator.execute_plan(plan, plan_idempotency_key="plan-laptop-1")
        assert res["ok"] and res["status"] == "completed"
        assert res["completed_count"] == 2
        assert all(s["verified"] for s in res["steps"])
        assert len(repo.tasks) == 1

        # Idempotent replay returns deduplicated result with zero duplicate tasks
        replay = await upos.orchestrator.execute_plan(plan, plan_idempotency_key="plan-laptop-1")
        assert replay["deduplicated"] is True
        assert len(repo.tasks) == 1

        # 2. Prerequisite failure halts downstream dependent step honestly
        fail_plan = [
            {"step_id": "a1", "entity": "task", "action": "create", "data": {"title": "Step 1 OK"}},
            {"step_id": "a2", "entity": "task", "action": "update", "entity_id": "missing-id", "data": {"title": "Fail"}},
            {"step_id": "a3", "entity": "reminder", "action": "create", "depends_on": ["a2"], "data": {"task_id": "$ref:a1"}},
        ]
        f_res = await upos.orchestrator.execute_plan(fail_plan)
        assert f_res["status"] == "partial"
        assert [s["status"] for s in f_res["steps"]] == ["done", "failed", "skipped"]

        # 3. Confirmation checkpoint pauses cleanly while preserving earlier step
        confirm_plan = [
            {"step_id": "c1", "entity": "task", "action": "create", "data": {"title": "Beli bensin"}},
            {
                "step_id": "c2",
                "entity": "transaction",
                "action": "record",
                "depends_on": ["c1"],
                "data": {"items": [{"title": "bensin", "amount": 50000, "currency": "IDR", "direction": "expense"}]},
            },
        ]
        c_res = await upos.orchestrator.execute_plan(confirm_plan)
        assert c_res["status"] == "awaiting_confirmation"
        assert c_res["requires_confirmation"] is True
        assert c_res["completed_count"] == 1
        assert c_res["confirmation_token"]

    asyncio.run(run())


def test_conditional_automation_reschedule_satisfied_expired_and_loop_guard(tmp_path: Path) -> None:
    async def run() -> None:
        upos, _ = _build_upos(tmp_path)

        # 1. Task incomplete on Friday -> NL conditional rule reschedules to Saturday morning (bounded max_fires=1)
        t_skripsi = (await upos.execute_crud(entity="task", action="create", data={"title": "Revisi skripsi"}, thread_id="thr-cond"))["task"]["id"]
        nl_cond = await upos.execute_natural_language(
            "Kalau Jumat belum selesai, geser task skripsi itu ke Sabtu pagi.",
            thread_id="thr-cond",
            now=REF_NOW,
        )
        assert nl_cond["ok"] and nl_cond["intent"] == "CREATE_CONDITION"
        cid1 = nl_cond["condition"]["id"]
        eval_time = nl_cond["condition"]["evaluate_at_ms"]

        ev1 = await upos.conditions.evaluate_due_conditions(now_ms=eval_time + 1000)
        assert cid1 in ev1["triggered"]
        assert upos.conditions.get_condition(cid1)["status"] == "triggered"
        assert upos.conditions.get_condition(cid1)["fired_count"] == 1

        # Re-evaluating MUST NOT fire a second time (hard loop prevention!)
        ev1_again = await upos.conditions.evaluate_due_conditions(now_ms=eval_time + 5000)
        assert ev1_again["triggered"] == []

        # 2. Task ALREADY completed -> conditional rule marks `satisfied`, ZERO spam reminder!
        t_done = (await upos.execute_crud(entity="task", action="create", data={"title": "Bayar internet"}))["task"]["id"]
        cid2 = upos.conditions.create_condition(task_id=t_done, evaluate_at_ms=eval_time, action_type="remind")["condition"]["id"]
        await upos.execute_crud(entity="task", action="complete", entity_id=t_done)
        ev2 = await upos.conditions.evaluate_due_conditions(now_ms=eval_time + 1000)
        assert cid2 in ev2["satisfied"]
        assert upos.conditions.get_condition(cid2)["status"] == "satisfied"

        # 3. Expired rule -> marks `expired`, never fires stale action!
        t_old = (await upos.execute_crud(entity="task", action="create", data={"title": "Old task"}))["task"]["id"]
        cid3 = upos.conditions.create_condition(task_id=t_old, evaluate_at_ms=eval_time, ttl_days=1)["condition"]["id"]
        ev3 = await upos.conditions.evaluate_due_conditions(now_ms=eval_time + 3 * 86_400_000)
        assert cid3 in ev3["expired"]

    asyncio.run(run())


def test_proactive_deadline_nudges_bounded_and_prioritized(tmp_path: Path) -> None:
    async def run() -> None:
        upos, _ = _build_upos(tmp_path)
        t_now = _ms(2026, 12, 17, 10, 0)
        await upos.execute_crud(entity="task", action="create", data={"title": "Overdue task", "due_at": "2026-12-16T10:00:00+07:00"})
        await upos.execute_crud(entity="task", action="create", data={"title": "Upcoming 6h", "due_at": "2026-12-17T16:00:00+07:00"})
        await upos.execute_crud(entity="task", action="create", data={"title": "Next week", "due_at": "2026-12-25T10:00:00+07:00"})

        nudges = await upos.conditions.detect_proactive_nudges(now_ms=t_now, limit=5)
        assert nudges["ok"] is True
        assert len(nudges["nudges"]) == 2
        assert nudges["nudges"][0]["kind"] == "overdue"
        assert nudges["nudges"][1]["kind"] == "upcoming_24h"

    asyncio.run(run())
