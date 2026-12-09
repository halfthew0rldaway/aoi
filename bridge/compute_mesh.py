"""AOI Hybrid Compute Mesh & Persistent Workload Queue (SQLite-backed, Opt-In, Lease-Secured)."""

from __future__ import annotations

import json
import hashlib
import hmac
import re
import secrets
import sqlite3
import threading
import time
import uuid
from contextlib import closing, contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

WIB = timezone(timedelta(hours=7))

ALLOWED_JOB_TYPES = frozenset({
    "embed_batch",
    "rerank_batch",
    "semantic_dedup",
    "ocr_chunk",
    "intel_classify",
})
CAMPUS_JOB = "kulon_sync"
CAMPUS_WORKER_ID = re.compile(r"campus-[a-z0-9-]{1,56}")
CAMPUS_FAILURES = {"reauth_required", "crawler_unavailable", "campus_unreachable", "resource_paused", "sync_timeout"}

ALLOWED_PROFILES = frozenset({"disabled", "eco", "balanced", "performance"})
ALLOWED_SCOPES = frozenset({"session", "15m", "30m", "1h", "manual"})
SCOPE_DURATION_SEC: dict[str, int] = {
    "session": 90,   # Renewed by active browser/UI heartbeat; expires in 90s if tab closes/crashes
    "15m": 15 * 60,
    "30m": 30 * 60,
    "1h": 60 * 60,
    "manual": 12 * 60 * 60,
}

PAUSED_WORKER_STATES = frozenset({
    "paused_gaming",
    "paused_thermal",
    "paused_memory",
    "paused_battery",
    "paused_foreground_gpu",
    "offline",
    "revoked",
})


def _now_wib_str() -> str:
    return datetime.now(WIB).strftime("%Y-%m-%d %H:%M:%S WIB")


