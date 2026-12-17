"""
Phase 3 — Durable Persistent Scheduler & Reliable Notification Delivery Queue.

Reuses AOI's canonical SQLite database (`aoi_ops.db` via `PersonalOSEngine._connect()`)
with strictly additive tables — ZERO parallel databases, ZERO in-memory-only timers.

Guarantees:
- Survives Gateway restarts, AOI restarts, PocketDock restarts, and VPS reboots.
- Atomic `BEGIN IMMEDIATE` due-job claiming + crashed-worker lease expiry recovery.
- Exact-once idempotency via unique `idempotency_key`.
- Multi-channel delivery routing with fallback & privacy-safe delivery log.
- Bounded exponential backoff retry -> dead-letter queue (`pos_scheduler_dead_letters`) -> requeue.
- UTC epoch-ms storage with user-timezone quiet-hours awareness and recurrence advancement.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from task_intelligence import DEFAULT_TZ


class PersistentScheduler:
    """Durable SQLite-backed job scheduler for reminders, recurrences, and follow-ups."""

    def __init__(
        self,
        *,
        connect_fn: Callable[[], sqlite3.Connection],
        lock: threading.RLock | None = None,
        tz: Any = DEFAULT_TZ,
        default_channels: tuple[str, ...] = ("telegram", "desktop_notch", "aoi_web"),
        quiet_hours: tuple[int, int] | None = None,  # e.g. (23, 6) -> 23:00..06:00 local
    ) -> None:
        self._connect = connect_fn
        self._lock = lock or threading.RLock()
        self.tz = tz
        self.default_channels = tuple(default_channels)
        self.quiet_hours = quiet_hours
        self._schema_ready = False
        self.ensure_schema()

    def ensure_schema(self) -> None:
        if self._schema_ready:
            return
        with self._lock:
            conn = self._connect()
            try:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS pos_scheduled_jobs (
                        id TEXT PRIMARY KEY,
                        idempotency_key TEXT UNIQUE NOT NULL,
                        job_type TEXT NOT NULL,
                        entity_id TEXT NOT NULL,
                        payload_json TEXT NOT NULL,
                        run_at_ms INTEGER NOT NULL,
                        timezone TEXT NOT NULL DEFAULT 'Asia/Jakarta',
                        rrule TEXT,
                        priority TEXT NOT NULL DEFAULT 'normal',
                        status TEXT NOT NULL DEFAULT 'queued',
                        attempts INTEGER NOT NULL DEFAULT 0,
                        max_attempts INTEGER NOT NULL DEFAULT 4,
                        lease_owner TEXT,
                        lease_expires_at_ms INTEGER,
                        last_error TEXT,
                        delivery_channel TEXT,
                        delivery_status TEXT NOT NULL DEFAULT 'queued',
                        created_at_ms INTEGER NOT NULL,
                        updated_at_ms INTEGER NOT NULL,
                        completed_at_ms INTEGER
                    );
                    CREATE INDEX IF NOT EXISTS idx_pos_jobs_due ON pos_scheduled_jobs(status, run_at_ms);
                    CREATE INDEX IF NOT EXISTS idx_pos_jobs_entity ON pos_scheduled_jobs(entity_id);

                    CREATE TABLE IF NOT EXISTS pos_scheduler_dead_letters (
                        id TEXT PRIMARY KEY,
                        job_id TEXT NOT NULL,
                        job_type TEXT NOT NULL,
                        entity_id TEXT NOT NULL,
                        payload_json TEXT NOT NULL,
                        attempts INTEGER NOT NULL,
                        last_error TEXT NOT NULL,
                        failed_at_ms INTEGER NOT NULL,
                        requeued_at_ms INTEGER
                    );

                    CREATE TABLE IF NOT EXISTS pos_scheduler_delivery_log (
                        id TEXT PRIMARY KEY,
                        job_id TEXT NOT NULL,
                        channel TEXT NOT NULL,
                        status TEXT NOT NULL,
                        error TEXT,
                        timestamp_ms INTEGER NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_pos_deliv_job ON pos_scheduler_delivery_log(job_id);
                    """
                )
                conn.commit()
                self._schema_ready = True
            finally:
                conn.close()

    @staticmethod
    def _row_to_job(row: tuple[Any, ...]) -> dict[str, Any]:
        return {
            "id": row[0],
            "idempotency_key": row[1],
            "job_type": row[2],
            "entity_id": row[3],
            "payload": json.loads(row[4] or "{}"),
            "run_at_ms": row[5],
            "timezone": row[6],
            "rrule": row[7],
            "priority": row[8],
            "status": row[9],
            "attempts": row[10],
            "max_attempts": row[11],
            "lease_owner": row[12],
            "lease_expires_at_ms": row[13],
            "last_error": row[14],
            "delivery_channel": row[15],
            "delivery_status": row[16],
            "created_at_ms": row[17],
            "updated_at_ms": row[18],
            "completed_at_ms": row[19],
        }

    def schedule_job(
        self,
        *,
        job_type: str,
        entity_id: str,
        run_at_ms: int,
        payload: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
        rrule: str | None = None,
        priority: str = "normal",
        max_attempts: int = 4,
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        """Durably enqueue a scheduled job (idempotent on `idempotency_key`)."""
        self.ensure_schema()
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        key = (idempotency_key or f"{job_type}:{entity_id}:{run_at_ms}").strip()
        jid = f"job-{uuid.uuid4().hex[:10]}"
        p_json = json.dumps(payload or {}, ensure_ascii=False, default=str)
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                existing = conn.execute(
                    "SELECT id, idempotency_key, job_type, entity_id, payload_json, run_at_ms, timezone, rrule, priority, status, attempts, max_attempts, lease_owner, lease_expires_at_ms, last_error, delivery_channel, delivery_status, created_at_ms, updated_at_ms, completed_at_ms FROM pos_scheduled_jobs WHERE idempotency_key = ?",
                    (key,),
                ).fetchone()
                if existing:
                    conn.commit()
                    return {"ok": True, "deduplicated": True, "job": self._row_to_job(existing)}

                conn.execute(
                    """
                    INSERT INTO pos_scheduled_jobs
                    (id, idempotency_key, job_type, entity_id, payload_json, run_at_ms, timezone, rrule, priority, status, attempts, max_attempts, lease_owner, lease_expires_at_ms, last_error, delivery_channel, delivery_status, created_at_ms, updated_at_ms, completed_at_ms)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'queued', 0, ?, NULL, NULL, NULL, NULL, 'queued', ?, ?, NULL)
                    """,
                    (jid, key, job_type, str(entity_id), p_json, int(run_at_ms), str(self.tz), rrule, priority, int(max_attempts), ts, ts),
                )
                row = conn.execute(
                    "SELECT id, idempotency_key, job_type, entity_id, payload_json, run_at_ms, timezone, rrule, priority, status, attempts, max_attempts, lease_owner, lease_expires_at_ms, last_error, delivery_channel, delivery_status, created_at_ms, updated_at_ms, completed_at_ms FROM pos_scheduled_jobs WHERE id = ?",
                    (jid,),
                ).fetchone()
                conn.commit()
                return {"ok": True, "deduplicated": False, "job": self._row_to_job(row)}
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT id, idempotency_key, job_type, entity_id, payload_json, run_at_ms, timezone, rrule, priority, status, attempts, max_attempts, lease_owner, lease_expires_at_ms, last_error, delivery_channel, delivery_status, created_at_ms, updated_at_ms, completed_at_ms FROM pos_scheduled_jobs WHERE id = ?",
                    (job_id,),
                ).fetchone()
                return self._row_to_job(row) if row else None
            finally:
                conn.close()

    def claim_due_jobs(
        self,
        *,
        worker_id: str = "worker-1",
        now_ms: int | None = None,
        lease_ms: int = 60_000,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """
        Atomically claim due queued/retrying jobs OR recover expired crashed-worker leases.
        Prevents double-claiming across concurrent workers.
        """
        self.ensure_schema()
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        lease_until = ts + max(5_000, int(lease_ms))
        claimed: list[dict[str, Any]] = []
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                rows = conn.execute(
                    """
                    SELECT id FROM pos_scheduled_jobs
                    WHERE (status IN ('queued', 'retrying') AND run_at_ms <= ?)
                       OR (status = 'claimed' AND lease_expires_at_ms IS NOT NULL AND lease_expires_at_ms <= ?)
                    ORDER BY run_at_ms ASC
                    LIMIT ?
                    """,
                    (ts, ts, int(limit)),
                ).fetchall()
                for (jid,) in rows:
                    conn.execute(
                        """
                        UPDATE pos_scheduled_jobs
                        SET status = 'claimed', lease_owner = ?, lease_expires_at_ms = ?, updated_at_ms = ?
                        WHERE id = ?
                        """,
                        (worker_id, lease_until, ts, jid),
                    )
                    full = conn.execute(
                        "SELECT id, idempotency_key, job_type, entity_id, payload_json, run_at_ms, timezone, rrule, priority, status, attempts, max_attempts, lease_owner, lease_expires_at_ms, last_error, delivery_channel, delivery_status, created_at_ms, updated_at_ms, completed_at_ms FROM pos_scheduled_jobs WHERE id = ?",
                        (jid,),
                    ).fetchone()
                    if full:
                        claimed.append(self._row_to_job(full))
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()
        return claimed

    def _in_quiet_hours(self, ts_ms: int) -> int | None:
        """If ts_ms falls in configured quiet hours, return deferred wake-up UTC epoch ms; else None."""
        if not self.quiet_hours:
            return None
        start_h, end_h = self.quiet_hours
        local_dt = datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc).astimezone(self.tz)
        h = local_dt.hour
        in_quiet = (h >= start_h or h < end_h) if start_h > end_h else (start_h <= h < end_h)
        if not in_quiet:
            return None
        wake_dt = local_dt.replace(hour=end_h, minute=0, second=0, microsecond=0)
        if wake_dt <= local_dt:
            wake_dt += timedelta(days=1)
        return int(wake_dt.astimezone(timezone.utc).timestamp() * 1000)

    def _compute_next_occurrence_ms(self, run_at_ms: int, rrule: str) -> int | None:
        rule = (rrule or "").strip().lower()
        if not rule:
            return None
        local_dt = datetime.fromtimestamp(run_at_ms / 1000, tz=timezone.utc).astimezone(self.tz)
        if "daily" in rule:
            nxt = local_dt + timedelta(days=1)
        elif "weekdays" in rule:
            nxt = local_dt + timedelta(days=1)
            while nxt.weekday() >= 5:
                nxt += timedelta(days=1)
        elif "biweekly" in rule:
            nxt = local_dt + timedelta(days=14)
        else:
            nxt = local_dt + timedelta(days=7)
        return int(nxt.astimezone(timezone.utc).timestamp() * 1000)

    def _is_recurrence_paused(self, entity_id: str) -> bool:
        with self._lock:
            conn = self._connect()
            try:
                # Check pos_recurrence_rules if table exists
                tbl = conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name='pos_recurrence_rules'"
                ).fetchone()
                if not tbl:
                    return False
                row = conn.execute(
                    "SELECT status FROM pos_recurrence_rules WHERE task_id = ? OR id = ? ORDER BY created_at_ms DESC LIMIT 1",
                    (entity_id, entity_id),
                ).fetchone()
                return bool(row and row[0] in ("paused", "cancelled"))
            finally:
                conn.close()

    def _log_delivery(self, job_id: str, channel: str, status: str, error: str | None, ts_ms: int) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "INSERT INTO pos_scheduler_delivery_log (id, job_id, channel, status, error, timestamp_ms) VALUES (?, ?, ?, ?, ?, ?)",
                    (f"dlv-{uuid.uuid4().hex[:10]}", job_id, channel, status, error, ts_ms),
                )
                conn.commit()
            finally:
                conn.close()

    def run_due_jobs(
        self,
        *,
        deliver_fn: Callable[[str, dict[str, Any]], dict[str, Any]],
        worker_id: str = "worker-1",
        now_ms: int | None = None,
        channels: tuple[str, ...] | None = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        """Claim and execute due jobs with channel fallback, quiet-hours deferral, backoff retry, and DLQ."""
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        chan_order = channels or self.default_channels
        claimed = self.claim_due_jobs(worker_id=worker_id, now_ms=ts, limit=limit)
        delivered_ids: list[str] = []
        deferred_ids: list[str] = []
        retrying_ids: list[str] = []
        dead_letter_ids: list[str] = []
        next_recurring_ids: list[str] = []

        for job in claimed:
            jid = job["id"]
            # Respect quiet hours for non-urgent notifications
            if job.get("priority") != "urgent":
                wake_ms = self._in_quiet_hours(ts)
                if wake_ms is not None:
                    with self._lock:
                        conn = self._connect()
                        try:
                            conn.execute(
                                "UPDATE pos_scheduled_jobs SET status = 'queued', run_at_ms = ?, lease_owner = NULL, lease_expires_at_ms = NULL, updated_at_ms = ? WHERE id = ?",
                                (wake_ms, ts, jid),
                            )
                            conn.commit()
                        finally:
                            conn.close()
                    deferred_ids.append(jid)
                    continue

            # Try channels in priority order with fallback
            delivered_ch: str | None = None
            delivery_state = "failed"
            last_err = "no_channel_succeeded"
            for ch in chan_order:
                self._log_delivery(jid, ch, "attempted", None, ts)
                try:
                    res = deliver_fn(ch, job)
                except Exception as exc:
                    res = {"ok": False, "error": str(exc)}
                if res.get("ok"):
                    delivered_ch = ch
                    delivery_state = str(res.get("status") or "delivered")
                    self._log_delivery(jid, ch, delivery_state, None, ts)
                    break
                last_err = str(res.get("error") or f"{ch}_delivery_failed")
                self._log_delivery(jid, ch, "failed", last_err, ts)

            if delivered_ch:
                with self._lock:
                    conn = self._connect()
                    try:
                        conn.execute(
                            """
                            UPDATE pos_scheduled_jobs
                            SET status = 'delivered', delivery_channel = ?, delivery_status = ?, attempts = attempts + 1,
                                lease_owner = NULL, lease_expires_at_ms = NULL, last_error = NULL,
                                completed_at_ms = ?, updated_at_ms = ?
                            WHERE id = ?
                            """,
                            (delivered_ch, delivery_state, ts, ts, jid),
                        )
                        conn.commit()
                    finally:
                        conn.close()
                delivered_ids.append(jid)

                # Advance recurrence if configured and not paused/cancelled
                rrule = job.get("rrule")
                task_ref = str(job.get("payload", {}).get("task_id") or job["entity_id"])
                if rrule and not self._is_recurrence_paused(task_ref):
                    nxt_ms = self._compute_next_occurrence_ms(job["run_at_ms"], rrule)
                    if nxt_ms:
                        nxt_res = self.schedule_job(
                            job_type=job["job_type"],
                            entity_id=job["entity_id"],
                            run_at_ms=nxt_ms,
                            payload=job["payload"],
                            idempotency_key=f"rec:{job['entity_id']}:{nxt_ms}",
                            rrule=rrule,
                            priority=job["priority"],
                            max_attempts=job["max_attempts"],
                            now_ms=ts,
                        )
                        if nxt_res.get("ok") and not nxt_res.get("deduplicated"):
                            next_recurring_ids.append(nxt_res["job"]["id"])
            else:
                new_attempts = int(job["attempts"]) + 1
                if new_attempts >= int(job["max_attempts"]):
                    dlq_id = f"dlq-{uuid.uuid4().hex[:10]}"
                    with self._lock:
                        conn = self._connect()
                        try:
                            conn.execute("BEGIN IMMEDIATE")
                            conn.execute(
                                """
                                UPDATE pos_scheduled_jobs
                                SET status = 'dead_letter', delivery_status = 'failed', attempts = ?,
                                    lease_owner = NULL, lease_expires_at_ms = NULL, last_error = ?, updated_at_ms = ?
                                WHERE id = ?
                                """,
                                (new_attempts, last_err, ts, jid),
                            )
                            conn.execute(
                                """
                                INSERT INTO pos_scheduler_dead_letters
                                (id, job_id, job_type, entity_id, payload_json, attempts, last_error, failed_at_ms, requeued_at_ms)
                                VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL)
                                """,
                                (dlq_id, jid, job["job_type"], job["entity_id"], json.dumps(job["payload"], ensure_ascii=False), new_attempts, last_err, ts),
                            )
                            conn.commit()
                        except Exception:
                            conn.rollback()
                            raise
                        finally:
                            conn.close()
                    dead_letter_ids.append(dlq_id)
                else:
                    # Bounded exponential backoff: 30s, 60s, 120s, max 300s
                    backoff_ms = min(300_000, 30_000 * (2 ** (new_attempts - 1)))
                    with self._lock:
                        conn = self._connect()
                        try:
                            conn.execute(
                                """
                                UPDATE pos_scheduled_jobs
                                SET status = 'retrying', delivery_status = 'failed', attempts = ?,
                                    run_at_ms = ?, lease_owner = NULL, lease_expires_at_ms = NULL,
                                    last_error = ?, updated_at_ms = ?
                                WHERE id = ?
                                """,
                                (new_attempts, ts + backoff_ms, last_err, ts, jid),
                            )
                            conn.commit()
                        finally:
                            conn.close()
                    retrying_ids.append(jid)

        return {
            "ok": True,
            "claimed": len(claimed),
            "delivered": delivered_ids,
            "deferred_quiet_hours": deferred_ids,
            "retrying": retrying_ids,
            "dead_letters": dead_letter_ids,
            "next_recurring": next_recurring_ids,
        }

    def acknowledge_job(self, job_id: str, *, now_ms: int | None = None) -> dict[str, Any]:
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    "UPDATE pos_scheduled_jobs SET status = 'acknowledged', delivery_status = 'acknowledged', updated_at_ms = ? WHERE id = ?",
                    (ts, job_id),
                )
                conn.commit()
                return {"ok": cur.rowcount > 0, "job_id": job_id, "status": "acknowledged"}
            finally:
                conn.close()

    def snooze_job(self, job_id: str, *, minutes: int = 15, now_ms: int | None = None) -> dict[str, Any]:
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        new_run = ts + max(1, int(minutes)) * 60_000
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    """
                    UPDATE pos_scheduled_jobs
                    SET status = 'queued', delivery_status = 'queued', run_at_ms = ?, attempts = 0,
                        lease_owner = NULL, lease_expires_at_ms = NULL, updated_at_ms = ?
                    WHERE id = ?
                    """,
                    (new_run, ts, job_id),
                )
                conn.commit()
                return {"ok": cur.rowcount > 0, "job_id": job_id, "run_at_ms": new_run}
            finally:
                conn.close()

    def cancel_job(self, job_id: str, *, now_ms: int | None = None) -> dict[str, Any]:
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    "UPDATE pos_scheduled_jobs SET status = 'cancelled', lease_owner = NULL, lease_expires_at_ms = NULL, updated_at_ms = ? WHERE id = ?",
                    (ts, job_id),
                )
                conn.commit()
                return {"ok": cur.rowcount > 0, "job_id": job_id, "status": "cancelled"}
            finally:
                conn.close()

    def cancel_jobs_for_entity(self, entity_id: str, *, now_ms: int | None = None) -> int:
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    "UPDATE pos_scheduled_jobs SET status = 'cancelled', lease_owner = NULL, lease_expires_at_ms = NULL, updated_at_ms = ? WHERE entity_id = ? AND status IN ('queued', 'retrying', 'claimed')",
                    (ts, str(entity_id)),
                )
                conn.commit()
                return cur.rowcount
            finally:
                conn.close()

    def requeue_dead_letter(self, dlq_id: str, *, now_ms: int | None = None) -> dict[str, Any]:
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute(
                    "SELECT job_id FROM pos_scheduler_dead_letters WHERE id = ?",
                    (dlq_id,),
                ).fetchone()
                if not row:
                    conn.rollback()
                    return {"ok": False, "error": f"Dead-letter entry '{dlq_id}' not found."}
                jid = row[0]
                conn.execute(
                    "UPDATE pos_scheduled_jobs SET status = 'queued', delivery_status = 'queued', attempts = 0, run_at_ms = ?, last_error = NULL, updated_at_ms = ? WHERE id = ?",
                    (ts, ts, jid),
                )
                conn.execute(
                    "UPDATE pos_scheduler_dead_letters SET requeued_at_ms = ? WHERE id = ?",
                    (ts, dlq_id),
                )
                conn.commit()
                return {"ok": True, "dlq_id": dlq_id, "job_id": jid, "status": "queued"}
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def list_delivery_log(self, job_id: str) -> list[dict[str, Any]]:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT id, job_id, channel, status, error, timestamp_ms FROM pos_scheduler_delivery_log WHERE job_id = ? ORDER BY timestamp_ms ASC",
                    (job_id,),
                ).fetchall()
                return [
                    {"id": r[0], "job_id": r[1], "channel": r[2], "status": r[3], "error": r[4], "timestamp_ms": r[5]}
                    for r in rows
                ]
            finally:
                conn.close()

    def get_health(self, *, now_ms: int | None = None) -> dict[str, Any]:
        self.ensure_schema()
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        with self._lock:
            conn = self._connect()
            try:
                counts = dict(
                    conn.execute("SELECT status, COUNT(*) FROM pos_scheduled_jobs GROUP BY status").fetchall()
                )
                overdue = conn.execute(
                    "SELECT COUNT(*) FROM pos_scheduled_jobs WHERE status IN ('queued', 'retrying') AND run_at_ms <= ?",
                    (ts,),
                ).fetchone()[0]
                dlq_open = conn.execute(
                    "SELECT COUNT(*) FROM pos_scheduler_dead_letters WHERE requeued_at_ms IS NULL"
                ).fetchone()[0]
                return {
                    "ok": True,
                    "counts": counts,
                    "overdue_pending": int(overdue),
                    "open_dead_letters": int(dlq_open),
                }
            finally:
                conn.close()
