"""
Phase 6 & 7 — Typed Action Plan Orchestrator & Durable Conditional Proactive Automation.

Reuses `UnifiedPersonalOS`, `PocketDockRepository`, `PersistentScheduler`, and canonical `aoi_ops.db`
with ZERO parallel databases or duplicate schedulers.

Guarantees:
- Dependency-aware multi-step execution with prerequisite failure halting & honest partial reporting.
- Result verification on every step (never claims success unless canonical store confirms `ok: True`).
- Confirmation checkpoints preserve completed earlier steps and pause cleanly for approval.
- Durable conditional triggers (`pos_conditional_rules`) with expiration, loop prevention (`max_fires`),
  and task-completion checks (if task is already DONE, rule marks `satisfied` with zero spam!).
"""

from __future__ import annotations

import json
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from task_intelligence import DEFAULT_TZ


class ActionPlanOrchestrator:
    """Executes typed, dependency-aware multi-step action plans against UnifiedPersonalOS."""

    def __init__(self, upos: Any) -> None:
        self.upos = upos

    async def execute_plan(
        self,
        steps: list[dict[str, Any]],
        *,
        surface: str = "aoi_web",
        thread_id: str | None = None,
        plan_idempotency_key: str | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> dict[str, Any]:
        """
        Execute an ordered list of typed steps:
          {"step_id": "s1", "entity": "task", "action": "create", "data": {...}, "depends_on": []}
        """
        if not steps:
            return {"ok": False, "error": "Action plan must contain at least one step."}

        if plan_idempotency_key:
            cached = self.upos._idempotency_get(plan_idempotency_key)
            if cached is not None:
                return {**cached, "deduplicated": True}

        step_results: dict[str, dict[str, Any]] = {}
        ordered_report: list[dict[str, Any]] = []
        completed_count = 0
        failed_count = 0
        skipped_count = 0
        paused_confirmation: dict[str, Any] | None = None

        for idx, step in enumerate(steps):
            sid = str(step.get("step_id") or f"step-{idx + 1}")
            deps = [str(d) for d in (step.get("depends_on") or [])]

            if cancel_check and cancel_check():
                entry = {"step_id": sid, "status": "cancelled", "verified": False}
                step_results[sid] = entry
                ordered_report.append(entry)
                skipped_count += 1
                continue

            # Check prerequisites
            failed_dep = next((d for d in deps if step_results.get(d, {}).get("status") != "done"), None)
            if failed_dep is not None:
                entry = {
                    "step_id": sid,
                    "status": "skipped",
                    "verified": False,
                    "reason": f"prerequisite_{failed_dep}_not_completed",
                }
                step_results[sid] = entry
                ordered_report.append(entry)
                skipped_count += 1
                continue

            ent = str(step.get("entity") or "").strip().lower()
            act = str(step.get("action") or "").strip().lower()
            data = dict(step.get("data") or {})
            entity_id = step.get("entity_id")

            # Allow referencing a previous step's created task/event ID via "$ref:<step_id>"
            if isinstance(entity_id, str) and entity_id.startswith("$ref:"):
                ref_sid = entity_id.split(":", 1)[1]
                entity_id = step_results.get(ref_sid, {}).get("created_id")
            for k, v in list(data.items()):
                if isinstance(v, str) and v.startswith("$ref:"):
                    ref_sid = v.split(":", 1)[1]
                    data[k] = step_results.get(ref_sid, {}).get("created_id")

            try:
                if ent == "reminder" and act == "create":
                    res = self.upos.create_reminder(
                        task_id=data.get("task_id"),
                        event_id=data.get("event_id"),
                        scheduled_at_ms=data.get("scheduled_at_ms"),
                        offset_minutes=int(data.get("offset_minutes") or 0),
                        surface=surface,
                    )
                elif ent == "calendar" and act == "free_slots":
                    res = self.upos.find_free_slots(
                        target_date=str(data.get("target_date") or ""),
                        duration_min=int(data.get("duration_min") or 60),
                    )
                else:
                    res = await self.upos.execute_crud(
                        entity=ent,
                        action=act,
                        entity_id=entity_id,
                        data=data,
                        confirmation_token=step.get("confirmation_token"),
                        surface=surface,
                        thread_id=thread_id,
                    )
            except Exception as exc:
                res = {"ok": False, "error": str(exc)}

            if res.get("requires_confirmation"):
                entry = {
                    "step_id": sid,
                    "status": "awaiting_confirmation",
                    "verified": False,
                    "confirmation_token": res.get("confirmation_token"),
                    "summary": res.get("summary"),
                }
                step_results[sid] = entry
                ordered_report.append(entry)
                paused_confirmation = entry
                break

            if res.get("ok"):
                created_id = (
                    (res.get("task") or {}).get("id")
                    or (res.get("event") or {}).get("id")
                    or (res.get("reminder") or {}).get("id")
                    or (res.get("note") or {}).get("id")
                )
                entry = {
                    "step_id": sid,
                    "status": "done",
                    "verified": True,
                    "created_id": created_id,
                    "result": res,
                }
                step_results[sid] = entry
                ordered_report.append(entry)
                completed_count += 1
            else:
                entry = {
                    "step_id": sid,
                    "status": "failed",
                    "verified": False,
                    "error": res.get("error") or "step_failed",
                }
                step_results[sid] = entry
                ordered_report.append(entry)
                failed_count += 1

        all_ok = failed_count == 0 and skipped_count == 0 and paused_confirmation is None
        out: dict[str, Any] = {
            "ok": all_ok or paused_confirmation is not None,
            "status": (
                "awaiting_confirmation"
                if paused_confirmation
                else ("completed" if all_ok else ("partial" if completed_count > 0 else "failed"))
            ),
            "completed_count": completed_count,
            "failed_count": failed_count,
            "skipped_count": skipped_count,
            "steps": ordered_report,
        }
        if paused_confirmation:
            out["requires_confirmation"] = True
            out["confirmation_token"] = paused_confirmation["confirmation_token"]
        if plan_idempotency_key and all_ok:
            self.upos._idempotency_record(plan_idempotency_key, "action_plan", out)
        return out


class ConditionalAutomationEngine:
    """
    Phase 7 — Durable conditional triggers ('if task incomplete by Friday, remind or reschedule')
    and bounded proactive deadline nudges backed by canonical `aoi_ops.db`.
    """

    def __init__(self, upos: Any) -> None:
        self.upos = upos
        self._lock = getattr(upos, "_local_lock", None) or threading.RLock()
        self._schema_ready = False
        self.ensure_schema()

    def ensure_schema(self) -> None:
        if self._schema_ready or not hasattr(self.upos, "_connect"):
            return
        with self._lock:
            conn = self.upos._connect()
            try:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS pos_conditional_rules (
                        id TEXT PRIMARY KEY,
                        task_id TEXT NOT NULL DEFAULT '',
                        trigger_type TEXT NOT NULL DEFAULT 'deadline_incomplete',
                        evaluate_at_ms INTEGER NOT NULL,
                        action_type TEXT NOT NULL DEFAULT 'remind',
                        action_payload_json TEXT NOT NULL DEFAULT '{}',
                        status TEXT NOT NULL DEFAULT 'active',
                        fired_count INTEGER NOT NULL DEFAULT 0,
                        max_fires INTEGER NOT NULL DEFAULT 1,
                        expires_at_ms INTEGER NOT NULL,
                        created_at_ms INTEGER NOT NULL,
                        updated_at_ms INTEGER NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_pos_cond_eval ON pos_conditional_rules(status, evaluate_at_ms);
                    """
                )
                conn.commit()
                self._schema_ready = True
            finally:
                conn.close()

    def create_condition(
        self,
        *,
        task_id: str,
        evaluate_at_ms: int,
        action_type: str = "remind",
        action_payload: dict[str, Any] | None = None,
        max_fires: int = 1,
        ttl_days: int = 7,
        surface: str = "aoi_web",
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        """Persist a bounded, expiring conditional rule and schedule its evaluation job."""
        self.ensure_schema()
        if action_type not in ("remind", "reschedule"):
            return {"ok": False, "error": f"Unsupported conditional action_type: {action_type}"}
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        cid = f"cond-{uuid.uuid4().hex[:10]}"
        exp_ms = int(evaluate_at_ms) + max(1, int(ttl_days)) * 86_400_000
        bounded_max = max(1, min(5, int(max_fires)))
        p_json = json.dumps(action_payload or {}, ensure_ascii=False, default=str)

        with self._lock:
            conn = self.upos._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO pos_conditional_rules
                    (id, task_id, trigger_type, evaluate_at_ms, action_type, action_payload_json, status, fired_count, max_fires, expires_at_ms, created_at_ms, updated_at_ms)
                    VALUES (?, ?, 'deadline_incomplete', ?, ?, ?, 'active', 0, ?, ?, ?, ?)
                    """,
                    (cid, str(task_id), int(evaluate_at_ms), action_type, p_json, bounded_max, exp_ms, ts, ts),
                )
                conn.commit()
            finally:
                conn.close()

        if self.upos.scheduler is not None:
            self.upos.scheduler.schedule_job(
                job_type="conditional",
                entity_id=cid,
                run_at_ms=int(evaluate_at_ms),
                payload={"condition_id": cid, "task_id": str(task_id), "action_type": action_type},
                idempotency_key=f"cond:{cid}",
                now_ms=ts,
            )

        self.upos._record_audit(
            entity="condition",
            action="create",
            entity_id=cid,
            surface=surface,
            summary=f"Created conditional rule {cid} ({action_type}) for task {task_id}",
        )
        return {
            "ok": True,
            "condition": {
                "id": cid,
                "task_id": str(task_id),
                "trigger_type": "deadline_incomplete",
                "evaluate_at_ms": int(evaluate_at_ms),
                "action_type": action_type,
                "action_payload": action_payload or {},
                "status": "active",
                "fired_count": 0,
                "max_fires": bounded_max,
                "expires_at_ms": exp_ms,
            },
        }

    def get_condition(self, condition_id: str) -> dict[str, Any] | None:
        self.ensure_schema()
        with self._lock:
            conn = self.upos._connect()
            try:
                r = conn.execute(
                    "SELECT id, task_id, trigger_type, evaluate_at_ms, action_type, action_payload_json, status, fired_count, max_fires, expires_at_ms FROM pos_conditional_rules WHERE id = ?",
                    (condition_id,),
                ).fetchone()
                if not r:
                    return None
                return {
                    "id": r[0],
                    "task_id": r[1],
                    "trigger_type": r[2],
                    "evaluate_at_ms": r[3],
                    "action_type": r[4],
                    "action_payload": json.loads(r[5] or "{}"),
                    "status": r[6],
                    "fired_count": r[7],
                    "max_fires": r[8],
                    "expires_at_ms": r[9],
                }
            finally:
                conn.close()

    async def evaluate_due_conditions(self, *, now_ms: int | None = None) -> dict[str, Any]:
        """Evaluate all due active conditional rules with expiration & loop prevention."""
        self.ensure_schema()
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        with self._lock:
            conn = self.upos._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT id, task_id, evaluate_at_ms, action_type, action_payload_json, fired_count, max_fires, expires_at_ms
                    FROM pos_conditional_rules
                    WHERE status = 'active' AND evaluate_at_ms <= ?
                    ORDER BY evaluate_at_ms ASC
                    """,
                    (ts,),
                ).fetchall()
            finally:
                conn.close()

        listed = await self.upos.repo.list_tasks()
        tasks_by_id = {str(t.get("id") or ""): t for t in listed.get("tasks", [])}
        triggered: list[str] = []
        satisfied: list[str] = []
        expired: list[str] = []

        for cid, task_id, _eval_ms, action_type, p_json, fired_count, max_fires, exp_ms in rows:
            if ts > int(exp_ms):
                self._set_status(cid, "expired", fired_count, ts)
                expired.append(cid)
                continue
            if int(fired_count) >= int(max_fires):
                self._set_status(cid, "triggered", fired_count, ts)
                continue

            task = tasks_by_id.get(str(task_id))
            if not task or str(task.get("statusName") or "").upper() in ("DONE", "CANCELLED"):
                # Task already completed/cancelled -> mark satisfied, ZERO spam!
                self._set_status(cid, "satisfied", fired_count, ts)
                satisfied.append(cid)
                continue

            payload = json.loads(p_json or "{}")
            if action_type == "reschedule" and payload.get("target_due_at"):
                await self.upos.execute_crud(
                    entity="task",
                    action="update",
                    entity_id=str(task_id),
                    data={"due_at": payload["target_due_at"]},
                    surface="conditional_automation",
                )
            elif action_type == "remind":
                rem_svc = getattr(self.upos, "reminders", None)
                if rem_svc is not None and hasattr(rem_svc, "create_reminder"):
                    rem_svc.create_reminder(
                        title=str(task.get("title") or f"Follow-up task {task_id}"),
                        description=f"Triggered by conditional rule {cid}",
                        scheduled_at_ms=ts,
                        task_id=str(task_id),
                        reminder_type="conditional",
                        category="conditional",
                        priority="high",
                        source_interface="conditional_automation",
                        idempotency_key=f"cond-fire:{cid}:{int(fired_count) + 1}",
                        now_ms=ts,
                    )
                elif self.upos.scheduler is not None:
                    self.upos.scheduler.schedule_job(
                        job_type="followup",
                        entity_id=str(task_id),
                        run_at_ms=ts,
                        payload={"task_id": str(task_id), "title": task.get("title"), "condition_id": cid},
                        idempotency_key=f"cond-fire:{cid}:{int(fired_count) + 1}",
                        now_ms=ts,
                    )

            new_fired = int(fired_count) + 1
            next_status = "triggered" if new_fired >= int(max_fires) else "active"
            self._set_status(cid, next_status, new_fired, ts)
            triggered.append(cid)

        return {"ok": True, "triggered": triggered, "satisfied": satisfied, "expired": expired}

    def _set_status(self, cid: str, status: str, fired_count: int, ts_ms: int) -> None:
        with self._lock:
            conn = self.upos._connect()
            try:
                conn.execute(
                    "UPDATE pos_conditional_rules SET status = ?, fired_count = ?, updated_at_ms = ? WHERE id = ?",
                    (status, int(fired_count), ts_ms, cid),
                )
                conn.commit()
            finally:
                conn.close()
        if status in ("satisfied", "expired", "triggered") and self.upos.scheduler is not None:
            self.upos.scheduler.cancel_jobs_for_entity(cid, now_ms=ts_ms)

    async def detect_proactive_nudges(self, *, now_ms: int | None = None, limit: int = 5) -> dict[str, Any]:
        """Bounded proactive deadline/overdue detector (max `limit` items, never spams)."""
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        horizon_ms = ts + 24 * 3_600_000
        listed = await self.upos.repo.list_tasks()
        nudges: list[dict[str, Any]] = []
        for t in listed.get("tasks", []):
            status = str(t.get("statusName") or "").upper()
            if status in ("DONE", "CANCELLED") or not t.get("dueAt"):
                continue
            due = int(t["dueAt"])
            if due < ts:
                nudges.append({"kind": "overdue", "priority": 1, "task_id": t["id"], "title": t["title"], "due_at_ms": due})
            elif due <= horizon_ms:
                nudges.append({"kind": "upcoming_24h", "priority": 2, "task_id": t["id"], "title": t["title"], "due_at_ms": due})
        nudges.sort(key=lambda x: (x["priority"], x["due_at_ms"]))
        return {"ok": True, "nudges": nudges[: max(1, int(limit))], "total_candidates": len(nudges)}
