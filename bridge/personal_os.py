"""AOI / Friday Personal Operating System Engine.

Provides unified, SQLite-backed (reusing ops_state.db) situational awareness,
persistent project intelligence, goal/intent tracking, proactive intelligence,
event-driven allowlisted automations, workflow discovery, universal inbox,
research dossiers, study/teaching aids, personal timeline, opt-in ambient
device context, capability discovery, and action dry-run previews.

Designed for 2-vCPU / 4 GB VPS constraints (MemoryMax=960M): zero heavy ML
dependencies, bounded queries, strict allowlists, and deterministic fallbacks.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import subprocess
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

WIB = timezone(timedelta(hours=7))

VALID_STATE_KINDS = frozenset({"confirmed", "last_known", "inferred", "historical", "unknown"})
VALID_DOMAINS = frozenset({"personal", "time", "device", "academic", "work", "dev", "external"})
VALID_GOAL_STATUSES = frozenset({"candidate", "active", "paused", "completed", "dismissed"})
VALID_FEEDBACK_KINDS = frozenset({"useful", "not_relevant", "mute_topic", "snooze"})

ALLOWLISTED_AUTOMATION_ACTIONS = frozenset({
    "create_task",
    "emit_proactive_notice",
    "create_research_dossier",
    "set_protocol",
    "record_timeline",
})


def _now_wib() -> datetime:
    return datetime.now(WIB)


def _now_iso() -> str:
    return _now_wib().isoformat(timespec="seconds")


def _parse_iso(ts: str | None) -> datetime | None:
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=WIB)
        return dt.astimezone(WIB)
    except Exception:
        return None


def _parse_deadline(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)) or re.fullmatch(r"\d{10,13}", str(value).strip()):
        try:
            epoch = float(value)
            if abs(epoch) >= 100_000_000_000:
                epoch /= 1000
            return datetime.fromtimestamp(epoch, WIB)
        except (OverflowError, OSError, TypeError, ValueError):
            return None
    raw = str(value).strip()
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
            parsed = parsed.replace(hour=23, minute=59, second=59)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=WIB)
        return parsed.astimezone(WIB)
    except (OverflowError, TypeError, ValueError):
        return None


def _compute_freshness(observed_at: str | None, ttl_minutes: int = 120) -> str:
    dt = _parse_iso(observed_at)
    if dt is None:
        return "unknown"
    age_min = (_now_wib() - dt).total_seconds() / 60.0
    if age_min <= ttl_minutes:
        return "fresh"
    if age_min <= ttl_minutes * 4:
        return "aging"
    if age_min <= ttl_minutes * 24:
        return "stale"
    return "expired"


def _json_dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def _json_loads(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except Exception:
        return default


def _hash_key(*parts: str) -> str:
    h = hashlib.sha256("|".join(parts).encode("utf-8", errors="ignore")).hexdigest()
    return h[:24]


class PersonalOSEngine:
    """Unified Personal OS layer backed by ops_state.db."""

    def __init__(self, workspace_dir: Path, db_path: Path | None = None, auto_init: bool = True) -> None:
        self.workspace_dir = Path(workspace_dir)
        self.db_path = Path(db_path) if db_path else self.workspace_dir / "ops_state.db"
        self._lock = threading.RLock()
        self._schema_ready = False
        if auto_init:
            self.ensure_schema()

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=15000")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    def ensure_schema(self) -> None:
        if self._schema_ready:
            return
        with self._lock:
            if self._schema_ready:
                return
            conn = self._connect()
            try:
                conn.execute("PRAGMA journal_mode=WAL")
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS world_state_entries (
                        domain TEXT NOT NULL,
                        key TEXT NOT NULL,
                        value_json TEXT NOT NULL,
                        source TEXT NOT NULL,
                        observed_at TEXT NOT NULL,
                        ttl_minutes INTEGER NOT NULL DEFAULT 120,
                        confidence REAL NOT NULL DEFAULT 1.0,
                        state_kind TEXT NOT NULL DEFAULT 'confirmed',
                        PRIMARY KEY (domain, key)
                    );

                    CREATE TABLE IF NOT EXISTS projects (
                        id TEXT PRIMARY KEY,
                        name TEXT NOT NULL,
                        repo_path TEXT NOT NULL DEFAULT '',
                        branch TEXT NOT NULL DEFAULT '',
                        summary TEXT NOT NULL DEFAULT '',
                        status TEXT NOT NULL DEFAULT 'active',
                        decisions_json TEXT NOT NULL DEFAULT '[]',
                        next_actions_json TEXT NOT NULL DEFAULT '[]',
                        last_handoff_json TEXT NOT NULL DEFAULT '{}',
                        updated_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS goals (
                        id TEXT PRIMARY KEY,
                        title TEXT NOT NULL,
                        domain TEXT NOT NULL DEFAULT 'personal',
                        priority INTEGER NOT NULL DEFAULT 3,
                        status TEXT NOT NULL DEFAULT 'active',
                        progress_pct INTEGER NOT NULL DEFAULT 0,
                        linked_project_id TEXT NOT NULL DEFAULT '',
                        linked_task_ids_json TEXT NOT NULL DEFAULT '[]',
                        research_topics_json TEXT NOT NULL DEFAULT '[]',
                        due_at TEXT NOT NULL DEFAULT '',
                        source TEXT NOT NULL DEFAULT 'user',
                        notes TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS proactive_notifications (
                        id TEXT PRIMARY KEY,
                        dedup_key TEXT NOT NULL,
                        topic TEXT NOT NULL,
                        title TEXT NOT NULL,
                        body TEXT NOT NULL,
                        urgency TEXT NOT NULL DEFAULT 'normal',
                        relevance_score REAL NOT NULL DEFAULT 0.7,
                        status TEXT NOT NULL DEFAULT 'pending',
                        feedback TEXT NOT NULL DEFAULT '',
                        source TEXT NOT NULL DEFAULT 'proactive_engine',
                        created_at TEXT NOT NULL,
                        expires_at TEXT NOT NULL DEFAULT '',
                        delivered_channels_json TEXT NOT NULL DEFAULT '[]'
                    );
                    CREATE INDEX IF NOT EXISTS idx_proactive_dedup ON proactive_notifications(dedup_key, created_at);

                    CREATE TABLE IF NOT EXISTS proactive_topic_prefs (
                        topic TEXT PRIMARY KEY,
                        muted INTEGER NOT NULL DEFAULT 0,
                        score_offset REAL NOT NULL DEFAULT 0.0,
                        cooldown_minutes INTEGER NOT NULL DEFAULT 180,
                        updated_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS automation_rules (
                        id TEXT PRIMARY KEY,
                        name TEXT NOT NULL,
                        event_type TEXT NOT NULL,
                        conditions_json TEXT NOT NULL DEFAULT '{}',
                        action_type TEXT NOT NULL,
                        action_payload_json TEXT NOT NULL DEFAULT '{}',
                        enabled INTEGER NOT NULL DEFAULT 1,
                        cooldown_seconds INTEGER NOT NULL DEFAULT 300,
                        max_runs_per_hour INTEGER NOT NULL DEFAULT 6,
                        last_triggered_at TEXT NOT NULL DEFAULT '',
                        run_count INTEGER NOT NULL DEFAULT 0,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS automation_event_log (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        rule_id TEXT NOT NULL,
                        event_type TEXT NOT NULL,
                        idempotency_key TEXT NOT NULL,
                        status TEXT NOT NULL,
                        dry_run INTEGER NOT NULL DEFAULT 0,
                        summary TEXT NOT NULL,
                        ran_at TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_auto_log_idem ON automation_event_log(rule_id, idempotency_key);

                    CREATE TABLE IF NOT EXISTS workflow_candidates (
                        id TEXT PRIMARY KEY,
                        pattern_key TEXT UNIQUE NOT NULL,
                        title TEXT NOT NULL,
                        description TEXT NOT NULL,
                        steps_json TEXT NOT NULL DEFAULT '[]',
                        occurrences INTEGER NOT NULL DEFAULT 1,
                        status TEXT NOT NULL DEFAULT 'observed',
                        approved_by TEXT NOT NULL DEFAULT '',
                        updated_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS universal_inbox (
                        id TEXT PRIMARY KEY,
                        content_hash TEXT UNIQUE NOT NULL,
                        kind TEXT NOT NULL,
                        source_channel TEXT NOT NULL DEFAULT 'web',
                        raw_content TEXT NOT NULL,
                        classification TEXT NOT NULL,
                        routed_to TEXT NOT NULL DEFAULT '',
                        status TEXT NOT NULL DEFAULT 'processed',
                        metadata_json TEXT NOT NULL DEFAULT '{}',
                        created_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS research_dossiers (
                        id TEXT PRIMARY KEY,
                        topic TEXT NOT NULL,
                        goal_id TEXT NOT NULL DEFAULT '',
                        summary TEXT NOT NULL,
                        findings_json TEXT NOT NULL DEFAULT '[]',
                        open_questions_json TEXT NOT NULL DEFAULT '[]',
                        sources_json TEXT NOT NULL DEFAULT '[]',
                        next_actions_json TEXT NOT NULL DEFAULT '[]',
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS ambient_context_sessions (
                        session_id TEXT PRIMARY KEY,
                        device_label TEXT NOT NULL,
                        opted_in INTEGER NOT NULL DEFAULT 0,
                        context_json TEXT NOT NULL DEFAULT '{}',
                        expires_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS personal_timeline (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        event_type TEXT NOT NULL,
                        domain TEXT NOT NULL DEFAULT 'personal',
                        title TEXT NOT NULL,
                        details TEXT NOT NULL DEFAULT '',
                        source TEXT NOT NULL DEFAULT 'system',
                        created_at TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_timeline_created ON personal_timeline(created_at DESC);

                    CREATE TABLE IF NOT EXISTS task_sessions (
                        id TEXT PRIMARY KEY,
                        title TEXT NOT NULL,
                        steps_json TEXT NOT NULL,
                        current_step INTEGER NOT NULL DEFAULT 0,
                        status TEXT NOT NULL DEFAULT 'pending',
                        checkpoint_json TEXT NOT NULL DEFAULT '{}',
                        retries INTEGER NOT NULL DEFAULT 0,
                        max_retries INTEGER NOT NULL DEFAULT 2,
                        timeout_seconds INTEGER NOT NULL DEFAULT 30,
                        last_error TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS intentions (
                        id TEXT PRIMARY KEY,
                        objective TEXT NOT NULL,
                        status TEXT NOT NULL DEFAULT 'exploring',
                        project_id TEXT NOT NULL DEFAULT '',
                        entities_json TEXT NOT NULL DEFAULT '[]',
                        conversation_ids_json TEXT NOT NULL DEFAULT '[]',
                        requirements_json TEXT NOT NULL DEFAULT '[]',
                        constraints_json TEXT NOT NULL DEFAULT '[]',
                        unresolved_questions_json TEXT NOT NULL DEFAULT '[]',
                        decisions_json TEXT NOT NULL DEFAULT '[]',
                        evidence_json TEXT NOT NULL DEFAULT '[]',
                        review_conditions TEXT NOT NULL DEFAULT '',
                        completion_criteria TEXT NOT NULL DEFAULT '',
                        confidence REAL NOT NULL DEFAULT 0.7,
                        created_at TEXT NOT NULL,
                        last_development_at TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_intentions_status ON intentions(status, last_development_at DESC);

                    CREATE TABLE IF NOT EXISTS open_loops (
                        id TEXT PRIMARY KEY,
                        title TEXT NOT NULL,
                        loop_type TEXT NOT NULL DEFAULT 'question',
                        status TEXT NOT NULL DEFAULT 'open',
                        intention_id TEXT NOT NULL DEFAULT '',
                        project_id TEXT NOT NULL DEFAULT '',
                        conversation_id TEXT NOT NULL DEFAULT '',
                        source_ref TEXT NOT NULL DEFAULT '',
                        pending_dependency TEXT NOT NULL DEFAULT '',
                        follow_up_condition TEXT NOT NULL DEFAULT '',
                        resolution_note TEXT NOT NULL DEFAULT '',
                        last_progress_at TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        resolved_at TEXT NOT NULL DEFAULT ''
                    );
                    CREATE INDEX IF NOT EXISTS idx_open_loops_status ON open_loops(status, last_progress_at DESC);

                    CREATE TABLE IF NOT EXISTS outcome_records (
                        id TEXT PRIMARY KEY,
                        ref_type TEXT NOT NULL,
                        ref_id TEXT NOT NULL,
                        objective TEXT NOT NULL,
                        success_criteria TEXT NOT NULL DEFAULT '',
                        execution_status TEXT NOT NULL DEFAULT 'succeeded',
                        outcome_status TEXT NOT NULL DEFAULT 'awaiting_feedback',
                        actions_json TEXT NOT NULL DEFAULT '[]',
                        evidence_json TEXT NOT NULL DEFAULT '[]',
                        user_feedback TEXT NOT NULL DEFAULT '',
                        lesson_learned TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_outcomes_ref ON outcome_records(ref_type, ref_id, updated_at DESC);

                    CREATE TABLE IF NOT EXISTS entity_dependencies (
                        id TEXT PRIMARY KEY,
                        subject_type TEXT NOT NULL,
                        subject_id TEXT NOT NULL,
                        depends_on_type TEXT NOT NULL,
                        depends_on_id TEXT NOT NULL,
                        status TEXT NOT NULL DEFAULT 'waiting_dependency',
                        reason TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_dependencies_subject ON entity_dependencies(subject_id, status);
                    """
                )
                proj_cols = {
                    str(row["name"])
                    for row in conn.execute("PRAGMA table_info(projects)").fetchall()
                }
                for col, defn in {
                    "category": "TEXT NOT NULL DEFAULT 'personal'",
                    "target_date": "TEXT NOT NULL DEFAULT ''",
                    "milestones_json": "TEXT NOT NULL DEFAULT '[]'",
                    "notes": "TEXT NOT NULL DEFAULT ''",
                    "linked_doc_refs_json": "TEXT NOT NULL DEFAULT '[]'",
                    "progress_pct": "INTEGER NOT NULL DEFAULT 0",
                }.items():
                    if col not in proj_cols:
                        conn.execute(f"ALTER TABLE projects ADD COLUMN {col} {defn}")
                conn.commit()
                self._schema_ready = True
            finally:
                conn.close()

    # ── 1. World State Engine ───────────────────────────────────────────────

    def update_world_state(
        self,
        domain: str,
        key: str,
        value: Any,
        *,
        source: str = "system",
        ttl_minutes: int = 120,
        confidence: float = 1.0,
        state_kind: str = "confirmed",
    ) -> dict[str, Any]:
        self.ensure_schema()
        dom = domain.strip().lower()
        if dom not in VALID_DOMAINS:
            raise ValueError(f"Unsupported domain '{domain}'. Allowed: {sorted(VALID_DOMAINS)}")
        sk = state_kind.strip().lower()
        if sk not in VALID_STATE_KINDS:
            sk = "inferred"
        now = _now_iso()
        conf = max(0.0, min(1.0, float(confidence)))
        ttl = max(1, int(ttl_minutes))
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO world_state_entries
                        (domain, key, value_json, source, observed_at, ttl_minutes, confidence, state_kind)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(domain, key) DO UPDATE SET
                        value_json = excluded.value_json,
                        source = excluded.source,
                        observed_at = excluded.observed_at,
                        ttl_minutes = excluded.ttl_minutes,
                        confidence = excluded.confidence,
                        state_kind = excluded.state_kind
                    """,
                    (dom, key.strip(), _json_dumps(value), source, now, ttl, conf, sk),
                )
                conn.commit()
            finally:
                conn.close()
        return {
            "domain": dom,
            "key": key.strip(),
            "value": value,
            "source": source,
            "observed_at": now,
            "freshness": "fresh",
            "confidence": conf,
            "state_kind": sk,
        }

    def refresh_world_state_from_sources(
        self,
        *,
        store: Any = None,
        ops_engine: Any = None,
        compute_mesh: Any = None,
        intel_engine: Any = None,
    ) -> None:
        """Synthesize live domain snapshots into world_state_entries."""
        now_dt = _now_wib()
        hour = now_dt.hour
        day_part = (
            "morning" if 5 <= hour < 12
            else "afternoon" if 12 <= hour < 17
            else "evening" if 17 <= hour < 22
            else "night"
        )
        self.update_world_state(
            "time",
            "clock",
            {
                "wib_iso": now_dt.isoformat(timespec="seconds"),
                "day_of_week": now_dt.strftime("%A"),
                "day_part": day_part,
                "is_work_hours": now_dt.weekday() < 5 and 9 <= hour < 18,
                "is_quiet_hours": hour >= 23 or hour < 6,
            },
            source="system_clock",
            ttl_minutes=5,
            confidence=1.0,
            state_kind="confirmed",
        )

        if store is not None:
            try:
                proto = store.get_protocol() or {}
                self.update_world_state(
                    "personal",
                    "protocol",
                    {"mode": proto.get("mode", "normal"), "title": proto.get("title", "Normal")},
                    source="snapshot_store",
                    ttl_minutes=60,
                    confidence=1.0,
                    state_kind="confirmed",
                )
            except Exception:
                pass

        if ops_engine is not None:
            try:
                tasks = ops_engine.list_pocketdock_tasks()
                open_tasks = [t for t in tasks if str(t.get("status", "")).lower() not in {"done", "completed", "archived"}]
                self.update_world_state(
                    "work",
                    "open_tasks",
                    {"count": len(open_tasks), "top": [t.get("title", "") for t in open_tasks[:5]]},
                    source="ops_engine",
                    ttl_minutes=30,
                    confidence=1.0,
                    state_kind="confirmed",
                )
            except Exception:
                pass
            try:
                kulon = ops_engine.list_kulon_summary() if hasattr(ops_engine, "list_kulon_summary") else None
                if kulon:
                    self.update_world_state(
                        "academic",
                        "kulon",
                        kulon,
                        source="ops_engine",
                        ttl_minutes=120,
                        confidence=0.9,
                        state_kind="last_known",
                    )
            except Exception:
                pass

        if compute_mesh is not None:
            try:
                workers = compute_mesh.list_workers() if hasattr(compute_mesh, "list_workers") else []
                online = [w.get("node_id") for w in workers if w.get("status") == "online"]
                self.update_world_state(
                    "device",
                    "compute_mesh",
                    {"total_workers": len(workers), "online_workers": online},
                    source="compute_mesh",
                    ttl_minutes=10,
                    confidence=0.95,
                    state_kind="confirmed" if workers else "unknown",
                )
            except Exception:
                pass

        if intel_engine is not None:
            try:
                watch = intel_engine.list_watchlist() if hasattr(intel_engine, "list_watchlist") else []
                self.update_world_state(
                    "external",
                    "watchlist",
                    {"count": len(watch), "topics": [w.get("topic", "") for w in watch[:5]]},
                    source="intel_engine",
                    ttl_minutes=60,
                    confidence=0.9,
                    state_kind="confirmed",
                )
            except Exception:
                pass

        # Dev domain: lightweight git branch check if workspace is a git repo
        if not os.getenv("PYTEST_CURRENT_TEST") and (self.workspace_dir / ".git").exists():
            try:
                proc = subprocess.run(
                    ["git", "-C", str(self.workspace_dir), "rev-parse", "--abbrev-ref", "HEAD"],
                    capture_output=True,
                    text=True,
                    timeout=2,
                )
                if proc.returncode == 0:
                    self.update_world_state(
                        "dev",
                        "git_branch",
                        {"branch": proc.stdout.strip()},
                        source="git",
                        ttl_minutes=30,
                        confidence=1.0,
                        state_kind="confirmed",
                    )
            except Exception:
                pass

    def get_world_state(self, domain: str | None = None) -> dict[str, Any]:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                if domain:
                    rows = conn.execute(
                        "SELECT * FROM world_state_entries WHERE domain = ? ORDER BY key",
                        (domain.strip().lower(),),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT * FROM world_state_entries ORDER BY domain, key"
                    ).fetchall()
                ambient_rows = conn.execute(
                    "SELECT * FROM ambient_context_sessions WHERE opted_in = 1"
                ).fetchall()
            finally:
                conn.close()

        domains: dict[str, dict[str, Any]] = {}
        now = _now_wib()
        for r in rows:
            freshness = _compute_freshness(r["observed_at"], r["ttl_minutes"])
            state_kind = r["state_kind"]
            if freshness in {"stale", "expired"} and state_kind == "confirmed":
                state_kind = "last_known"
            domains.setdefault(r["domain"], {})[r["key"]] = {
                "value": _json_loads(r["value_json"], None),
                "source": r["source"],
                "observed_at": r["observed_at"],
                "freshness": freshness,
                "confidence": r["confidence"],
                "state_kind": state_kind,
            }

        active_ambient: list[dict[str, Any]] = []
        for a in ambient_rows:
            exp = _parse_iso(a["expires_at"])
            if exp and exp > now:
                active_ambient.append(
                    {
                        "session_id": a["session_id"],
                        "device_label": a["device_label"],
                        "context": _json_loads(a["context_json"], {}),
                        "expires_at": a["expires_at"],
                    }
                )

        return {
            "ok": True,
            "generated_at": _now_iso(),
            "domains": domains,
            "ambient_sessions": active_ambient,
        }

    def format_world_state_prompt_block(self) -> str:
        ws = self.get_world_state()
        lines: list[str] = ["[WORLD STATE SNAPSHOT]"]
        for dom, entries in ws.get("domains", {}).items():
            parts = []
            for k, meta in list(entries.items())[:4]:
                parts.append(f"{k}={_json_dumps(meta['value'])} ({meta['state_kind']}/{meta['freshness']})")
            if parts:
                lines.append(f"- {dom}: " + "; ".join(parts))
        if ws.get("ambient_sessions"):
            for amb in ws["ambient_sessions"][:2]:
                lines.append(f"- ambient[{amb['device_label']}]: {_json_dumps(amb['context'])}")
        goals = self.list_goals(status="active")
        if goals:
            lines.append("- active_goals: " + "; ".join(f"{g['title']} (p{g['priority']}, {g['progress_pct']}%)" for g in goals[:4]))
        return "\n".join(lines) if len(lines) > 1 else ""

    # ── 2. Persistent Project Intelligence ──────────────────────────────────

    def upsert_project(
        self,
        *,
        project_id: str | None = None,
        name: str,
        repo_path: str = "",
        branch: str = "",
        summary: str = "",
        status: str = "active",
        next_actions: list[str] | None = None,
        category: str | None = None,
        target_date: str | None = None,
        milestones: list[dict[str, Any]] | None = None,
        notes: str | None = None,
        linked_doc_refs: list[dict[str, Any]] | None = None,
        progress_pct: int | None = None,
    ) -> dict[str, Any]:
        self.ensure_schema()
        pid = (project_id or re.sub(r"[^a-z0-9_-]+", "-", name.strip().lower()).strip("-") or f"proj-{uuid.uuid4().hex[:8]}")
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            try:
                existing = conn.execute("SELECT * FROM projects WHERE id = ?", (pid,)).fetchone()
                decisions = _json_loads(existing["decisions_json"], []) if existing else []
                handoff = _json_loads(existing["last_handoff_json"], {}) if existing else {}
                actions = next_actions if next_actions is not None else (
                    _json_loads(existing["next_actions_json"], []) if existing else []
                )
                cat = str(category if category is not None else (existing["category"] if existing else "personal")).strip().lower()
                if cat not in {"personal", "academic", "work"}:
                    cat = "personal"
                tdate = str(target_date if target_date is not None else (existing["target_date"] if existing else "")).strip()[:32]
                ms_list = milestones if milestones is not None else (
                    _json_loads(existing["milestones_json"], []) if existing else []
                )
                p_notes = str(notes if notes is not None else (existing["notes"] if existing else "")).strip()[:2000]
                docs_list = linked_doc_refs if linked_doc_refs is not None else (
                    _json_loads(existing["linked_doc_refs_json"], []) if existing else []
                )
                if progress_pct is not None:
                    prog = max(0, min(100, int(progress_pct)))
                elif ms_list:
                    done_ms = sum(1 for m in ms_list if isinstance(m, dict) and m.get("done"))
                    prog = int(round((done_ms / len(ms_list)) * 100))
                else:
                    prog = int(existing["progress_pct"]) if existing else 0
                conn.execute(
                    """
                    INSERT INTO projects
                        (id, name, repo_path, branch, summary, status, decisions_json, next_actions_json, last_handoff_json,
                         category, target_date, milestones_json, notes, linked_doc_refs_json, progress_pct, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        name = excluded.name,
                        repo_path = CASE WHEN excluded.repo_path != '' THEN excluded.repo_path ELSE projects.repo_path END,
                        branch = CASE WHEN excluded.branch != '' THEN excluded.branch ELSE projects.branch END,
                        summary = CASE WHEN excluded.summary != '' THEN excluded.summary ELSE projects.summary END,
                        status = excluded.status,
                        next_actions_json = excluded.next_actions_json,
                        category = excluded.category,
                        target_date = excluded.target_date,
                        milestones_json = excluded.milestones_json,
                        notes = excluded.notes,
                        linked_doc_refs_json = excluded.linked_doc_refs_json,
                        progress_pct = excluded.progress_pct,
                        updated_at = excluded.updated_at
                    """,
                    (
                        pid, name.strip(), repo_path, branch, summary, status,
                        _json_dumps(decisions), _json_dumps(actions), _json_dumps(handoff),
                        cat, tdate, _json_dumps(ms_list), p_notes, _json_dumps(docs_list), prog, now,
                    ),
                )
                conn.commit()
            finally:
                conn.close()
        self.record_timeline_event("project_updated", "dev", f"Project updated: {name}", summary[:160], source="project_intel")
        return self.get_project(pid) or {"id": pid, "name": name}

    def delete_project(self, project_id: str) -> bool:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    def delete_goal(self, goal_id: str) -> bool:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("DELETE FROM goals WHERE id = ?", (goal_id,))
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    def record_project_decision(self, project_id: str, decision: str, rationale: str = "") -> dict[str, Any]:
        self.ensure_schema()
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
                if not row:
                    raise KeyError(f"Project '{project_id}' not found")
                decisions = _json_loads(row["decisions_json"], [])
                decisions.append({"decision": decision.strip(), "rationale": rationale.strip(), "recorded_at": now})
                decisions = decisions[-30:]
                conn.execute(
                    "UPDATE projects SET decisions_json = ?, updated_at = ? WHERE id = ?",
                    (_json_dumps(decisions), now, project_id),
                )
                conn.commit()
            finally:
                conn.close()
        self.record_timeline_event("project_decision", "dev", f"[{project_id}] {decision[:80]}", rationale[:160], source="project_intel")
        return self.get_project(project_id)  # type: ignore[return-value]

    def generate_project_handoff(self, project_id: str, active_tasks: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        proj = self.get_project(project_id)
        if not proj:
            raise KeyError(f"Project '{project_id}' not found")
        goals = [g for g in self.list_goals() if g.get("linked_project_id") == project_id]
        handoff = {
            "project_id": proj["id"],
            "name": proj["name"],
            "branch": proj["branch"] or "main",
            "status": proj["status"],
            "summary": proj["summary"],
            "recent_decisions": proj["decisions"][-5:],
            "next_actions": proj["next_actions"][:6],
            "linked_goals": [{"id": g["id"], "title": g["title"], "progress_pct": g["progress_pct"]} for g in goals[:5]],
            "open_tasks_count": len(active_tasks or []),
            "generated_at": _now_iso(),
        }
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "UPDATE projects SET last_handoff_json = ?, updated_at = ? WHERE id = ?",
                    (_json_dumps(handoff), _now_iso(), project_id),
                )
                conn.commit()
            finally:
                conn.close()
        return handoff

    def get_project(self, project_id: str) -> dict[str, Any] | None:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
            finally:
                conn.close()
        if not row:
            return None
        return {
            "id": row["id"],
            "name": row["name"],
            "repo_path": row["repo_path"],
            "branch": row["branch"],
            "summary": row["summary"],
            "status": row["status"],
            "category": row["category"] if "category" in row.keys() else "personal",
            "target_date": row["target_date"] if "target_date" in row.keys() else "",
            "milestones": _json_loads(row["milestones_json"], []) if "milestones_json" in row.keys() else [],
            "notes": row["notes"] if "notes" in row.keys() else "",
            "linked_doc_refs": _json_loads(row["linked_doc_refs_json"], []) if "linked_doc_refs_json" in row.keys() else [],
            "progress_pct": int(row["progress_pct"]) if "progress_pct" in row.keys() else 0,
            "decisions": _json_loads(row["decisions_json"], []),
            "next_actions": _json_loads(row["next_actions_json"], []),
            "last_handoff": _json_loads(row["last_handoff_json"], {}),
            "updated_at": row["updated_at"],
        }

    def list_projects(self) -> list[dict[str, Any]]:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute("SELECT * FROM projects ORDER BY updated_at DESC LIMIT 30").fetchall()
            finally:
                conn.close()
        return [
            {
                "id": r["id"],
                "name": r["name"],
                "repo_path": r["repo_path"],
                "branch": r["branch"],
                "summary": r["summary"],
                "status": r["status"],
                "category": r["category"] if "category" in r.keys() else "personal",
                "target_date": r["target_date"] if "target_date" in r.keys() else "",
                "milestones": _json_loads(r["milestones_json"], []) if "milestones_json" in r.keys() else [],
                "notes": r["notes"] if "notes" in r.keys() else "",
                "linked_doc_refs": _json_loads(r["linked_doc_refs_json"], []) if "linked_doc_refs_json" in r.keys() else [],
                "progress_pct": int(r["progress_pct"]) if "progress_pct" in r.keys() else 0,
                "decisions": _json_loads(r["decisions_json"], []),
                "next_actions": _json_loads(r["next_actions_json"], []),
                "last_handoff": _json_loads(r["last_handoff_json"], {}),
                "updated_at": r["updated_at"],
            }
            for r in rows
        ]

    # ── 3. Goal & Intent Engine ─────────────────────────────────────────────

    def upsert_goal(
        self,
        *,
        goal_id: str | None = None,
        title: str,
        domain: str = "personal",
        priority: int = 3,
        status: str = "active",
        progress_pct: int = 0,
        linked_project_id: str = "",
        linked_task_ids: list[str] | None = None,
        research_topics: list[str] | None = None,
        due_at: str = "",
        source: str = "user",
        notes: str = "",
    ) -> dict[str, Any]:
        self.ensure_schema()
        gid = goal_id or f"goal-{uuid.uuid4().hex[:10]}"
        st = status.strip().lower()
        if st not in VALID_GOAL_STATUSES:
            st = "active"
        prio = max(1, min(5, int(priority)))
        prog = max(0, min(100, int(progress_pct)))
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            try:
                existing = conn.execute("SELECT * FROM goals WHERE id = ?", (gid,)).fetchone()
                created = existing["created_at"] if existing else now
                t_ids = linked_task_ids if linked_task_ids is not None else (_json_loads(existing["linked_task_ids_json"], []) if existing else [])
                r_topics = research_topics if research_topics is not None else (_json_loads(existing["research_topics_json"], []) if existing else [])
                conn.execute(
                    """
                    INSERT INTO goals
                        (id, title, domain, priority, status, progress_pct, linked_project_id,
                         linked_task_ids_json, research_topics_json, due_at, source, notes, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        title = excluded.title,
                        domain = excluded.domain,
                        priority = excluded.priority,
                        status = excluded.status,
                        progress_pct = excluded.progress_pct,
                        linked_project_id = excluded.linked_project_id,
                        linked_task_ids_json = excluded.linked_task_ids_json,
                        research_topics_json = excluded.research_topics_json,
                        due_at = excluded.due_at,
                        notes = excluded.notes,
                        updated_at = excluded.updated_at
                    """,
                    (
                        gid,
                        title.strip(),
                        domain.strip().lower() or "personal",
                        prio,
                        st,
                        prog,
                        linked_project_id,
                        _json_dumps(t_ids),
                        _json_dumps(r_topics),
                        due_at,
                        source,
                        notes,
                        created,
                        now,
                    ),
                )
                conn.commit()
            finally:
                conn.close()
        self.record_timeline_event("goal_updated", domain, f"Goal ({st}): {title}", f"Priority {prio}, {prog}%", source=source)
        return next(g for g in self.list_goals() if g["id"] == gid)

    def list_goals(self, status: str | None = None) -> list[dict[str, Any]]:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                if status:
                    rows = conn.execute(
                        "SELECT * FROM goals WHERE status = ? ORDER BY priority ASC, updated_at DESC",
                        (status.strip().lower(),),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT * FROM goals ORDER BY priority ASC, updated_at DESC LIMIT 50"
                    ).fetchall()
            finally:
                conn.close()
        return [
            {
                "id": r["id"],
                "title": r["title"],
                "domain": r["domain"],
                "priority": r["priority"],
                "status": r["status"],
                "progress_pct": r["progress_pct"],
                "linked_project_id": r["linked_project_id"],
                "linked_task_ids": _json_loads(r["linked_task_ids_json"], []),
                "research_topics": _json_loads(r["research_topics_json"], []),
                "due_at": r["due_at"],
                "source": r["source"],
                "notes": r["notes"],
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
            }
            for r in rows
        ]

    # ── 4. Proactive Intelligence Engine ────────────────────────────────────

    def _get_topic_pref(self, conn: sqlite3.Connection, topic: str) -> dict[str, Any]:
        row = conn.execute("SELECT * FROM proactive_topic_prefs WHERE topic = ?", (topic,)).fetchone()
        if not row:
            return {"topic": topic, "muted": False, "score_offset": 0.0, "cooldown_minutes": 180}
        return {
            "topic": row["topic"],
            "muted": bool(row["muted"]),
            "score_offset": float(row["score_offset"]),
            "cooldown_minutes": int(row["cooldown_minutes"]),
        }

    def emit_proactive_notification(
        self,
        *,
        topic: str,
        title: str,
        body: str,
        urgency: str = "normal",
        relevance_score: float = 0.75,
        source: str = "proactive_engine",
        dedup_hint: str = "",
        respect_quiet_hours: bool = True,
        deduplicate_forever: bool = False,
    ) -> dict[str, Any]:
        self.ensure_schema()
        top = topic.strip().lower() or "general"
        urg = urgency.strip().lower()
        if urg not in {"low", "normal", "high", "critical"}:
            urg = "normal"

        now_dt = _now_wib()
        in_quiet = (now_dt.hour >= 23 or now_dt.hour < 6)
        if respect_quiet_hours and in_quiet and urg != "critical":
            return {"ok": True, "suppressed": True, "reason": "quiet_hours"}

        dedup_key = _hash_key(top, dedup_hint or title.strip().lower())
        with self._lock:
            conn = self._connect()
            try:
                pref = self._get_topic_pref(conn, top)
                if pref["muted"] and urg != "critical":
                    return {"ok": True, "suppressed": True, "reason": "topic_muted"}

                adjusted_score = max(0.0, min(1.0, float(relevance_score) + pref["score_offset"]))
                if adjusted_score < 0.35 and urg not in {"high", "critical"}:
                    return {"ok": True, "suppressed": True, "reason": "low_relevance_after_feedback"}

                if deduplicate_forever:
                    recent = conn.execute(
                        "SELECT id FROM proactive_notifications WHERE dedup_key = ? LIMIT 1",
                        (dedup_key,),
                    ).fetchone()
                else:
                    cutoff = (now_dt - timedelta(minutes=pref["cooldown_minutes"])).isoformat(timespec="seconds")
                    recent = conn.execute(
                        "SELECT id FROM proactive_notifications WHERE dedup_key = ? AND created_at >= ? LIMIT 1",
                        (dedup_key, cutoff),
                    ).fetchone()
                if recent:
                    return {"ok": True, "suppressed": True, "reason": "cooldown_dedup", "existing_id": recent["id"]}

                nid = f"pro-{uuid.uuid4().hex[:10]}"
                now_str = now_dt.isoformat(timespec="seconds")
                conn.execute(
                    """
                    INSERT INTO proactive_notifications
                        (id, dedup_key, topic, title, body, urgency, relevance_score, status, source, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?)
                    """,
                    (nid, dedup_key, top, title.strip(), body.strip(), urg, adjusted_score, source, now_str),
                )
                conn.commit()
            finally:
                conn.close()

        self.record_timeline_event("proactive_notice", top, title, body[:160], source=source)
        return {"ok": True, "suppressed": False, "id": nid, "topic": top, "urgency": urg, "relevance_score": adjusted_score}

    def evaluate_proactive_triggers(
        self,
        *,
        ops_engine: Any = None,
        store: Any = None,
    ) -> dict[str, Any]:
        """Evaluate world state, goals, tasks, and protocol to generate relevant proactive notices."""
        self.ensure_schema()
        emitted: list[dict[str, Any]] = []
        suppressed: list[dict[str, Any]] = []

        # Respect barndoor / ghost protocol
        if store is not None:
            try:
                proto = store.get_protocol() or {}
                if proto.get("mode") in {"ghost", "barndoor"}:
                    return {"ok": True, "emitted": [], "suppressed": [{"reason": f"protocol:{proto.get('mode')}"}]}
            except Exception:
                pass

        # 1. Active high-priority goals due within 48h
        now_dt = _now_wib()
        for g in self.list_goals(status="active"):
            due = _parse_iso(g.get("due_at"))
            if due and timedelta(0) <= (due - now_dt) <= timedelta(hours=48) and g["progress_pct"] < 90:
                res = self.emit_proactive_notification(
                    topic="goals",
                    title=f"Goal deadline approaching: {g['title']}",
                    body=f"Priority {g['priority']} goal is at {g['progress_pct']}% and due {g['due_at']}.",
                    urgency="high" if g["priority"] <= 2 else "normal",
                    relevance_score=0.85,
                    dedup_hint=f"goal_due:{g['id']}",
                )
                (suppressed if res.get("suppressed") else emitted).append(res)

        # 2. High-priority PocketDock tasks
        if ops_engine is not None:
            try:
                tasks = ops_engine.list_pocketdock_tasks()
                urgent = [t for t in tasks if str(t.get("priority", "")).lower() in {"high", "urgent", "p1"} and str(t.get("status", "")).lower() not in {"done", "completed"}]
                if len(urgent) >= 3:
                    res = self.emit_proactive_notification(
                        topic="tasks",
                        title=f"{len(urgent)} high-priority tasks pending",
                        body="Top pending: " + ", ".join(str(t.get("title", "")) for t in urgent[:3]),
                        urgency="normal",
                        relevance_score=0.75,
                        dedup_hint=f"urgent_tasks:{len(urgent)}",
                    )
                    (suppressed if res.get("suppressed") else emitted).append(res)
            except Exception:
                pass

        # 3. Prospective commitments & open loops (deadlines / follow-ups)
        for loop in self.list_open_loops(status="open", limit=40):
            cond = str(loop.get("follow_up_condition") or "")
            m_due = re.search(r"due:(\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}[^\s;]*)?)", cond)
            if not m_due:
                continue
            due_dt = _parse_deadline(m_due.group(1))
            if not due_dt:
                continue
            delta = due_dt - now_dt
            if timedelta(hours=-48) <= delta <= timedelta(hours=48):
                is_overdue = delta < timedelta(0)
                res = self.emit_proactive_notification(
                    topic="commitments",
                    title=f"{'Overdue commitment' if is_overdue else 'Upcoming commitment'}: {loop['title']}",
                    body=f"Target: {m_due.group(1)}. Source: {loop.get('conversation_id') or 'conversation'}.",
                    urgency="high" if is_overdue else "normal",
                    relevance_score=0.88 if is_overdue else 0.80,
                    source="prospective_memory",
                    dedup_hint=f"loop_due:{loop['id']}:{'overdue' if is_overdue else 'upcoming'}",
                )
                (suppressed if res.get("suppressed") else emitted).append(res)

        return {"ok": True, "emitted": emitted, "suppressed": suppressed}

    def list_proactive_notifications(self, limit: int = 20) -> list[dict[str, Any]]:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT * FROM proactive_notifications ORDER BY created_at DESC LIMIT ?",
                    (max(1, min(100, int(limit))),),
                ).fetchall()
            finally:
                conn.close()
        return [
            {
                "id": r["id"],
                "topic": r["topic"],
                "title": r["title"],
                "body": r["body"],
                "urgency": r["urgency"],
                "relevance_score": r["relevance_score"],
                "status": r["status"],
                "feedback": r["feedback"],
                "source": r["source"],
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    def submit_proactive_feedback(self, notification_id: str, feedback: str) -> dict[str, Any]:
        self.ensure_schema()
        fb = feedback.strip().lower()
        if fb not in VALID_FEEDBACK_KINDS:
            raise ValueError(f"Unsupported feedback '{feedback}'. Allowed: {sorted(VALID_FEEDBACK_KINDS)}")
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM proactive_notifications WHERE id = ?", (notification_id,)).fetchone()
                if not row:
                    raise KeyError(f"Notification '{notification_id}' not found")
                topic = row["topic"]
                pref = self._get_topic_pref(conn, topic)
                muted = 1 if fb == "mute_topic" else (1 if pref["muted"] else 0)
                offset = pref["score_offset"]
                cooldown = pref["cooldown_minutes"]
                if fb == "useful":
                    offset = min(0.25, offset + 0.08)
                elif fb == "not_relevant":
                    offset = max(-0.5, offset - 0.15)
                elif fb == "snooze":
                    cooldown = min(1440, cooldown * 2)

                conn.execute(
                    "UPDATE proactive_notifications SET feedback = ?, status = 'acknowledged' WHERE id = ?",
                    (fb, notification_id),
                )
                conn.execute(
                    """
                    INSERT INTO proactive_topic_prefs (topic, muted, score_offset, cooldown_minutes, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(topic) DO UPDATE SET
                        muted = excluded.muted,
                        score_offset = excluded.score_offset,
                        cooldown_minutes = excluded.cooldown_minutes,
                        updated_at = excluded.updated_at
                    """,
                    (topic, muted, offset, cooldown, now),
                )
                conn.commit()
            finally:
                conn.close()
        return {"ok": True, "notification_id": notification_id, "feedback": fb, "topic": topic, "muted": bool(muted), "score_offset": offset}

    # ── 5. Event-Driven Automation Engine ───────────────────────────────────

    def upsert_automation_rule(
        self,
        *,
        rule_id: str | None = None,
        name: str,
        event_type: str,
        conditions: dict[str, Any] | None = None,
        action_type: str,
        action_payload: dict[str, Any] | None = None,
        enabled: bool = True,
        cooldown_seconds: int = 300,
        max_runs_per_hour: int = 6,
    ) -> dict[str, Any]:
        self.ensure_schema()
        act = action_type.strip().lower()
        if act not in ALLOWLISTED_AUTOMATION_ACTIONS:
            raise ValueError(f"Action '{action_type}' is not allowlisted. Allowed: {sorted(ALLOWLISTED_AUTOMATION_ACTIONS)}")
        rid = rule_id or f"rule-{uuid.uuid4().hex[:8]}"
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            try:
                existing = conn.execute("SELECT created_at, last_triggered_at, run_count FROM automation_rules WHERE id = ?", (rid,)).fetchone()
                created = existing["created_at"] if existing else now
                last_trig = existing["last_triggered_at"] if existing else ""
                run_cnt = existing["run_count"] if existing else 0
                conn.execute(
                    """
                    INSERT INTO automation_rules
                        (id, name, event_type, conditions_json, action_type, action_payload_json,
                         enabled, cooldown_seconds, max_runs_per_hour, last_triggered_at, run_count, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        name = excluded.name,
                        event_type = excluded.event_type,
                        conditions_json = excluded.conditions_json,
                        action_type = excluded.action_type,
                        action_payload_json = excluded.action_payload_json,
                        enabled = excluded.enabled,
                        cooldown_seconds = excluded.cooldown_seconds,
                        max_runs_per_hour = excluded.max_runs_per_hour,
                        updated_at = excluded.updated_at
                    """,
                    (
                        rid,
                        name.strip(),
                        event_type.strip().lower(),
                        _json_dumps(conditions or {}),
                        act,
                        _json_dumps(action_payload or {}),
                        1 if enabled else 0,
                        max(5, int(cooldown_seconds)),
                        max(1, min(60, int(max_runs_per_hour))),
                        last_trig,
                        run_cnt,
                        created,
                        now,
                    ),
                )
                conn.commit()
            finally:
                conn.close()
        return next(r for r in self.list_automation_rules() if r["id"] == rid)

    def list_automation_rules(self) -> list[dict[str, Any]]:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute("SELECT * FROM automation_rules ORDER BY updated_at DESC").fetchall()
            finally:
                conn.close()
        return [
            {
                "id": r["id"],
                "name": r["name"],
                "event_type": r["event_type"],
                "conditions": _json_loads(r["conditions_json"], {}),
                "action_type": r["action_type"],
                "action_payload": _json_loads(r["action_payload_json"], {}),
                "enabled": bool(r["enabled"]),
                "cooldown_seconds": r["cooldown_seconds"],
                "max_runs_per_hour": r["max_runs_per_hour"],
                "last_triggered_at": r["last_triggered_at"],
                "run_count": r["run_count"],
                "updated_at": r["updated_at"],
            }
            for r in rows
        ]

    def evaluate_automation_event(
        self,
        *,
        event_type: str,
        payload: dict[str, Any] | None = None,
        idempotency_key: str = "",
        dry_run: bool = False,
        ops_engine: Any = None,
        store: Any = None,
    ) -> dict[str, Any]:
        self.ensure_schema()
        ev = event_type.strip().lower()
        ev_payload = payload or {}
        idem = idempotency_key.strip() or _hash_key(ev, _json_dumps(ev_payload))
        now_dt = _now_wib()
        now_str = now_dt.isoformat(timespec="seconds")
        results: list[dict[str, Any]] = []

        for rule in self.list_automation_rules():
            if not rule["enabled"] or rule["event_type"] != ev:
                continue

            # Condition matching: every key/value in rule.conditions must match ev_payload
            conds = rule["conditions"]
            matched = all(str(ev_payload.get(k, "")).lower() == str(v).lower() for k, v in conds.items())
            if not matched:
                continue

            with self._lock:
                conn = self._connect()
                try:
                    # Idempotency check (skip only for non-dry-run)
                    if not dry_run:
                        dup = conn.execute(
                            "SELECT id FROM automation_event_log WHERE rule_id = ? AND idempotency_key = ? AND dry_run = 0 LIMIT 1",
                            (rule["id"], idem),
                        ).fetchone()
                        if dup:
                            results.append({"rule_id": rule["id"], "status": "skipped_idempotent"})
                            continue

                    # Cooldown check
                    last_dt = _parse_iso(rule["last_triggered_at"])
                    if not dry_run and last_dt and (now_dt - last_dt).total_seconds() < rule["cooldown_seconds"]:
                        results.append({"rule_id": rule["id"], "status": "skipped_cooldown"})
                        continue

                    # Hourly loop guard
                    hour_ago = (now_dt - timedelta(hours=1)).isoformat(timespec="seconds")
                    cnt_row = conn.execute(
                        "SELECT COUNT(*) AS c FROM automation_event_log WHERE rule_id = ? AND dry_run = 0 AND status = 'executed' AND ran_at >= ?",
                        (rule["id"], hour_ago),
                    ).fetchone()
                    if not dry_run and cnt_row and cnt_row["c"] >= rule["max_runs_per_hour"]:
                        results.append({"rule_id": rule["id"], "status": "skipped_rate_limit"})
                        continue
                finally:
                    conn.close()

            action_type = rule["action_type"]
            action_payload = dict(rule["action_payload"])
            summary = f"{'[DRY-RUN] ' if dry_run else ''}Executed {action_type} for {rule['name']}"

            if not dry_run:
                if action_type == "create_task" and ops_engine is not None and hasattr(ops_engine, "upsert_pocketdock_tasks"):
                    ops_engine.upsert_pocketdock_tasks([
                        {
                            "id": f"auto-{uuid.uuid4().hex[:8]}",
                            "title": str(action_payload.get("title", f"Auto: {ev}")),
                            "status": "todo",
                            "priority": str(action_payload.get("priority", "normal")),
                            "source": f"rule:{rule['id']}",
                        }
                    ])
                elif action_type == "emit_proactive_notice":
                    self.emit_proactive_notification(
                        topic=str(action_payload.get("topic", "automation")),
                        title=str(action_payload.get("title", rule["name"])),
                        body=str(action_payload.get("body", f"Event {ev} matched {rule['name']}")),
                        urgency=str(action_payload.get("urgency", "normal")),
                        source=f"rule:{rule['id']}",
                        dedup_hint=idem,
                    )
                elif action_type == "create_research_dossier":
                    self.create_research_dossier(
                        topic=str(action_payload.get("topic", ev_payload.get("topic", rule["name"]))),
                        summary=str(action_payload.get("summary", f"Automated research dossier for {ev}")),
                    )
                elif action_type == "set_protocol" and store is not None and hasattr(store, "set_protocol"):
                    store.set_protocol(str(action_payload.get("mode", "normal")))
                elif action_type == "record_timeline":
                    self.record_timeline_event(
                        "automation_action",
                        "personal",
                        str(action_payload.get("title", rule["name"])),
                        _json_dumps(ev_payload)[:160],
                        source=f"rule:{rule['id']}",
                    )

            with self._lock:
                conn = self._connect()
                try:
                    conn.execute(
                        """
                        INSERT INTO automation_event_log (rule_id, event_type, idempotency_key, status, dry_run, summary, ran_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (rule["id"], ev, idem, "dry_run" if dry_run else "executed", 1 if dry_run else 0, summary, now_str),
                    )
                    if not dry_run:
                        conn.execute(
                            "UPDATE automation_rules SET last_triggered_at = ?, run_count = run_count + 1 WHERE id = ?",
                            (now_str, rule["id"]),
                        )
                    conn.commit()
                finally:
                    conn.close()

            results.append({"rule_id": rule["id"], "name": rule["name"], "action_type": action_type, "status": "dry_run" if dry_run else "executed", "summary": summary})

        return {"ok": True, "event_type": ev, "idempotency_key": idem, "results": results}

    def get_automation_audit(self, limit: int = 30) -> list[dict[str, Any]]:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT * FROM automation_event_log ORDER BY id DESC LIMIT ?",
                    (max(1, min(100, int(limit))),),
                ).fetchall()
            finally:
                conn.close()
        return [dict(r) for r in rows]

    # ── 6. Workflow Discovery & Skill Development ───────────────────────────

    def record_task_pattern(self, title: str, steps: list[str], description: str = "") -> dict[str, Any]:
        self.ensure_schema()
        clean_steps = [s.strip() for s in steps if s and s.strip()]
        pattern_key = _hash_key(title.strip().lower(), "->".join(s.lower() for s in clean_steps))
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            try:
                existing = conn.execute("SELECT * FROM workflow_candidates WHERE pattern_key = ?", (pattern_key,)).fetchone()
                if existing:
                    occ = int(existing["occurrences"]) + 1
                    status = existing["status"]
                    if status == "observed" and occ >= 2:
                        status = "candidate"
                    conn.execute(
                        "UPDATE workflow_candidates SET occurrences = ?, status = ?, updated_at = ? WHERE id = ?",
                        (occ, status, now, existing["id"]),
                    )
                    wid = existing["id"]
                else:
                    wid = f"wf-{uuid.uuid4().hex[:8]}"
                    conn.execute(
                        """
                        INSERT INTO workflow_candidates
                            (id, pattern_key, title, description, steps_json, occurrences, status, updated_at)
                        VALUES (?, ?, ?, ?, ?, 1, 'observed', ?)
                        """,
                        (wid, pattern_key, title.strip(), description.strip(), _json_dumps(clean_steps), now),
                    )
                conn.commit()
            finally:
                conn.close()
        return next(w for w in self.list_workflow_candidates() if w["id"] == wid)

    def review_workflow_candidate(self, workflow_id: str, decision: str, actor: str = "user") -> dict[str, Any]:
        self.ensure_schema()
        dec = decision.strip().lower()
        if dec not in {"approve", "reject", "disable"}:
            raise ValueError("Decision must be approve, reject, or disable")
        new_status = "approved" if dec == "approve" else ("rejected" if dec == "reject" else "disabled")
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT id FROM workflow_candidates WHERE id = ?", (workflow_id,)).fetchone()
                if not row:
                    raise KeyError(f"Workflow '{workflow_id}' not found")
                conn.execute(
                    "UPDATE workflow_candidates SET status = ?, approved_by = ?, updated_at = ? WHERE id = ?",
                    (new_status, actor, _now_iso(), workflow_id),
                )
                conn.commit()
            finally:
                conn.close()
        return next(w for w in self.list_workflow_candidates() if w["id"] == workflow_id)

    def list_workflow_candidates(self) -> list[dict[str, Any]]:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute("SELECT * FROM workflow_candidates ORDER BY occurrences DESC, updated_at DESC").fetchall()
            finally:
                conn.close()
        return [
            {
                "id": r["id"],
                "title": r["title"],
                "description": r["description"],
                "steps": _json_loads(r["steps_json"], []),
                "occurrences": r["occurrences"],
                "status": r["status"],
                "approved_by": r["approved_by"],
                "updated_at": r["updated_at"],
            }
            for r in rows
        ]

    # ── 7. Universal Inbox ──────────────────────────────────────────────────

    def _inbox_item_from_row(self, row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
        item = dict(row)
        try:
            item["metadata"] = json.loads(str(item.get("metadata_json") or "{}"))
        except (TypeError, json.JSONDecodeError):
            item["metadata"] = {}
        return item

    def get_inbox_item(self, item_id: str) -> dict[str, Any] | None:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM universal_inbox WHERE id = ?", (str(item_id),)).fetchone()
            finally:
                conn.close()
        return self._inbox_item_from_row(row) if row else None

    def list_content_inbox_items(self, limit: int = 30) -> list[dict[str, Any]]:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT * FROM universal_inbox
                    WHERE status IN ('pending_review', 'saved', 'resolved', 'added_to_knowledge', 'converted_to_task')
                    ORDER BY created_at DESC LIMIT ?
                    """,
                    (max(1, min(100, int(limit))),),
                ).fetchall()
            finally:
                conn.close()
        return [self._inbox_item_from_row(row) for row in rows]

    def capture_content_item(self, *, content: str, source_channel: str = "web") -> dict[str, Any]:
        """Stage user-shared content for review without routing it into tasks or memory."""
        self.ensure_schema()
        raw = str(content or "").strip()[:12000]
        if not raw:
            raise ValueError("Inbox content cannot be empty")
        chash = _hash_key(raw.lower())
        match = re.search(r"https?://[^\s<>]+", raw, flags=re.IGNORECASE)
        source_url = (match.group(0).rstrip(".,;:!?)]}") if match else "")[:2048]
        host = ""
        if source_url:
            host_match = re.match(r"https?://([^/:?#]+)", source_url, flags=re.IGNORECASE)
            host = (host_match.group(1).lower() if host_match else "").removeprefix("www.")
        platform = "article"
        if host.endswith(("tiktok.com", "tiktokv.com")):
            platform = "tiktok"
        elif host.endswith(("youtube.com", "youtu.be")):
            platform = "youtube"
        elif host.endswith("instagram.com"):
            platform = "instagram"
        elif host.endswith(("threads.net", "threads.com")):
            platform = "threads"
        elif host.endswith(("reddit.com", "redd.it")):
            platform = "reddit"
        elif host.endswith(("x.com", "twitter.com")):
            platform = "x"
        elif host.endswith("github.com"):
            platform = "github"
        elif host:
            platform = "web"
        content_type = {
            "tiktok": "short_form_video",
            "youtube": "long_form_video",
            "instagram": "social_post",
            "threads": "social_post",
            "reddit": "discussion_thread",
            "x": "social_post",
            "github": "repository",
            "article": "article",
            "web": "unknown_external_content",
        }.get(platform, "note")
        metadata = {
            "original_source_url": source_url,
            "canonical_url": source_url,
            "platform": platform if source_url else "user_supplied_text",
            "content_type": content_type,
            "evidence_completeness": "unresolved" if source_url else "user_supplied_text",
            "actual_retrieved_media": False,
        }
        item_id = ""
        with self._lock:
            conn = self._connect()
            try:
                dup = conn.execute(
                    "SELECT id, classification, routed_to FROM universal_inbox WHERE content_hash = ?",
                    (chash,),
                ).fetchone()
                if dup:
                    return {
                        "ok": True,
                        "duplicate": True,
                        "id": str(dup["id"]),
                        "classification": str(dup["classification"]),
                        "routed_to": str(dup["routed_to"]),
                        "item": self.get_inbox_item(str(dup["id"])),
                    }
                item_id = f"inb-{uuid.uuid4().hex[:10]}"
                now = _now_iso()
                conn.execute(
                    """
                    INSERT INTO universal_inbox
                        (id, content_hash, kind, source_channel, raw_content, classification, routed_to, status, metadata_json, created_at)
                    VALUES (?, ?, 'saved_content', ?, ?, 'saved_content', 'inbox_review', 'pending_review', ?, ?)
                    """,
                    (
                        item_id,
                        chash,
                        str(source_channel or "web")[:40],
                        raw,
                        json.dumps(metadata, ensure_ascii=False),
                        now,
                    ),
                )
                conn.commit()
            finally:
                conn.close()
        self.record_timeline_event(
            "content_captured",
            "external" if source_url else "personal",
            f"Saved content: {(source_url or raw)[:90]}",
            "Awaiting review; no task or permanent memory was created.",
            source=source_channel,
        )
        return {"ok": True, "duplicate": False, "id": item_id, "item": self.get_inbox_item(item_id)}

    def update_content_resolution(self, item_id: str, resolution: dict[str, Any]) -> dict[str, Any]:
        item = self.get_inbox_item(item_id)
        if item is None:
            raise KeyError(f"Inbox item '{item_id}' not found")
        metadata = dict(item.get("metadata") or {})
        metadata["resolution"] = resolution
        metadata["evidence_completeness"] = str(resolution.get("evidence_completeness") or "unavailable")
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "UPDATE universal_inbox SET metadata_json = ?, status = CASE WHEN status = 'pending_review' THEN 'resolved' ELSE status END WHERE id = ?",
                    (json.dumps(metadata, ensure_ascii=False), item_id),
                )
                conn.commit()
            finally:
                conn.close()
        return self.get_inbox_item(item_id) or item

    def decide_content_item(
        self,
        item_id: str,
        *,
        action: str,
        ops_engine: Any = None,
        second_brain: Any = None,
        project_id: str = "",
    ) -> dict[str, Any]:
        """Apply an explicit user decision to one staged item; discard is a reversible status."""
        item = self.get_inbox_item(item_id)
        if item is None:
            raise KeyError(f"Inbox item '{item_id}' not found")
        metadata = dict(item.get("metadata") or {})
        action_key = str(action or "").strip().lower()
        raw = str(item.get("raw_content") or "")
        source_url = str(metadata.get("original_source_url") or "")
        resolution = metadata.get("resolution") or {}
        title = str(resolution.get("title") or raw.splitlines()[0][:120] or "Saved content")
        status = "saved"
        routed_to = "inbox_review"
        if action_key in {"keep", "bookmark"}:
            status = "saved"
        elif action_key == "discard":
            status = "discarded"
            routed_to = "soft_discard"
        elif action_key == "associate_project":
            target = str(project_id or "").strip()
            if not target or not any(str(project.get("id")) == target for project in self.list_projects()):
                raise ValueError("Choose an existing active project")
            metadata["project_id"] = target
            metadata["project_associated_at"] = _now_iso()
            status = "saved"
            routed_to = f"project:{target}"
        elif action_key == "create_task":
            if ops_engine is None or not hasattr(ops_engine, "upsert_pocketdock_tasks"):
                raise ValueError("Task service is unavailable")
            task_id = f"inbox-{item_id}"
            ops_engine.upsert_pocketdock_tasks([{
                "id": task_id,
                "title": title[:140],
                "status": "todo",
                "priority": "normal",
                "source": f"inbox:{item.get('source_channel', 'web')}",
                "source_url": source_url,
            }])
            status = "converted_to_task"
            routed_to = f"pocketdock_tasks:{task_id}"
        elif action_key == "add_to_knowledge":
            if second_brain is None or not hasattr(second_brain, "upsert_note"):
                raise ValueError("Knowledge store is unavailable")
            if item.get("status") != "added_to_knowledge":
                excerpt = str(resolution.get("text_excerpt") or resolution.get("description") or "")[:1200]
                note_content = f"Source: {source_url or 'user supplied'}\r\n\r\n{raw[:2400]}"
                if excerpt:
                    note_content += f"\r\n\r\nAccessible source excerpt:\r\n{excerpt}"
                second_brain.upsert_note(
                    note_key=f"saved-content:{item_id}",
                    source_type="shared_content",
                    title=title[:100],
                    folder_label="Saved Content",
                    file_path=source_url or f"inbox://{item_id}",
                    content=note_content,
                    extra_tags=["saved_content", str(metadata.get("platform") or "shared")],
                )
            status = "added_to_knowledge"
            routed_to = "second_brain"
        else:
            raise ValueError("Unsupported inbox decision")
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "UPDATE universal_inbox SET metadata_json = ?, status = ?, routed_to = ? WHERE id = ?",
                    (json.dumps(metadata, ensure_ascii=False), status, routed_to, item_id),
                )
                conn.commit()
            finally:
                conn.close()
        return {"ok": True, "action": action_key, "item": self.get_inbox_item(item_id)}


    def ingest_inbox_item(
        self,
        *,
        content: str,
        kind: str = "auto",
        source_channel: str = "web",
        ops_engine: Any = None,
        second_brain: Any = None,
        learning_engine: Any = None,
    ) -> dict[str, Any]:
        self.ensure_schema()
        raw = content.strip()
        if not raw:
            raise ValueError("Inbox content cannot be empty")
        chash = _hash_key(raw.lower())

        with self._lock:
            conn = self._connect()
            try:
                dup = conn.execute("SELECT * FROM universal_inbox WHERE content_hash = ?", (chash,)).fetchone()
                if dup:
                    return {
                        "ok": True,
                        "duplicate": True,
                        "id": dup["id"],
                        "classification": dup["classification"],
                        "routed_to": dup["routed_to"],
                    }
            finally:
                conn.close()

        lower = raw.lower()
        if kind != "auto":
            classification = kind.strip().lower()
        elif any(tok in lower for tok in ("todo:", "task:", "remind me", "jangan lupa", "deadline", "besok harus")):
            classification = "task"
        elif any(tok in lower for tok in ("correction:", "actually ", "bukan ", "ralat", "koreksi")):
            classification = "memory_correction"
        elif re.search(r"https?://", lower) or any(tok in lower for tok in ("research", "riset", "paper", "study", "pelajari")):
            classification = "research"
        else:
            classification = "note"

        routed_to = "inbox_only"
        if classification == "task" and ops_engine is not None and hasattr(ops_engine, "upsert_pocketdock_tasks"):
            ops_engine.upsert_pocketdock_tasks([
                {
                    "id": f"inbox-{chash[:8]}",
                    "title": raw[:140],
                    "status": "todo",
                    "priority": "normal",
                    "source": f"inbox:{source_channel}",
                }
            ])
            routed_to = "pocketdock_tasks"
        elif classification == "research":
            dossier = self.create_research_dossier(topic=raw[:100], summary=f"Captured from {source_channel} inbox: {raw[:300]}")
            routed_to = f"research_dossier:{dossier['id']}"
        elif classification == "memory_correction" and learning_engine is not None and hasattr(learning_engine, "record_personal_fact"):
            learning_engine.record_personal_fact(
                category="correction",
                key=f"inbox_{chash[:8]}",
                value=raw[:300],
                confidence=0.85,
                source=f"inbox:{source_channel}",
            )
            routed_to = "personal_facts"
        elif second_brain is not None and hasattr(second_brain, "upsert_note"):
            second_brain.upsert_note(
                note_key=f"inbox:{chash[:16]}",
                source_type="inbox_item",
                title=raw[:70],
                folder_label="Saved Content",
                file_path=f"inbox://{chash[:16]}",
                content=raw,
                extra_tags=["inbox", source_channel],
            )
            routed_to = "second_brain"

        iid = f"inb-{uuid.uuid4().hex[:10]}"
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO universal_inbox
                        (id, content_hash, kind, source_channel, raw_content, classification, routed_to, status, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, 'processed', ?)
                    """,
                    (iid, chash, kind, source_channel, raw, classification, routed_to, now),
                )
                conn.commit()
            finally:
                conn.close()

        self.record_timeline_event("inbox_ingested", "personal", f"Inbox ({classification}): {raw[:70]}", f"Routed to {routed_to}", source=source_channel)
        return {"ok": True, "duplicate": False, "id": iid, "classification": classification, "routed_to": routed_to}

    def list_inbox_items(self, limit: int = 30) -> list[dict[str, Any]]:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT * FROM universal_inbox ORDER BY created_at DESC LIMIT ?",
                    (max(1, min(100, int(limit))),),
                ).fetchall()
            finally:
                conn.close()
        return [dict(r) for r in rows]

    # ── 8. Research Dossiers & Study/Teaching Aid ───────────────────────────

    def create_research_dossier(
        self,
        *,
        topic: str,
        goal_id: str = "",
        summary: str = "",
        intel_engine: Any = None,
        second_brain: Any = None,
    ) -> dict[str, Any]:
        self.ensure_schema()
        findings: list[str] = []
        sources: list[dict[str, Any]] = []
        if intel_engine is not None and hasattr(intel_engine, "list_nodes"):
            try:
                nodes = intel_engine.list_nodes(limit=30)
                q_words = [w for w in re.findall(r"[a-z0-9]{3,}", topic.lower())]
                for n in nodes:
                    text = f"{n.get('title', '')} {n.get('summary', '')}".lower()
                    if any(w in text for w in q_words):
                        findings.append(f"{n.get('title', '')}: {str(n.get('summary', ''))[:160]}")
                        sources.append({"title": n.get("title", ""), "url": n.get("url", ""), "trust_score": n.get("trust_score", 0.5)})
                    if len(findings) >= 5:
                        break
            except Exception:
                pass

        if second_brain is not None and hasattr(second_brain, "search_notes"):
            try:
                notes = second_brain.search_notes(topic, limit=3)
                for n in notes:
                    findings.append(f"[Note] {n.get('title', '')}: {str(n.get('content', ''))[:140]}")
            except Exception:
                pass

        did = f"dos-{uuid.uuid4().hex[:8]}"
        now = _now_iso()
        final_summary = summary.strip() or (
            f"Research dossier on '{topic.strip()}' with {len(findings)} grounded findings."
            if findings
            else f"Research dossier initialized for '{topic.strip()}'. Pending deeper source sweep."
        )
        open_q = [f"What are the primary constraints and actionable next steps for {topic.strip()}?"]
        next_act = [f"Review {len(sources)} linked sources", f"Connect findings to goal {goal_id}" if goal_id else "Link to an active goal"]

        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO research_dossiers
                        (id, topic, goal_id, summary, findings_json, open_questions_json, sources_json, next_actions_json, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (did, topic.strip(), goal_id, final_summary, _json_dumps(findings), _json_dumps(open_q), _json_dumps(sources), _json_dumps(next_act), now, now),
                )
                conn.commit()
            finally:
                conn.close()
        return next(d for d in self.list_research_dossiers() if d["id"] == did)

    def get_research_dossier(self, dossier_id: str) -> dict[str, Any] | None:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT id,topic,summary FROM research_dossiers WHERE id=?", (dossier_id,)).fetchone()
                return dict(row) if row else None
            finally:
                conn.close()

    def list_research_dossiers(self, limit: int = 20) -> list[dict[str, Any]]:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT * FROM research_dossiers ORDER BY updated_at DESC LIMIT ?",
                    (max(1, min(50, int(limit))),),
                ).fetchall()
            finally:
                conn.close()
        return [
            {
                "id": r["id"],
                "topic": r["topic"],
                "goal_id": r["goal_id"],
                "summary": r["summary"],
                "findings": _json_loads(r["findings_json"], []),
                "open_questions": _json_loads(r["open_questions_json"], []),
                "sources": _json_loads(r["sources_json"], []),
                "next_actions": _json_loads(r["next_actions_json"], []),
                "created_at": r["created_at"],
                "updated_at": r["updated_at"],
            }
            for r in rows
        ]

    def generate_study_pack(self, topic: str, mode: str = "quiz", second_brain: Any = None) -> dict[str, Any]:
        notes: list[dict[str, Any]] = []
        if second_brain is not None and hasattr(second_brain, "search_notes"):
            try:
                notes = second_brain.search_notes(topic, limit=5)
            except Exception:
                notes = []
        concepts = [str(n.get("title", "")).strip() for n in notes if n.get("title")] or [topic.strip()]
        cards = [
            {
                "prompt": f"Explain the core principle behind: {c}",
                "hint": str(notes[idx].get("content", ""))[:140] if idx < len(notes) else f"Connect {c} to practical examples.",
            }
            for idx, c in enumerate(concepts[:5])
        ]
        return {
            "ok": True,
            "topic": topic.strip(),
            "mode": mode,
            "grounded_notes_count": len(notes),
            "items": cards,
            "generated_at": _now_iso(),
        }

    # ── 9. Opt-in Session-Scoped Ambient Device Context ─────────────────────

    def set_ambient_context(
        self,
        *,
        session_id: str,
        device_label: str,
        opted_in: bool,
        context: dict[str, Any] | None = None,
        ttl_minutes: int = 60,
    ) -> dict[str, Any]:
        self.ensure_schema()
        sid = session_id.strip() or f"amb-{uuid.uuid4().hex[:8]}"
        now_dt = _now_wib()
        exp = (now_dt + timedelta(minutes=max(5, min(480, int(ttl_minutes))))).isoformat(timespec="seconds")
        now_str = now_dt.isoformat(timespec="seconds")
        with self._lock:
            conn = self._connect()
            try:
                if not opted_in:
                    conn.execute("DELETE FROM ambient_context_sessions WHERE session_id = ?", (sid,))
                    conn.commit()
                    return {"ok": True, "session_id": sid, "opted_in": False, "revoked": True}
                # Strip any accidental secret-like keys
                safe_ctx = {
                    str(k): v
                    for k, v in (context or {}).items()
                    if not any(s in str(k).lower() for s in ("token", "password", "secret", "cookie", "key"))
                }
                conn.execute(
                    """
                    INSERT INTO ambient_context_sessions (session_id, device_label, opted_in, context_json, expires_at, updated_at)
                    VALUES (?, ?, 1, ?, ?, ?)
                    ON CONFLICT(session_id) DO UPDATE SET
                        device_label = excluded.device_label,
                        opted_in = 1,
                        context_json = excluded.context_json,
                        expires_at = excluded.expires_at,
                        updated_at = excluded.updated_at
                    """,
                    (sid, device_label.strip() or "device", _json_dumps(safe_ctx), exp, now_str),
                )
                conn.commit()
            finally:
                conn.close()
        return {"ok": True, "session_id": sid, "opted_in": True, "expires_at": exp, "context": safe_ctx}

    # ── 10. Personal Timeline ───────────────────────────────────────────────

    def record_timeline_event(
        self,
        event_type: str,
        domain: str,
        title: str,
        details: str = "",
        source: str = "system",
    ) -> None:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO personal_timeline (event_type, domain, title, details, source, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (event_type, domain, title[:200], details[:500], source, _now_iso()),
                )
                conn.commit()
            finally:
                conn.close()

    def get_timeline(self, limit: int = 40, domain: str | None = None) -> list[dict[str, Any]]:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                if domain:
                    rows = conn.execute(
                        "SELECT * FROM personal_timeline WHERE domain = ? ORDER BY id DESC LIMIT ?",
                        (domain.strip().lower(), max(1, min(150, int(limit)))),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT * FROM personal_timeline ORDER BY id DESC LIMIT ?",
                        (max(1, min(150, int(limit))),),
                    ).fetchall()
            finally:
                conn.close()
        return [dict(r) for r in rows]

    # ── 11. Capability Discovery & Action Dry-Run Preview ───────────────────

    def get_capability_registry(
        self,
        *,
        vector_engine: Any = None,
        compute_mesh: Any = None,
        ops_engine: Any = None,
        intel_engine: Any = None,
        learning_engine: Any = None,
        google_workspace: Any = None,
        openclaw_bridge: Any = None,
    ) -> dict[str, Any]:
        from cognitive_continuity import build_unified_capability_registry

        return build_unified_capability_registry(
            vector_engine=vector_engine,
            compute_mesh=compute_mesh,
            ops_engine=ops_engine,
            intel_engine=intel_engine,
            learning_engine=learning_engine,
            google_workspace=google_workspace,
            openclaw_bridge=openclaw_bridge,
            checked_at=_now_iso(),
        )

    def preview_action(self, action_type: str, target: str = "", params: dict[str, Any] | None = None) -> dict[str, Any]:
        act = action_type.strip().lower()
        p = params or {}
        high_risk = act in {"control_fedora", "control_desktop_pc", "set_protocol", "correct_personal_fact", "delete_project"}
        return {
            "ok": True,
            "action_type": act,
            "target": target,
            "params": p,
            "reversible": act not in {"delete_project"},
            "requires_confirmation": high_risk,
            "impact_summary": f"Dry-run preview: '{act}' targeting '{target or 'workspace'}' with keys {sorted(p.keys())}.",
            "warnings": ["Mutates live device/state; confirm before executing."] if high_risk else [],
        }

    # ── 12. Real Proactive Telegram Delivery & Repo/Goal Integrations ───────

    async def deliver_proactive_to_telegram(self, ops_engine: Any, *, limit: int = 3) -> dict[str, Any]:
        """Deliver undelivered proactive notifications to Telegram, respecting quiet hours and dedup."""
        self.ensure_schema()
        now_dt = _now_wib()
        # Respect canonical ReminderService quiet hours when configured; fall back to 23:00-06:00 WIB
        in_quiet = now_dt.hour >= 23 or now_dt.hour < 6
        try:
            from reminder_service import ReminderService

            rem_svc = ReminderService(connect_fn=self._connect, lock=self._lock, auto_init=False)
            qh = rem_svc.get_quiet_hours_config()
            if isinstance(qh, dict):
                if not qh.get("enabled", True):
                    in_quiet = False
                else:
                    from zoneinfo import ZoneInfo

                    tz_name = str(qh.get("timezone") or "Asia/Jakarta")
                    try:
                        qh_now = datetime.now(ZoneInfo(tz_name))
                    except Exception:
                        qh_now = now_dt
                    sh, sm = (int(x) for x in str(qh.get("start") or "23:00").split(":", 1))
                    eh, em = (int(x) for x in str(qh.get("end") or "06:00").split(":", 1))
                    if not (0 <= sh <= 23 and 0 <= sm <= 59 and 0 <= eh <= 23 and 0 <= em <= 59):
                        sh, sm, eh, em = 23, 0, 6, 0
                    cur_m = qh_now.hour * 60 + qh_now.minute
                    s_m, e_m = sh * 60 + sm, eh * 60 + em
                    in_quiet = (cur_m >= s_m or cur_m < e_m) if s_m > e_m else (s_m <= cur_m < e_m)
        except Exception:
            pass
        if in_quiet:
            return {"ok": True, "delivered": 0, "skipped_reason": "quiet_hours"}
        if ops_engine is None or not hasattr(ops_engine, "send_telegram_message"):
            return {"ok": False, "delivered": 0, "error": "ops_engine_unavailable"}

        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT * FROM proactive_notifications WHERE status = 'pending' ORDER BY created_at DESC LIMIT 20"
                ).fetchall()
            finally:
                conn.close()

        from notification_intelligence import NotificationIntelligenceEngine

        notif_engine = NotificationIntelligenceEngine(connect_fn=self._connect, lock=self._lock)
        delivered_ids: list[str] = []
        errors: list[str] = []
        for r in rows:
            if len(delivered_ids) >= limit:
                break
            channels = _json_loads(r["delivered_channels_json"], [])
            if "telegram" in channels or "telegram_digest" in channels:
                continue
            topic = str(r["topic"] or "habit_nudges")
            urgency = str(r["urgency"] or "normal").lower() if "urgency" in r.keys() else "normal"
            if topic == "calendar_reminder":
                mapped_cat = "personal_reminders"
                mapped_sev = "high" if urgency in ("normal", "high", "urgent", "critical") else "medium"
            elif topic in {"academic_work", "personal_reminders", "system_alerts", "weather"}:
                mapped_cat = topic
                mapped_sev = "high" if urgency in ("high", "urgent", "critical") else "medium"
            else:
                mapped_cat = "habit_nudges"
                mapped_sev = "high" if urgency in ("urgent", "critical") else "low"
            ingested = notif_engine.ingest_event(
                {
                    "title": str(r["title"] or "Personal Update"),
                    "summary": str(r["body"] or ""),
                    "category": mapped_cat,
                    "source": "personal_os_proactive",
                    "severity": mapped_sev,
                },
                send_fn=None,
            )
            if ingested.get("delivery_policy") == "immediate":
                msg = f"[FRIDAY · {topic.upper()}] {r['title']}\n{r['body']}"
                try:
                    res = await ops_engine.send_telegram_message(msg)
                    if isinstance(res, dict) and res.get("ok"):
                        channels.append("telegram")
                        with self._lock:
                            conn = self._connect()
                            try:
                                conn.execute(
                                    "UPDATE proactive_notifications SET delivered_channels_json = ?, status = 'delivered' WHERE id = ?",
                                    (_json_dumps(channels), r["id"]),
                                )
                                conn.commit()
                            finally:
                                conn.close()
                        delivered_ids.append(r["id"])
                    else:
                        errors.append(str((res or {}).get("error", "telegram_send_failed")))
                except Exception as exc:
                    errors.append(str(exc)[:120])
            else:
                # Routed to 12h digest or suppressed cleanly — mark as queued_digest so it won't spam individually
                channels.append("telegram_digest")
                with self._lock:
                    conn = self._connect()
                    try:
                        conn.execute(
                            "UPDATE proactive_notifications SET delivered_channels_json = ?, status = 'delivered' WHERE id = ?",
                            (_json_dumps(channels), r["id"]),
                        )
                        conn.commit()
                    finally:
                        conn.close()
                delivered_ids.append(r["id"])

        return {"ok": True, "delivered": len(delivered_ids), "ids": delivered_ids, "errors": errors}

    def sync_repo_project_context(self, project_id: str) -> dict[str, Any]:
        """Inspect actual git repository metadata (branch, commits, dirty files) for a tracked project."""
        proj = self.get_project(project_id)
        if not proj:
            raise KeyError(f"Project '{project_id}' not found")
        repo = Path(proj["repo_path"]) if proj.get("repo_path") else self.workspace_dir
        if not (repo / ".git").exists():
            return {"ok": False, "project_id": project_id, "error": f"No .git repository at {repo}"}
        try:
            branch = subprocess.run(["git", "-C", str(repo), "rev-parse", "--abbrev-ref", "HEAD"], capture_output=True, text=True, timeout=2).stdout.strip()
            log = subprocess.run(["git", "-C", str(repo), "log", "-n", "5", "--oneline"], capture_output=True, text=True, timeout=2).stdout.strip().splitlines()
            status = subprocess.run(["git", "-C", str(repo), "status", "--short"], capture_output=True, text=True, timeout=2).stdout.strip().splitlines()
            summary = f"Branch {branch}; {len(status)} modified; latest: {log[0] if log else 'n/a'}"
            updated = self.upsert_project(project_id=project_id, name=proj["name"], repo_path=str(repo), branch=branch, summary=summary)
            self.update_world_state("dev", f"project:{project_id}", {"branch": branch, "dirty_files": len(status), "recent_commits": log[:3]}, source="git_repo", ttl_minutes=30)
            return {"ok": True, "project": updated, "recent_commits": log, "dirty_files": status[:15]}
        except Exception as exc:
            return {"ok": False, "project_id": project_id, "error": str(exc)[:160]}

    def run_autonomous_goal_research(self, *, intel_engine: Any = None, second_brain: Any = None) -> dict[str, Any]:
        """Generate or refresh a grounded research dossier for the highest-priority active goal."""
        goals = self.list_goals(status="active")
        for g in goals:
            topics = g.get("research_topics") or []
            if topics:
                dossier = self.create_research_dossier(topic=str(topics[0]), goal_id=g["id"], intel_engine=intel_engine, second_brain=second_brain)
                return {"ok": True, "goal_id": g["id"], "dossier_id": dossier["id"], "topic": dossier["topic"]}
        return {"ok": True, "skipped": True, "reason": "no_active_goal_with_research_topics"}

    # ── 13. Resumable Task Execution Sessions ───────────────────────────────

    def create_task_session(
        self,
        *,
        title: str,
        steps: list[dict[str, Any]],
        max_retries: int = 2,
        timeout_seconds: int = 30,
    ) -> dict[str, Any]:
        self.ensure_schema()
        normalized: list[dict[str, Any]] = []
        for idx, s in enumerate(steps):
            act = str(s.get("action_type", "")).strip().lower()
            if act not in ALLOWLISTED_AUTOMATION_ACTIONS:
                raise ValueError(f"Step {idx} action '{act}' is not allowlisted")
            normalized.append({
                "index": idx,
                "name": str(s.get("name", f"Step {idx + 1}")),
                "action_type": act,
                "params": dict(s.get("params") or {}),
                "idempotency_key": str(s.get("idempotency_key") or f"step-{idx}-{_hash_key(title, act, str(idx))}"),
                "status": "pending",
                "result": None,
            })
        sid = f"tsess-{uuid.uuid4().hex[:10]}"
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO task_sessions
                        (id, title, steps_json, current_step, status, checkpoint_json, retries, max_retries, timeout_seconds, created_at, updated_at)
                    VALUES (?, ?, ?, 0, 'pending', '{}', 0, ?, ?, ?, ?)
                    """,
                    (sid, title.strip(), _json_dumps(normalized), max(0, int(max_retries)), max(5, int(timeout_seconds)), now, now),
                )
                conn.commit()
            finally:
                conn.close()
        return self.get_task_session(sid)  # type: ignore[return-value]

    def get_task_session(self, session_id: str) -> dict[str, Any] | None:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                r = conn.execute("SELECT * FROM task_sessions WHERE id = ?", (session_id,)).fetchone()
            finally:
                conn.close()
        if not r:
            return None
        return {
            "id": r["id"],
            "title": r["title"],
            "steps": _json_loads(r["steps_json"], []),
            "current_step": r["current_step"],
            "status": r["status"],
            "checkpoint": _json_loads(r["checkpoint_json"], {}),
            "retries": r["retries"],
            "max_retries": r["max_retries"],
            "timeout_seconds": r["timeout_seconds"],
            "last_error": r["last_error"],
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
        }

    def list_task_sessions(self, limit: int = 20) -> list[dict[str, Any]]:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute("SELECT id FROM task_sessions ORDER BY updated_at DESC LIMIT ?", (max(1, min(50, int(limit))),)).fetchall()
            finally:
                conn.close()
        return [s for r in rows if (s := self.get_task_session(r["id"])) is not None]

    def resume_task_session(
        self,
        session_id: str,
        *,
        ops_engine: Any = None,
        store: Any = None,
        max_steps: int | None = None,
    ) -> dict[str, Any]:
        """Execute remaining pending steps from checkpoint without repeating completed steps."""
        sess = self.get_task_session(session_id)
        if not sess:
            raise KeyError(f"Task session '{session_id}' not found")
        if sess["status"] in {"cancelled", "completed"}:
            return sess

        steps = list(sess["steps"])
        executed_now = 0
        for idx, step in enumerate(steps):
            if step["status"] == "completed":
                continue
            if max_steps is not None and executed_now >= max_steps:
                break

            act = step["action_type"]
            p = step.get("params") or {}
            try:
                if act == "create_task" and ops_engine is not None and hasattr(ops_engine, "upsert_pocketdock_tasks"):
                    ops_engine.upsert_pocketdock_tasks([{
                        "id": f"sess-{step['idempotency_key'][:10]}",
                        "title": str(p.get("title", step["name"])),
                        "status": "todo",
                        "priority": str(p.get("priority", "normal")),
                        "source": f"task_session:{session_id}",
                    }])
                elif act == "emit_proactive_notice":
                    self.emit_proactive_notification(
                        topic=str(p.get("topic", "tasks")),
                        title=str(p.get("title", step["name"])),
                        body=str(p.get("body", f"Completed step {step['name']}")),
                        dedup_hint=step["idempotency_key"],
                        respect_quiet_hours=False,
                    )
                elif act == "create_research_dossier":
                    self.create_research_dossier(topic=str(p.get("topic", step["name"])), summary=str(p.get("summary", "")))
                elif act == "set_protocol" and store is not None and hasattr(store, "set_protocol"):
                    store.set_protocol(str(p.get("mode", "normal")))
                elif act == "record_timeline":
                    self.record_timeline_event("task_step", "work", str(p.get("title", step["name"])), session_id, source="task_session")

                step["status"] = "completed"
                step["result"] = {"ok": True, "at": _now_iso()}
                executed_now += 1
            except Exception as exc:
                retries = sess["retries"] + 1
                new_status = "failed" if retries > sess["max_retries"] else "paused"
                with self._lock:
                    conn = self._connect()
                    try:
                        conn.execute(
                            "UPDATE task_sessions SET steps_json = ?, current_step = ?, status = ?, retries = ?, last_error = ?, updated_at = ? WHERE id = ?",
                            (_json_dumps(steps), idx, new_status, retries, str(exc)[:200], _now_iso(), session_id),
                        )
                        conn.commit()
                    finally:
                        conn.close()
                return self.get_task_session(session_id)  # type: ignore[return-value]

        all_done = all(s["status"] == "completed" for s in steps)
        next_idx = next((i for i, s in enumerate(steps) if s["status"] != "completed"), len(steps))
        final_status = "completed" if all_done else "paused"
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "UPDATE task_sessions SET steps_json = ?, current_step = ?, status = ?, checkpoint_json = ?, updated_at = ? WHERE id = ?",
                    (_json_dumps(steps), next_idx, final_status, _json_dumps({"last_completed_idx": next_idx - 1}), _now_iso(), session_id),
                )
                conn.commit()
            finally:
                conn.close()
        return self.get_task_session(session_id)  # type: ignore[return-value]

    def cancel_task_session(self, session_id: str) -> dict[str, Any]:
        sess = self.get_task_session(session_id)
        if not sess:
            raise KeyError(f"Task session '{session_id}' not found")
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("UPDATE task_sessions SET status = 'cancelled', updated_at = ? WHERE id = ?", (_now_iso(), session_id))
                conn.commit()
            finally:
                conn.close()
        return self.get_task_session(session_id)  # type: ignore[return-value]

    # ── 14. Unified Intelligence Search ─────────────────────────────────────

    def unified_search(
        self,
        query: str,
        *,
        learning_engine: Any = None,
        second_brain: Any = None,
        intel_engine: Any = None,
        vector_engine: Any = None,
        ops_engine: Any = None,
        google_workspace: Any = None,
        proactive_engine: Any = None,
        web_intel: Any = None,
        artifact_service: Any = None,
        limit: int = 12,
        mode: str = "hybrid",
        source_types: list[str] | None = None,
    ) -> dict[str, Any]:
        """Search personal sources, connected Drive indexes, saved research, artifacts, and semantic recall."""
        q = query.strip()
        search_mode = mode if mode in {"exact", "hybrid", "semantic"} else "hybrid"
        selected_sources = {str(source).strip().lower() for source in (source_types or []) if str(source).strip()}
        if not q:
            return {"ok": True, "query": q, "mode": search_mode, "hits": []}
        terms = [word for word in re.findall(r"[a-z0-9]{2,}", q.lower())]
        hits: list[dict[str, Any]] = []
        seen_keys: set[str] = set()

        def score_text(value: str) -> float:
            low = value.lower()
            if not terms:
                return 0.0
            matched = sum(1 for term in terms if term in low)
            return round(matched / len(terms), 3) if matched else 0.0

        def add_hit(
            key: str,
            source_type: str,
            title: str,
            snippet: str,
            trust: str,
            timestamp: str,
            score: float,
            metadata: dict[str, Any] | None = None,
        ) -> None:
            if key in seen_keys or score <= 0:
                return
            seen_keys.add(key)
            hit = {
                "key": key,
                "source_type": source_type,
                "title": title[:140],
                "snippet": snippet[:260],
                "trust_level": trust,
                "observed_at": timestamp,
                "score": round(float(score), 4),
            }
            if metadata:
                hit.update(metadata)
            hits.append(hit)

        for project in self.list_projects():
            blob = f"{project['name']} {project['summary']} " + " ".join(
                decision.get("decision", "") for decision in project.get("decisions", [])
            )
            add_hit(
                f"project:{project['id']}", "project", project["name"], blob,
                "user_authored", project["updated_at"], score_text(blob) + 0.1,
            )

        for dossier in self.list_research_dossiers(limit=40):
            blob = f"{dossier['topic']} {dossier['summary']} " + " ".join(dossier.get("findings", []))
            add_hit(
                f"dossier:{dossier['id']}", "research_dossier", dossier["topic"], dossier["summary"],
                "grounded_synthesis", dossier["updated_at"], score_text(blob) + 0.08,
            )

        for event in self.get_timeline(limit=80):
            blob = f"{event['title']} {event['details']}"
            add_hit(
                f"timeline:{event['id']}", "timeline", event["title"], event["details"],
                "system_observed", event["created_at"], score_text(blob),
            )

        if learning_engine is not None and hasattr(learning_engine, "list_personal_facts"):
            try:
                for fact in learning_engine.list_personal_facts(limit=100):
                    blob = f"{fact.get('category', '')} {fact.get('fact', fact.get('value', ''))}"
                    add_hit(
                        f"fact:{fact.get('id')}", "personal_memory", str(fact.get("category", "fact")),
                        blob, "user_personal", str(fact.get("updated_at", "")), score_text(blob) + 0.15,
                    )
            except Exception:
                pass
        if learning_engine is not None and hasattr(learning_engine, "recall_reflexions"):
            try:
                for lesson in learning_engine.recall_reflexions(q, limit=5):
                    blob = f"{lesson.get('lesson', '')} {lesson.get('preventive_rule', '')}"
                    add_hit(
                        f"reflexion:{lesson.get('id')}", "reflective_lesson",
                        str(lesson.get("topic", "lesson")), blob, "verified_lesson",
                        str(lesson.get("created_at", "")), 0.75,
                    )
            except Exception:
                pass

        if second_brain is not None and hasattr(second_brain, "list_notes"):
            try:
                for note in second_brain.list_notes(query=q, limit=8):
                    add_hit(
                        f"note:{note.get('note_key')}", "note", str(note.get("title", "")),
                        str(note.get("excerpt", "")), "user_notes", str(note.get("updated_at", "")), 0.8, {"note_id": note.get("id")},
                    )
            except Exception:
                pass

        if intel_engine is not None and hasattr(intel_engine, "list_nodes"):
            try:
                for node in intel_engine.list_nodes(limit=80):
                    blob = f"{node.get('title', '')} {node.get('summary', '')}"
                    score = score_text(blob)
                    if score > 0:
                        add_hit(
                            f"intel:{node.get('id')}", "external_intel", str(node.get("title", "")),
                            str(node.get("summary", "")),
                            f"external_trust_{node.get('trust_score', 0.5)}",
                            str(node.get("updated_at", "")), score,
                            {"url": str(node.get("url") or node.get("source_url") or "")},
                        )
            except Exception:
                pass

        if ops_engine is not None:
            try:
                for task in ops_engine.list_pocketdock_tasks():
                    title = str(task.get("title") or task.get("name") or "PocketDock task")
                    blob = f"{title} {task.get('description', '')} {task.get('notes', '')}"
                    add_hit(
                        f"task:{task.get('id')}", "task", title, blob,
                        "user_task", str(task.get("updated_at") or task.get("updatedAt") or ""),
                        score_text(blob) + 0.12,
                        {"url": str(task.get("source_url") or "")},
                    )
            except Exception:
                pass
            try:
                for thread in ops_engine.list_chat_threads(limit=250):
                    messages = thread.get("messages") or []

                    def flatten_message(value: Any) -> str:
                        if isinstance(value, str):
                            return value
                        if isinstance(value, list):
                            return " ".join(flatten_message(part) for part in value)
                        if isinstance(value, dict):
                            return " ".join(
                                flatten_message(value.get(key))
                                for key in ("content", "text", "parts")
                                if value.get(key) is not None
                            )
                        return ""

                    body = " ".join(flatten_message(message) for message in messages[-40:])[:6000]
                    title = str(thread.get("title") or "Conversation")
                    blob = f"{title} {body}"
                    add_hit(
                        f"conversation:{thread.get('id')}", "conversation", title,
                        body or title, "user_conversation", str(thread.get("updatedAt") or ""),
                        score_text(blob) + 0.08,
                    )
            except Exception:
                pass

        for item in self.list_content_inbox_items(limit=60):
            metadata = item.get("metadata") or {}
            resolution = metadata.get("resolution") or {}
            title = str(resolution.get("title") or item.get("raw_content") or "Saved content").splitlines()[0]
            excerpt = str(resolution.get("text_excerpt") or resolution.get("description") or "")
            blob = f"{title} {item.get('raw_content', '')} {excerpt}"
            add_hit(
                f"saved_content:{item.get('id')}", "saved_content", title, excerpt or str(item.get("raw_content", "")),
                "user_saved_external_reference", str(item.get("created_at") or ""), score_text(blob) + 0.1,
                {"url": str(metadata.get("canonical_url") or metadata.get("original_source_url") or ""),
                 "platform": str(metadata.get("platform") or "")},
            )

        if proactive_engine is not None and hasattr(proactive_engine, "list_calendar_events"):
            try:
                for event in proactive_engine.list_calendar_events()[:250]:
                    title = str(event.get("title") or "Calendar event")
                    details = str(event.get("notes") or event.get("description") or "")
                    start_at = str(event.get("start_iso") or event.get("start") or "")
                    blob = f"{title} {details} {start_at}"
                    add_hit(
                        f"calendar:{event.get('id')}", "calendar_event", title,
                        f"{start_at} {details}".strip(), "user_calendar", start_at,
                        score_text(blob), {"url": str(event.get("url") or "")},
                    )
            except Exception:
                pass

        if web_intel is not None and hasattr(web_intel, "list_research_sessions"):
            try:
                for session in web_intel.list_research_sessions(limit=50):
                    topic = str(session.get("topic") or "Research session")
                    status = str(session.get("status") or "")
                    stage = str(session.get("stage") or "")
                    blob = f"{topic} {status} {stage}"
                    add_hit(
                        f"web_research:{session.get('id')}", "web_research_session", topic,
                        f"{status} · {stage}".strip(" ·"), "user_research", str(session.get("updated_at") or session.get("created_at") or ""),
                        score_text(blob) + 0.06,
                        {"session_id": str(session.get("id") or ""), "status": status,
                         "dossier_id": str(session.get("dossier_id") or "")},
                    )
            except Exception:
                pass

        if artifact_service is not None:
            try:
                records, _total = artifact_service.store.search(query=q, limit=12, offset=0)
                for record in records:
                    title = str(record.filename)
                    blob = f"{title} {record.format.value} {record.conversation_id} {record.turn_id}"
                    add_hit(
                        f"artifact:{record.id}", "artifact", title,
                        f"{record.format.value.upper()} · version {record.version} · {record.size_bytes} bytes",
                        "user_generated_artifact", record.created_at.isoformat(), score_text(blob) + 0.1,
                        {"artifact_id": record.id, "format": record.format.value,
                         "version": record.version, "parent_id": record.parent_id},
                    )
            except Exception:
                pass

        if google_workspace is not None and hasattr(google_workspace, "search_indexed_knowledge"):
            try:
                drive = google_workspace.search_indexed_knowledge(q, limit=8)
                for document in drive.get("results", []):
                    blob = f"{document.get('file_name', '')} {document.get('excerpt', '')}"
                    add_hit(
                        f"google_drive:{document.get('doc_key')}:{document.get('section_ref')}",
                        "google_drive", str(document.get("file_name") or "Google Drive file"),
                        str(document.get("excerpt") or ""), str(drive.get("trust_level") or "untrusted_private_document"),
                        str(document.get("modified_time") or document.get("indexed_at") or ""),
                        score_text(blob) + 0.16,
                        {"account_key": str(document.get("account_key") or ""),
                         "url": str(document.get("source_url") or ""),
                         "section_ref": str(document.get("section_ref") or "")},
                    )
            except Exception:
                pass
        if google_workspace is not None and hasattr(google_workspace, "list_selected_calendar_events"):
            try:
                calendar_snapshot = google_workspace.list_selected_calendar_events()
                for event in (calendar_snapshot.get("events") or [])[:250]:
                    title = str(event.get("title") or "Google Calendar event")
                    start_at = str(event.get("start_iso") or "")
                    details = str(event.get("schedule_detail") or event.get("notes") or "")
                    blob = f"{title} {start_at} {details} {event.get('calendar_name', '')}"
                    add_hit(
                        f"google_calendar:{event.get('id')}", "google_calendar_event", title,
                        f"{start_at} {details}".strip(), "user_calendar", start_at,
                        score_text(blob),
                        {"url": str(event.get("url") or ""),
                         "account_key": str(event.get("account_key") or ""),
                         "stale": bool(event.get("stale"))},
                    )
            except Exception:
                pass

        if search_mode != "exact" and vector_engine is not None and hasattr(vector_engine, "hybrid_search"):
            try:
                vector_hits, retrieval_mode = vector_engine.hybrid_search(q, top_k=8, use_reranker=True)
                for vector_hit in vector_hits:
                    add_hit(
                        str(vector_hit.get("doc_key")), f"vector:{vector_hit.get('kind', 'memory')}",
                        str(vector_hit.get("title", "")), str(vector_hit.get("text", "")),
                        str(retrieval_mode), "", float(vector_hit.get("rerank_score") or vector_hit.get("score") or 0.7),
                    )
            except Exception:
                pass

        if selected_sources:
            hits = [hit for hit in hits if str(hit.get("source_type", "")).lower() in selected_sources]
        hits.sort(key=lambda hit: hit["score"], reverse=True)
        bounded = hits[: max(1, min(30, int(limit)))]
        return {
            "ok": True,
            "query": q,
            "mode": search_mode,
            "sources": sorted(selected_sources),
            "count": len(bounded),
            "hits": bounded,
        }

    def get_integration_health(
        self,
        *,
        vector_engine: Any = None,
        ops_engine: Any = None,
        compute_mesh: Any = None,
    ) -> dict[str, Any]:
        checks: list[dict[str, Any]] = []
        ws = self.get_world_state()
        stale_domains = [
            f"{d}.{k}"
            for d, entries in ws.get("domains", {}).items()
            for k, meta in entries.items()
            if meta.get("freshness") in {"stale", "expired"}
        ]
        checks.append({
            "id": "world_state",
            "status": "degraded" if stale_domains else "healthy",
            "details": f"{len(stale_domains)} stale keys" if stale_domains else "all fresh",
            "recovery": "Run POST /api/os/world-state?refresh=true" if stale_domains else "",
        })
        if vector_engine is not None and hasattr(vector_engine, "get_status"):
            vs = vector_engine.get_status()
            checks.append({
                "id": "qdrant_vector",
                "status": "healthy" if vs.get("qdrant_reachable") else "degraded",
                "details": f"points={vs.get('points_count', 0)}, circuit_open={vs.get('circuit_open')}",
                "recovery": "Check qdrant.service or fall back to SQLite FTS5" if not vs.get("qdrant_reachable") else "",
            })
        if ops_engine is not None and hasattr(ops_engine, "get_telegram_status"):
            try:
                ts = ops_engine.get_telegram_status()
                checks.append({
                    "id": "telegram",
                    "status": "healthy" if ts.get("configured") else "unconfigured",
                    "details": f"configured={bool(ts.get('configured'))}",
                    "recovery": "Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in bridge/.env" if not ts.get("configured") else "",
                })
            except Exception as exc:
                checks.append({"id": "telegram", "status": "error", "details": str(exc)[:100], "recovery": "Inspect ops_engine"})
        if compute_mesh is not None and hasattr(compute_mesh, "list_workers"):
            workers = compute_mesh.list_workers()
            online = sum(1 for w in workers if w.get("status") == "online")
            checks.append({
                "id": "compute_mesh",
                "status": "healthy" if online > 0 else "standby",
                "details": f"{online}/{len(workers)} workers online",
                "recovery": "Start worker/aoi_worker.py on local node when needed" if online == 0 else "",
            })
        overall = "healthy" if all(c["status"] in {"healthy", "standby"} for c in checks) else "degraded"
        return {"ok": True, "overall": overall, "checked_at": _now_iso(), "checks": checks}

    def generate_daily_briefing(
        self,
        *,
        ops_engine: Any = None,
        learning_engine: Any = None,
        intel_engine: Any = None,
        store: Any = None,
    ) -> dict[str, Any]:
        proto_mode = "normal"
        if store is not None:
            try:
                proto_mode = str((store.get_protocol() or {}).get("mode", "normal"))
            except Exception:
                pass
        if proto_mode in {"ghost", "barndoor"}:
            return {"ok": True, "suppressed": True, "reason": f"protocol:{proto_mode}", "generated_at": _now_iso()}

        goals = self.list_goals(status="active")
        projects = self.list_projects()
        tasks = ops_engine.list_pocketdock_tasks() if ops_engine and hasattr(ops_engine, "list_pocketdock_tasks") else []
        open_tasks = [task for task in tasks if str(task.get("status", "")).lower() not in {"done", "completed"}]
        overnight = learning_engine.get_overnight_learning_summary() if learning_engine and hasattr(learning_engine, "get_overnight_learning_summary") else {}
        intel = intel_engine.list_nodes(limit=5) if intel_engine and hasattr(intel_engine, "list_nodes") else []
        deadlines: list[dict[str, Any]] = []
        for goal in goals:
            due_at = str(goal.get("due_at") or "")
            parsed_due = _parse_deadline(due_at)
            if parsed_due:
                deadlines.append({"title": goal["title"], "due_at": due_at, "source_type": "goal", "overdue": parsed_due < _now_wib()})
        for task in open_tasks:
            due_at = str(task.get("due_at") or task.get("dueAt") or "")
            parsed_due = _parse_deadline(task.get("due_at") or task.get("dueAt"))
            if parsed_due:
                deadlines.append({"title": str(task.get("title") or task.get("name") or "Task"), "due_at": due_at, "source_type": "task", "overdue": parsed_due < _now_wib()})
        deadlines.sort(key=lambda item: (_parse_deadline(item["due_at"]) or _now_wib(), str(item["title"])))
        overdue_deadlines = [item for item in deadlines if item["overdue"]]
        upcoming_deadlines = [item for item in deadlines if not item["overdue"]]
        campus_preparation: list[dict[str, Any]] = []
        if store is not None and hasattr(store, "get_campus"):
            from campus_engine import campus_preparation_candidates
            from snapshot_store import SnapshotStore

            campus_data = store.get_campus()
            campus_preparation = campus_preparation_candidates(
                campus_data, last_success=SnapshotStore.campus_sync_timestamp(campus_data), now=_now_wib(),
            )

        return {
            "ok": True,
            "suppressed": False,
            "generated_at": _now_iso(),
            "protocol": proto_mode,
            "active_goals": [{"title": g["title"], "priority": g["priority"], "progress_pct": g["progress_pct"]} for g in goals[:5]],
            "active_projects": [{"name": p["name"], "branch": p["branch"], "summary": p["summary"]} for p in projects[:4]],
            "open_tasks_count": len(open_tasks),
            "top_tasks": [task.get("title", task.get("name", "")) for task in open_tasks[:5]],
            "overdue_deadlines": overdue_deadlines[:8],
            "upcoming_deadlines": upcoming_deadlines[:8],
            "campus_preparation": campus_preparation,
            "overnight_learning": overnight,
            "top_intel": [{"title": n.get("title", ""), "category": n.get("category", "")} for n in intel[:3]],
            "active_intentions": self.list_intentions(limit=5),
            "open_loops": self.list_open_loops(status="open", limit=5),
        }

    # ------------------------------------------------------------------
    # PHASE A/B/C: Intentions, Open Loops, Outcomes, Dependencies, Rehydration
    # ------------------------------------------------------------------

    INTENTION_STATUSES = {
        "exploring",
        "considering",
        "active",
        "waiting",
        "blocked",
        "decided",
        "executing",
        "completed",
        "paused",
        "abandoned",
        "superseded",
        "reconsideration_suggested",
    }

    OUTCOME_STATUSES = {
        "not_evaluated",
        "awaiting_feedback",
        "partially_achieved",
        "achieved_with_evidence",
        "not_achieved",
        "invalidated",
        "abandoned",
        "unable_to_verify",
    }

    DEPENDENCY_STATUSES = {
        "ready",
        "waiting_dependency",
        "waiting_device",
        "waiting_approval",
        "blocked_info",
        "blocked_integration",
        "completed",
    }

    def _row_to_intention(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "objective": row["objective"],
            "status": row["status"],
            "project_id": row["project_id"],
            "entities": _json_loads(row["entities_json"], []),
            "conversation_ids": _json_loads(row["conversation_ids_json"], []),
            "requirements": _json_loads(row["requirements_json"], []),
            "constraints": _json_loads(row["constraints_json"], []),
            "unresolved_questions": _json_loads(row["unresolved_questions_json"], []),
            "decisions": _json_loads(row["decisions_json"], []),
            "evidence": _json_loads(row["evidence_json"], []),
            "review_conditions": row["review_conditions"],
            "completion_criteria": row["completion_criteria"],
            "confidence": float(row["confidence"]),
            "created_at": row["created_at"],
            "last_development_at": row["last_development_at"],
        }

    def upsert_intention(
        self,
        *,
        objective: str,
        intention_id: str | None = None,
        status: str = "exploring",
        project_id: str = "",
        entities: list[str] | None = None,
        conversation_id: str | None = None,
        requirements: list[str] | None = None,
        constraints: list[str] | None = None,
        unresolved_questions: list[str] | None = None,
        decisions: list[dict[str, Any]] | None = None,
        evidence: list[dict[str, Any]] | None = None,
        review_conditions: str = "",
        completion_criteria: str = "",
        confidence: float = 0.72,
    ) -> dict[str, Any]:
        clean_obj = (objective or "").strip()
        if not clean_obj:
            raise ValueError("Intention objective is required.")
        safe_status = status if status in self.INTENTION_STATUSES else "exploring"
        iid = intention_id or f"int-{_hash_key(clean_obj.lower(), project_id)[:12]}"
        now = _now_iso()

        with self._lock:
            with self._connect() as conn:
                existing = conn.execute("SELECT * FROM intentions WHERE id = ?", (iid,)).fetchone()
                if existing:
                    prev = self._row_to_intention(existing)
                    merged_conv = list(dict.fromkeys([*prev["conversation_ids"], *([conversation_id] if conversation_id else [])]))
                    merged_ent = list(dict.fromkeys([*prev["entities"], *(entities or [])]))
                    merged_req = list(dict.fromkeys([*prev["requirements"], *(requirements or [])]))
                    merged_con = list(dict.fromkeys([*prev["constraints"], *(constraints or [])]))
                    merged_q = unresolved_questions if unresolved_questions is not None else prev["unresolved_questions"]
                    merged_dec = [*prev["decisions"], *(decisions or [])][-20:]
                    merged_ev = [*prev["evidence"], *(evidence or [])][-25:]
                    conn.execute(
                        """
                        UPDATE intentions
                        SET objective = ?, status = ?, project_id = ?,
                            entities_json = ?, conversation_ids_json = ?,
                            requirements_json = ?, constraints_json = ?,
                            unresolved_questions_json = ?, decisions_json = ?,
                            evidence_json = ?, review_conditions = ?,
                            completion_criteria = ?, confidence = ?, last_development_at = ?
                        WHERE id = ?
                        """,
                        (
                            clean_obj,
                            safe_status,
                            project_id or prev["project_id"],
                            _json_dumps(merged_ent),
                            _json_dumps(merged_conv),
                            _json_dumps(merged_req),
                            _json_dumps(merged_con),
                            _json_dumps(merged_q),
                            _json_dumps(merged_dec),
                            _json_dumps(merged_ev),
                            review_conditions or prev["review_conditions"],
                            completion_criteria or prev["completion_criteria"],
                            max(0.0, min(1.0, float(confidence))),
                            now,
                            iid,
                        ),
                    )
                else:
                    conn.execute(
                        """
                        INSERT INTO intentions (
                            id, objective, status, project_id, entities_json,
                            conversation_ids_json, requirements_json, constraints_json,
                            unresolved_questions_json, decisions_json, evidence_json,
                            review_conditions, completion_criteria, confidence,
                            created_at, last_development_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            iid,
                            clean_obj,
                            safe_status,
                            project_id,
                            _json_dumps(entities or []),
                            _json_dumps([conversation_id] if conversation_id else []),
                            _json_dumps(requirements or []),
                            _json_dumps(constraints or []),
                            _json_dumps(unresolved_questions or []),
                            _json_dumps(decisions or []),
                            _json_dumps(evidence or []),
                            review_conditions,
                            completion_criteria,
                            max(0.0, min(1.0, float(confidence))),
                            now,
                            now,
                        ),
                    )
                row = conn.execute("SELECT * FROM intentions WHERE id = ?", (iid,)).fetchone()
        return self._row_to_intention(row)

    def get_intention(self, intention_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM intentions WHERE id = ?", (intention_id,)).fetchone()
        return self._row_to_intention(row) if row else None

    def list_intentions(
        self,
        *,
        status: str | None = None,
        project_id: str | None = None,
        limit: int = 30,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if status:
            clauses.append("status = ?")
            params.append(status)
        if project_id:
            clauses.append("project_id = ?")
            params.append(project_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(100, int(limit))))
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM intentions {where} ORDER BY last_development_at DESC LIMIT ?",
                params,
            ).fetchall()
        return [self._row_to_intention(r) for r in rows]

    def reassess_intention(
        self,
        intention_id: str,
        *,
        new_evidence: str,
        changed_circumstances: str = "",
        suggest_reconsideration: bool = True,
    ) -> dict[str, Any] | None:
        """Evaluate whether a settled intention/decision warrants reassessment without auto-reversing it."""
        existing = self.get_intention(intention_id)
        if not existing:
            return None
        next_status = (
            "reconsideration_suggested"
            if suggest_reconsideration and existing["status"] in {"decided", "executing", "active"}
            else existing["status"]
        )
        return self.upsert_intention(
            intention_id=intention_id,
            objective=existing["objective"],
            status=next_status,
            project_id=existing["project_id"],
            evidence=[
                {
                    "summary": new_evidence.strip(),
                    "changed_circumstances": changed_circumstances.strip(),
                    "observed_at": _now_iso(),
                    "kind": "reassessment_trigger",
                }
            ],
            confidence=existing["confidence"],
        )

    def _row_to_open_loop(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "title": row["title"],
            "loop_type": row["loop_type"],
            "status": row["status"],
            "intention_id": row["intention_id"],
            "project_id": row["project_id"],
            "conversation_id": row["conversation_id"],
            "source_ref": row["source_ref"],
            "pending_dependency": row["pending_dependency"],
            "follow_up_condition": row["follow_up_condition"],
            "resolution_note": row["resolution_note"],
            "last_progress_at": row["last_progress_at"],
            "created_at": row["created_at"],
            "resolved_at": row["resolved_at"],
        }

    def upsert_open_loop(
        self,
        *,
        title: str,
        loop_id: str | None = None,
        loop_type: str = "question",
        intention_id: str = "",
        project_id: str = "",
        conversation_id: str = "",
        source_ref: str = "",
        pending_dependency: str = "",
        follow_up_condition: str = "",
    ) -> dict[str, Any]:
        clean = (title or "").strip()
        if not clean:
            raise ValueError("Open loop title is required.")
        lid = loop_id or f"loop-{_hash_key(clean.lower(), intention_id, conversation_id)[:12]}"
        now = _now_iso()
        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO open_loops (
                        id, title, loop_type, status, intention_id, project_id,
                        conversation_id, source_ref, pending_dependency,
                        follow_up_condition, resolution_note, last_progress_at,
                        created_at, resolved_at
                    ) VALUES (?, ?, ?, 'open', ?, ?, ?, ?, ?, ?, '', ?, ?, '')
                    ON CONFLICT(id) DO UPDATE SET
                        title = excluded.title,
                        loop_type = excluded.loop_type,
                        intention_id = COALESCE(NULLIF(excluded.intention_id, ''), open_loops.intention_id),
                        project_id = COALESCE(NULLIF(excluded.project_id, ''), open_loops.project_id),
                        conversation_id = COALESCE(NULLIF(excluded.conversation_id, ''), open_loops.conversation_id),
                        source_ref = COALESCE(NULLIF(excluded.source_ref, ''), open_loops.source_ref),
                        pending_dependency = excluded.pending_dependency,
                        follow_up_condition = excluded.follow_up_condition,
                        last_progress_at = excluded.last_progress_at
                    """,
                    (
                        lid,
                        clean,
                        loop_type,
                        intention_id,
                        project_id,
                        conversation_id,
                        source_ref,
                        pending_dependency,
                        follow_up_condition,
                        now,
                        now,
                    ),
                )
                row = conn.execute("SELECT * FROM open_loops WHERE id = ?", (lid,)).fetchone()
        return self._row_to_open_loop(row)

    def list_open_loops(
        self,
        *,
        status: str | None = "open",
        intention_id: str | None = None,
        limit: int = 30,
    ) -> list[dict[str, Any]]:
        self.ensure_schema()
        clauses: list[str] = []
        params: list[Any] = []
        if status and status != "all":
            clauses.append("status = ?")
            params.append(status)
        if intention_id:
            clauses.append("intention_id = ?")
            params.append(intention_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(100, int(limit))))
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM open_loops {where} ORDER BY last_progress_at DESC LIMIT ?",
                params,
            ).fetchall()
        return [self._row_to_open_loop(r) for r in rows]

    def resolve_open_loop(
        self,
        loop_id: str,
        *,
        status: str = "resolved",
        note: str = "",
    ) -> dict[str, Any] | None:
        safe_status = status if status in {"resolved", "dismissed", "archived", "open"} else "resolved"
        now = _now_iso()
        resolved_at = "" if safe_status == "open" else now
        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    """
                    UPDATE open_loops
                    SET status = ?, resolution_note = ?, last_progress_at = ?, resolved_at = ?
                    WHERE id = ?
                    """,
                    (safe_status, note.strip(), now, resolved_at, loop_id),
                )
                row = conn.execute("SELECT * FROM open_loops WHERE id = ?", (loop_id,)).fetchone()
        return self._row_to_open_loop(row) if row else None

    def extract_prospective_commitments(
        self,
        user_message: str,
        *,
        conversation_id: str = "",
        source_platform: str = "chat",
        source_timestamp: Any = None,
    ) -> list[dict[str, Any]]:
        """Detect natural-language future intentions, commitments & deadlines (filtering out speculation)."""
        raw = re.sub(r"\s+", " ", (user_message or "").strip())
        if len(raw) < 12:
            return []
        if re.search(r"\b(misalnya|seandainya|what if|hypothetically|for example|kalau misalnya|pretend|imagine)\b", raw, re.I):
            return []

        commitment_re = re.compile(
            r"\b(besok\s+(?:gw|aku|saya|kita)\s+(?:mau|harus|akan|bakal)|"
            r"minggu\s+depan\s+(?:harus|mau|akan)|"
            r"nanti\s+kalau\s+.{3,40}|"
            r"(?:gw|aku|saya)\s+(?:perlu|harus|mau|janji)\s+(?:follow\s*up|kirim|cek|benerin|kerjain|selesaiin|submit|bayar)|"
            r"jangan\s+sampai\s+lupa|"
            r"ingatkan\s+(?:gw|aku|saya)|"
            r"tunggu\s+sampai\s+ada\s+balasan|"
            r"setelah\s+.{3,35}\s+selesai|"
            r"remind\s+me\s+(?:before|to|about|when)|"
            r"next\s+week\s+i\s+(?:need|have|will)|"
            r"i\s+promise\s+to|i\s+need\s+to\s+follow\s+up|"
            r"deadline(?:\s+nya)?\s+(?:tanggal|besok|minggu|hari)?)\b",
            re.I,
        )
        if not commitment_re.search(raw):
            return []

        from temporal_context import parse_timestamp, resolve_relative_date

        ref_dt = parse_timestamp(source_timestamp) or _now_wib()
        resolved = resolve_relative_date(raw, ref_dt)
        due_str = ""
        if resolved and resolved.get("date"):
            due_str = str(resolved["date"])

        loop_type = "awaiting_reply" if re.search(r"\btunggu\s+sampai\b|\bwait(?:ing)?\s+for\b", raw, re.I) else "commitment"
        cond_parts = [f"source:{source_platform}"]
        if due_str:
            cond_parts.append(f"due:{due_str}")
        if resolved and resolved.get("expression"):
            cond_parts.append(f"expr:{resolved['expression']}")

        stored = self.upsert_open_loop(
            title=raw[:160],
            loop_type=loop_type,
            conversation_id=conversation_id,
            source_ref=f"{source_platform}:{ref_dt.isoformat(timespec='seconds')}",
            follow_up_condition="; ".join(cond_parts),
        )
        return [stored]

    def update_prospective_commitment(
        self,
        loop_id: str,
        *,
        action: str,
        note: str = "",
        snooze_until: str = "",
    ) -> dict[str, Any] | None:
        act = action.strip().lower()
        if act in {"complete", "completed", "done"}:
            return self.resolve_open_loop(loop_id, status="resolved", note=note or "completed_by_user")
        if act in {"cancel", "dismiss", "dismissed"}:
            return self.resolve_open_loop(loop_id, status="dismissed", note=note or "cancelled_by_user")
        if act == "snooze":
            now = _now_iso()
            cond = f"snoozed_until:{snooze_until}" if snooze_until else "snoozed"
            with self._lock:
                with self._connect() as conn:
                    conn.execute(
                        "UPDATE open_loops SET follow_up_condition = ?, last_progress_at = ? WHERE id = ?",
                        (cond, now, loop_id),
                    )
                    row = conn.execute("SELECT * FROM open_loops WHERE id = ?", (loop_id,)).fetchone()
            return self._row_to_open_loop(row) if row else None
        return None

    def _row_to_outcome(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "ref_type": row["ref_type"],
            "ref_id": row["ref_id"],
            "objective": row["objective"],
            "success_criteria": row["success_criteria"],
            "execution_status": row["execution_status"],
            "outcome_status": row["outcome_status"],
            "actions": _json_loads(row["actions_json"], []),
            "evidence": _json_loads(row["evidence_json"], []),
            "user_feedback": row["user_feedback"],
            "lesson_learned": row["lesson_learned"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def record_outcome(
        self,
        *,
        ref_type: str,
        ref_id: str,
        objective: str,
        success_criteria: str = "",
        execution_status: str = "succeeded",
        outcome_status: str = "awaiting_feedback",
        actions: list[str] | None = None,
        evidence: list[str] | None = None,
        outcome_id: str | None = None,
    ) -> dict[str, Any]:
        """Record execution status separately from verified real-world outcome status."""
        safe_outcome = outcome_status if outcome_status in self.OUTCOME_STATUSES else "awaiting_feedback"
        oid = outcome_id or f"out-{_hash_key(ref_type, ref_id, objective)[:12]}"
        now = _now_iso()
        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO outcome_records (
                        id, ref_type, ref_id, objective, success_criteria,
                        execution_status, outcome_status, actions_json, evidence_json,
                        user_feedback, lesson_learned, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, '', '', ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        execution_status = excluded.execution_status,
                        outcome_status = excluded.outcome_status,
                        actions_json = excluded.actions_json,
                        evidence_json = excluded.evidence_json,
                        updated_at = excluded.updated_at
                    """,
                    (
                        oid,
                        ref_type,
                        ref_id,
                        objective.strip(),
                        success_criteria.strip(),
                        execution_status,
                        safe_outcome,
                        _json_dumps(actions or []),
                        _json_dumps(evidence or []),
                        now,
                        now,
                    ),
                )
                row = conn.execute("SELECT * FROM outcome_records WHERE id = ?", (oid,)).fetchone()
        return self._row_to_outcome(row)

    def update_outcome_feedback(
        self,
        outcome_id: str,
        *,
        outcome_status: str,
        user_feedback: str = "",
        evidence: list[str] | None = None,
        lesson_learned: str = "",
        learning_engine: Any = None,
    ) -> dict[str, Any] | None:
        """Record verified outcome or user feedback and optionally feed a bounded reflexion."""
        safe_outcome = outcome_status if outcome_status in self.OUTCOME_STATUSES else "awaiting_feedback"
        now = _now_iso()
        with self._lock:
            with self._connect() as conn:
                existing = conn.execute("SELECT * FROM outcome_records WHERE id = ?", (outcome_id,)).fetchone()
                if not existing:
                    return None
                prev_ev = _json_loads(existing["evidence_json"], [])
                merged_ev = [*prev_ev, *(evidence or [])][-20:]
                conn.execute(
                    """
                    UPDATE outcome_records
                    SET outcome_status = ?, user_feedback = ?, evidence_json = ?,
                        lesson_learned = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        safe_outcome,
                        user_feedback.strip() or existing["user_feedback"],
                        _json_dumps(merged_ev),
                        lesson_learned.strip() or existing["lesson_learned"],
                        now,
                        outcome_id,
                    ),
                )
                row = conn.execute("SELECT * FROM outcome_records WHERE id = ?", (outcome_id,)).fetchone()

        updated = self._row_to_outcome(row)
        # Feed verified failures / successes into Reflective Lessons without mutating durable skills
        if learning_engine is not None and hasattr(learning_engine, "add_reflexion"):
            if safe_outcome in {"not_achieved", "invalidated"} and (user_feedback or lesson_learned):
                learning_engine.add_reflexion(
                    symptom=updated["objective"][:240],
                    root_cause=f"Execution succeeded ({updated['execution_status']}) but outcome was {safe_outcome}: {user_feedback[:240]}",
                    preventive_rule=lesson_learned or f"Do not blindly repeat prior approach for '{updated['objective'][:120]}'; incorporate new evidence.",
                    trigger_keywords=[updated["ref_type"]],
                    source="outcome_feedback",
                )
        return updated

    def list_outcomes(
        self,
        *,
        ref_type: str | None = None,
        outcome_status: str | None = None,
        limit: int = 30,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if ref_type:
            clauses.append("ref_type = ?")
            params.append(ref_type)
        if outcome_status:
            clauses.append("outcome_status = ?")
            params.append(outcome_status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(100, int(limit))))
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM outcome_records {where} ORDER BY updated_at DESC LIMIT ?",
                params,
            ).fetchall()
        return [self._row_to_outcome(r) for r in rows]

    def upsert_dependency(
        self,
        *,
        subject_type: str,
        subject_id: str,
        depends_on_type: str,
        depends_on_id: str,
        status: str = "waiting_dependency",
        reason: str = "",
    ) -> dict[str, Any]:
        safe_status = status if status in self.DEPENDENCY_STATUSES else "waiting_dependency"
        dep_id = f"dep-{_hash_key(subject_type, subject_id, depends_on_type, depends_on_id)[:12]}"
        now = _now_iso()
        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO entity_dependencies (
                        id, subject_type, subject_id, depends_on_type, depends_on_id,
                        status, reason, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        status = excluded.status,
                        reason = excluded.reason,
                        updated_at = excluded.updated_at
                    """,
                    (dep_id, subject_type, subject_id, depends_on_type, depends_on_id, safe_status, reason.strip(), now, now),
                )
                row = conn.execute("SELECT * FROM entity_dependencies WHERE id = ?", (dep_id,)).fetchone()
        return dict(row)

    def list_dependencies(
        self,
        *,
        subject_id: str | None = None,
        status: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        params: list[Any] = []
        if subject_id:
            clauses.append("subject_id = ?")
            params.append(subject_id)
        if status:
            clauses.append("status = ?")
            params.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM entity_dependencies {where} ORDER BY updated_at DESC LIMIT 60",
                params,
            ).fetchall()
        return [dict(r) for r in rows]

    def evolve_research_dossier(
        self,
        dossier_id: str,
        *,
        finding: str,
        source_url: str = "",
        classification: str = "new_info",
        revised_conclusion: str = "",
    ) -> dict[str, Any] | None:
        """Incrementally evolve a living research dossier while rejecting redundant duplicates."""
        self.ensure_schema()
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM research_dossiers WHERE id = ?", (dossier_id,)).fetchone()
        if not row:
            return None
        dossier = {
            "id": row["id"],
            "topic": row["topic"],
            "goal_id": row["goal_id"],
            "summary": row["summary"],
            "findings": _json_loads(row["findings_json"], []),
            "open_questions": _json_loads(row["open_questions_json"], []),
            "sources": _json_loads(row["sources_json"], []),
            "next_actions": _json_loads(row["next_actions_json"], []),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
        clean_finding = (finding or "").strip()
        if not clean_finding:
            return dossier

        findings = list(dossier["findings"])
        sources = list(dossier["sources"])
        existing_norm = {
            (str(f.get("text") if isinstance(f, dict) else f)).strip().lower()
            for f in findings
        }
        if classification == "redundant" or clean_finding.lower() in existing_norm:
            return {**dossier, "delta_applied": False, "delta_reason": "redundant"}

        now = _now_iso()
        findings.append(
            {
                "text": clean_finding,
                "classification": classification,
                "source_url": source_url,
                "observed_at": now,
            }
        )
        if source_url and source_url not in sources:
            sources.append(source_url)

        next_summary = dossier["summary"] or ""
        if revised_conclusion.strip():
            # Preserve historical conclusion before recording revision
            next_summary = f"{revised_conclusion.strip()}\n[Previous conclusion preserved: {next_summary[:260]}]"

        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    """
                    UPDATE research_dossiers
                    SET summary = ?, findings_json = ?, sources_json = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (next_summary, _json_dumps(findings[-40:]), _json_dumps(sources[-40:]), now, dossier_id),
                )
        return {
            **dossier,
            "summary": next_summary,
            "findings": findings[-40:],
            "sources": sources[-40:],
            "updated_at": now,
            "delta_applied": True,
            "delta_reason": classification,
        }

    def rehydrate_context(
        self,
        query: str = "",
        *,
        conversation_id: str | None = None,
        project_id: str | None = None,
        max_chars: int = 850,
    ) -> dict[str, Any]:
        """Reconstruct a compact, token-bounded continuation packet without injecting full chat logs."""
        tokens = [
            t.lower()
            for t in re.findall(r"[a-zA-Z0-9_-]{3,}", query or "")
            if t.lower() not in {"yang", "kemarin", "lanjut", "tadi", "the", "and", "for", "with", "that", "this", "dari", "untuk"}
        ]

        all_intentions = self.list_intentions(limit=25)
        active_intentions = [
            i for i in all_intentions
            if i["status"] not in {"completed", "abandoned", "superseded"}
        ]
        scored_intentions: list[tuple[int, dict[str, Any]]] = []
        for item in active_intentions:
            score = 0
            if conversation_id and conversation_id in item["conversation_ids"]:
                score += 6
            if project_id and item["project_id"] == project_id:
                score += 5
            hay = f"{item['objective']} {' '.join(item['entities'])} {' '.join(item['requirements'])}".lower()
            for tok in tokens:
                if tok in hay:
                    score += 2
            if score > 0 or not tokens:
                scored_intentions.append((score, item))
        scored_intentions.sort(key=lambda pair: (pair[0], pair[1]["last_development_at"]), reverse=True)
        matched_intentions = [pair[1] for pair in scored_intentions[:3]]

        open_loops = self.list_open_loops(status="open", limit=15)
        matched_loops = [
            lp for lp in open_loops
            if not tokens
            or any(tok in f"{lp['title']} {lp['pending_dependency']}".lower() for tok in tokens)
            or (conversation_id and lp["conversation_id"] == conversation_id)
        ][:3]

        unresolved_outcomes = [
            o for o in self.list_outcomes(limit=15)
            if o["outcome_status"] in {"not_achieved", "awaiting_feedback", "partially_achieved"}
            and (not tokens or any(tok in f"{o['objective']} {o['user_feedback']}".lower() for tok in tokens))
        ][:2]

        lines: list[str] = []
        for it in matched_intentions:
            reqs = f" | reqs: {', '.join(it['requirements'][:3])}" if it["requirements"] else ""
            lines.append(f"- Intention [{it['status']}] ({it['last_development_at'][:10]}): {it['objective']}{reqs}")
        for lp in matched_loops:
            dep = f" (waiting: {lp['pending_dependency']})" if lp["pending_dependency"] else ""
            lines.append(f"- Open loop [{lp['loop_type']}] ({lp['last_progress_at'][:10]}): {lp['title']}{dep}")
        for oc in unresolved_outcomes:
            fb = f" — feedback: {oc['user_feedback'][:90]}" if oc["user_feedback"] else ""
            lines.append(f"- Prior outcome [{oc['outcome_status']}]: {oc['objective']}{fb}")

        prompt_block = "\n".join(lines)[:max_chars]
        return {
            "intentions": matched_intentions,
            "open_loops": matched_loops,
            "unresolved_outcomes": unresolved_outcomes,
            "prompt_block": prompt_block,
            "ambiguous": len(matched_intentions) > 1 and not tokens,
        }
