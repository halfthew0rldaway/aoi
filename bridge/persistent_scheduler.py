"""
Phase 3 & Phase A — Durable Persistent Scheduler & Reliable Notification Delivery Queue.

Reuses AOI's canonical SQLite database (`ops_state.db` via `PersonalOSEngine._connect()`)
with strictly additive tables and columns — ZERO parallel databases, ZERO in-memory-only timers.

Guarantees:
- Survives Gateway restarts, AOI restarts, PocketDock restarts, and VPS reboots.
- Atomic `BEGIN IMMEDIATE` due-job claiming + per-claim `lease_token` fencing + lease renewal.
- Exact-once idempotency via unique `idempotency_key`.
- RFC-5545 (`dateutil.rrule`) + legacy shorthand recurrence with IANA timezone & DST correctness
  and `skipped_dates` exclusion support.
- Misfire coalescing (`coalesce`, `fire_once`, `skip_if_stale`) preventing downtime catch-up storms.
- Multi-channel delivery routing with fallback & privacy-safe delivery log.
- Bounded exponential backoff retry -> dead-letter queue (`pos_scheduler_dead_letters`) -> requeue.
- Dynamic or static quiet-hours awareness with urgent/critical/wake-up bypass support.
"""

from __future__ import annotations

import json
import os
import re
import socket
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Callable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dateutil.rrule import rrulestr

from task_intelligence import DEFAULT_TZ

_LEGACY_WEEKDAYS = {
    "mon": "MO",
    "monday": "MO",
    "senin": "MO",
    "tue": "TU",
    "tuesday": "TU",
    "selasa": "TU",
    "wed": "WE",
    "wednesday": "WE",
    "rabu": "WE",
    "thu": "TH",
    "thursday": "TH",
    "kamis": "TH",
    "fri": "FR",
    "friday": "FR",
    "jumat": "FR",
    "sat": "SA",
    "saturday": "SA",
    "sabtu": "SA",
    "sun": "SU",
    "sunday": "SU",
    "minggu": "SU",
}

_JOB_COLUMNS = (
    "id, idempotency_key, job_type, entity_id, payload_json, run_at_ms, timezone, rrule, "
    "priority, status, attempts, max_attempts, lease_owner, lease_expires_at_ms, last_error, "
    "delivery_channel, delivery_status, created_at_ms, updated_at_ms, completed_at_ms, "
    "reminder_id, escalation_step_idx, misfire_policy, lease_token"
)


def default_worker_id() -> str:
    """Process-unique worker identifier so multiple processes never collide on lease fencing."""
    host = re.sub(r"[^A-Za-z0-9._-]", "", socket.gethostname() or "aoi")[:24] or "aoi"
    return f"{host}:{os.getpid()}:{uuid.uuid4().hex[:6]}"


def _resolve_tz(tz: Any) -> ZoneInfo:
    if isinstance(tz, ZoneInfo):
        return tz
    if isinstance(tz, str) and tz.strip():
        try:
            return ZoneInfo(tz.strip())
        except ZoneInfoNotFoundError:
            pass
    if isinstance(DEFAULT_TZ, ZoneInfo):
        return DEFAULT_TZ
    return ZoneInfo("Asia/Jakarta")


def normalize_rrule_string(rrule: str | None) -> str | None:
    """Convert legacy AOI shorthand or RFC-5545 RRULE into a normalized RFC-5545 rule string."""
    raw = (rrule or "").strip()
    if not raw:
        return None
    upper = raw.upper()
    if upper.startswith("RRULE:"):
        raw = raw[6:].strip()
        upper = raw.upper()
    if "FREQ=" in upper:
        _validate_rrule_safety(upper)
        return upper

    low = raw.lower()
    if low == "daily":
        return "FREQ=DAILY;INTERVAL=1"
    if low == "weekdays":
        return "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR"
    if low == "weekend":
        return "FREQ=WEEKLY;BYDAY=SA,SU"
    if low == "biweekly":
        return "FREQ=WEEKLY;INTERVAL=2"
    if low == "weekly":
        return "FREQ=WEEKLY;INTERVAL=1"
    if low.startswith("weekly:"):
        days_raw = low.split(":", 1)[1]
        mapped = [
            _LEGACY_WEEKDAYS[p.strip()]
            for p in re.split(r"[,;/\s]+", days_raw)
            if p.strip() in _LEGACY_WEEKDAYS
        ]
        if mapped:
            return f"FREQ=WEEKLY;BYDAY={','.join(dict.fromkeys(mapped))}"
        return "FREQ=WEEKLY;INTERVAL=1"
    if low == "monthly":
        return "FREQ=MONTHLY;INTERVAL=1"
    if low.startswith("monthly:"):
        dom_str = low.split(":", 1)[1].strip()
        if dom_str.isdigit():
            dom = max(1, min(31, int(dom_str)))
            return f"FREQ=MONTHLY;BYMONTHDAY={dom}"
        return "FREQ=MONTHLY;INTERVAL=1"
    if low.startswith("every_"):
        m = re.match(r"every_(\d+)_(hour|hours|day|days|week|weeks|month|months)$", low)
        if m:
            n = max(1, int(m.group(1)))
            unit = m.group(2).rstrip("s").upper()
            freq_map = {"HOUR": "HOURLY", "DAY": "DAILY", "WEEK": "WEEKLY", "MONTH": "MONTHLY"}
            return f"FREQ={freq_map[unit]};INTERVAL={n}"
    raise ValueError(f"Unsupported or invalid recurrence rule: {rrule}")


_MAX_DAYS_IN_MONTH: dict[int, int] = {
    1: 31, 2: 29, 3: 31, 4: 30, 5: 31, 6: 30,
    7: 31, 8: 31, 9: 30, 10: 31, 11: 30, 12: 31,
}


def _has_impossible_calendar_date(normalized: str) -> bool:
    """Detect impossible BYMONTH + BYMONTHDAY combinations (e.g. Feb 30, Apr 31) before dateutil scans to year 9999."""
    upper = normalized.upper()
    m_mon = re.search(r"(?:^|;)BYMONTH=([0-9,]+)", upper)
    m_day = re.search(r"(?:^|;)BYMONTHDAY=([0-9,-]+)", upper)
    if not m_mon or not m_day:
        return False
    months = [int(x) for x in m_mon.group(1).split(",") if x.isdigit() and 1 <= int(x) <= 12]
    days = [int(x) for x in m_day.group(1).split(",") if x.lstrip("-").isdigit()]
    if not months or not days:
        return False
    pos_days = [d for d in days if d > 0]
    if not pos_days:
        return False
    # Impossible if NO (month, day) pair can ever exist in any year
    return not any(d <= _MAX_DAYS_IN_MONTH[mo] for mo in months for d in pos_days)


