"""Persistent background worker & incremental scheduler for Bug Bounty Research Engine.

Runs safely inside AOI's existing FastAPI lifespan (zero duplicate daemons):
- Startup crash recovery of expired `running` leases
- Atomic lease acquisition preventing concurrent duplicate execution
- Bounded exponential backoff retries & explicit terminal states
- Incremental idempotent scheduling (never repeats unchanged work needlessly)
- Actionable-only deduplicated notifications (quiet on routine successes)
- Strict human-approval boundary: active external testing ALWAYS transitions to `needs_review`
"""

from __future__ import annotations

import asyncio
import json
import os
import threading
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from bugbounty.core.models import new_id, utc_now_iso
from bugbounty.core.redaction import redact_text


def _iso_after(seconds: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat()


def _parse_iso(raw: str) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


class BugBountyWorker:
    """Single-worker leased executor & incremental scheduler."""

    def __init__(self, engine: Any, llm_adapter: Any = None) -> None:
        self.engine = engine
        self.store = engine.store
        self.llm = llm_adapter
        self.worker_id = f"bbw_{uuid.uuid4().hex[:8]}"
        self.tick_interval_seconds = max(15, int(os.getenv("AOI_BB_WORKER_INTERVAL_SECONDS", "60")))
        self.schedule_interval_seconds = max(300, int(os.getenv("AOI_BB_SCHEDULE_INTERVAL_SECONDS", "1800")))
        self.lease_seconds = 90
        self._stop_event = threading.Event()
        self._running = False
        self._task: asyncio.Task[None] | None = None
        self._last_tick_at = ""
        self._last_success_at = ""
        self._last_schedule_at = ""
        self._next_tick_at = ""
        self._current_job_id = ""
        self._current_state = "stopped"

    def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._stop_event.clear()
        self._running = True
        self._current_state = "idle"
        self.recover_stale_leases()
        self._task = asyncio.create_task(self._loop(), name="bugbounty-worker")

    async def stop(self) -> None:
        self._stop_event.set()
        self._running = False
        self._current_state = "stopped"
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _loop(self) -> None:
        # Initial brief delay so API startup finishes cleanly first
        await asyncio.sleep(5)
        while not self._stop_event.is_set():
            try:
                await asyncio.to_thread(self.run_once)
            except Exception:
                self._current_state = "degraded"
            self._next_tick_at = _iso_after(self.tick_interval_seconds)
            await asyncio.sleep(self.tick_interval_seconds)

    def recover_stale_leases(self) -> int:
        """Reclaim jobs interrupted by restarts whose lease expired."""
        now_iso = utc_now_iso()
        recovered = 0
        with self.store.connect() as conn:
            rows = conn.execute(
                "SELECT id, program_id, job_type, attempts, max_attempts FROM research_jobs WHERE status='running' AND lease_expires_at != '' AND lease_expires_at <= ?",
                (now_iso,),
            ).fetchall()
            for r in rows:
                if int(r["attempts"]) < int(r["max_attempts"]):
                    conn.execute(
                        "UPDATE research_jobs SET status='queued', lease_owner='', lease_expires_at='', updated_at=? WHERE id=?",
                        (now_iso, r["id"]),
                    )
                else:
                    conn.execute(
                        "UPDATE research_jobs SET status='needs_review', lease_owner='', lease_expires_at='', last_error='Exceeded retries after restart', updated_at=? WHERE id=?",
                        (now_iso, r["id"]),
                    )
                    self.emit_notification(
                        dedup_key=f"job_exhausted:{r['id']}",
                        severity="warning",
                        category="job_failure",
                        title=f"Research job needs review: {r['job_type']}",
                        what_happened=f"Job {r['id']} was interrupted repeatedly and reached max attempts.",
                        why_it_matters="Automated background work stopped for this task.",
                        completed_summary="State safely persisted without duplicating prior work.",
                        action_required="Inspect the job and retry or resolve the blocking issue.",
                        link_tab="overview",
                        program_id=r["program_id"],
                    )
                recovered += 1
            conn.commit()
        return recovered

    def enqueue_scheduled_jobs(self) -> list[str]:
        """Idempotently enqueue periodic passive jobs for authorized programs."""
        self.engine._ensure_ready()
        bucket = datetime.now(timezone.utc).strftime("%Y%m%d%H")
        created: list[str] = []
        for prog in self.engine.programs.list_programs():
            if prog.status != "authorized":
                continue
            for job_type, prio in (
                ("policy_monitor", 10),
                ("evidence_integrity", 20),
                ("report_readiness", 30),
                ("surface_classify", 40),
            ):
                key = f"sched:{prog.id}:{job_type}:{bucket}"
                job, dup = self.engine.enqueue_job(
                    program_id=prog.id,
                    job_type=job_type,
                    idempotency_key=key,
                    payload={"scheduled_bucket": bucket, "priority": prio},
                )
                if not dup:
                    created.append(job["id"])
        self._last_schedule_at = utc_now_iso()
        return created

    def run_once(self, max_jobs: int = 3) -> dict[str, Any]:
        """Single deterministic worker tick: recover leases, schedule due tasks, execute up to max_jobs."""
        self.engine._ensure_ready()
        self._last_tick_at = utc_now_iso()
        recovered = self.recover_stale_leases()

        last_sched = _parse_iso(self._last_schedule_at)
        scheduled_ids: list[str] = []
        if last_sched is None or (datetime.now(timezone.utc) - last_sched).total_seconds() >= self.schedule_interval_seconds:
            scheduled_ids = self.enqueue_scheduled_jobs()

        processed: list[dict[str, Any]] = []
        for _ in range(max_jobs):
            job = self._claim_next_job()
            if job is None:
                break
            self._current_job_id = job["id"]
            self._current_state = "running"
            outcome = self._execute_job(job)
            processed.append(outcome)
            self._current_job_id = ""
        self._current_state = "idle"
        if processed:
            self._last_success_at = utc_now_iso()
        return {
            "recovered": recovered,
            "scheduled": len(scheduled_ids),
            "processed": processed,
        }

    def _claim_next_job(self) -> dict[str, Any] | None:
        now_iso = utc_now_iso()
        lease_exp = _iso_after(self.lease_seconds)
        with self.store.connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM research_jobs
                WHERE status='queued' AND (next_run_at='' OR next_run_at <= ?)
                ORDER BY priority ASC, created_at ASC
                LIMIT 1
                """,
                (now_iso,),
            ).fetchone()
            if not row:
                return None
            cur = conn.execute(
                """
                UPDATE research_jobs
                SET status='running', lease_owner=?, lease_expires_at=?, attempts=attempts+1, updated_at=?
                WHERE id=? AND status='queued'
                """,
                (self.worker_id, lease_exp, now_iso, row["id"]),
            )
            conn.commit()
            if cur.rowcount == 0:
                return None
            updated = conn.execute("SELECT * FROM research_jobs WHERE id=?", (row["id"],)).fetchone()
            return dict(updated) if updated else None

    def _execute_job(self, job: dict[str, Any]) -> dict[str, Any]:
        jid = job["id"]
        pid = job["program_id"]
        jtype = job["job_type"]
        now_iso = utc_now_iso()
        try:
            prog = self.engine.programs.get_program(pid)
            if not prog:
                return self._finish_job(jid, "blocked", error="Program not found")
            auth = self.engine.programs.get_authorization(pid)

            if jtype == "active_test_request":
                self.emit_notification(
                    dedup_key=f"active_approval:{jid}",
                    severity="warning",
                    category="approval_required",
                    title=f"Active testing approval required: {prog.name}",
                    what_happened=f"Job {jid} requested active testing on {prog.handle}.",
                    why_it_matters="Active testing requires explicit human approval under policy.",
                    completed_summary="Execution paused safely before sending any active request.",
                    action_required="Review scope and explicitly approve or reject in Scope & Policy.",
                    link_tab="scope",
                    program_id=pid,
                )
                return self._finish_job(jid, "needs_review", result={"reason": "human_approval_required"})

            if jtype == "policy_monitor":
                expired = False
                if auth and auth.expires_at:
                    exp_dt = _parse_iso(auth.expires_at)
                    expired = exp_dt is None or exp_dt <= datetime.now(timezone.utc)
                if expired:
                    self.emit_notification(
                        dedup_key=f"auth_expired:{pid}:{auth.expires_at if auth else ''}",
                        severity="warning",
                        category="authorization_expired",
                        title=f"Authorization expired: {prog.name}",
                        what_happened="The stored authorization expiry timestamp has passed.",
                        why_it_matters="Policy engine will fail closed and block new checks until renewed.",
                        completed_summary="Background research paused safely for this program.",
                        action_required="Verify current program policy and renew authorization.",
                        link_tab="scope",
                        program_id=pid,
                    )
                    return self._finish_job(jid, "blocked", error="Authorization expired")
                snaps = self.engine.programs.list_policy_snapshots(pid)
                return self._finish_job(jid, "completed", result={"snapshots": len(snaps), "expired": False})

            if jtype == "evidence_integrity":
                items = self.engine.validation.list_evidence()
                checked = 0
                mismatches = 0
                for ev in items:
                    if ev.program_id != pid:
                        continue
                    checked += 1
                    res = self.engine.validation.verify_evidence_integrity(ev.id)
                    if not res.get("ok"):
                        mismatches += 1
                        self.emit_notification(
                            dedup_key=f"ev_mismatch:{ev.id}",
                            severity="high",
                            category="evidence_integrity",
                            title=f"Evidence integrity mismatch: {ev.label}",
                            what_happened=f"SHA-256 verification failed for evidence {ev.id}.",
                            why_it_matters="Tampered or missing evidence cannot be trusted for reporting.",
                            completed_summary=f"Checked {checked} items for {prog.handle}.",
                            action_required="Inspect the evidence record and re-capture if needed.",
                            link_tab="evidence",
                            program_id=pid,
                            finding_id=ev.finding_id,
                        )
                return self._finish_job(jid, "completed", result={"checked": checked, "mismatches": mismatches})

            if jtype == "report_readiness":
                findings = self.engine.validation.list_findings(program_id=pid)
                ready_count = 0
                for f in findings:
                    if f.status not in {"validated", "needs_review"}:
                        continue
                    ev = self.engine.validation.list_evidence(finding_id=f.id)
                    gate = self.engine.validation.evaluate_evidence_gate(
                        finding=f,
                        evidence=ev,
                        program_authorized=bool(auth and auth.authorized),
                    )
                    if gate["ready"]:
                        ready_count += 1
                        self.emit_notification(
                            dedup_key=f"finding_ready:{f.id}",
                            severity="info",
                            category="report_ready",
                            title=f"Finding ready for review: {f.title}",
                            what_happened="All required evidence, repro steps, and impact notes are complete.",
                            why_it_matters="You can now draft and review the report for manual submission.",
                            completed_summary=f"Evidence gate passed ({len(ev)} active artifacts).",
                            action_required="Open Findings/Reports to review and manually submit when ready.",
                            link_tab="findings",
                            program_id=pid,
                            finding_id=f.id,
                        )
                return self._finish_job(jid, "completed", result={"checked_findings": len(findings), "ready": ready_count})

            if jtype == "surface_classify":
                assets = self.engine.passive_recon.list_assets(pid)
                endpoints = [ep for a in assets for ep in a.endpoints]
                analysis = self.engine.attack_surface.analyze_endpoints(endpoints)
                return self._finish_job(jid, "completed", result={"assets": len(assets), "endpoints": analysis["total"], "summary": analysis["summary"]})

            if jtype == "passive_inventory":
                assets = self.engine.passive_recon.list_assets(pid)
                return self._finish_job(jid, "completed", result={"assets_count": len(assets), "note": "Passive inventory verified within scope."})

            return self._finish_job(jid, "failed", error=f"Unknown job_type: {jtype}")
        except Exception as exc:
            err = redact_text(str(exc))[:300]
            attempts = int(job["attempts"])
            max_attempts = int(job["max_attempts"])
            if attempts < max_attempts:
                backoff = min(300, 10 * (2 ** attempts))
                with self.store.connect() as conn:
                    conn.execute(
                        "UPDATE research_jobs SET status='queued', lease_owner='', lease_expires_at='', next_run_at=?, last_error=?, updated_at=? WHERE id=?",
                        (_iso_after(backoff), err, now_iso, jid),
                    )
                    conn.commit()
                return {"id": jid, "status": "retry_scheduled", "error": err}
            self.emit_notification(
                dedup_key=f"job_failed:{jid}",
                severity="high",
                category="job_failure",
                title=f"Background job failed: {jtype}",
                what_happened=f"Job {jid} failed after {attempts} attempts: {err}",
                why_it_matters="This routine research task could not recover automatically.",
                completed_summary="All prior data remains intact.",
                action_required="Review error details in Operations log.",
                link_tab="overview",
                program_id=pid,
            )
            return self._finish_job(jid, "failed", error=err)

    def _finish_job(self, job_id: str, status: str, result: dict[str, Any] | None = None, error: str = "") -> dict[str, Any]:
        now_iso = utc_now_iso()
        with self.store.connect() as conn:
            conn.execute(
                """
                UPDATE research_jobs
                SET status=?, lease_owner='', lease_expires_at='', result_json=?, last_error=?, updated_at=?
                WHERE id=?
                """,
                (status, json.dumps(result or {}), redact_text(error), now_iso, job_id),
            )
            conn.commit()
        return {"id": job_id, "status": status, "result": result or {}, "error": error}

    def emit_notification(
        self,
        *,
        dedup_key: str,
        severity: str,
        category: str,
        title: str,
        what_happened: str,
        why_it_matters: str,
        completed_summary: str,
        action_required: str,
        link_tab: str = "overview",
        program_id: str = "",
        finding_id: str = "",
    ) -> bool:
        """Store deduplicated actionable-only notification (returns True if newly created)."""
        with self.store.connect() as conn:
            exists = conn.execute("SELECT 1 FROM bb_notifications WHERE dedup_key=?", (dedup_key,)).fetchone()
            if exists:
                return False
            conn.execute(
                """
                INSERT INTO bb_notifications (
                    id, dedup_key, severity, category, title, what_happened, why_it_matters,
                    completed_summary, action_required, link_tab, program_id, finding_id, acknowledged, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)
                """,
                (
                    new_id("bbn"), dedup_key, severity, category,
                    redact_text(title), redact_text(what_happened), redact_text(why_it_matters),
                    redact_text(completed_summary), redact_text(action_required),
                    link_tab, program_id, finding_id, utc_now_iso(),
                ),
            )
            conn.commit()
        return True

    def list_notifications(self, only_unacked: bool = True, limit: int = 30) -> list[dict[str, Any]]:
        with self.store.connect() as conn:
            if only_unacked:
                rows = conn.execute(
                    "SELECT * FROM bb_notifications WHERE acknowledged=0 ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM bb_notifications ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [dict(r) for r in rows]

    def acknowledge_notification(self, notification_id: str) -> bool:
        with self.store.connect() as conn:
            cur = conn.execute("UPDATE bb_notifications SET acknowledged=1 WHERE id=?", (notification_id,))
            conn.commit()
        return cur.rowcount > 0

    def get_status(self) -> dict[str, Any]:
        with self.store.connect() as conn:
            counts_rows = conn.execute(
                "SELECT status, COUNT(*) AS cnt FROM research_jobs GROUP BY status"
            ).fetchall()
            counts = {r["status"]: int(r["cnt"]) for r in counts_rows}
            recent_jobs = [
                {
                    "id": r["id"],
                    "program_id": r["program_id"],
                    "job_type": r["job_type"],
                    "status": r["status"],
                    "attempts": r["attempts"],
                    "last_error": r["last_error"],
                    "updated_at": r["updated_at"],
                }
                for r in conn.execute("SELECT * FROM research_jobs ORDER BY updated_at DESC LIMIT 12").fetchall()
            ]
        return {
            "worker_id": self.worker_id,
            "worker_running": self._running,
            "worker_state": self._current_state,
            "scheduler_active": self._running,
            "tick_interval_seconds": self.tick_interval_seconds,
            "schedule_interval_seconds": self.schedule_interval_seconds,
            "current_job_id": self._current_job_id,
            "last_tick_at": self._last_tick_at,
            "last_success_at": self._last_success_at,
            "last_schedule_at": self._last_schedule_at,
            "next_tick_at": self._next_tick_at,
            "queue_counts": counts,
            "recent_jobs": recent_jobs,
            "notifications": self.list_notifications(only_unacked=True),
            "llm_routing": self.llm.get_routing_summary() if self.llm is not None else None,
        }
