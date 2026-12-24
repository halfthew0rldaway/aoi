"""Personal Activity Intelligence & Whole-Brain Integration Engine for AOI / Friday.

Pure domain module backed by a dedicated SQLite WAL database (`<workspace>/memory/desktop_activity.db`)
following AOI's existing storage convention (`intel_brain.db`, `second_brain.db`, `aoi_learning.db`).

Design principles:
- Raw events, aggregated summaries, and cognitive world-state remain strictly separated layers.
- Zero LLM calls for ingestion, aggregation, or deterministic summary generation.
- Measured facts are always separated from inferred observations with session provenance IDs.
- Idempotent ingestion prevents duplicate events or retries from inflating durations.
- UTC epoch-millisecond storage with timezone-aware local date bucketing.
- Never stores keystrokes, screenshots, clipboard contents, browser page content, or raw window titles.
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
from collections import defaultdict
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

DEFAULT_TZ = "Asia/Jakarta"
PRODUCTIVITY_CATEGORIES = frozenset({"development", "writing", "research", "creative"})

_ACTIVITY_QUERY_RE = re.compile(
    r"\b("
    r"what\s+did\s+i\s+do|apa\s+aja\s+yang\s+(gw|gue|aku|saya)\s+(lakuin|kerjain|buka)|"
    r"screen\s*time|desktop\s+activity|pc\s+usage|computer\s+usage|aktivitas\s+(pc|komputer|desktop)|"
    r"how\s+long\s+(did\s+i|have\s+i)\s+(play|code|use|spend|work)|berapa\s+lama\s+(gw|gue|aku|main|coding|pake)|"
    r"what\s+games?\s+did\s+i\s+play|main\s+game\s+apa|"
    r"when\s+did\s+i\s+last\s+(open|use|play)|kapan\s+terakhir\s+(buka|main|pake)|"
    r"before\s+i\s+switched|sebelum\s+pindah\s+app|"
    r"hours?\s+(did\s+i\s+spend|coding|gaming|playing)|"
    r"most\s+used\s+app|app\s+paling\s+sering|aplikasi\s+apa\s+aja|"
    r"daily\s+recap|daily\s+journal|rekap\s+hari|workflow|project\s+session"
    r")\b",
    re.IGNORECASE,
)


def _safe_tz(tz_name: str | None) -> tuple[str, Any]:
    name = (tz_name or DEFAULT_TZ).strip() or DEFAULT_TZ
    try:
        return name, ZoneInfo(name)
    except Exception:
        return "UTC+7", timezone(timedelta(hours=7))


def _ms_to_local_dt(ts_ms: int, tz_info: Any) -> datetime:
    return datetime.fromtimestamp(ts_ms / 1000.0, tz=timezone.utc).astimezone(tz_info)


def format_duration_human(ms: int) -> str:
    mins = max(0, int(ms)) // 60_000
    if mins < 1:
        secs = max(0, int(ms)) // 1000
        return f"{secs}s"
    if mins >= 60:
        h, m = divmod(mins, 60)
        return f"{h}h {m}m" if m else f"{h}h"
    return f"{mins}m"


def _deoverlap_sessions(sessions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Guarantees non-overlapping foreground intervals even if two devices/retries race."""
    ordered = sorted(sessions, key=lambda s: (int(s["start_ts_ms"]), int(s["end_ts_ms"])))
    cleaned: list[dict[str, Any]] = []
    last_end = 0
    for s in ordered:
        start = int(s["start_ts_ms"])
        end = int(s["end_ts_ms"])
        active_ms = max(0, int(s.get("active_duration_ms") or 0))
        if end <= start or active_ms <= 0:
            continue
        if start < last_end:
            overlap = last_end - start
            start = last_end
            if start >= end:
                continue
            active_ms = max(0, min(active_ms, end - start, active_ms - overlap))
            if active_ms <= 0:
                continue
        row = dict(s)
        row["start_ts_ms"] = start
        row["end_ts_ms"] = end
        row["active_duration_ms"] = active_ms
        cleaned.append(row)
        last_end = max(last_end, end)
    return cleaned