class ComputeMeshStore:
    """Control-plane SQLite store for optional local compute workers, leases, and jobs."""

    def __init__(self, workspace_dir: Path | str, auto_init: bool = True) -> None:
        self.workspace_dir = Path(workspace_dir)
        self.mem_dir = self.workspace_dir / "memory"
        self.db_path = self.mem_dir / "compute_mesh.db"
        self._lock = threading.RLock()
        self._schema_ready = False
        if auto_init:
            self.ensure_schema()

    def _connect(self) -> sqlite3.Connection:
        self.mem_dir.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path, timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    def ensure_schema(self) -> None:
        if self._schema_ready:
            return
        with self._lock:
            if self._schema_ready:
                return
            conn = self._connect()
            try:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS mesh_workers (
                        worker_id TEXT PRIMARY KEY,
                        device_name TEXT NOT NULL,
                        platform TEXT NOT NULL,
                        arch TEXT NOT NULL DEFAULT '',
                        cpu_model TEXT NOT NULL DEFAULT '',
                        cpu_cores INTEGER NOT NULL DEFAULT 0,
                        ram_total_mb INTEGER NOT NULL DEFAULT 0,
                        gpu_name TEXT NOT NULL DEFAULT '',
                        gpu_vram_total_mb INTEGER NOT NULL DEFAULT 0,
                        capabilities_json TEXT NOT NULL DEFAULT '[]',
                        status TEXT NOT NULL DEFAULT 'standby',
                        profile TEXT NOT NULL DEFAULT 'disabled',
                        pause_reason TEXT NOT NULL DEFAULT '',
                        telemetry_json TEXT NOT NULL DEFAULT '{}',
                        last_heartbeat_ts REAL NOT NULL DEFAULT 0,
                        last_heartbeat_at TEXT NOT NULL DEFAULT '',
                        completed_jobs INTEGER NOT NULL DEFAULT 0,
                        failed_jobs INTEGER NOT NULL DEFAULT 0,
                        active_job_id TEXT NOT NULL DEFAULT '',
                        last_execution_provider TEXT NOT NULL DEFAULT '',
                        last_job_ms INTEGER NOT NULL DEFAULT 0
                    );
                    CREATE TABLE IF NOT EXISTS mesh_leases (
                        lease_id TEXT PRIMARY KEY,
                        worker_id TEXT NOT NULL,
                        scope TEXT NOT NULL,
                        profile TEXT NOT NULL,
                        granted_at TEXT NOT NULL,
                        expires_at_ts REAL NOT NULL,
                        last_renewed_ts REAL NOT NULL,
                        revoked INTEGER NOT NULL DEFAULT 0,
                        revoke_reason TEXT NOT NULL DEFAULT ''
                    );
                    CREATE TABLE IF NOT EXISTS mesh_jobs (
                        job_id TEXT PRIMARY KEY,
                        job_type TEXT NOT NULL,
                        priority INTEGER NOT NULL DEFAULT 3,
                        payload_json TEXT NOT NULL DEFAULT '{}',
                        dedup_key TEXT,
                        status TEXT NOT NULL DEFAULT 'queued',
                        assigned_worker_id TEXT,
                        lease_token TEXT NOT NULL DEFAULT '',
                        lease_until_ts REAL NOT NULL DEFAULT 0,
                        attempts INTEGER NOT NULL DEFAULT 0,
                        max_attempts INTEGER NOT NULL DEFAULT 3,
                        result_json TEXT,
                        error TEXT,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_mesh_jobs_status_pri
                        ON mesh_jobs(status, priority, created_at);
                    CREATE INDEX IF NOT EXISTS idx_mesh_jobs_dedup
                        ON mesh_jobs(dedup_key);
                    CREATE TABLE IF NOT EXISTS mesh_audit (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        event_type TEXT NOT NULL,
                        actor TEXT NOT NULL DEFAULT 'system',
                        detail TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS mesh_campus_credentials (
                        worker_id TEXT PRIMARY KEY,
                        token_hash TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS mesh_campus_snapshot (
                        id INTEGER PRIMARY KEY CHECK (id = 1),
                        snapshot_json TEXT NOT NULL
                    );
                    """
                )
                w_cols = {r[1] for r in conn.execute("PRAGMA table_info(mesh_workers)").fetchall()}
                for col, ddl in (
                    ("active_job_id", "TEXT NOT NULL DEFAULT ''"),
                    ("last_execution_provider", "TEXT NOT NULL DEFAULT ''"),
                    ("last_job_ms", "INTEGER NOT NULL DEFAULT 0"),
                ):
                    if col not in w_cols:
                        conn.execute(f"ALTER TABLE mesh_workers ADD COLUMN {col} {ddl}")
                j_cols = {r[1] for r in conn.execute("PRAGMA table_info(mesh_jobs)").fetchall()}
                if "lease_token" not in j_cols:
                    conn.execute("ALTER TABLE mesh_jobs ADD COLUMN lease_token TEXT NOT NULL DEFAULT ''")
                conn.commit()
                self._schema_ready = True
            finally:
                conn.close()

    def _audit(self, conn: sqlite3.Connection, event_type: str, actor: str, detail: str) -> None:
        conn.execute(
            "INSERT INTO mesh_audit (event_type, actor, detail, created_at) VALUES (?, ?, ?, ?)",
            (event_type[:48], actor[:64], detail[:400], _now_wib_str()),
        )
        conn.execute(
            "DELETE FROM mesh_audit WHERE id NOT IN (SELECT id FROM mesh_audit ORDER BY id DESC LIMIT 250)"
        )

    def register_worker(self, info: dict[str, Any]) -> dict[str, Any]:
        self.ensure_schema()
        worker_id = str(info.get("worker_id") or "").strip()[:64]
        if not worker_id:
            raise ValueError("worker_id is required")
        caps = [c for c in (info.get("capabilities") or []) if c in ALLOWED_JOB_TYPES | {CAMPUS_JOB}]
        now_ts = time.time()
        now_str = _now_wib_str()

        with self._lock:
            conn = self._connect()
            try:
                existing = conn.execute(
                    "SELECT status, profile, completed_jobs, failed_jobs FROM mesh_workers WHERE worker_id = ?",
                    (worker_id,),
                ).fetchone()
                # Always stay standby/disabled unless an active non-expired lease exists
                status = "standby"
                profile = "disabled"
                if existing and existing["profile"] in ALLOWED_PROFILES:
                    lease = conn.execute(
                        "SELECT 1 FROM mesh_leases WHERE worker_id = ? AND revoked = 0 AND expires_at_ts > ?",
                        (worker_id, now_ts),
                    ).fetchone()
                    if lease:
                        profile = existing["profile"]
                        status = "authorized" if profile != "disabled" else "standby"

                conn.execute(
                    """
                    INSERT OR REPLACE INTO mesh_workers (
                        worker_id, device_name, platform, arch, cpu_model, cpu_cores,
                        ram_total_mb, gpu_name, gpu_vram_total_mb, capabilities_json,
                        status, profile, pause_reason, telemetry_json,
                        last_heartbeat_ts, last_heartbeat_at, completed_jobs, failed_jobs
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        worker_id,
                        str(info.get("device_name") or worker_id)[:80],
                        str(info.get("platform") or "unknown")[:40],
                        str(info.get("arch") or "")[:32],
                        str(info.get("cpu_model") or "")[:100],
                        int(info.get("cpu_cores") or 0),
                        int(info.get("ram_total_mb") or 0),
                        str(info.get("gpu_name") or "")[:100],
                        int(info.get("gpu_vram_total_mb") or 0),
                        json.dumps(caps),
                        status,
                        profile,
                        "",
                        json.dumps(info.get("telemetry") or {}),
                        now_ts,
                        now_str,
                        int(existing["completed_jobs"]) if existing else 0,
                        int(existing["failed_jobs"]) if existing else 0,
                    ),
                )
                self._audit(conn, "worker_register", worker_id, f"Registered {info.get('device_name', worker_id)} caps={caps}")
                conn.commit()
                row = conn.execute("SELECT * FROM mesh_workers WHERE worker_id = ?", (worker_id,)).fetchone()
                return self._row_to_worker(row, now_ts)
            finally:
                conn.close()

    def heartbeat_worker(
        self,
        worker_id: str,
        *,
        telemetry: dict[str, Any] | None = None,
        status_override: str | None = None,
        pause_reason: str = "",
    ) -> dict[str, Any]:
        self.ensure_schema()
        now_ts = time.time()
        now_str = _now_wib_str()
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM mesh_workers WHERE worker_id = ?", (worker_id,)).fetchone()
                if not row:
                    raise ValueError(f"Unknown worker: {worker_id}")
                lease = conn.execute(
                    "SELECT * FROM mesh_leases WHERE worker_id = ? AND revoked = 0 AND expires_at_ts > ? ORDER BY granted_at DESC LIMIT 1",
                    (worker_id, now_ts),
                ).fetchone()

                next_profile = row["profile"] if lease else "disabled"
                next_status = "standby"
                if lease and next_profile != "disabled":
                    if status_override in PAUSED_WORKER_STATES or status_override == "throttled":
                        next_status = status_override
                    else:
                        next_status = "authorized"

                conn.execute(
                    """
                    UPDATE mesh_workers
                    SET telemetry_json = ?, status = ?, profile = ?, pause_reason = ?,
                        last_heartbeat_ts = ?, last_heartbeat_at = ?
                    WHERE worker_id = ?
                    """,
                    (
                        json.dumps(telemetry if telemetry is not None else json.loads(row["telemetry_json"] or "{}")),
                        next_status,
                        next_profile,
                        pause_reason[:160],
                        now_ts,
                        now_str,
                        worker_id,
                    ),
                )
                conn.commit()
                updated = conn.execute("SELECT * FROM mesh_workers WHERE worker_id = ?", (worker_id,)).fetchone()
                return self._row_to_worker(updated, now_ts)
            finally:
                conn.close()

    def authorize_worker(
        self,
        worker_id: str,
        *,
        scope: str = "session",
        profile: str = "eco",
    ) -> dict[str, Any]:
        self.ensure_schema()
        if scope not in ALLOWED_SCOPES:
            raise ValueError(f"Invalid scope: {scope}")
        if profile not in ALLOWED_PROFILES or profile == "disabled":
            raise ValueError(f"Invalid active profile: {profile}")

        now_ts = time.time()
        ttl = SCOPE_DURATION_SEC[scope]
        lease_id = f"lease_{uuid.uuid4().hex[:12]}"

        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM mesh_workers WHERE worker_id = ?", (worker_id,)).fetchone()
                if not row:
                    raise ValueError(f"Worker not registered: {worker_id}")
                conn.execute(
                    "UPDATE mesh_leases SET revoked = 1, revoke_reason = 'superseded' WHERE worker_id = ? AND revoked = 0",
                    (worker_id,),
                )
                conn.execute(
                    """
                    INSERT INTO mesh_leases (lease_id, worker_id, scope, profile, granted_at, expires_at_ts, last_renewed_ts, revoked)
                    VALUES (?, ?, ?, ?, ?, ?, ?, 0)
                    """,
                    (lease_id, worker_id, scope, profile, _now_wib_str(), now_ts + ttl, now_ts),
                )
                conn.execute(
                    "UPDATE mesh_workers SET status = 'authorized', profile = ?, pause_reason = '' WHERE worker_id = ?",
                    (profile, worker_id),
                )
                self._audit(conn, "authorize", worker_id, f"scope={scope} profile={profile} ttl={ttl}s")
                conn.commit()
                return {
                    "ok": True,
                    "lease_id": lease_id,
                    "worker_id": worker_id,
                    "scope": scope,
                    "profile": profile,
                    "expires_in_sec": ttl,
                }
            finally:
                conn.close()

    def renew_session_lease(self, worker_id: str) -> dict[str, Any]:
        self.ensure_schema()
        now_ts = time.time()
        with self._lock:
            conn = self._connect()
            try:
                lease = conn.execute(
                    "SELECT * FROM mesh_leases WHERE worker_id = ? AND revoked = 0 AND expires_at_ts > ? ORDER BY granted_at DESC LIMIT 1",
                    (worker_id, now_ts),
                ).fetchone()
                if not lease:
                    return {"ok": False, "active": False}
                if lease["scope"] == "session":
                    conn.execute(
                        "UPDATE mesh_leases SET expires_at_ts = ?, last_renewed_ts = ? WHERE lease_id = ?",
                        (now_ts + SCOPE_DURATION_SEC["session"], now_ts, lease["lease_id"]),
                    )
                    conn.commit()
                return {"ok": True, "active": True, "lease_id": lease["lease_id"], "profile": lease["profile"]}
            finally:
                conn.close()

    def _release_worker_jobs(self, conn: sqlite3.Connection, worker_id: str, reason: str) -> None:
        conn.execute(
            """UPDATE mesh_jobs SET status = CASE WHEN attempts >= max_attempts THEN 'dead_letter' ELSE 'queued' END,
               assigned_worker_id = NULL, lease_token = '', lease_until_ts = 0, error = ?, updated_at = ?
               WHERE assigned_worker_id = ? AND status = 'leased'""",
            (reason, _now_wib_str(), worker_id),
        )
        conn.execute("UPDATE mesh_workers SET active_job_id = '' WHERE worker_id = ?", (worker_id,))

    def _expire_jobs(self, conn: sqlite3.Connection, now: float) -> None:
        conn.execute(
            """UPDATE mesh_jobs SET status = CASE WHEN attempts >= max_attempts THEN 'dead_letter' ELSE 'queued' END,
               assigned_worker_id = NULL, lease_token = '', lease_until_ts = 0, error = 'lease_expired', updated_at = ?
               WHERE status = 'leased' AND (lease_until_ts <= ? OR NOT EXISTS (
                   SELECT 1 FROM mesh_leases WHERE worker_id = mesh_jobs.assigned_worker_id
                   AND revoked = 0 AND expires_at_ts > ?
               ))""",
            (_now_wib_str(), now, now),
        )
        conn.execute(
            """UPDATE mesh_workers SET active_job_id = '' WHERE active_job_id != '' AND NOT EXISTS (
               SELECT 1 FROM mesh_jobs WHERE job_id = mesh_workers.active_job_id AND status = 'leased'
                  AND assigned_worker_id = mesh_workers.worker_id)"""
        )

    def set_campus_credential(self, worker_id: str, *, revoke: bool = False) -> str | None:
        if not CAMPUS_WORKER_ID.fullmatch(worker_id):
            raise ValueError("Use a campus- worker ID containing lowercase letters, numbers or hyphens")
        self.ensure_schema()
        token = None if revoke else secrets.token_urlsafe(32)
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            if token is None:
                conn.execute("DELETE FROM mesh_campus_credentials WHERE worker_id = ?", (worker_id,))
            else:
                conn.execute("INSERT OR REPLACE INTO mesh_campus_credentials VALUES (?, ?)",
                             (worker_id, hashlib.sha256(token.encode()).hexdigest()))
            conn.execute("UPDATE mesh_leases SET revoked = 1, revoke_reason = 'credential_changed' WHERE worker_id = ?", (worker_id,))
            conn.execute("UPDATE mesh_workers SET status = 'standby', profile = 'disabled' WHERE worker_id = ?", (worker_id,))
            self._release_worker_jobs(conn, worker_id, "credential_changed")
            self._audit(conn, "campus_credential_revoked" if revoke else "campus_credential_issued", worker_id, "")
        return token

    def verify_campus_credential(self, worker_id: str, token: str) -> bool:
        if not CAMPUS_WORKER_ID.fullmatch(worker_id) or len(token) != 43:
            return False
        self.ensure_schema()
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT token_hash FROM mesh_campus_credentials WHERE worker_id = ?", (worker_id,)).fetchone()
        return bool(row and hmac.compare_digest(row["token_hash"], hashlib.sha256(token.encode()).hexdigest()))

    def campus_is_configured(self) -> bool:
        self.ensure_schema()
        with closing(self._connect()) as conn:
            return conn.execute("SELECT 1 FROM mesh_campus_credentials LIMIT 1").fetchone() is not None

    def get_campus_snapshot(self) -> dict[str, Any] | None:
        if not self.db_path.is_file():
            return None
        self.ensure_schema()
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT snapshot_json FROM mesh_campus_snapshot WHERE id = 1").fetchone()
        return json.loads(row["snapshot_json"]) if row else None

    def cancel_campus_job(self) -> bool:
        self.ensure_schema()
        with self._lock, closing(self._connect()) as conn, conn:
            count = conn.execute(
                """UPDATE mesh_jobs SET status = 'cancelled', error = 'user_cancelled',
                   assigned_worker_id = NULL, lease_token = '', lease_until_ts = 0, updated_at = ?
                   WHERE job_type = ? AND status IN ('queued', 'leased')""",
                (_now_wib_str(), CAMPUS_JOB),
            ).rowcount
            self._expire_jobs(conn, time.time())
            return bool(count)

    @contextmanager
    def campus_worker(self, worker_id: str, token: str):
        with self._lock:
            if not self.verify_campus_credential(worker_id, token):
                raise PermissionError("Invalid campus device credential")
            yield

    def revoke_worker(self, worker_id: str, reason: str = "manual_revoke") -> dict[str, Any]:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    "UPDATE mesh_leases SET revoked = 1, revoke_reason = ? WHERE worker_id = ? AND revoked = 0",
                    (reason[:80], worker_id),
                )
                conn.execute(
                    "UPDATE mesh_workers SET status = 'standby', profile = 'disabled', pause_reason = ? WHERE worker_id = ?",
                    (reason[:120], worker_id),
                )
                self._release_worker_jobs(conn, worker_id, reason)
                self._audit(conn, "revoke", worker_id, reason)
                conn.commit()
                return {"ok": True, "worker_id": worker_id, "revoked_leases": cur.rowcount}
            finally:
                conn.close()

    def emergency_stop(self, reason: str = "emergency_stop") -> dict[str, Any]:
        self.ensure_schema()
        now_str = _now_wib_str()
        with self._lock:
            conn = self._connect()
            try:
                cur_l = conn.execute(
                    "UPDATE mesh_leases SET revoked = 1, revoke_reason = ? WHERE revoked = 0",
                    (reason[:80],),
                )
                cur_j = conn.execute(
                    "UPDATE mesh_jobs SET status = 'cancelled', assigned_worker_id = NULL, lease_until_ts = 0, error = ?, updated_at = ? WHERE status IN ('queued', 'leased')",
                    (reason[:120], now_str),
                )
                conn.execute(
                    "UPDATE mesh_workers SET status = 'revoked', profile = 'disabled', active_job_id = '', pause_reason = ?",
                    (reason[:120],),
                )
                self._audit(conn, "emergency_stop", "user", f"revoked_leases={cur_l.rowcount}, cancelled_jobs={cur_j.rowcount}")
                conn.commit()
                return {
                    "ok": True,
                    "revoked_leases": cur_l.rowcount,
                    "cancelled_jobs": cur_j.rowcount,
                    "stopped_at": now_str,
                }
            finally:
                conn.close()

    def enqueue_job(
        self,
        *,
        job_type: str,
        payload: dict[str, Any],
        priority: int = 3,
        dedup_key: str | None = None,
        max_attempts: int = 3,
    ) -> dict[str, Any]:
        self.ensure_schema()
        if job_type not in ALLOWED_JOB_TYPES | {CAMPUS_JOB}:
            raise ValueError(f"Unsupported job_type: {job_type}")
        pri = max(0, min(4, int(priority)))
        now_str = _now_wib_str()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                if job_type == CAMPUS_JOB:
                    existing = conn.execute(
                        "SELECT * FROM mesh_jobs WHERE job_type = ? AND status IN ('queued', 'leased') LIMIT 1",
                        (CAMPUS_JOB,),
                    ).fetchone()
                    if existing:
                        return {"ok": True, "deduped": True, "job": dict(existing)}
                if dedup_key:
                    existing = conn.execute(
                        """SELECT * FROM mesh_jobs WHERE dedup_key = ? AND job_type = ?
                           AND (job_type = 'kulon_sync' OR status IN ('queued', 'leased', 'completed')) LIMIT 1""",
                        (dedup_key, job_type),
                    ).fetchone()
                    if existing:
                        return {"ok": True, "deduped": True, "job": dict(existing)}

                # Enforce bounded queue size (max 200 active queued jobs)
                q_count = conn.execute(
                    "SELECT COUNT(*) AS c FROM mesh_jobs WHERE status IN ('queued', 'leased')"
                ).fetchone()["c"]
                if q_count >= 200:
                    raise ValueError("Compute queue full (200 active jobs); try again later")

                job_id = f"job_{uuid.uuid4().hex[:12]}"
                conn.execute(
                    """
                    INSERT INTO mesh_jobs (
                        job_id, job_type, priority, payload_json, dedup_key, status,
                        attempts, max_attempts, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, 'queued', 0, ?, ?, ?)
                    """,
                    (
                        job_id,
                        job_type,
                        pri,
                        json.dumps(payload, ensure_ascii=False)[:120_000],
                        dedup_key,
                        max(1, min(5, int(max_attempts))),
                        now_str,
                        now_str,
                    ),
                )
                conn.commit()
                row = conn.execute("SELECT * FROM mesh_jobs WHERE job_id = ?", (job_id,)).fetchone()
                return {"ok": True, "deduped": False, "job": dict(row)}
            finally:
                conn.close()

    def claim_next_job(self, worker_id: str, lease_seconds: int = 90) -> dict[str, Any] | None:
        self.ensure_schema()
        now_ts = time.time()
        now_str = _now_wib_str()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                self._expire_jobs(conn, now_ts)
                conn.commit()
                conn.execute("BEGIN IMMEDIATE")
                worker = conn.execute("SELECT * FROM mesh_workers WHERE worker_id = ?", (worker_id,)).fetchone()
                if not worker:
                    return None
                if worker["profile"] == "disabled" or worker["status"] in PAUSED_WORKER_STATES:
                    return None
                if worker["active_job_id"] or float(worker["last_heartbeat_ts"]) <= now_ts - 90:
                    return None

                active_lease = conn.execute(
                    "SELECT 1 FROM mesh_leases WHERE worker_id = ? AND revoked = 0 AND expires_at_ts > ?",
                    (worker_id, now_ts),
                ).fetchone()
                if not active_lease:
                    return None

                caps = set(json.loads(worker["capabilities_json"] or "[]")) & ALLOWED_JOB_TYPES
                if CAMPUS_WORKER_ID.fullmatch(worker_id):
                    telemetry = json.loads(worker["telemetry_json"] or "{}")
                    caps = {CAMPUS_JOB} if telemetry.get("campus_auth") in {"credentials_ready", "authenticated"} else set()
                if not caps:
                    return None

                placeholders = ",".join("?" for _ in caps)
                job = conn.execute(
                    f"""
                    SELECT * FROM mesh_jobs
                    WHERE status = 'queued' AND job_type IN ({placeholders})
                      AND CASE WHEN job_type = ? THEN (
                        COALESCE(json_extract(payload_json, '$.worker_id'), '') IN ('', ?)
                        AND COALESCE(json_extract(payload_json, '$.platform'), '') IN ('', ?)
                      ) ELSE 1 END
                    ORDER BY priority ASC, created_at ASC
                    LIMIT 1
                    """,
                    (*caps, CAMPUS_JOB, worker_id, worker["platform"]),
                ).fetchone()
                if not job:
                    conn.commit()
                    return None

                lease_token = f"tok_{uuid.uuid4().hex[:12]}"
                conn.execute(
                    """
                    UPDATE mesh_jobs
                    SET status = 'leased', assigned_worker_id = ?, lease_token = ?, lease_until_ts = ?,
                        attempts = attempts + 1, updated_at = ?
                    WHERE job_id = ? AND status = 'queued'
                    """,
                    (worker_id, lease_token, now_ts + max(15, min(300, lease_seconds)), now_str, job["job_id"]),
                )
                conn.execute(
                    "UPDATE mesh_workers SET active_job_id = ? WHERE worker_id = ?",
                    (job["job_id"], worker_id),
                )
                conn.commit()
                claimed = conn.execute("SELECT * FROM mesh_jobs WHERE job_id = ?", (job["job_id"],)).fetchone()
                if not claimed:
                    return None
                out = dict(claimed)
                out["payload"] = json.loads(out.get("payload_json") or "{}")
                return out
            finally:
                conn.close()

    def renew_campus_job(self, job_id: str, worker_id: str, lease_token: str) -> bool:
        self.ensure_schema()
        now = time.time()
        with self._lock, closing(self._connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            self._expire_jobs(conn, now)
            renewed = conn.execute(
                """UPDATE mesh_jobs SET lease_until_ts = ?, updated_at = ? WHERE job_id = ?
                   AND job_type = ? AND status = 'leased' AND assigned_worker_id = ? AND lease_token = ?""",
                (now + 45, _now_wib_str(), job_id, CAMPUS_JOB, worker_id, lease_token),
            ).rowcount
            if renewed:
                conn.execute("UPDATE mesh_workers SET last_heartbeat_ts = ?, last_heartbeat_at = ? WHERE worker_id = ?",
                             (now, _now_wib_str(), worker_id))
            return bool(renewed)

    def complete_job(
        self,
        job_id: str,
        worker_id: str,
        *,
        ok: bool,
        lease_token: str | None = None,
        result: dict[str, Any] | None = None,
        error: str | None = None,
        campus_only: bool = False,
    ) -> dict[str, Any]:
        self.ensure_schema()
        now_str = _now_wib_str()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                job = conn.execute("SELECT * FROM mesh_jobs WHERE job_id = ?", (job_id,)).fetchone()
                if not job:
                    raise ValueError(f"Unknown job: {job_id}")
                if campus_only != (job["job_type"] == CAMPUS_JOB):
                    raise ValueError("Incompatible job capability")
                if job["assigned_worker_id"] != worker_id or not lease_token or not hmac.compare_digest(lease_token, job["lease_token"]):
                    raise ValueError("Stale lease_token: job was reassigned or expired")
                if job["status"] == "completed":
                    return {"ok": True, "already_completed": True, "job": dict(job)}
                now = time.time()
                if job["status"] != "leased" or job["lease_until_ts"] <= now or not conn.execute(
                    "SELECT 1 FROM mesh_leases WHERE worker_id = ? AND revoked = 0 AND expires_at_ts > ?",
                    (worker_id, now),
                ).fetchone():
                    raise ValueError("Job is no longer authorized or leased")

                res_dict = dict(result or {})
                if campus_only and ok:
                    snapshot = res_dict.pop("snapshot", None)
                    if not isinstance(snapshot, dict) or not isinstance(snapshot.get("courses"), list):
                        raise ValueError("Expected a campus snapshot with courses")
                    snapshot.pop("user", None)
                    snapshot.pop("new_items", None)
                    snapshot.update(last_synced=now_str, source_worker_id=worker_id)
                    serialized = json.dumps(snapshot, ensure_ascii=False, allow_nan=False)
                    if len(serialized.encode()) > 1_500_000:
                        raise ValueError("Campus snapshot exceeds 1.5 MB")
                    conn.execute("INSERT OR REPLACE INTO mesh_campus_snapshot VALUES (1, ?)", (serialized,))
                    res_dict = {"course_count": len(snapshot["courses"]), "execution_provider": "kulon"}
                if campus_only and not ok:
                    error = error if error in CAMPUS_FAILURES else "worker_error"
                    if error in CAMPUS_FAILURES:
                        worker = conn.execute("SELECT telemetry_json FROM mesh_workers WHERE worker_id = ?", (worker_id,)).fetchone()
                        telemetry = json.loads(worker["telemetry_json"] or "{}")
                        telemetry["campus_auth"] = error
                        conn.execute("UPDATE mesh_workers SET telemetry_json = ? WHERE worker_id = ?", (json.dumps(telemetry), worker_id))
                if ok and job["job_type"] == "embed_batch" and "vectors" in res_dict:
                    vecs = res_dict["vectors"]
                    if not isinstance(vecs, list) or any(
                        not isinstance(v, list) or len(v) != 384 for v in vecs
                    ):
                        raise ValueError("Invalid embed_batch vectors: expected 384-dim lists")

                exec_provider = str(res_dict.get("execution_provider") or "")[:64]
                elapsed_ms = int(res_dict.get("elapsed_ms") or 0)

                if ok:
                    conn.execute(
                        """
                        UPDATE mesh_jobs
                        SET status = 'completed', result_json = ?, error = NULL, lease_until_ts = 0, updated_at = ?
                        WHERE job_id = ?
                        """,
                        (json.dumps(res_dict, ensure_ascii=False)[:250_000], now_str, job_id),
                    )
                    conn.execute(
                        """
                        UPDATE mesh_workers
                        SET completed_jobs = completed_jobs + 1,
                            active_job_id = '',
                            last_execution_provider = CASE WHEN ? != '' THEN ? ELSE last_execution_provider END,
                            last_job_ms = CASE WHEN ? > 0 THEN ? ELSE last_job_ms END
                        WHERE worker_id = ?
                        """,
                        (exec_provider, exec_provider, elapsed_ms, elapsed_ms, worker_id),
                    )
                else:
                    next_status = "dead_letter" if int(job["attempts"]) >= int(job["max_attempts"]) else "queued"
                    conn.execute(
                        """
                        UPDATE mesh_jobs
                        SET status = ?, assigned_worker_id = NULL, lease_token = '', lease_until_ts = 0, error = ?, updated_at = ?
                        WHERE job_id = ?
                        """,
                        (next_status, (error or "worker_error")[:400], now_str, job_id),
                    )
                    conn.execute(
                        "UPDATE mesh_workers SET failed_jobs = failed_jobs + 1, active_job_id = '' WHERE worker_id = ?",
                        (worker_id,),
                    )
                conn.commit()
                updated = conn.execute("SELECT * FROM mesh_jobs WHERE job_id = ?", (job_id,)).fetchone()
                return {"ok": True, "already_completed": False, "job": dict(updated)}
            finally:
                conn.close()

    def _row_to_worker(self, row: sqlite3.Row, now_ts: float) -> dict[str, Any]:
        d = dict(row)
        hb_age = max(0.0, now_ts - float(d.get("last_heartbeat_ts") or 0))
        online = hb_age < 90.0 and float(d.get("last_heartbeat_ts") or 0) > 0
        status = d.get("status") or "standby"
        if not online:
            status = "offline"
        return {
            "worker_id": d["worker_id"],
            "device_name": d["device_name"],
            "platform": d["platform"],
            "arch": d["arch"],
            "cpu_model": d["cpu_model"],
            "cpu_cores": d["cpu_cores"],
            "ram_total_mb": d["ram_total_mb"],
            "gpu_name": d["gpu_name"],
            "gpu_vram_total_mb": d["gpu_vram_total_mb"],
            "capabilities": json.loads(d.get("capabilities_json") or "[]"),
            "status": status,
            "profile": d.get("profile") or "disabled",
            "pause_reason": d.get("pause_reason") or "",
            "telemetry": json.loads(d.get("telemetry_json") or "{}"),
            "online": online,
            "last_heartbeat_at": d.get("last_heartbeat_at") or "",
            "completed_jobs": int(d.get("completed_jobs") or 0),
            "failed_jobs": int(d.get("failed_jobs") or 0),
            "active_job_id": d.get("active_job_id") or "",
            "last_execution_provider": d.get("last_execution_provider") or "",
            "last_job_ms": int(d.get("last_job_ms") or 0),
        }

    def enqueue_diagnostic_job(self) -> dict[str, Any]:
        """Enqueue a small 3-text embedding diagnostic to verify real local acceleration."""
        st = self.get_status()
        if not any(worker["online"] and worker["status"] == "authorized" and "embed_batch" in worker["capabilities"]
                   for worker in st["workers"]):
            raise ValueError("No authorized online worker available for diagnostic")
        return self.enqueue_job(
            job_type="embed_batch",
            priority=1,
            payload={
                "diagnostic": True,
                "model": "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2",
                "texts": [
                    "AOI hybrid compute mesh diagnostic check",
                    "Jadwal kuliah UNDIRA dan cuaca Bekasi",
                    "DeepSeek V4.1 reasoning and DDR5 pricing",
                ],
            },
        )

    def get_status(self) -> dict[str, Any]:
        self.ensure_schema()
        now_ts = time.time()
        with self._lock:
            conn = self._connect()
            try:
                # Expire stale leases automatically
                conn.execute(
                    "UPDATE mesh_leases SET revoked = 1, revoke_reason = 'expired' WHERE revoked = 0 AND expires_at_ts <= ?",
                    (now_ts,),
                )
                self._expire_jobs(conn, now_ts)
                workers = [
                    self._row_to_worker(r, now_ts)
                    for r in conn.execute("SELECT * FROM mesh_workers ORDER BY last_heartbeat_ts DESC").fetchall()
                ]
                active_leases = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT lease_id, worker_id, scope, profile, granted_at, expires_at_ts FROM mesh_leases WHERE revoked = 0 AND expires_at_ts > ?",
                        (now_ts,),
                    ).fetchall()
                ]
                queue_counts = {
                    r["status"]: r["c"]
                    for r in conn.execute("SELECT status, COUNT(*) AS c FROM mesh_jobs GROUP BY status").fetchall()
                }
                recent_jobs = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT job_id, job_type, priority, status, assigned_worker_id, attempts, error, created_at, updated_at FROM mesh_jobs ORDER BY updated_at DESC LIMIT 20"
                    ).fetchall()
                ]
                conn.commit()
            finally:
                conn.close()

        any_active = any(w["online"] and w["profile"] != "disabled" and w["status"] == "authorized" for w in workers)
        return {
            "ok": True,
            "mode": "hybrid_active" if any_active else "cloud_only",
            "workers": workers,
            "active_leases": active_leases,
            "queue_counts": queue_counts,
            "recent_jobs": recent_jobs,
            "checked_at": _now_wib_str(),
        }
