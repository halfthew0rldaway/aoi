"""Isolated SQLite storage for the Bug Bounty Research Engine.

Keeps ALL bug bounty records strictly inside `<workspace>/bugbounty/bugbounty.db`.
Never touches `personal_os.db`, `aoi_learning.db`, `second_brain.db`, or `intel_brain.db`.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Any

from bugbounty.core.models import utc_now_iso
from bugbounty.core.redaction import redact_value


SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS programs (
    id TEXT PRIMARY KEY,
    platform TEXT NOT NULL,
    handle TEXT NOT NULL,
    name TEXT NOT NULL,
    url TEXT DEFAULT '',
    program_type TEXT DEFAULT 'vdp',
    safe_harbor INTEGER DEFAULT 0,
    reward_min INTEGER DEFAULT 0,
    reward_max INTEGER DEFAULT 0,
    currency TEXT DEFAULT 'USD',
    eligibility TEXT DEFAULT 'open',
    in_scope_json TEXT DEFAULT '[]',
    out_of_scope_json TEXT DEFAULT '[]',
    exclusions_json TEXT DEFAULT '[]',
    automation_policy TEXT DEFAULT 'passive_only',
    rate_limit_rps REAL DEFAULT 2.0,
    disclosure_policy TEXT DEFAULT 'coordinated_only',
    source_url TEXT DEFAULT '',
    status TEXT DEFAULT 'review_required',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(platform, handle)
);

CREATE TABLE IF NOT EXISTS policy_snapshots (
    id TEXT PRIMARY KEY,
    program_id TEXT NOT NULL,
    version_hash TEXT NOT NULL,
    raw_policy TEXT NOT NULL,
    parsed_json TEXT NOT NULL,
    ambiguities_json TEXT DEFAULT '[]',
    source_url TEXT DEFAULT '',
    captured_at TEXT NOT NULL,
    FOREIGN KEY(program_id) REFERENCES programs(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS authorizations (
    program_id TEXT PRIMARY KEY,
    authorized INTEGER DEFAULT 0,
    active_testing_approved INTEGER DEFAULT 0,
    approved_by TEXT DEFAULT '',
    approved_at TEXT DEFAULT '',
    expires_at TEXT DEFAULT '',
    allowed_methods_json TEXT DEFAULT '["GET","HEAD","OPTIONS"]',
    max_requests_per_second REAL DEFAULT 2.0,
    required_headers_json TEXT DEFAULT '{}',
    stop_conditions_json TEXT DEFAULT '[]',
    notes TEXT DEFAULT '',
    updated_at TEXT NOT NULL,
    FOREIGN KEY(program_id) REFERENCES programs(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS assets (
    id TEXT PRIMARY KEY,
    program_id TEXT NOT NULL,
    value TEXT NOT NULL,
    asset_type TEXT DEFAULT 'web',
    in_scope INTEGER DEFAULT 0,
    technologies_json TEXT DEFAULT '[]',
    endpoints_json TEXT DEFAULT '[]',
    classification_json TEXT DEFAULT '{}',
    source TEXT DEFAULT 'manual',
    discovered_at TEXT NOT NULL,
    UNIQUE(program_id, value),
    FOREIGN KEY(program_id) REFERENCES programs(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS research_sessions (
    id TEXT PRIMARY KEY,
    program_id TEXT NOT NULL,
    title TEXT NOT NULL,
    stage TEXT DEFAULT 'discovery',
    status TEXT DEFAULT 'active',
    summary TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY(program_id) REFERENCES programs(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS scan_runs (
    id TEXT PRIMARY KEY,
    program_id TEXT NOT NULL,
    session_id TEXT DEFAULT '',
    mode TEXT NOT NULL,
    target_asset TEXT NOT NULL,
    status TEXT NOT NULL,
    request_count INTEGER DEFAULT 0,
    stop_reason TEXT DEFAULT '',
    results_json TEXT DEFAULT '[]',
    created_at TEXT NOT NULL,
    FOREIGN KEY(program_id) REFERENCES programs(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS findings (
    id TEXT PRIMARY KEY,
    program_id TEXT NOT NULL,
    asset TEXT NOT NULL,
    title TEXT NOT NULL,
    vuln_class TEXT NOT NULL,
    severity TEXT DEFAULT 'medium',
    status TEXT DEFAULT 'candidate',
    confidence TEXT DEFAULT 'low',
    fingerprint TEXT NOT NULL,
    summary TEXT DEFAULT '',
    expected_behavior TEXT DEFAULT '',
    actual_behavior TEXT DEFAULT '',
    repro_steps_json TEXT DEFAULT '[]',
    impact TEXT DEFAULT '',
    remediation TEXT DEFAULT '',
    source_engine TEXT DEFAULT 'manual',
    lesson_id TEXT DEFAULT '',
    reward_amount INTEGER DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(program_id, fingerprint),
    FOREIGN KEY(program_id) REFERENCES programs(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS evidence (
    id TEXT PRIMARY KEY,
    finding_id TEXT NOT NULL,
    program_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    label TEXT NOT NULL,
    content_redacted TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    provenance_json TEXT DEFAULT '{}',
    created_at TEXT NOT NULL,
    FOREIGN KEY(finding_id) REFERENCES findings(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS reports (
    id TEXT PRIMARY KEY,
    finding_id TEXT NOT NULL,
    program_id TEXT NOT NULL,
    title TEXT NOT NULL,
    platform TEXT NOT NULL,
    severity TEXT NOT NULL,
    status TEXT DEFAULT 'draft',
    markdown_body TEXT NOT NULL,
    redaction_verified INTEGER DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY(finding_id) REFERENCES findings(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS learning_progress (
    lesson_id TEXT PRIMARY KEY,
    status TEXT DEFAULT 'not_started',
    notes TEXT DEFAULT '',
    quiz_score INTEGER DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS finding_status_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    finding_id TEXT NOT NULL,
    from_status TEXT NOT NULL,
    to_status TEXT NOT NULL,
    confidence TEXT DEFAULT '',
    actor TEXT DEFAULT 'owner',
    note TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    FOREIGN KEY(finding_id) REFERENCES findings(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS research_jobs (
    id TEXT PRIMARY KEY,
    program_id TEXT NOT NULL,
    job_type TEXT NOT NULL,
    idempotency_key TEXT NOT NULL UNIQUE,
    status TEXT DEFAULT 'queued',
    attempts INTEGER DEFAULT 0,
    max_attempts INTEGER DEFAULT 3,
    priority INTEGER DEFAULT 50,
    timeout_seconds INTEGER DEFAULT 30,
    lease_owner TEXT DEFAULT '',
    lease_expires_at TEXT DEFAULT '',
    next_run_at TEXT DEFAULT '',
    payload_json TEXT DEFAULT '{}',
    result_json TEXT DEFAULT '{}',
    last_error TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY(program_id) REFERENCES programs(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS bb_llm_usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    model TEXT DEFAULT '',
    provider_source TEXT DEFAULT '',
    prompt_tokens INTEGER DEFAULT 0,
    completion_tokens INTEGER DEFAULT 0,
    total_tokens INTEGER DEFAULT 0,
    latency_ms INTEGER DEFAULT 0,
    cached INTEGER DEFAULT 0,
    ok INTEGER DEFAULT 1,
    error TEXT DEFAULT '',
    response_text TEXT DEFAULT '',
    day_bucket TEXT NOT NULL,
    month_bucket TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS bb_notifications (
    id TEXT PRIMARY KEY,
    dedup_key TEXT NOT NULL UNIQUE,
    severity TEXT DEFAULT 'info',
    category TEXT NOT NULL,
    title TEXT NOT NULL,
    what_happened TEXT NOT NULL,
    why_it_matters TEXT DEFAULT '',
    completed_summary TEXT DEFAULT '',
    action_required TEXT NOT NULL,
    link_tab TEXT DEFAULT 'overview',
    program_id TEXT DEFAULT '',
    finding_id TEXT DEFAULT '',
    acknowledged INTEGER DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    program_id TEXT DEFAULT '',
    action TEXT NOT NULL,
    target TEXT DEFAULT '',
    actor TEXT NOT NULL,
    allowed INTEGER NOT NULL,
    reason TEXT NOT NULL,
    metadata_json TEXT DEFAULT '{}',
    created_at TEXT NOT NULL
);
"""