class DesktopActivityEngine:
    """SQLite-backed desktop activity store, deterministic aggregator & Friday Whole-Brain adapter."""

    def __init__(self, workspace_dir: Path | str, auto_init: bool = True) -> None:
        self.workspace_dir = Path(workspace_dir)
        self.db_path = self.workspace_dir / "memory" / "desktop_activity.db"
        self._lock = threading.RLock()
        if auto_init:
            self.ensure_schema()

    @contextmanager
    def _connect(self):
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def ensure_schema(self) -> None:
        with self._lock:
            with self._connect() as conn:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS applications (
                        app_id TEXT PRIMARY KEY,
                        display_name TEXT NOT NULL,
                        exe_name TEXT NOT NULL,
                        exe_path TEXT NOT NULL DEFAULT '',
                        product_name TEXT NOT NULL DEFAULT '',
                        publisher TEXT NOT NULL DEFAULT '',
                        file_version TEXT NOT NULL DEFAULT '',
                        category TEXT NOT NULL DEFAULT 'unknown',
                        role TEXT NOT NULL DEFAULT 'application',
                        identity_source TEXT NOT NULL DEFAULT 'exe_fallback',
                        confidence TEXT NOT NULL DEFAULT 'low',
                        first_seen_ms INTEGER NOT NULL DEFAULT 0,
                        last_seen_ms INTEGER NOT NULL DEFAULT 0,
                        launch_count INTEGER NOT NULL DEFAULT 0,
                        device_id TEXT NOT NULL DEFAULT 'windows-desktop'
                    );

                    CREATE TABLE IF NOT EXISTS application_identity_mappings (
                        match_key TEXT PRIMARY KEY,
                        display_name TEXT NOT NULL,
                        category TEXT NOT NULL DEFAULT '',
                        excluded INTEGER NOT NULL DEFAULT 0,
                        updated_at_ms INTEGER NOT NULL DEFAULT 0
                    );

                    CREATE TABLE IF NOT EXISTS activity_events (
                        event_id TEXT PRIMARY KEY,
                        app_id TEXT NOT NULL,
                        display_name TEXT NOT NULL,
                        category TEXT NOT NULL DEFAULT 'unknown',
                        event_type TEXT NOT NULL,
                        ts_ms INTEGER NOT NULL,
                        source TEXT NOT NULL DEFAULT 'desktop_monitor',
                        device_id TEXT NOT NULL DEFAULT 'windows-desktop'
                    );
                    CREATE INDEX IF NOT EXISTS idx_act_events_ts ON activity_events(ts_ms);
                    CREATE INDEX IF NOT EXISTS idx_act_events_app ON activity_events(app_id, ts_ms);

                    CREATE TABLE IF NOT EXISTS activity_sessions (
                        session_id TEXT PRIMARY KEY,
                        app_id TEXT NOT NULL,
                        display_name TEXT NOT NULL,
                        exe_name TEXT NOT NULL DEFAULT '',
                        category TEXT NOT NULL DEFAULT 'unknown',
                        role TEXT NOT NULL DEFAULT 'application',
                        confidence TEXT NOT NULL DEFAULT 'low',
                        identity_source TEXT NOT NULL DEFAULT 'exe_fallback',
                        start_ts_ms INTEGER NOT NULL,
                        end_ts_ms INTEGER NOT NULL,
                        active_duration_ms INTEGER NOT NULL,
                        idle_duration_ms INTEGER NOT NULL DEFAULT 0,
                        fullscreen INTEGER NOT NULL DEFAULT 0,
                        mode TEXT NOT NULL DEFAULT 'idle',
                        event_refs_json TEXT NOT NULL DEFAULT '[]',
                        reconciled INTEGER NOT NULL DEFAULT 0,
                        device_id TEXT NOT NULL DEFAULT 'windows-desktop'
                    );
                    CREATE INDEX IF NOT EXISTS idx_act_sessions_start ON activity_sessions(start_ts_ms);
                    CREATE INDEX IF NOT EXISTS idx_act_sessions_app ON activity_sessions(app_id, start_ts_ms);

                    CREATE TABLE IF NOT EXISTS daily_activity_summaries (
                        date_key TEXT PRIMARY KEY,
                        date TEXT NOT NULL,
                        tz_name TEXT NOT NULL,
                        total_active_ms INTEGER NOT NULL DEFAULT 0,
                        total_idle_ms INTEGER NOT NULL DEFAULT 0,
                        gaming_ms INTEGER NOT NULL DEFAULT 0,
                        productivity_ms INTEGER NOT NULL DEFAULT 0,
                        media_ms INTEGER NOT NULL DEFAULT 0,
                        communication_ms INTEGER NOT NULL DEFAULT 0,
                        other_ms INTEGER NOT NULL DEFAULT 0,
                        session_count INTEGER NOT NULL DEFAULT 0,
                        first_activity_ms INTEGER,
                        last_activity_ms INTEGER,
                        longest_session_app TEXT,
                        longest_session_ms INTEGER NOT NULL DEFAULT 0,
                        summary_json TEXT NOT NULL DEFAULT '{}',
                        updated_at_ms INTEGER NOT NULL DEFAULT 0
                    );

                    CREATE TABLE IF NOT EXISTS application_usage_aggregates (
                        agg_key TEXT PRIMARY KEY,
                        period_type TEXT NOT NULL,
                        period_key TEXT NOT NULL,
                        app_id TEXT NOT NULL,
                        display_name TEXT NOT NULL,
                        category TEXT NOT NULL,
                        active_ms INTEGER NOT NULL DEFAULT 0,
                        session_count INTEGER NOT NULL DEFAULT 0,
                        launch_count INTEGER NOT NULL DEFAULT 0,
                        longest_session_ms INTEGER NOT NULL DEFAULT 0,
                        last_active_ms INTEGER NOT NULL DEFAULT 0
                    );
                    CREATE INDEX IF NOT EXISTS idx_app_usage_period ON application_usage_aggregates(period_type, period_key);

                    CREATE TABLE IF NOT EXISTS activity_sync_state (
                        device_id TEXT PRIMARY KEY,
                        last_synced_ts_ms INTEGER NOT NULL DEFAULT 0,
                        last_ingest_at_ms INTEGER NOT NULL DEFAULT 0,
                        total_events INTEGER NOT NULL DEFAULT 0,
                        total_sessions INTEGER NOT NULL DEFAULT 0,
                        last_error TEXT
                    );

                    CREATE TABLE IF NOT EXISTS activity_workflows (
                        workflow_id TEXT PRIMARY KEY,
                        name TEXT NOT NULL,
                        project_name TEXT NOT NULL DEFAULT '',
                        app_ids_json TEXT NOT NULL DEFAULT '[]',
                        app_names_json TEXT NOT NULL DEFAULT '[]',
                        category_hint TEXT NOT NULL DEFAULT 'general',
                        status TEXT NOT NULL DEFAULT 'suggested',
                        occurrences INTEGER NOT NULL DEFAULT 1,
                        last_seen_ms INTEGER NOT NULL DEFAULT 0,
                        source TEXT NOT NULL DEFAULT 'inferred',
                        updated_at_ms INTEGER NOT NULL DEFAULT 0
                    );

                    CREATE TABLE IF NOT EXISTS daily_activity_journal (
                        date TEXT PRIMARY KEY,
                        note TEXT NOT NULL DEFAULT '',
                        project_tags_json TEXT NOT NULL DEFAULT '[]',
                        updated_at_ms INTEGER NOT NULL DEFAULT 0
                    );
                    """
                )

    def ingest_batch(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Idempotently ingest batched applications, mappings, events, and sessions from Friday Desktop."""
        self.ensure_schema()
        device_id = str(payload.get("deviceId") or payload.get("device_id") or "windows-desktop").strip()[:96]
        apps = payload.get("applications") if isinstance(payload.get("applications"), list) else []
        mappings = payload.get("mappings") if isinstance(payload.get("mappings"), list) else []
        events = payload.get("events") if isinstance(payload.get("events"), list) else []
        sessions = payload.get("sessions") if isinstance(payload.get("sessions"), list) else []
        workflows = payload.get("workflows") if isinstance(payload.get("workflows"), list) else []
        journal_items = payload.get("journal") if isinstance(payload.get("journal"), list) else []

        now_ms = int(time.time() * 1000)
        inserted_events = 0
        upserted_sessions = 0
        touched_dates: set[str] = set()
        tz_name, tz_info = _safe_tz(str(payload.get("tzName") or DEFAULT_TZ))
        max_ts_ms = 0

        with self._lock:
            with self._connect() as conn:
                for m in mappings[:200]:
                    if not isinstance(m, dict):
                        continue
                    mk = str(m.get("matchKey") or m.get("match_key") or "").strip()[:260]
                    dn = str(m.get("displayName") or m.get("display_name") or "").strip()[:120]
                    if not mk or not dn:
                        continue
                    conn.execute(
                        """
                        INSERT INTO application_identity_mappings (match_key, display_name, category, excluded, updated_at_ms)
                        VALUES (?, ?, ?, ?, ?)
                        ON CONFLICT(match_key) DO UPDATE SET
                            display_name = excluded.display_name,
                            category = excluded.category,
                            excluded = excluded.excluded,
                            updated_at_ms = MAX(application_identity_mappings.updated_at_ms, excluded.updated_at_ms)
                        """,
                        (
                            mk,
                            dn,
                            str(m.get("category") or "")[:32],
                            1 if m.get("excluded") else 0,
                            int(m.get("updatedAtMs") or m.get("updated_at_ms") or now_ms),
                        ),
                    )

                for a in apps[:500]:
                    if not isinstance(a, dict):
                        continue
                    app_id = str(a.get("appId") or a.get("app_id") or "").strip()[:64]
                    if not app_id:
                        continue
                    conn.execute(
                        """
                        INSERT INTO applications (
                            app_id, display_name, exe_name, exe_path, product_name, publisher,
                            file_version, category, role, identity_source, confidence,
                            first_seen_ms, last_seen_ms, launch_count, device_id
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(app_id) DO UPDATE SET
                            display_name = excluded.display_name,
                            publisher = CASE WHEN excluded.publisher != '' THEN excluded.publisher ELSE applications.publisher END,
                            product_name = CASE WHEN excluded.product_name != '' THEN excluded.product_name ELSE applications.product_name END,
                            file_version = CASE WHEN excluded.file_version != '' THEN excluded.file_version ELSE applications.file_version END,
                            category = excluded.category,
                            role = excluded.role,
                            identity_source = excluded.identity_source,
                            confidence = excluded.confidence,
                            last_seen_ms = MAX(applications.last_seen_ms, excluded.last_seen_ms),
                            launch_count = MAX(applications.launch_count, excluded.launch_count)
                        """,
                        (
                            app_id,
                            str(a.get("displayName") or a.get("display_name") or "Unknown")[:120],
                            str(a.get("exeName") or a.get("exe_name") or "")[:120],
                            str(a.get("exePath") or a.get("exe_path") or "")[:360],
                            str(a.get("productName") or a.get("product_name") or "")[:160],
                            str(a.get("publisher") or "")[:160],
                            str(a.get("fileVersion") or a.get("file_version") or "")[:64],
                            str(a.get("category") or "unknown")[:32],
                            str(a.get("role") or "application")[:32],
                            str(a.get("identitySource") or a.get("identity_source") or "exe_fallback")[:32],
                            str(a.get("confidence") or "low")[:16],
                            int(a.get("firstSeenMs") or a.get("first_seen_ms") or now_ms),
                            int(a.get("lastSeenMs") or a.get("last_seen_ms") or now_ms),
                            max(0, int(a.get("launchCount") or a.get("launch_count") or 0)),
                            device_id,
                        ),
                    )

                for ev in events[:1000]:
                    if not isinstance(ev, dict):
                        continue
                    eid = str(ev.get("eventId") or ev.get("event_id") or "").strip()[:160]
                    app_id = str(ev.get("appId") or ev.get("app_id") or "").strip()[:64]
                    ts_ms = int(ev.get("tsMs") or ev.get("ts_ms") or 0)
                    if not eid or not app_id or ts_ms <= 0:
                        continue
                    cur = conn.execute(
                        """
                        INSERT OR IGNORE INTO activity_events (
                            event_id, app_id, display_name, category, event_type, ts_ms, source, device_id
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            eid,
                            app_id,
                            str(ev.get("displayName") or ev.get("display_name") or "Unknown")[:120],
                            str(ev.get("category") or "unknown")[:32],
                            str(ev.get("eventType") or ev.get("event_type") or "unknown")[:48],
                            ts_ms,
                            str(ev.get("source") or "desktop_monitor")[:48],
                            device_id,
                        ),
                    )
                    inserted_events += cur.rowcount
                    max_ts_ms = max(max_ts_ms, ts_ms)

                for s in sessions[:500]:
                    if not isinstance(s, dict):
                        continue
                    sid = str(s.get("sessionId") or s.get("session_id") or "").strip()[:120]
                    app_id = str(s.get("appId") or s.get("app_id") or "").strip()[:64]
                    start_ms = int(s.get("startTsMs") or s.get("start_ts_ms") or 0)
                    end_ms = int(s.get("endTsMs") or s.get("end_ts_ms") or 0)
                    active_ms = max(0, int(s.get("activeDurationMs") or s.get("active_duration_ms") or 0))
                    if not sid or not app_id or start_ms <= 0 or end_ms < start_ms:
                        continue
                    event_refs = s.get("eventRefs") or s.get("event_refs") or []
                    conn.execute(
                        """
                        INSERT INTO activity_sessions (
                            session_id, app_id, display_name, exe_name, category, role,
                            confidence, identity_source, start_ts_ms, end_ts_ms,
                            active_duration_ms, idle_duration_ms, fullscreen, mode,
                            event_refs_json, reconciled, device_id
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(session_id) DO UPDATE SET
                            end_ts_ms = MAX(activity_sessions.end_ts_ms, excluded.end_ts_ms),
                            active_duration_ms = MAX(activity_sessions.active_duration_ms, excluded.active_duration_ms),
                            idle_duration_ms = MAX(activity_sessions.idle_duration_ms, excluded.idle_duration_ms),
                            reconciled = excluded.reconciled
                        """,
                        (
                            sid,
                            app_id,
                            str(s.get("displayName") or s.get("display_name") or "Unknown")[:120],
                            str(s.get("exeName") or s.get("exe_name") or "")[:120],
                            str(s.get("category") or "unknown")[:32],
                            str(s.get("role") or "application")[:32],
                            str(s.get("confidence") or "low")[:16],
                            str(s.get("identitySource") or s.get("identity_source") or "exe_fallback")[:32],
                            start_ms,
                            end_ms,
                            active_ms,
                            max(0, int(s.get("idleDurationMs") or s.get("idle_duration_ms") or 0)),
                            1 if s.get("fullscreen") else 0,
                            str(s.get("mode") or "idle")[:32],
                            json.dumps(event_refs[:24]),
                            1 if s.get("reconciled") else 0,
                            device_id,
                        ),
                    )
                    upserted_sessions += 1
                    touched_dates.add(_ms_to_local_dt(start_ms, tz_info).strftime("%Y-%m-%d"))
                    max_ts_ms = max(max_ts_ms, end_ms)

                for wf in workflows[:100]:
                    if not isinstance(wf, dict):
                        continue
                    wid = str(wf.get("workflowId") or wf.get("workflow_id") or "").strip()[:96]
                    if not wid:
                        continue
                    conn.execute(
                        """
                        INSERT INTO activity_workflows (
                            workflow_id, name, project_name, app_ids_json, app_names_json,
                            category_hint, status, occurrences, last_seen_ms, source, updated_at_ms
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(workflow_id) DO UPDATE SET
                            name = CASE WHEN excluded.source = 'user' OR activity_workflows.source != 'user' THEN excluded.name ELSE activity_workflows.name END,
                            project_name = CASE WHEN excluded.source = 'user' OR activity_workflows.source != 'user' THEN excluded.project_name ELSE activity_workflows.project_name END,
                            status = CASE WHEN excluded.source = 'user' OR activity_workflows.source != 'user' THEN excluded.status ELSE activity_workflows.status END,
                            occurrences = MAX(activity_workflows.occurrences, excluded.occurrences),
                            last_seen_ms = MAX(activity_workflows.last_seen_ms, excluded.last_seen_ms),
                            updated_at_ms = MAX(activity_workflows.updated_at_ms, excluded.updated_at_ms)
                        """,
                        (
                            wid,
                            str(wf.get("name") or "Workflow")[:120],
                            str(wf.get("projectName") or wf.get("project_name") or "")[:96],
                            json.dumps(wf.get("appIds") or wf.get("app_ids") or []),
                            json.dumps(wf.get("appNames") or wf.get("app_names") or []),
                            str(wf.get("categoryHint") or wf.get("category_hint") or "general")[:32],
                            str(wf.get("status") or "suggested")[:24],
                            max(1, int(wf.get("occurrences") or 1)),
                            int(wf.get("lastSeenMs") or wf.get("last_seen_ms") or now_ms),
                            str(wf.get("source") or "inferred")[:24],
                            int(wf.get("updatedAtMs") or wf.get("updated_at_ms") or now_ms),
                        ),
                    )

                for j in journal_items[:120]:
                    if not isinstance(j, dict):
                        continue
                    jd = str(j.get("date") or "").strip()[:10]
                    if len(jd) != 10:
                        continue
                    conn.execute(
                        """
                        INSERT INTO daily_activity_journal (date, note, project_tags_json, updated_at_ms)
                        VALUES (?, ?, ?, ?)
                        ON CONFLICT(date) DO UPDATE SET
                            note = CASE WHEN excluded.updated_at_ms >= daily_activity_journal.updated_at_ms THEN excluded.note ELSE daily_activity_journal.note END,
                            project_tags_json = CASE WHEN excluded.updated_at_ms >= daily_activity_journal.updated_at_ms THEN excluded.project_tags_json ELSE daily_activity_journal.project_tags_json END,
                            updated_at_ms = MAX(daily_activity_journal.updated_at_ms, excluded.updated_at_ms)
                        """,
                        (
                            jd,
                            str(j.get("note") or "")[:2000],
                            json.dumps(j.get("projectTags") or j.get("project_tags") or []),
                            int(j.get("updatedAtMs") or j.get("updated_at_ms") or now_ms),
                        ),
                    )

                total_ev = int(conn.execute("SELECT COUNT(*) FROM activity_events").fetchone()[0])
                total_sess = int(conn.execute("SELECT COUNT(*) FROM activity_sessions").fetchone()[0])
                conn.execute(
                    """
                    INSERT INTO activity_sync_state (device_id, last_synced_ts_ms, last_ingest_at_ms, total_events, total_sessions, last_error)
                    VALUES (?, ?, ?, ?, ?, NULL)
                    ON CONFLICT(device_id) DO UPDATE SET
                        last_synced_ts_ms = MAX(activity_sync_state.last_synced_ts_ms, excluded.last_synced_ts_ms),
                        last_ingest_at_ms = excluded.last_ingest_at_ms,
                        total_events = excluded.total_events,
                        total_sessions = excluded.total_sessions,
                        last_error = NULL
                    """,
                    (device_id, max_ts_ms, now_ms, total_ev, total_sess),
                )

        # Incrementally rebuild daily summaries & usage aggregates for affected dates
        for d in sorted(touched_dates):
            self._rebuild_daily_cache(d, tz_name)

        return {
            "ok": True,
            "deviceId": device_id,
            "insertedEvents": inserted_events,
            "upsertedSessions": upserted_sessions,
            "cursorMs": max_ts_ms,
            "rebuiltDates": sorted(touched_dates),
        }

    def upsert_mapping(self, match_key: str, display_name: str, category: str = "", excluded: bool = False) -> dict[str, Any]:
        self.ensure_schema()
        mk = match_key.strip()[:260]
        dn = display_name.strip()[:120]
        if not mk or not dn:
            raise ValueError("match_key and display_name are required")
        now_ms = int(time.time() * 1000)
        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO application_identity_mappings (match_key, display_name, category, excluded, updated_at_ms)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(match_key) DO UPDATE SET
                        display_name = excluded.display_name,
                        category = excluded.category,
                        excluded = excluded.excluded,
                        updated_at_ms = excluded.updated_at_ms
                    """,
                    (mk, dn, category.strip()[:32], 1 if excluded else 0, now_ms),
                )
        return {"ok": True, "matchKey": mk, "displayName": dn, "category": category, "excluded": excluded}

    def _fetch_sessions_window(self, start_ms: int, end_ms: int) -> list[dict[str, Any]]:
        if not self.db_path.is_file():
            return []
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM activity_sessions
                WHERE start_ts_ms >= ? AND start_ts_ms < ?
                ORDER BY start_ts_ms ASC
                """,
                (start_ms, end_ms),
            ).fetchall()
        return [dict(r) for r in rows]

    def _date_range_bounds_ms(self, target_date: str | None, range_kind: str, tz_info: Any) -> tuple[str, int, int]:
        now_local = datetime.now(tz_info).date()
        try:
            anchor = date.fromisoformat(target_date) if target_date else now_local
        except ValueError:
            anchor = now_local
        rk = (range_kind or "day").lower()
        if rk == "week":
            start_d = anchor - timedelta(days=6)
            end_d = anchor + timedelta(days=1)
        elif rk == "month":
            start_d = anchor - timedelta(days=29)
            end_d = anchor + timedelta(days=1)
        else:
            start_d = anchor
            end_d = anchor + timedelta(days=1)
        start_dt = datetime(start_d.year, start_d.month, start_d.day, tzinfo=tz_info)
        end_dt = datetime(end_d.year, end_d.month, end_d.day, tzinfo=tz_info)
        return anchor.isoformat(), int(start_dt.timestamp() * 1000), int(end_dt.timestamp() * 1000)

    def _compute_summary(
        self,
        sessions: list[dict[str, Any]],
        *,
        label_date: str,
        range_kind: str,
        tz_name: str,
        tz_info: Any,
        app_query: str = "",
        category_filter: str = "",
    ) -> dict[str, Any]:
        aq = app_query.strip().lower()
        cf = category_filter.strip().lower()
        deduped = _deoverlap_sessions(sessions)
        filtered = [
            s
            for s in deduped
            if (not aq or aq in str(s["display_name"]).lower() or aq in str(s["exe_name"]).lower())
            and (not cf or str(s["category"]).lower() == cf)
        ]

        # Count launches from applications table when available
        launch_map: dict[str, int] = {}
        if self.db_path.is_file():
            with self._connect() as conn:
                for row in conn.execute("SELECT app_id, launch_count FROM applications").fetchall():
                    launch_map[str(row["app_id"])] = int(row["launch_count"])

        by_app: dict[str, dict[str, Any]] = {}
        category_ms: dict[str, int] = defaultdict(int)
        total_active_ms = 0
        total_idle_ms = 0
        gaming_ms = 0
        productivity_ms = 0
        media_ms = 0
        communication_ms = 0
        other_ms = 0
        longest_ms = 0
        longest_app: str | None = None
        first_ms: int | None = None
        last_ms: int | None = None
        provenance_ids: list[str] = []
        switch_count = max(0, len(filtered) - 1)

        for s in filtered:
            act = int(s["active_duration_ms"])
            idl = int(s.get("idle_duration_ms") or 0)
            cat = str(s["category"])
            st = int(s["start_ts_ms"])
            en = int(s["end_ts_ms"])
            total_active_ms += act
            total_idle_ms += idl
            category_ms[cat] += act
            if cat == "gaming":
                gaming_ms += act
            elif cat in PRODUCTIVITY_CATEGORIES:
                productivity_ms += act
            elif cat == "media":
                media_ms += act
            elif cat == "communication":
                communication_ms += act
            else:
                other_ms += act

            if act > longest_ms:
                longest_ms = act
                longest_app = str(s["display_name"])
            first_ms = st if first_ms is None else min(first_ms, st)
            last_ms = en if last_ms is None else max(last_ms, en)
            provenance_ids.append(str(s["session_id"]))

            aid = str(s["app_id"])
            entry = by_app.setdefault(
                aid,
                {
                    "appId": aid,
                    "displayName": str(s["display_name"]),
                    "exeName": str(s["exe_name"]),
                    "category": cat,
                    "activeMs": 0,
                    "sessionCount": 0,
                    "launchCount": launch_map.get(aid, 0),
                    "longestSessionMs": 0,
                    "lastActiveMs": 0,
                },
            )
            entry["activeMs"] += act
            entry["sessionCount"] += 1
            entry["longestSessionMs"] = max(entry["longestSessionMs"], act)
            entry["lastActiveMs"] = max(entry["lastActiveMs"], en)

        apps_sorted = sorted(by_app.values(), key=lambda x: x["activeMs"], reverse=True)

        # Strictly separate measured facts from inferred observations
        facts: list[str] = []
        inferences: list[str] = []
        if apps_sorted:
            top_games = [a for a in apps_sorted if a["category"] == "gaming"]
            if top_games and top_games[0]["activeMs"] >= 60_000:
                g = top_games[0]
                facts.append(
                    f"{g['displayName']}: {format_duration_human(g['activeMs'])} across {g['sessionCount']} session{'s' if g['sessionCount'] != 1 else ''}."
                )
            if productivity_ms >= 60_000:
                facts.append(
                    f"Productivity/focus apps: {format_duration_human(productivity_ms)} total."
                )
            if longest_app and longest_ms >= 60_000:
                facts.append(
                    f"Longest continuous session: {longest_app} ({format_duration_human(longest_ms)})."
                )
            # Inferred switching pattern only when enough evidence exists
            dev_ms = category_ms.get("development", 0)
            res_ms = category_ms.get("research", 0)
            if dev_ms >= 10 * 60_000 and res_ms >= 5 * 60_000 and switch_count >= 6:
                inferences.append(
                    f"Frequent switching observed ({switch_count} foreground transitions) between development and research tools."
                )

        return {
            "ok": True,
            "date": label_date,
            "range": range_kind,
            "timezone": tz_name,
            "totalActiveMs": total_active_ms,
            "totalIdleMs": total_idle_ms,
            "gamingMs": gaming_ms,
            "productivityMs": productivity_ms,
            "mediaMs": media_ms,
            "communicationMs": communication_ms,
            "otherMs": other_ms,
            "sessionCount": len(filtered),
            "switchCount": switch_count,
            "firstActivityLocal": _ms_to_local_dt(first_ms, tz_info).strftime("%H:%M") if first_ms else None,
            "lastActivityLocal": _ms_to_local_dt(last_ms, tz_info).strftime("%H:%M") if last_ms else None,
            "longestSessionApp": longest_app,
            "longestSessionMs": longest_ms,
            "categoryMs": dict(category_ms),
            "apps": apps_sorted,
            "facts": facts,
            "inferences": inferences,
            "provenanceSessionIds": provenance_ids[:200],
        }

    def _rebuild_daily_cache(self, target_date: str, tz_name: str = DEFAULT_TZ) -> None:
        tz_label, tz_info = _safe_tz(tz_name)
        anchor, start_ms, end_ms = self._date_range_bounds_ms(target_date, "day", tz_info)
        sessions = self._fetch_sessions_window(start_ms, end_ms)
        summary = self._compute_summary(
            sessions, label_date=anchor, range_kind="day", tz_name=tz_label, tz_info=tz_info
        )
        now_ms = int(time.time() * 1000)
        date_key = f"{anchor}|{tz_label}"
        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO daily_activity_summaries (
                        date_key, date, tz_name, total_active_ms, total_idle_ms,
                        gaming_ms, productivity_ms, media_ms, communication_ms, other_ms,
                        session_count, first_activity_ms, last_activity_ms,
                        longest_session_app, longest_session_ms, summary_json, updated_at_ms
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(date_key) DO UPDATE SET
                        total_active_ms = excluded.total_active_ms,
                        total_idle_ms = excluded.total_idle_ms,
                        gaming_ms = excluded.gaming_ms,
                        productivity_ms = excluded.productivity_ms,
                        media_ms = excluded.media_ms,
                        communication_ms = excluded.communication_ms,
                        other_ms = excluded.other_ms,
                        session_count = excluded.session_count,
                        longest_session_app = excluded.longest_session_app,
                        longest_session_ms = excluded.longest_session_ms,
                        summary_json = excluded.summary_json,
                        updated_at_ms = excluded.updated_at_ms
                    """,
                    (
                        date_key,
                        anchor,
                        tz_label,
                        summary["totalActiveMs"],
                        summary["totalIdleMs"],
                        summary["gamingMs"],
                        summary["productivityMs"],
                        summary["mediaMs"],
                        summary["communicationMs"],
                        summary["otherMs"],
                        summary["sessionCount"],
                        min((int(s["start_ts_ms"]) for s in sessions), default=None),
                        max((int(s["end_ts_ms"]) for s in sessions), default=None),
                        summary["longestSessionApp"],
                        summary["longestSessionMs"],
                        json.dumps(summary, ensure_ascii=False),
                        now_ms,
                    ),
                )
                for app in summary["apps"]:
                    agg_key = f"day|{anchor}|{app['appId']}"
                    conn.execute(
                        """
                        INSERT INTO application_usage_aggregates (
                            agg_key, period_type, period_key, app_id, display_name, category,
                            active_ms, session_count, launch_count, longest_session_ms, last_active_ms
                        ) VALUES (?, 'day', ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(agg_key) DO UPDATE SET
                            display_name = excluded.display_name,
                            category = excluded.category,
                            active_ms = excluded.active_ms,
                            session_count = excluded.session_count,
                            launch_count = excluded.launch_count,
                            longest_session_ms = excluded.longest_session_ms,
                            last_active_ms = excluded.last_active_ms
                        """,
                        (
                            agg_key,
                            anchor,
                            app["appId"],
                            app["displayName"],
                            app["category"],
                            app["activeMs"],
                            app["sessionCount"],
                            app["launchCount"],
                            app["longestSessionMs"],
                            app["lastActiveMs"],
                        ),
                    )

    def query_summary(
        self,
        *,
        target_date: str | None = None,
        range_kind: str = "day",
        tz_name: str = DEFAULT_TZ,
        app_query: str = "",
        category: str = "",
    ) -> dict[str, Any]:
        tz_label, tz_info = _safe_tz(tz_name)
        anchor, start_ms, end_ms = self._date_range_bounds_ms(target_date, range_kind, tz_info)
        sessions = self._fetch_sessions_window(start_ms, end_ms)
        return self._compute_summary(
            sessions,
            label_date=anchor,
            range_kind=range_kind,
            tz_name=tz_label,
            tz_info=tz_info,
            app_query=app_query,
            category_filter=category,
        )

    def query_timeline(
        self,
        *,
        target_date: str | None = None,
        tz_name: str = DEFAULT_TZ,
        q: str = "",
        category: str = "",
        limit: int = 100,
    ) -> dict[str, Any]:
        tz_label, tz_info = _safe_tz(tz_name)
        anchor, start_ms, end_ms = self._date_range_bounds_ms(target_date, "day", tz_info)
        sessions = _deoverlap_sessions(self._fetch_sessions_window(start_ms, end_ms))
        ql = q.strip().lower()
        cf = category.strip().lower()
        items = []
        for s in sessions:
            if ql and ql not in str(s["display_name"]).lower() and ql not in str(s["exe_name"]).lower():
                continue
            if cf and str(s["category"]).lower() != cf:
                continue
            st_dt = _ms_to_local_dt(int(s["start_ts_ms"]), tz_info)
            en_dt = _ms_to_local_dt(int(s["end_ts_ms"]), tz_info)
            items.append(
                {
                    "sessionId": s["session_id"],
                    "appId": s["app_id"],
                    "displayName": s["display_name"],
                    "exeName": s["exe_name"],
                    "category": s["category"],
                    "role": s["role"],
                    "confidence": s["confidence"],
                    "identitySource": s["identity_source"],
                    "startTime": st_dt.strftime("%H:%M"),
                    "endTime": en_dt.strftime("%H:%M"),
                    "startTsMs": int(s["start_ts_ms"]),
                    "endTsMs": int(s["end_ts_ms"]),
                    "activeMs": int(s["active_duration_ms"]),
                    "idleMs": int(s.get("idle_duration_ms") or 0),
                    "durationLabel": format_duration_human(int(s["active_duration_ms"])),
                    "reconciled": bool(s.get("reconciled")),
                }
            )
        items = items[: max(1, min(300, limit))]
        return {"ok": True, "date": anchor, "timezone": tz_label, "count": len(items), "sessions": items}

    def find_last_opened(self, app_query: str, tz_name: str = DEFAULT_TZ) -> dict[str, Any]:
        if not self.db_path.is_file() or not app_query.strip():
            return {"found": False, "query": app_query}
        tz_label, tz_info = _safe_tz(tz_name)
        like = f"%{app_query.strip()}%"
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT display_name, exe_name, category, start_ts_ms, end_ts_ms, active_duration_ms
                FROM activity_sessions
                WHERE LOWER(display_name) LIKE LOWER(?) OR LOWER(exe_name) LIKE LOWER(?)
                ORDER BY end_ts_ms DESC
                LIMIT 1
                """,
                (like, like),
            ).fetchone()
        if not row:
            return {"found": False, "query": app_query}
        dt = _ms_to_local_dt(int(row["end_ts_ms"]), tz_info)
        return {
            "found": True,
            "displayName": row["display_name"],
            "category": row["category"],
            "lastActiveLocal": dt.strftime(f"%Y-%m-%d %H:%M ({tz_label})"),
            "lastDurationLabel": format_duration_human(int(row["active_duration_ms"])),
        }

    def query_workflows(self, status: str = "") -> list[dict[str, Any]]:
        if not self.db_path.is_file():
            return []
        with self._connect() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM activity_workflows WHERE status = ? ORDER BY occurrences DESC, last_seen_ms DESC",
                    (status,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM activity_workflows ORDER BY occurrences DESC, last_seen_ms DESC"
                ).fetchall()
        out = []
        for r in rows:
            out.append(
                {
                    "workflowId": r["workflow_id"],
                    "name": r["name"],
                    "projectName": r["project_name"],
                    "appIds": json.loads(r["app_ids_json"] or "[]"),
                    "appNames": json.loads(r["app_names_json"] or "[]"),
                    "categoryHint": r["category_hint"],
                    "status": r["status"],
                    "occurrences": int(r["occurrences"]),
                    "lastSeenMs": int(r["last_seen_ms"]),
                    "source": r["source"],
                }
            )
        return out

    def upsert_workflow(
        self,
        workflow_id: str,
        *,
        name: str,
        status: str = "confirmed",
        project_name: str = "",
        app_ids: list[str] | None = None,
        app_names: list[str] | None = None,
        category_hint: str = "general",
    ) -> dict[str, Any]:
        self.ensure_schema()
        now_ms = int(time.time() * 1000)
        wid = workflow_id.strip()[:96]
        norm_status = status if status in {"suggested", "confirmed", "rejected"} else "suggested"
        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO activity_workflows (
                        workflow_id, name, project_name, app_ids_json, app_names_json,
                        category_hint, status, occurrences, last_seen_ms, source, updated_at_ms
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, 'user', ?)
                    ON CONFLICT(workflow_id) DO UPDATE SET
                        name = excluded.name,
                        project_name = excluded.project_name,
                        status = excluded.status,
                        app_ids_json = CASE WHEN excluded.app_ids_json != '[]' THEN excluded.app_ids_json ELSE activity_workflows.app_ids_json END,
                        app_names_json = CASE WHEN excluded.app_names_json != '[]' THEN excluded.app_names_json ELSE activity_workflows.app_names_json END,
                        source = 'user',
                        updated_at_ms = excluded.updated_at_ms
                    """,
                    (
                        wid,
                        name.strip()[:120] or "Workflow",
                        project_name.strip()[:96],
                        json.dumps(app_ids or []),
                        json.dumps(app_names or []),
                        category_hint[:32],
                        norm_status,
                        now_ms,
                        now_ms,
                    ),
                )
        return {"ok": True, "workflowId": wid, "name": name.strip(), "projectName": project_name.strip(), "status": norm_status}

    def save_journal_note(self, target_date: str, note: str, project_tags: list[str] | None = None) -> dict[str, Any]:
        self.ensure_schema()
        d = target_date.strip()[:10]
        if len(d) != 10:
            raise ValueError("date must be YYYY-MM-DD")
        now_ms = int(time.time() * 1000)
        tags = [str(t).strip()[:64] for t in (project_tags or []) if str(t).strip()][:12]
        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO daily_activity_journal (date, note, project_tags_json, updated_at_ms)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(date) DO UPDATE SET
                        note = excluded.note,
                        project_tags_json = excluded.project_tags_json,
                        updated_at_ms = excluded.updated_at_ms
                    """,
                    (d, note.strip()[:2000], json.dumps(tags), now_ms),
                )
        return {"ok": True, "date": d, "note": note.strip(), "projectTags": tags, "updatedAtMs": now_ms}

    def query_journal(self, target_date: str | None = None, tz_name: str = DEFAULT_TZ) -> dict[str, Any]:
        tz_label, tz_info = _safe_tz(tz_name)
        anchor, _, _ = self._date_range_bounds_ms(target_date, "day", tz_info)
        summary = self.query_summary(target_date=anchor, range_kind="day", tz_name=tz_label)
        timeline = self.query_timeline(target_date=anchor, tz_name=tz_label, limit=100)["sessions"]
        transitions = [
            {"startTime": timeline[i]["startTime"], "from": timeline[i - 1]["displayName"], "to": timeline[i]["displayName"]}
            for i in range(1, len(timeline))
            if timeline[i - 1]["appId"] != timeline[i]["appId"] and timeline[i]["activeMs"] >= 60_000
        ][:20]
        annotation = {"date": anchor, "note": "", "projectTags": [], "updatedAtMs": 0}
        if self.db_path.is_file():
            with self._connect() as conn:
                row = conn.execute("SELECT * FROM daily_activity_journal WHERE date = ?", (anchor,)).fetchone()
                if row:
                    annotation = {
                        "date": row["date"],
                        "note": row["note"],
                        "projectTags": json.loads(row["project_tags_json"] or "[]"),
                        "updatedAtMs": int(row["updated_at_ms"]),
                    }
        day_app_ids = {a["appId"] for a in summary["apps"]}
        projects = [
            w["projectName"]
            for w in self.query_workflows(status="confirmed")
            if w["projectName"] and any(aid in day_app_ids for aid in w["appIds"])
        ]
        for t in annotation["projectTags"]:
            if t not in projects:
                projects.append(t)
        return {
            "ok": True,
            "date": anchor,
            "timezone": tz_label,
            "summary": summary,
            "notableTransitions": transitions,
            "confirmedProjects": projects,
            "userAnnotation": annotation,
            "measuredFacts": summary["facts"],
            "inferredPatterns": summary["inferences"],
        }

    def query_project_activity(self, project_name: str, tz_name: str = DEFAULT_TZ) -> dict[str, Any]:
        pq = project_name.strip().lower()
        if not pq or not self.db_path.is_file():
            return {"ok": True, "project": project_name, "matchedSessions": 0, "totalActiveMs": 0, "lastActiveLocal": None}
        tz_label, tz_info = _safe_tz(tz_name)
        app_ids: set[str] = set()
        for w in self.query_workflows(status="confirmed"):
            if pq in w["projectName"].lower():
                app_ids.update(w["appIds"])
        if not app_ids:
            return {"ok": True, "project": project_name, "matchedSessions": 0, "totalActiveMs": 0, "lastActiveLocal": None}
        placeholders = ",".join("?" for _ in app_ids)
        with self._connect() as conn:
            rows = [
                dict(r)
                for r in conn.execute(
                    f"SELECT * FROM activity_sessions WHERE app_id IN ({placeholders}) ORDER BY start_ts_ms ASC",
                    tuple(app_ids),
                ).fetchall()
            ]
        clean = _deoverlap_sessions(rows)
        total = sum(int(r["active_duration_ms"]) for r in clean)
        last_end = max((int(r["end_ts_ms"]) for r in clean), default=0)
        return {
            "ok": True,
            "project": project_name,
            "matchedAppIds": sorted(app_ids),
            "matchedSessions": len(clean),
            "totalActiveMs": total,
            "totalActiveLabel": format_duration_human(total),
            "lastActiveLocal": _ms_to_local_dt(last_end, tz_info).strftime(f"%Y-%m-%d %H:%M ({tz_label})") if last_end else None,
        }

    def get_sync_state(self) -> list[dict[str, Any]]:
        if not self.db_path.is_file():
            return []
        with self._connect() as conn:
            return [dict(r) for r in conn.execute("SELECT * FROM activity_sync_state").fetchall()]

    def export_all(self) -> dict[str, Any]:
        self.ensure_schema()
        with self._connect() as conn:
            return {
                "exportedAtMs": int(time.time() * 1000),
                "applications": [dict(r) for r in conn.execute("SELECT * FROM applications").fetchall()],
                "mappings": [dict(r) for r in conn.execute("SELECT * FROM application_identity_mappings").fetchall()],
                "sessions": [dict(r) for r in conn.execute("SELECT * FROM activity_sessions ORDER BY start_ts_ms ASC").fetchall()],
                "dailySummaries": [dict(r) for r in conn.execute("SELECT * FROM daily_activity_summaries ORDER BY date ASC").fetchall()],
                "syncState": [dict(r) for r in conn.execute("SELECT * FROM activity_sync_state").fetchall()],
            }

    def clear_history(self) -> dict[str, Any]:
        self.ensure_schema()
        with self._lock:
            with self._connect() as conn:
                conn.executescript(
                    """
                    DELETE FROM activity_events;
                    DELETE FROM activity_sessions;
                    DELETE FROM daily_activity_summaries;
                    DELETE FROM application_usage_aggregates;
                    DELETE FROM applications;
                    DELETE FROM activity_sync_state;
                    """
                )
        return {"ok": True, "cleared": True}

    def promote_daily_summary_to_world_state(
        self, personal_os: Any, target_date: str | None = None, tz_name: str = DEFAULT_TZ
    ) -> bool:
        """Promote ONE distilled daily summary (never raw events) into PersonalOS world state."""
        summary = self.query_summary(target_date=target_date, range_kind="day", tz_name=tz_name)
        if summary["totalActiveMs"] < 15 * 60_000 or not summary["apps"]:
            return False
        top = ", ".join(
            f"{a['displayName']} ({format_duration_human(a['activeMs'])})" for a in summary["apps"][:4]
        )
        personal_os.update_world_state(
            domain="desktop_activity",
            key=f"summary_{summary['date']}",
            value={
                "date": summary["date"],
                "totalActive": format_duration_human(summary["totalActiveMs"]),
                "gaming": format_duration_human(summary["gamingMs"]),
                "productivity": format_duration_human(summary["productivityMs"]),
                "topApps": top,
                "sessionCount": summary["sessionCount"],
                "provenanceCount": len(summary["provenanceSessionIds"]),
            },
            source="desktop_activity_summary",
            ttl_minutes=24 * 60,
            confidence=1.0,
            state_kind="measured",
        )
        return True

    def build_activity_prompt_context(self, user_message: str, tz_name: str = DEFAULT_TZ) -> str:
        """Relevance-gated grounded desktop activity context (0 tokens for unrelated questions)."""
        q = (user_message or "").strip()
        if not q or not _ACTIVITY_QUERY_RE.search(q):
            return ""
        if not self.db_path.is_file():
            return "Desktop Activity History: no synced activity database exists yet (do not invent app usage)."

        ql = q.lower()
        tz_label, tz_info = _safe_tz(tz_name)
        now_local = datetime.now(tz_info).date()
        if any(w in ql for w in ("yesterday", "kemarin")):
            target_date = (now_local - timedelta(days=1)).isoformat()
            range_kind = "day"
            label = f"yesterday ({target_date})"
        elif any(w in ql for w in ("this week", "minggu ini", "7 days", "seminggu")):
            target_date = now_local.isoformat()
            range_kind = "week"
            label = "past 7 days"
        elif any(w in ql for w in ("this month", "bulan ini", "30 days", "sebulan")):
            target_date = now_local.isoformat()
            range_kind = "month"
            label = "past 30 days"
        else:
            target_date = now_local.isoformat()
            range_kind = "day"
            label = f"today ({target_date})"

        summary = self.query_summary(target_date=target_date, range_kind=range_kind, tz_name=tz_label)
        if summary["sessionCount"] == 0:
            return (
                f"Desktop Activity ({label}, {tz_label}): NO tracked sessions recorded. "
                "State honestly that no PC activity is synced/recorded for this period."
            )

        lines = [
            f"Measured Desktop Activity ({label}, {tz_label}; {summary['sessionCount']} session(s), "
            f"active={format_duration_human(summary['totalActiveMs'])}, idle={format_duration_human(summary['totalIdleMs'])}):"
        ]
        for app in summary["apps"][:6]:
            lines.append(
                f"- {app['displayName']} [{app['category']}]: {format_duration_human(app['activeMs'])} "
                f"across {app['sessionCount']} session{'s' if app['sessionCount'] != 1 else ''}"
            )
        for fact in summary["facts"][:3]:
            lines.append(f"- [Measured Fact] {fact}")
        for inf in summary["inferences"][:2]:
            lines.append(f"- [Inferred Pattern] {inf}")
        journal = self.query_journal(target_date=target_date, tz_name=tz_label) if range_kind == "day" else None
        if journal:
            if journal["confirmedProjects"]:
                lines.append(f"- [Confirmed Projects] {', '.join(journal['confirmedProjects'][:5])}")
            if journal["userAnnotation"].get("note"):
                lines.append(f"- [User Annotation] {journal['userAnnotation']['note'][:240]}")
        wfs = self.query_workflows(status="confirmed")
        if wfs:
            wf_txt = "; ".join(f"{w['name']} ({w['projectName'] or 'unlinked'})" for w in wfs[:4])
            lines.append(f"- [Confirmed Workflows] {wf_txt}")
        lines.append("Ground your reply strictly in these measured records. Clearly separate measured facts, user annotations, and inferred patterns. Never invent missing apps or times.")
        return "\n".join(lines)


_GLOBAL_ACTIVITY: DesktopActivityEngine | None = None
_ACTIVITY_LOCK = threading.Lock()


def get_desktop_activity_engine(workspace_dir: Path | str | None = None) -> DesktopActivityEngine:
    global _GLOBAL_ACTIVITY
    with _ACTIVITY_LOCK:
        ws = Path(workspace_dir) if workspace_dir else Path(".")
        if _GLOBAL_ACTIVITY is None or _GLOBAL_ACTIVITY.workspace_dir != ws:
            _GLOBAL_ACTIVITY = DesktopActivityEngine(ws)
        return _GLOBAL_ACTIVITY