def _validate_rrule_safety(normalized: str) -> None:
    """Reject abusive sub-5-minute frequencies or malformed RRULE strings."""
    upper = normalized.upper()
    if "FREQ=SECONDLY" in upper:
        raise ValueError("FREQ=SECONDLY is not permitted.")
    if "FREQ=MINUTELY" in upper:
        m_iv = re.search(r"INTERVAL=(\d+)", upper)
        if not m_iv or int(m_iv.group(1)) < 5:
            raise ValueError("FREQ=MINUTELY requires INTERVAL>=5.")
    if not re.search(r"FREQ=(HOURLY|DAILY|WEEKLY|MONTHLY|YEARLY|MINUTELY)\b", upper):
        raise ValueError(f"Invalid RRULE frequency: {normalized}")


def compute_next_occurrence_ms(
    run_at_ms: int,
    rrule: str | None,
    *,
    tz: Any = DEFAULT_TZ,
    skipped_dates: set[str] | list[str] | None = None,
    after_ms: int | None = None,
    misfire_policy: str = "fire_once",
    max_horizon_days: int = 735,
) -> int | None:
    """
    Compute the next UTC epoch-ms occurrence for an RFC-5545 or legacy recurrence rule.

    Computes wall-clock transitions in the configured IANA timezone so local times
    (e.g. 07:00) stay anchored across DST shifts, skips any `YYYY-MM-DD` entries in
    `skipped_dates`, enforces a bounded 2-year horizon (preventing CPU DoS on impossible
    rules like Feb 30), handles DST fall-back fold unambiguously, and coalesces past-due
    occurrences when `misfire_policy == 'coalesce'`.
    """
    try:
        normalized = normalize_rrule_string(rrule)
    except ValueError:
        return None
    if not normalized:
        return None
    try:
        _validate_rrule_safety(normalized)
    except ValueError:
        return None
    if _has_impossible_calendar_date(normalized):
        return None
    zone = _resolve_tz(tz)
    skipped = {str(d).strip() for d in (skipped_dates or ()) if str(d).strip()}

    start_utc = datetime.fromtimestamp(run_at_ms / 1000, tz=timezone.utc)
    start_local = start_utc.astimezone(zone)
    dtstart_naive = start_local.replace(tzinfo=None)

    threshold_ms = int(run_at_ms)
    if misfire_policy == "coalesce" and after_ms is not None and int(after_ms) > threshold_ms:
        threshold_ms = int(after_ms)
    threshold_utc = datetime.fromtimestamp(threshold_ms / 1000, tz=timezone.utc)
    threshold_local = threshold_utc.astimezone(zone)
    threshold_local_naive = threshold_local.replace(tzinfo=None)

    # Strip Z from UNTIL if computing on naive local wall-clock to avoid dateutil tz mismatch
    rule_for_eval = normalized
    until_match = re.search(r"(?:^|;)UNTIL=([0-9T]+Z?)", rule_for_eval)
    until_utc: datetime | None = None
    if until_match:
        u_raw = until_match.group(1)
        try:
            if u_raw.endswith("Z"):
                until_utc = datetime.strptime(u_raw, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
            elif "T" in u_raw:
                until_utc = datetime.strptime(u_raw, "%Y%m%dT%H%M%S").replace(tzinfo=zone).astimezone(timezone.utc)
            else:
                until_utc = (
                    datetime.strptime(u_raw, "%Y%m%d")
                    .replace(hour=23, minute=59, second=59, tzinfo=zone)
                    .astimezone(timezone.utc)
                )
            rule_for_eval = re.sub(r";?UNTIL=[0-9T]+Z?", "", rule_for_eval).strip(";")
        except ValueError:
            until_utc = None

    # Bound naive search horizon to +max_horizon_days so impossible rules (e.g. Feb 30) finish in <1ms!
    horizon_local_naive = threshold_local_naive + timedelta(days=max(30, int(max_horizon_days)))
    if "COUNT=" not in rule_for_eval.upper():
        rule_for_eval = f"{rule_for_eval};UNTIL={horizon_local_naive.strftime('%Y%m%dT%H%M%S')}"

    try:
        rule_obj = rrulestr(f"RRULE:{rule_for_eval}", dtstart=dtstart_naive)
    except Exception:
        return None

    candidate = rule_obj.after(threshold_local_naive, inc=False)
    for _ in range(400):
        if candidate is None:
            return None
        cand_local = candidate.replace(tzinfo=zone, fold=0)
        cand_utc = cand_local.astimezone(timezone.utc)
        # Handle DST fall-back repeated hour: if fold=0 fell on or before threshold_utc, try fold=1
        if cand_utc <= threshold_utc:
            cand_local_f1 = candidate.replace(tzinfo=zone, fold=1)
            cand_utc_f1 = cand_local_f1.astimezone(timezone.utc)
            if cand_utc_f1 > threshold_utc:
                cand_local = cand_local_f1
                cand_utc = cand_utc_f1
            else:
                candidate = rule_obj.after(candidate, inc=False)
                continue
        if until_utc is not None and cand_utc > until_utc:
            return None
        if cand_local.strftime("%Y-%m-%d") not in skipped:
            return int(cand_utc.timestamp() * 1000)
        candidate = rule_obj.after(candidate, inc=False)
    return None


class PersistentScheduler:
    """Durable SQLite-backed job scheduler for reminders, recurrences, escalations, and follow-ups."""

    def __init__(
        self,
        *,
        connect_fn: Callable[[], sqlite3.Connection],
        lock: threading.RLock | None = None,
        tz: Any = DEFAULT_TZ,
        default_channels: tuple[str, ...] = ("telegram", "desktop_notch", "aoi_web"),
        quiet_hours: tuple[int, int] | None = None,  # e.g. (23, 6) -> 23:00..06:00 local
        quiet_hours_fn: Callable[[], dict[str, Any] | tuple[int, int] | None] | None = None,
        worker_id: str | None = None,
        stale_misfire_ms: int = 86_400_000,
        auto_init: bool = True,
    ) -> None:
        self._connect = connect_fn
        self._lock = lock or threading.RLock()
        self.tz = _resolve_tz(tz)
        self.default_channels = tuple(default_channels)
        self.quiet_hours = quiet_hours
        self.quiet_hours_fn = quiet_hours_fn
        self.worker_id = (worker_id or default_worker_id()).strip()
        self.stale_misfire_ms = max(60_000, int(stale_misfire_ms))
        self._schema_ready = False
        if auto_init:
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
                        completed_at_ms INTEGER,
                        reminder_id TEXT,
                        escalation_step_idx INTEGER NOT NULL DEFAULT 0,
                        misfire_policy TEXT NOT NULL DEFAULT 'coalesce',
                        lease_token TEXT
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
                # Additive, reversible migrations for pre-Phase-A pos_scheduled_jobs tables
                existing_cols = {
                    row[1] for row in conn.execute("PRAGMA table_info(pos_scheduled_jobs)").fetchall()
                }
                migrations = [
                    ("reminder_id", "ALTER TABLE pos_scheduled_jobs ADD COLUMN reminder_id TEXT"),
                    (
                        "escalation_step_idx",
                        "ALTER TABLE pos_scheduled_jobs ADD COLUMN escalation_step_idx INTEGER NOT NULL DEFAULT 0",
                    ),
                    (
                        "misfire_policy",
                        "ALTER TABLE pos_scheduled_jobs ADD COLUMN misfire_policy TEXT NOT NULL DEFAULT 'coalesce'",
                    ),
                    ("lease_token", "ALTER TABLE pos_scheduled_jobs ADD COLUMN lease_token TEXT"),
                ]
                for col_name, alter_sql in migrations:
                    if col_name not in existing_cols:
                        conn.execute(alter_sql)
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_pos_jobs_reminder ON pos_scheduled_jobs(reminder_id)"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_pos_jobs_status_lease ON pos_scheduled_jobs(status, lease_expires_at_ms)"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_pos_dlq_open ON pos_scheduler_dead_letters(requeued_at_ms, failed_at_ms DESC)"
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
            "reminder_id": row[20] if len(row) > 20 else None,
            "escalation_step_idx": int(row[21]) if len(row) > 21 and row[21] is not None else 0,
            "misfire_policy": (row[22] if len(row) > 22 and row[22] else "coalesce"),
            "lease_token": row[23] if len(row) > 23 else None,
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
        timezone_name: str | None = None,
        reminder_id: str | None = None,
        escalation_step_idx: int = 0,
        misfire_policy: str = "coalesce",
    ) -> dict[str, Any]:
        """Durably enqueue a scheduled job (idempotent on `idempotency_key`)."""
        self.ensure_schema()
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        key = (idempotency_key or f"{job_type}:{entity_id}:{run_at_ms}").strip()
        jid = f"job-{uuid.uuid4().hex[:10]}"
        clean_payload = dict(payload or {})
        resolved_reminder_id = reminder_id or clean_payload.get("reminder_id")
        if resolved_reminder_id is not None:
            resolved_reminder_id = str(resolved_reminder_id)
        p_json = json.dumps(clean_payload, ensure_ascii=False, default=str)
        tz_str = str(_resolve_tz(timezone_name or self.tz))
        policy = misfire_policy if misfire_policy in ("coalesce", "fire_once", "skip_if_stale") else "coalesce"
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                existing = conn.execute(
                    f"SELECT {_JOB_COLUMNS} FROM pos_scheduled_jobs WHERE idempotency_key = ?",
                    (key,),
                ).fetchone()
                if existing:
                    conn.commit()
                    return {"ok": True, "deduplicated": True, "job": self._row_to_job(existing)}

                conn.execute(
                    """
                    INSERT INTO pos_scheduled_jobs
                    (id, idempotency_key, job_type, entity_id, payload_json, run_at_ms, timezone, rrule, priority,
                     status, attempts, max_attempts, lease_owner, lease_expires_at_ms, last_error, delivery_channel,
                     delivery_status, created_at_ms, updated_at_ms, completed_at_ms,
                     reminder_id, escalation_step_idx, misfire_policy, lease_token)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'queued', 0, ?, NULL, NULL, NULL, NULL, 'queued', ?, ?, NULL, ?, ?, ?, NULL)
                    """,
                    (
                        jid,
                        key,
                        job_type,
                        str(entity_id),
                        p_json,
                        int(run_at_ms),
                        tz_str,
                        rrule,
                        priority,
                        int(max_attempts),
                        ts,
                        ts,
                        resolved_reminder_id,
                        int(escalation_step_idx),
                        policy,
                    ),
                )
                row = conn.execute(
                    f"SELECT {_JOB_COLUMNS} FROM pos_scheduled_jobs WHERE id = ?",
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
                    f"SELECT {_JOB_COLUMNS} FROM pos_scheduled_jobs WHERE id = ?",
                    (job_id,),
                ).fetchone()
                return self._row_to_job(row) if row else None
            finally:
                conn.close()

    def list_jobs(
        self,
        *,
        status: str | None = None,
        reminder_id: str | None = None,
        entity_id: str | None = None,
        job_type: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        self.ensure_schema()
        sql = f"SELECT {_JOB_COLUMNS} FROM pos_scheduled_jobs WHERE 1=1"
        params: list[Any] = []
        if status:
            sql += " AND status = ?"
            params.append(status)
        if reminder_id:
            sql += " AND (reminder_id = ? OR entity_id = ?)"
            params.extend([str(reminder_id), str(reminder_id)])
        if entity_id:
            sql += " AND entity_id = ?"
            params.append(str(entity_id))
        if job_type:
            sql += " AND job_type = ?"
            params.append(job_type)
        sql += " ORDER BY run_at_ms ASC LIMIT ?"
        params.append(max(1, min(500, int(limit))))
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(sql, params).fetchall()
                return [self._row_to_job(r) for r in rows]
            finally:
                conn.close()

    def claim_due_jobs(
        self,
        *,
        worker_id: str | None = None,
        now_ms: int | None = None,
        lease_ms: int = 60_000,
        limit: int = 20,
        skip_job_types: tuple[str, ...] = (),
    ) -> list[dict[str, Any]]:
        """
        Atomically claim due queued/retrying jobs OR recover expired crashed-worker leases.
        Issues a fresh per-claim `lease_token` so stale workers can never overwrite completion state.
        """
        self.ensure_schema()
        owner = (worker_id or self.worker_id).strip()
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        lease_until = ts + max(5_000, int(lease_ms))
        claimed: list[dict[str, Any]] = []
        skip_clause = ""
        skip_params: list[Any] = []
        if skip_job_types:
            placeholders = ",".join("?" for _ in skip_job_types)
            skip_clause = f" AND job_type NOT IN ({placeholders})"
            skip_params = list(skip_job_types)
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                rows = conn.execute(
                    f"""
                    SELECT id, status, attempts, max_attempts, job_type, entity_id, payload_json FROM pos_scheduled_jobs
                    WHERE (
                        (status IN ('queued', 'retrying') AND run_at_ms <= ?)
                        OR (status = 'claimed' AND lease_expires_at_ms IS NOT NULL AND lease_expires_at_ms <= ?)
                    ){skip_clause}
                    ORDER BY run_at_ms ASC
                    LIMIT ?
                    """,
                    (ts, ts, *skip_params, int(limit)),
                ).fetchall()
                for jid, prev_status, prev_attempts, max_att, jtype, ent_id, p_json in rows:
                    if prev_status == "claimed":
                        # Expired crashed-worker lease: count recovery attempt so poison pills cannot loop infinitely
                        next_att = int(prev_attempts or 0) + 1
                        if next_att >= max(1, int(max_att or 4)):
                            dlq_id = f"dlq-{uuid.uuid4().hex[:10]}"
                            conn.execute(
                                """
                                UPDATE pos_scheduled_jobs
                                SET status = 'dead_letter', delivery_status = 'failed', attempts = ?,
                                    lease_owner = NULL, lease_token = NULL, lease_expires_at_ms = NULL,
                                    last_error = 'worker_lease_expired_max_attempts', updated_at_ms = ?
                                WHERE id = ?
                                """,
                                (next_att, ts, jid),
                            )
                            conn.execute(
                                """
                                INSERT INTO pos_scheduler_dead_letters
                                (id, job_id, job_type, entity_id, payload_json, attempts, last_error, failed_at_ms, requeued_at_ms)
                                VALUES (?, ?, ?, ?, ?, ?, 'worker_lease_expired_max_attempts', ?, NULL)
                                """,
                                (dlq_id, jid, jtype, ent_id, p_json or "{}", next_att, ts),
                            )
                            continue
                        token = uuid.uuid4().hex[:16]
                        conn.execute(
                            """
                            UPDATE pos_scheduled_jobs
                            SET status = 'claimed', attempts = ?, lease_owner = ?, lease_token = ?,
                                lease_expires_at_ms = ?, updated_at_ms = ?
                            WHERE id = ?
                            """,
                            (next_att, owner, token, lease_until, ts, jid),
                        )
                    else:
                        token = uuid.uuid4().hex[:16]
                        conn.execute(
                            """
                            UPDATE pos_scheduled_jobs
                            SET status = 'claimed', lease_owner = ?, lease_token = ?,
                                lease_expires_at_ms = ?, updated_at_ms = ?
                            WHERE id = ?
                            """,
                            (owner, token, lease_until, ts, jid),
                        )
                    full = conn.execute(
                        f"SELECT {_JOB_COLUMNS} FROM pos_scheduled_jobs WHERE id = ?",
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

    def renew_lease(
        self,
        job_id: str,
        *,
        worker_id: str,
        lease_token: str,
        extend_ms: int = 60_000,
        now_ms: int | None = None,
    ) -> bool:
        """Extend an active claim lease only if the caller still owns the matching lease token."""
        self.ensure_schema()
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        new_exp = ts + max(5_000, int(extend_ms))
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    """
                    UPDATE pos_scheduled_jobs
                    SET lease_expires_at_ms = ?, updated_at_ms = ?
                    WHERE id = ? AND status = 'claimed' AND lease_owner = ? AND lease_token = ?
                    """,
                    (new_exp, ts, job_id, worker_id, lease_token),
                )
                conn.commit()
                return cur.rowcount == 1
            finally:
                conn.close()

    def _resolve_quiet_hours(self) -> tuple[int, int, int, int, ZoneInfo] | None:
        raw = self.quiet_hours_fn() if self.quiet_hours_fn is not None else self.quiet_hours
        if not raw:
            return None
        if isinstance(raw, tuple) and len(raw) == 2:
            return (int(raw[0]), 0, int(raw[1]), 0, self.tz)
        if isinstance(raw, dict):
            if not raw.get("enabled", True):
                return None
            start_s = str(raw.get("start") or "23:00")
            end_s = str(raw.get("end") or "06:00")
            try:
                sh, sm = (int(x) for x in start_s.split(":", 1))
                eh, em = (int(x) for x in end_s.split(":", 1))
                if not (0 <= sh <= 23 and 0 <= sm <= 59 and 0 <= eh <= 23 and 0 <= em <= 59):
                    raise ValueError("out_of_range")
            except ValueError:
                sh, sm, eh, em = 23, 0, 6, 0
            zone = _resolve_tz(raw.get("timezone") or self.tz)
            return (sh, sm, eh, em, zone)
        return None

    def _in_quiet_hours(self, ts_ms: int) -> int | None:
        """If ts_ms falls in configured quiet hours, return deferred wake-up UTC epoch ms; else None."""
        qh = self._resolve_quiet_hours()
        if not qh:
            return None
        sh, sm, eh, em, zone = qh
        local_dt = datetime.fromtimestamp(ts_ms / 1000, tz=timezone.utc).astimezone(zone)
        cur_min = local_dt.hour * 60 + local_dt.minute
        start_min = sh * 60 + sm
        end_min = eh * 60 + em
        in_quiet = (
            (cur_min >= start_min or cur_min < end_min)
            if start_min > end_min
            else (start_min <= cur_min < end_min)
        )
        if not in_quiet:
            return None
        wake_dt = local_dt.replace(hour=eh, minute=em, second=0, microsecond=0)
        if wake_dt <= local_dt:
            wake_dt += timedelta(days=1)
        return int(wake_dt.astimezone(timezone.utc).timestamp() * 1000)

    def _compute_next_occurrence_ms(
        self,
        run_at_ms: int,
        rrule: str,
        *,
        timezone_name: str | None = None,
        skipped_dates: set[str] | list[str] | None = None,
        after_ms: int | None = None,
        misfire_policy: str = "fire_once",
    ) -> int | None:
        return compute_next_occurrence_ms(
            run_at_ms,
            rrule,
            tz=timezone_name or self.tz,
            skipped_dates=skipped_dates,
            after_ms=after_ms,
            misfire_policy=misfire_policy,
        )

    def _load_recurrence_meta(self, entity_id: str, reminder_id: str | None = None) -> tuple[bool, set[str]]:
        """Return (is_paused_or_cancelled, skipped_dates_set) across canonical reminders & recurrence rules."""
        paused = False
        skipped: set[str] = set()
        with self._lock:
            conn = self._connect()
            try:
                if reminder_id:
                    rem_tbl = conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table' AND name='pos_reminders'"
                    ).fetchone()
                    if rem_tbl:
                        cols = {r[1] for r in conn.execute("PRAGMA table_info(pos_reminders)").fetchall()}
                        if {"recurrence_paused", "exceptions_json", "lifecycle_state"}.issubset(cols):
                            r = conn.execute(
                                "SELECT recurrence_paused, exceptions_json, lifecycle_state, muted FROM pos_reminders WHERE id = ?",
                                (reminder_id,),
                            ).fetchone()
                            if r:
                                if bool(r[0]) or bool(r[3]) or str(r[2]) in ("cancelled", "expired"):
                                    paused = True
                                try:
                                    for d in json.loads(r[1] or "[]"):
                                        if isinstance(d, str) and d.strip():
                                            skipped.add(d.strip())
                                except Exception:
                                    pass
                tbl = conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name='pos_recurrence_rules'"
                ).fetchone()
                if tbl:
                    row = conn.execute(
                        "SELECT status, skipped_dates_json FROM pos_recurrence_rules WHERE task_id = ? OR id = ? ORDER BY created_at_ms DESC LIMIT 1",
                        (entity_id, entity_id),
                    ).fetchone()
                    if row:
                        if row[0] in ("paused", "cancelled"):
                            paused = True
                        try:
                            for d in json.loads(row[1] or "[]"):
                                if isinstance(d, str) and d.strip():
                                    skipped.add(d.strip())
                        except Exception:
                            pass
            finally:
                conn.close()
        return paused, skipped

    def _is_recurrence_paused(self, entity_id: str) -> bool:
        paused, _ = self._load_recurrence_meta(entity_id)
        return paused

    def is_in_quiet_hours(self, ts_ms: int) -> bool:
        """Public check whether `ts_ms` falls within configured quiet hours."""
        return self._in_quiet_hours(ts_ms) is not None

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
        worker_id: str | None = None,
        now_ms: int | None = None,
        channels: tuple[str, ...] | None = None,
        limit: int = 20,
        skip_job_types: tuple[str, ...] = (),
        on_job_outcome: Callable[[dict[str, Any], str, dict[str, Any]], None] | None = None,
        grouping_enabled: bool = False,
        grouping_window_ms: int = 300_000,
        deliver_group_fn: Callable[[list[dict[str, Any]], str], dict[str, Any]] | None = None,
        presence_fn: Callable[[], dict[str, Any]] | None = None,
        cross_device_dedup_enabled: bool = False,
    ) -> dict[str, Any]:
        """Claim and execute due jobs with fenced leases, quiet-hours deferral, optional grouping, misfire handling, retry, and DLQ."""
        owner = (worker_id or self.worker_id).strip()
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        chan_order = channels or self.default_channels
        claimed = self.claim_due_jobs(
            worker_id=owner,
            now_ms=ts,
            limit=limit,
            skip_job_types=skip_job_types,
        )
        delivered_ids: list[str] = []
        grouped_bundles: list[dict[str, Any]] = []
        deferred_ids: list[str] = []
        retrying_ids: list[str] = []
        dead_letter_ids: list[str] = []
        next_recurring_ids: list[str] = []
        skipped_stale_ids: list[str] = []
        lease_lost_ids: list[str] = []

        # Phase N5: Pre-filter stale & quiet-hours jobs, then optionally coalesce eligible low/normal jobs
        runnable: list[dict[str, Any]] = []
        for job in claimed:
            jid = job["id"]
            lease_token = job.get("lease_token") or ""
            payload = job.get("payload") or {}
            policy = str(job.get("misfire_policy") or "coalesce")

            if (
                policy == "skip_if_stale"
                and (ts - int(job["run_at_ms"])) > self.stale_misfire_ms
                and job.get("priority") not in ("urgent", "critical")
            ):
                with self._lock:
                    conn = self._connect()
                    try:
                        cur = conn.execute(
                            """
                            UPDATE pos_scheduled_jobs
                            SET status = 'cancelled', delivery_status = 'expired',
                                lease_owner = NULL, lease_token = NULL, lease_expires_at_ms = NULL,
                                last_error = 'misfire_stale_skipped', updated_at_ms = ?
                            WHERE id = ? AND status = 'claimed' AND lease_owner = ? AND lease_token = ?
                            """,
                            (ts, jid, owner, lease_token),
                        )
                        conn.commit()
                    finally:
                        conn.close()
                if cur.rowcount == 0:
                    lease_lost_ids.append(jid)
                    continue
                skipped_stale_ids.append(jid)
                if on_job_outcome:
                    on_job_outcome(job, "expired", {"reason": "misfire_stale_skipped", "ts_ms": ts})
                continue

            bypass_quiet = (
                job.get("priority") in ("urgent", "critical")
                or bool(payload.get("bypass_quiet_hours"))
            )
            if not bypass_quiet:
                wake_ms = self._in_quiet_hours(ts)
                if wake_ms is not None:
                    with self._lock:
                        conn = self._connect()
                        try:
                            cur = conn.execute(
                                """
                                UPDATE pos_scheduled_jobs
                                SET status = 'queued', run_at_ms = ?,
                                    lease_owner = NULL, lease_token = NULL, lease_expires_at_ms = NULL,
                                    updated_at_ms = ?
                                WHERE id = ? AND status = 'claimed' AND lease_owner = ? AND lease_token = ?
                                """,
                                (wake_ms, ts, jid, owner, lease_token),
                            )
                            conn.commit()
                        finally:
                            conn.close()
                    if cur.rowcount == 0:
                        lease_lost_ids.append(jid)
                        continue
                    deferred_ids.append(jid)
                    if on_job_outcome:
                        on_job_outcome(
                            job,
                            "deferred_quiet_hours",
                            {"wake_at_ms": wake_ms, "ts_ms": ts},
                        )
                    continue
            runnable.append(job)

        individual_jobs: list[dict[str, Any]] = runnable
        if grouping_enabled and deliver_group_fn is not None and len(runnable) >= 2:
            from notification_grouper import partition_due_jobs

            part = partition_due_jobs(runnable, grouping_enabled=True, window_ms=grouping_window_ms)
            individual_jobs = list(part["immediate"])
            for grp in part["groups"]:
                grp_id = grp["group_id"]
                grp_jobs = grp["jobs"]
                job_ts = ts if now_ms is not None else int(time.time() * 1000)
                try:
                    grp_res = deliver_group_fn(grp_jobs, grp_id)
                except Exception as exc:
                    grp_res = {"ok": False, "error": str(exc)}
                if isinstance(grp_res, dict) and grp_res.get("ok"):
                    grp_ch = str(grp_res.get("channel") or grp_res.get("provider") or "telegram")
                    bundle_delivered: list[str] = []
                    for gjob in grp_jobs:
                        gjid = gjob["id"]
                        g_lease = gjob.get("lease_token") or ""
                        g_payload = gjob.get("payload") or {}
                        g_policy = str(gjob.get("misfire_policy") or "coalesce")
                        with self._lock:
                            conn = self._connect()
                            try:
                                conn.execute("BEGIN IMMEDIATE")
                                cur = conn.execute(
                                    """
                                    UPDATE pos_scheduled_jobs
                                    SET status = 'delivered', delivery_channel = ?, delivery_status = 'delivered',
                                        attempts = attempts + 1, lease_owner = NULL, lease_token = NULL,
                                        lease_expires_at_ms = NULL, last_error = NULL, completed_at_ms = ?, updated_at_ms = ?
                                    WHERE id = ? AND status = 'claimed' AND lease_owner = ? AND lease_token = ?
                                    """,
                                    (grp_ch, job_ts, job_ts, gjid, owner, g_lease),
                                )
                                conn.commit()
                            finally:
                                conn.close()
                        if cur.rowcount == 0:
                            lease_lost_ids.append(gjid)
                            continue
                        self._log_delivery(gjid, grp_ch, "delivered", None, job_ts)
                        delivered_ids.append(gjid)
                        bundle_delivered.append(gjid)
                        rrule = gjob.get("rrule")
                        task_ref = str(g_payload.get("task_id") or gjob["entity_id"])
                        rem_id = gjob.get("reminder_id") or g_payload.get("reminder_id")
                        computed_next_ms: int | None = None
                        if rrule:
                            is_paused, skipped_dates = self._load_recurrence_meta(task_ref, rem_id)
                            if not is_paused:
                                anchor_ms = int(g_payload.get("anchor_scheduled_at_ms") or gjob["run_at_ms"])
                                nxt_ms = self._compute_next_occurrence_ms(
                                    anchor_ms,
                                    rrule,
                                    timezone_name=gjob.get("timezone"),
                                    skipped_dates=skipped_dates,
                                    after_ms=max(job_ts, int(gjob["run_at_ms"])) if g_policy == "coalesce" else int(gjob["run_at_ms"]),
                                    misfire_policy=g_policy,
                                )
                                if nxt_ms:
                                    computed_next_ms = nxt_ms
                                    nxt_res = self.schedule_job(
                                        job_type=gjob["job_type"],
                                        entity_id=gjob["entity_id"],
                                        run_at_ms=nxt_ms,
                                        payload={**g_payload, "anchor_scheduled_at_ms": anchor_ms},
                                        idempotency_key=f"rec:{gjob['entity_id']}:{nxt_ms}",
                                        rrule=rrule,
                                        priority=gjob["priority"],
                                        max_attempts=gjob["max_attempts"],
                                        now_ms=job_ts,
                                        timezone_name=gjob.get("timezone"),
                                        reminder_id=rem_id,
                                        escalation_step_idx=0,
                                        misfire_policy=g_policy,
                                    )
                                    if nxt_res.get("ok") and not nxt_res.get("deduplicated"):
                                        next_recurring_ids.append(nxt_res["job"]["id"])
                        if on_job_outcome:
                            on_job_outcome(
                                gjob,
                                "delivered",
                                {
                                    "channel": grp_ch,
                                    "delivery_status": "delivered",
                                    "grouped": True,
                                    "group_id": grp_id,
                                    "provider_result": grp_res,
                                    "attempts_detail": [{"channel": grp_ch, "ok": True, "result": {**grp_res, "grouped": True, "group_id": grp_id}}],
                                    "next_occurrence_ms": computed_next_ms,
                                    "ts_ms": job_ts,
                                },
                            )
                    if bundle_delivered:
                        grouped_bundles.append({"group_id": grp_id, "channel": grp_ch, "job_ids": bundle_delivered})
                else:
                    # Fallback cleanly to individual delivery if grouped send failed
                    individual_jobs.extend(grp_jobs)

        current_presence = presence_fn() if (cross_device_dedup_enabled and callable(presence_fn)) else None

        for job in individual_jobs:
            jid = job["id"]
            lease_token = job.get("lease_token") or ""
            payload = job.get("payload") or {}
            policy = str(job.get("misfire_policy") or "coalesce")

            # Resolve per-job channel list if supplied in payload, else caller channel order
            job_channels_raw = payload.get("channels")
            if isinstance(job_channels_raw, list) and job_channels_raw:
                effective_channels = tuple(str(c) for c in job_channels_raw if str(c).strip())
            else:
                effective_channels = chan_order

            if cross_device_dedup_enabled and current_presence is not None:
                from notification_grouper import select_delivery_channels_with_presence

                sel = select_delivery_channels_with_presence(
                    list(effective_channels),
                    priority=str(job.get("priority") or payload.get("priority") or "normal"),
                    ack_required=bool(payload.get("ack_required")),
                    presence=current_presence,
                    cross_device_dedup_enabled=True,
                )
                effective_channels = tuple(sel["channels"])

            delivered_ch: str | None = None
            delivery_state = "failed"
            last_err = "no_channel_succeeded"
            last_res: dict[str, Any] = {}
            attempts_detail: list[dict[str, Any]] = []
            non_retryable_stop = False

            # Refresh lease right before calling external providers to avoid mid-batch expiry
            job_ts = ts if now_ms is not None else int(time.time() * 1000)
            if not self.renew_lease(jid, worker_id=owner, lease_token=lease_token, extend_ms=60_000, now_ms=job_ts):
                lease_lost_ids.append(jid)
                continue

            for ch in effective_channels:
                self._log_delivery(jid, ch, "attempted", None, job_ts)
                try:
                    res = deliver_fn(ch, job)
                except Exception as exc:
                    res = {"ok": False, "error": str(exc)}
                if not isinstance(res, dict):
                    res = {"ok": bool(res)}
                last_res = res
                if res.get("ok"):
                    delivered_ch = ch
                    delivery_state = str(res.get("status") or "delivered")
                    self._log_delivery(jid, ch, delivery_state, None, job_ts)
                    attempts_detail.append({"channel": ch, "ok": True, "result": res})
                    break
                last_err = str(res.get("error") or f"{ch}_delivery_failed")
                self._log_delivery(jid, ch, "failed", last_err, job_ts)
                attempts_detail.append({"channel": ch, "ok": False, "error": last_err, "result": res})
                if res.get("retryable") is False:
                    non_retryable_stop = True
                    break

            if non_retryable_stop and not delivered_ch:
                with self._lock:
                    conn = self._connect()
                    try:
                        conn.execute("BEGIN IMMEDIATE")
                        cur = conn.execute(
                            """
                            UPDATE pos_scheduled_jobs
                            SET status = 'cancelled', delivery_status = ?, attempts = attempts + 1,
                                lease_owner = NULL, lease_token = NULL, lease_expires_at_ms = NULL,
                                last_error = ?, updated_at_ms = ?
                            WHERE id = ? AND status = 'claimed' AND lease_owner = ? AND lease_token = ?
                            """,
                            (str(last_res.get("status") or "blocked_policy"), last_err, job_ts, jid, owner, lease_token),
                        )
                        conn.commit()
                    finally:
                        conn.close()
                if cur.rowcount == 0:
                    lease_lost_ids.append(jid)
                    continue
                if on_job_outcome:
                    on_job_outcome(
                        job,
                        "cancelled_policy",
                        {
                            "error": last_err,
                            "provider_result": last_res,
                            "attempts_detail": attempts_detail,
                            "ts_ms": job_ts,
                        },
                    )
                continue

            if delivered_ch:
                with self._lock:
                    conn = self._connect()
                    try:
                        conn.execute("BEGIN IMMEDIATE")
                        cur = conn.execute(
                            """
                            UPDATE pos_scheduled_jobs
                            SET status = 'delivered', delivery_channel = ?, delivery_status = ?, attempts = attempts + 1,
                                lease_owner = NULL, lease_token = NULL, lease_expires_at_ms = NULL,
                                last_error = NULL, completed_at_ms = ?, updated_at_ms = ?
                            WHERE id = ? AND status = 'claimed' AND lease_owner = ? AND lease_token = ?
                            """,
                            (delivered_ch, delivery_state, job_ts, job_ts, jid, owner, lease_token),
                        )
                        conn.commit()
                    finally:
                        conn.close()
                if cur.rowcount == 0:
                    lease_lost_ids.append(jid)
                    continue
                delivered_ids.append(jid)

                # Advance recurrence before outcome callback so ReminderService knows next_occurrence_ms
                rrule = job.get("rrule")
                task_ref = str(payload.get("task_id") or job["entity_id"])
                rem_id = job.get("reminder_id") or payload.get("reminder_id")
                computed_next_ms: int | None = None
                if rrule:
                    is_paused, skipped_dates = self._load_recurrence_meta(task_ref, rem_id)
                    if not is_paused:
                        anchor_ms = int(payload.get("anchor_scheduled_at_ms") or job["run_at_ms"])
                        nxt_ms = self._compute_next_occurrence_ms(
                            anchor_ms,
                            rrule,
                            timezone_name=job.get("timezone"),
                            skipped_dates=skipped_dates,
                            after_ms=max(job_ts, int(job["run_at_ms"])) if policy == "coalesce" else int(job["run_at_ms"]),
                            misfire_policy=policy,
                        )
                        if nxt_ms:
                            computed_next_ms = nxt_ms
                            nxt_res = self.schedule_job(
                                job_type=job["job_type"],
                                entity_id=job["entity_id"],
                                run_at_ms=nxt_ms,
                                payload={**payload, "anchor_scheduled_at_ms": anchor_ms},
                                idempotency_key=f"rec:{job['entity_id']}:{nxt_ms}",
                                rrule=rrule,
                                priority=job["priority"],
                                max_attempts=job["max_attempts"],
                                now_ms=job_ts,
                                timezone_name=job.get("timezone"),
                                reminder_id=rem_id,
                                escalation_step_idx=0,
                                misfire_policy=policy,
                            )
                            if nxt_res.get("ok") and not nxt_res.get("deduplicated"):
                                next_recurring_ids.append(nxt_res["job"]["id"])

                if on_job_outcome:
                    on_job_outcome(
                        job,
                        "delivered",
                        {
                            "channel": delivered_ch,
                            "delivery_status": delivery_state,
                            "provider_result": last_res,
                            "attempts_detail": attempts_detail,
                            "next_occurrence_ms": computed_next_ms,
                            "ts_ms": job_ts,
                        },
                    )
            else:
                new_attempts = int(job["attempts"]) + 1
                if new_attempts >= int(job["max_attempts"]):
                    dlq_id = f"dlq-{uuid.uuid4().hex[:10]}"
                    with self._lock:
                        conn = self._connect()
                        try:
                            conn.execute("BEGIN IMMEDIATE")
                            cur = conn.execute(
                                """
                                UPDATE pos_scheduled_jobs
                                SET status = 'dead_letter', delivery_status = 'failed', attempts = ?,
                                    lease_owner = NULL, lease_token = NULL, lease_expires_at_ms = NULL,
                                    last_error = ?, updated_at_ms = ?
                                WHERE id = ? AND status = 'claimed' AND lease_owner = ? AND lease_token = ?
                                """,
                                (new_attempts, last_err, job_ts, jid, owner, lease_token),
                            )
                            if cur.rowcount == 0:
                                conn.rollback()
                                lease_lost_ids.append(jid)
                                continue
                            conn.execute(
                                """
                                INSERT INTO pos_scheduler_dead_letters
                                (id, job_id, job_type, entity_id, payload_json, attempts, last_error, failed_at_ms, requeued_at_ms)
                                VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL)
                                """,
                                (
                                    dlq_id,
                                    jid,
                                    job["job_type"],
                                    job["entity_id"],
                                    json.dumps(payload, ensure_ascii=False),
                                    new_attempts,
                                    last_err,
                                    job_ts,
                                ),
                            )
                            conn.commit()
                        except Exception:
                            conn.rollback()
                            raise
                        finally:
                            conn.close()
                    dead_letter_ids.append(dlq_id)
                    # Preserve recurring series even if ONE occurrence hit DLQ!
                    rrule = job.get("rrule")
                    computed_next_ms = None
                    if rrule:
                        task_ref = str(payload.get("task_id") or job["entity_id"])
                        rem_id = job.get("reminder_id") or payload.get("reminder_id")
                        is_paused, skipped_dates = self._load_recurrence_meta(task_ref, rem_id)
                        if not is_paused:
                            anchor_ms = int(payload.get("anchor_scheduled_at_ms") or job["run_at_ms"])
                            nxt_ms = self._compute_next_occurrence_ms(
                                anchor_ms,
                                rrule,
                                timezone_name=job.get("timezone"),
                                skipped_dates=skipped_dates,
                                after_ms=max(job_ts, int(job["run_at_ms"])),
                                misfire_policy="coalesce",
                            )
                            if nxt_ms:
                                computed_next_ms = nxt_ms
                                nxt_res = self.schedule_job(
                                    job_type=job["job_type"],
                                    entity_id=job["entity_id"],
                                    run_at_ms=nxt_ms,
                                    payload={**payload, "anchor_scheduled_at_ms": anchor_ms},
                                    idempotency_key=f"rec:{job['entity_id']}:{nxt_ms}",
                                    rrule=rrule,
                                    priority=job["priority"],
                                    max_attempts=job["max_attempts"],
                                    now_ms=job_ts,
                                    timezone_name=job.get("timezone"),
                                    reminder_id=rem_id,
                                    escalation_step_idx=0,
                                    misfire_policy=policy,
                                )
                                if nxt_res.get("ok") and not nxt_res.get("deduplicated"):
                                    next_recurring_ids.append(nxt_res["job"]["id"])
                    if on_job_outcome:
                        on_job_outcome(
                            job,
                            "dead_letter",
                            {
                                "dlq_id": dlq_id,
                                "error": last_err,
                                "attempts": new_attempts,
                                "attempts_detail": attempts_detail,
                                "next_occurrence_ms": computed_next_ms,
                                "ts_ms": job_ts,
                            },
                        )
                else:
                    # Bounded exponential backoff: 30s, 60s, 120s, max 300s
                    backoff_ms = min(300_000, 30_000 * (2 ** (new_attempts - 1)))
                    with self._lock:
                        conn = self._connect()
                        try:
                            conn.execute("BEGIN IMMEDIATE")
                            cur = conn.execute(
                                """
                                UPDATE pos_scheduled_jobs
                                SET status = 'retrying', delivery_status = 'failed', attempts = ?,
                                    run_at_ms = ?, lease_owner = NULL, lease_token = NULL, lease_expires_at_ms = NULL,
                                    last_error = ?, updated_at_ms = ?
                                WHERE id = ? AND status = 'claimed' AND lease_owner = ? AND lease_token = ?
                                """,
                                (new_attempts, job_ts + backoff_ms, last_err, job_ts, jid, owner, lease_token),
                            )
                            conn.commit()
                        finally:
                            conn.close()
                    if cur.rowcount == 0:
                        lease_lost_ids.append(jid)
                        continue
                    retrying_ids.append(jid)
                    if on_job_outcome:
                        on_job_outcome(
                            job,
                            "retrying",
                            {
                                "error": last_err,
                                "attempts": new_attempts,
                                "next_retry_at_ms": job_ts + backoff_ms,
                                "attempts_detail": attempts_detail,
                                "ts_ms": job_ts,
                            },
                        )

        return {
            "ok": True,
            "worker_id": owner,
            "claimed": len(claimed),
            "delivered": delivered_ids,
            "grouped_bundles": grouped_bundles,
            "deferred_quiet_hours": deferred_ids,
            "retrying": retrying_ids,
            "dead_letters": dead_letter_ids,
            "next_recurring": next_recurring_ids,
            "skipped_stale": skipped_stale_ids,
            "lease_lost": lease_lost_ids,
        }

    def acknowledge_job(self, job_id: str, *, now_ms: int | None = None) -> dict[str, Any]:
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    "UPDATE pos_scheduled_jobs SET status = 'acknowledged', delivery_status = 'acknowledged', lease_owner = NULL, lease_token = NULL, lease_expires_at_ms = NULL, updated_at_ms = ? WHERE id = ?",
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
                        lease_owner = NULL, lease_token = NULL, lease_expires_at_ms = NULL, updated_at_ms = ?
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
                    "UPDATE pos_scheduled_jobs SET status = 'cancelled', lease_owner = NULL, lease_token = NULL, lease_expires_at_ms = NULL, updated_at_ms = ? WHERE id = ?",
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
                    """
                    UPDATE pos_scheduled_jobs
                    SET status = 'cancelled', lease_owner = NULL, lease_token = NULL,
                        lease_expires_at_ms = NULL, updated_at_ms = ?
                    WHERE (entity_id = ? OR reminder_id = ?) AND status IN ('queued', 'retrying', 'claimed')
                    """,
                    (ts, str(entity_id), str(entity_id)),
                )
                conn.commit()
                return cur.rowcount
            finally:
                conn.close()

    def cancel_jobs_for_reminder(self, reminder_id: str, *, now_ms: int | None = None) -> int:
        return self.cancel_jobs_for_entity(reminder_id, now_ms=now_ms)

    def has_queued_job_for_reminder(
        self,
        reminder_id: str,
        *,
        min_run_at_ms: int | None = None,
        escalation_step_idx: int | None = 0,
    ) -> bool:
        """Return True if at least one queued job already exists for this reminder."""
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                clauses = ["(reminder_id = ? OR entity_id = ?)", "status = 'queued'"]
                params: list[Any] = [str(reminder_id), str(reminder_id)]
                if min_run_at_ms is not None:
                    clauses.append("run_at_ms >= ?")
                    params.append(int(min_run_at_ms))
                if escalation_step_idx is not None:
                    clauses.append("escalation_step_idx = ?")
                    params.append(int(escalation_step_idx))
                row = conn.execute(
                    f"SELECT 1 FROM pos_scheduled_jobs WHERE {' AND '.join(clauses)} LIMIT 1",
                    tuple(params),
                ).fetchone()
                return row is not None
            finally:
                conn.close()

    def cancel_occurrence_jobs_for_reminder(
        self,
        reminder_id: str,
        *,
        preserve_future_after_ms: int | None = None,
        now_ms: int | None = None,
    ) -> int:
        """
        Cancel escalation/retry/current-occurrence jobs for a reminder while preserving
        any future step-0 recurring occurrence scheduled strictly after `preserve_future_after_ms`.
        """
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                if preserve_future_after_ms is not None:
                    cur = conn.execute(
                        """
                        UPDATE pos_scheduled_jobs
                        SET status = 'cancelled', lease_owner = NULL, lease_token = NULL,
                            lease_expires_at_ms = NULL, updated_at_ms = ?
                        WHERE (entity_id = ? OR reminder_id = ?)
                          AND status IN ('queued', 'retrying', 'claimed')
                          AND (escalation_step_idx > 0 OR run_at_ms <= ?)
                        """,
                        (ts, str(reminder_id), str(reminder_id), int(preserve_future_after_ms)),
                    )
                else:
                    cur = conn.execute(
                        """
                        UPDATE pos_scheduled_jobs
                        SET status = 'cancelled', lease_owner = NULL, lease_token = NULL,
                            lease_expires_at_ms = NULL, updated_at_ms = ?
                        WHERE (entity_id = ? OR reminder_id = ?)
                          AND status IN ('queued', 'retrying', 'claimed')
                        """,
                        (ts, str(reminder_id), str(reminder_id)),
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
                    "SELECT job_id, entity_id, requeued_at_ms FROM pos_scheduler_dead_letters WHERE id = ?",
                    (dlq_id,),
                ).fetchone()
                if not row:
                    conn.rollback()
                    return {"ok": False, "error": f"Dead-letter entry '{dlq_id}' not found."}
                jid, entity_id, already_requeued = row[0], row[1], row[2]
                if already_requeued is not None:
                    conn.rollback()
                    return {"ok": False, "error": f"Dead-letter entry '{dlq_id}' was already requeued."}
                cur = conn.execute(
                    """
                    UPDATE pos_scheduled_jobs
                    SET status = 'queued', delivery_status = 'queued', attempts = 0, run_at_ms = ?,
                        lease_owner = NULL, lease_token = NULL, lease_expires_at_ms = NULL,
                        last_error = NULL, updated_at_ms = ?
                    WHERE id = ? AND status = 'dead_letter'
                    """,
                    (ts, ts, jid),
                )
                if cur.rowcount == 0:
                    conn.rollback()
                    return {"ok": False, "error": f"Job '{jid}' is no longer in dead_letter state."}
                conn.execute(
                    "UPDATE pos_scheduler_dead_letters SET requeued_at_ms = ? WHERE id = ? AND requeued_at_ms IS NULL",
                    (ts, dlq_id),
                )
                conn.commit()
                return {"ok": True, "dlq_id": dlq_id, "job_id": jid, "entity_id": entity_id, "status": "queued"}
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def list_dead_letters(self, *, include_requeued: bool = False, limit: int = 50) -> list[dict[str, Any]]:
        self.ensure_schema()
        sql = "SELECT id, job_id, job_type, entity_id, payload_json, attempts, last_error, failed_at_ms, requeued_at_ms FROM pos_scheduler_dead_letters"
        if not include_requeued:
            sql += " WHERE requeued_at_ms IS NULL"
        sql += " ORDER BY failed_at_ms DESC LIMIT ?"
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(sql, (max(1, min(200, int(limit))),)).fetchall()
                return [
                    {
                        "id": r[0],
                        "job_id": r[1],
                        "job_type": r[2],
                        "entity_id": r[3],
                        "payload": json.loads(r[4] or "{}"),
                        "attempts": r[5],
                        "last_error": r[6],
                        "failed_at_ms": r[7],
                        "requeued_at_ms": r[8],
                    }
                    for r in rows
                ]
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
                next_run = conn.execute(
                    "SELECT MIN(run_at_ms) FROM pos_scheduled_jobs WHERE status IN ('queued', 'retrying') AND run_at_ms > ?",
                    (ts,),
                ).fetchone()[0]
                dlq_open = conn.execute(
                    "SELECT COUNT(*) FROM pos_scheduler_dead_letters WHERE requeued_at_ms IS NULL"
                ).fetchone()[0]
                recent_err_rows = conn.execute(
                    """
                    SELECT id, job_type, entity_id, last_error, updated_at_ms
                    FROM pos_scheduled_jobs
                    WHERE last_error IS NOT NULL AND last_error != ''
                    ORDER BY updated_at_ms DESC LIMIT 10
                    """
                ).fetchall()
                return {
                    "ok": True,
                    "worker_id": self.worker_id,
                    "counts": counts,
                    "overdue_pending": int(overdue),
                    "next_run_at_ms": int(next_run) if next_run is not None else None,
                    "open_dead_letters": int(dlq_open),
                    "recent_errors": [
                        {
                            "job_id": r[0],
                            "job_type": r[1],
                            "entity_id": r[2],
                            "error": r[3],
                            "updated_at_ms": r[4],
                        }
                        for r in recent_err_rows
                    ],
                }
            finally:
                conn.close()