class BugBountyStore:
    """Thread-safe isolated SQLite store strictly scoped to bug bounty research."""

    def __init__(self, workspace_dir: Path | str, db_filename: str = "bugbounty.db") -> None:
        self.root_dir = Path(workspace_dir) / "bugbounty"
        self.evidence_dir = self.root_dir / "evidence"
        self.reports_dir = self.root_dir / "reports"
        self.db_path = self.root_dir / db_filename
        self._lock = threading.RLock()
        self._initialized = False

    def ensure_init(self) -> None:
        with self._lock:
            if self._initialized and self.db_path.is_file():
                return
            self.root_dir.mkdir(parents=True, exist_ok=True)
            self.evidence_dir.mkdir(parents=True, exist_ok=True)
            self.reports_dir.mkdir(parents=True, exist_ok=True)
            with sqlite3.connect(self.db_path) as conn:
                conn.executescript(SCHEMA_SQL)
                self._run_migrations(conn)
                conn.commit()
            self._initialized = True

    def _run_migrations(self, conn: sqlite3.Connection) -> None:
        """Idempotent additive migrations preserving all existing rows."""
        self._ensure_column(conn, "findings", "reviewer_notes", "TEXT DEFAULT ''")
        self._ensure_column(conn, "findings", "proven_impact", "TEXT DEFAULT ''")
        self._ensure_column(conn, "findings", "theoretical_impact", "TEXT DEFAULT ''")
        self._ensure_column(conn, "findings", "session_id", "TEXT DEFAULT ''")
        self._ensure_column(conn, "findings", "prerequisites", "TEXT DEFAULT ''")

        self._ensure_column(conn, "evidence", "session_id", "TEXT DEFAULT ''")
        self._ensure_column(conn, "evidence", "target", "TEXT DEFAULT ''")
        self._ensure_column(conn, "evidence", "description", "TEXT DEFAULT ''")
        self._ensure_column(conn, "evidence", "mime_type", "TEXT DEFAULT 'text/plain'")
        self._ensure_column(conn, "evidence", "file_size", "INTEGER DEFAULT 0")
        self._ensure_column(conn, "evidence", "storage_relpath", "TEXT DEFAULT ''")
        self._ensure_column(conn, "evidence", "deleted_at", "TEXT DEFAULT ''")

        self._ensure_column(conn, "research_jobs", "priority", "INTEGER DEFAULT 50")
        self._ensure_column(conn, "research_jobs", "timeout_seconds", "INTEGER DEFAULT 30")
        self._ensure_column(conn, "research_jobs", "lease_owner", "TEXT DEFAULT ''")
        self._ensure_column(conn, "research_jobs", "lease_expires_at", "TEXT DEFAULT ''")
        self._ensure_column(conn, "research_jobs", "next_run_at", "TEXT DEFAULT ''")

    @staticmethod
    def _ensure_column(conn: sqlite3.Connection, table: str, column: str, col_def: str) -> None:
        cols = {row[1] for row in conn.execute(f"PRAGMA table_info({table});").fetchall()}
        if column not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {col_def};")

    def connect(self) -> sqlite3.Connection:
        self.ensure_init()
        conn = sqlite3.connect(self.db_path, timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=15000;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def backup_to(self, dest_path: Path | str) -> Path:
        """Safe online SQLite backup using sqlite3.Connection.backup()."""
        dest = Path(dest_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        with self._lock, self.connect() as src:
            with sqlite3.connect(dest) as target:
                src.backup(target)
        return dest

    def restore_from(self, backup_path: Path | str) -> None:
        """Restore isolated database from a verified SQLite backup file."""
        src_path = Path(backup_path)
        if not src_path.is_file():
            raise FileNotFoundError(f"Backup file not found: {src_path}")
        with self._lock:
            self.root_dir.mkdir(parents=True, exist_ok=True)
            with sqlite3.connect(src_path) as src:
                integrity = src.execute("PRAGMA integrity_check;").fetchone()
                if not integrity or integrity[0] != "ok":
                    raise ValueError(f"Backup integrity check failed: {integrity}")
                with sqlite3.connect(self.db_path) as dst:
                    src.backup(dst)
            self._initialized = True

    def log_audit(
        self,
        *,
        action: str,
        allowed: bool,
        reason: str,
        actor: str = "system",
        program_id: str = "",
        target: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> None:
        safe_meta = redact_value(metadata or {})
        with self._lock, self.connect() as conn:
            conn.execute(
                """
                INSERT INTO audit_log (program_id, action, target, actor, allowed, reason, metadata_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    program_id,
                    action,
                    target,
                    actor,
                    1 if allowed else 0,
                    str(redact_value(reason)),
                    json.dumps(safe_meta),
                    utc_now_iso(),
                ),
            )
            conn.commit()

    def list_audit(self, program_id: str = "", limit: int = 100) -> list[dict[str, Any]]:
        capped = max(1, min(int(limit), 500))
        with self._lock, self.connect() as conn:
            if program_id:
                rows = conn.execute(
                    "SELECT * FROM audit_log WHERE program_id = ? ORDER BY id DESC LIMIT ?",
                    (program_id, capped),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM audit_log ORDER BY id DESC LIMIT ?",
                    (capped,),
                ).fetchall()
        return [
            {
                "id": r["id"],
                "program_id": r["program_id"],
                "action": r["action"],
                "target": r["target"],
                "actor": r["actor"],
                "allowed": bool(r["allowed"]),
                "reason": r["reason"],
                "metadata": json.loads(r["metadata_json"] or "{}"),
                "created_at": r["created_at"],
            }
            for r in rows
        ]
