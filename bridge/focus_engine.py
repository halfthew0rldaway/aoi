"""
Unified Focus / Deep-Work Session Engine (`focus_engine.py`).

Pure domain module (zero `friday_api` or `api.*` imports).
Lives inside `personal_os.db` and emits canonical lifecycle events into `AOIEventFabric`.

Features:
- Start, pause, resume, complete, cancel, extend, and view session history.
- Timestamp-authoritative countdown (`ends_at_ms` & accumulated `elapsed_sec`) so countdowns
  recover accurately across browser refresh, Desktop Notch sleep/wake, and VPS restarts.
- Temporary, inspectable DND policy (`dnd_enabled`) that NEVER permanently overwrites global
  notification settings.
- Canceled or incomplete sessions are never counted toward completed focus totals.
"""

from __future__ import annotations

import sqlite3
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Callable
from zoneinfo import ZoneInfo

from event_fabric import AOIEventFabric


class FocusSessionEngine:
    """Single canonical focus session store synchronized across Web, Chat & Desktop Notch."""

    def __init__(
        self,
        *,
        connect_fn: Callable[[], sqlite3.Connection],
        lock: threading.RLock | None = None,
        event_fabric: AOIEventFabric | None = None,
        auto_init: bool = True,
    ) -> None:
        self._connect = connect_fn
        self._lock = lock or threading.RLock()
        self.events = event_fabric
        self._schema_ready = False
        if auto_init:
            self.ensure_schema()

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
                    CREATE TABLE IF NOT EXISTS aoi_focus_sessions (
                        id TEXT PRIMARY KEY,
                        title TEXT NOT NULL,
                        duration_sec INTEGER NOT NULL,
                        elapsed_sec INTEGER NOT NULL DEFAULT 0,
                        started_at_ms INTEGER NOT NULL,
                        segment_started_at_ms INTEGER,
                        ends_at_ms INTEGER,
                        paused_at_ms INTEGER,
                        completed_at_ms INTEGER,
                        cancelled_at_ms INTEGER,
                        status TEXT NOT NULL DEFAULT 'running',
                        project_id TEXT,
                        task_id TEXT,
                        objective TEXT NOT NULL DEFAULT '',
                        break_interval_min INTEGER NOT NULL DEFAULT 0,
                        dnd_enabled INTEGER NOT NULL DEFAULT 1,
                        source_interface TEXT NOT NULL DEFAULT 'web',
                        revision INTEGER NOT NULL DEFAULT 1,
                        updated_at_ms INTEGER NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_focus_status ON aoi_focus_sessions(status, started_at_ms DESC);
                    CREATE INDEX IF NOT EXISTS idx_focus_completed ON aoi_focus_sessions(completed_at_ms DESC);
                    """
                )
                conn.commit()
                self._schema_ready = True
            finally:
                conn.close()

    def _serialize(self, row: sqlite3.Row | tuple[Any, ...], *, now_ms: int | None = None) -> dict[str, Any]:
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        status = str(row[10])
        duration_sec = int(row[2])
        stored_elapsed = int(row[3])
        seg_start = int(row[5]) if row[5] is not None else None
        if status == "running" and seg_start is not None:
            live_elapsed = stored_elapsed + max(0, (ts - seg_start) // 1000)
        else:
            live_elapsed = stored_elapsed
        remaining_sec = max(0, duration_sec - live_elapsed) if status in ("running", "paused") else 0
        progress_pct = min(100, round((live_elapsed / max(1, duration_sec)) * 100)) if duration_sec > 0 else 0
        return {
            "id": str(row[0]),
            "title": str(row[1]),
            "duration_sec": duration_sec,
            "duration_min": max(1, round(duration_sec / 60)),
            "elapsed_sec": live_elapsed,
            "remaining_sec": remaining_sec,
            "progress_pct": progress_pct,
            "started_at_ms": int(row[4]),
            "ends_at_ms": int(row[6]) if row[6] is not None else None,
            "paused_at_ms": int(row[7]) if row[7] is not None else None,
            "completed_at_ms": int(row[8]) if row[8] is not None else None,
            "cancelled_at_ms": int(row[9]) if row[9] is not None else None,
            "status": status,
            "project_id": row[11],
            "task_id": row[12],
            "objective": str(row[13] or ""),
            "break_interval_min": int(row[14] or 0),
            "dnd_enabled": bool(row[15]),
            "dnd_active": status == "running" and bool(row[15]),
            "source_interface": str(row[16] or "web"),
            "revision": int(row[17] or 1),
            "updated_at_ms": int(row[18]),
            "server_now_ms": ts,
        }

    def _emit(self, event_type: str, session: dict[str, Any], *, actor: str = "owner") -> None:
        if self.events is None:
            return
        try:
            self.events.publish(
                event_type=event_type,
                source="focus",
                entity_type="focus_session",
                entity_id=session["id"],
                actor=actor,
                revision=int(session["revision"]),
                context={
                    "title": session["title"],
                    "duration_min": session["duration_min"],
                    "elapsed_sec": session["elapsed_sec"],
                    "project_id": session.get("project_id"),
                    "task_id": session.get("task_id"),
                    "objective": session.get("objective") or "",
                    "dnd_enabled": session["dnd_enabled"],
                    "source_interface": session["source_interface"],
                },
                provenance={
                    "kind": "canonical",
                    "verified": True,
                    "source": session["source_interface"],
                },
                occurred_at_ms=session.get("completed_at_ms") or session["updated_at_ms"],
            )
        except Exception:
            pass

    def get_active(self, *, now_ms: int | None = None) -> dict[str, Any] | None:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    """
                    SELECT id, title, duration_sec, elapsed_sec, started_at_ms, segment_started_at_ms,
                           ends_at_ms, paused_at_ms, completed_at_ms, cancelled_at_ms, status,
                           project_id, task_id, objective, break_interval_min, dnd_enabled,
                           source_interface, revision, updated_at_ms
                    FROM aoi_focus_sessions
                    WHERE status IN ('running', 'paused')
                    ORDER BY started_at_ms DESC LIMIT 1
                    """
                ).fetchone()
            finally:
                conn.close()
        return self._serialize(row, now_ms=now_ms) if row else None

    def start_session(
        self,
        *,
        title: str,
        duration_min: int = 45,
        project_id: str | None = None,
        task_id: str | None = None,
        objective: str = "",
        break_interval_min: int = 0,
        dnd_enabled: bool = True,
        source_interface: str = "web",
        replace_active: bool = False,
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        self.ensure_schema()
        clean_title = str(title or "").strip()[:160] or "Deep Focus"
        dur_min = max(1, min(360, int(duration_min or 45)))
        dur_sec = dur_min * 60
        ts = now_ms if now_ms is not None else int(time.time() * 1000)

        active = self.get_active(now_ms=ts)
        if active is not None:
            if not replace_active:
                raise ValueError(f"Focus session '{active['title']}' is already {active['status']}.")
            self.cancel_session(active["id"], source_interface=source_interface, now_ms=ts)

        sid = f"foc-{uuid.uuid4().hex[:10]}"
        ends_at_ms = ts + dur_sec * 1000
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO aoi_focus_sessions
                    (id, title, duration_sec, elapsed_sec, started_at_ms, segment_started_at_ms,
                     ends_at_ms, paused_at_ms, completed_at_ms, cancelled_at_ms, status,
                     project_id, task_id, objective, break_interval_min, dnd_enabled,
                     source_interface, revision, updated_at_ms)
                    VALUES (?, ?, ?, 0, ?, ?, ?, NULL, NULL, NULL, 'running', ?, ?, ?, ?, ?, ?, 1, ?)
                    """,
                    (
                        sid,
                        clean_title,
                        dur_sec,
                        ts,
                        ts,
                        ends_at_ms,
                        project_id,
                        task_id,
                        str(objective or "").strip()[:300],
                        max(0, min(60, int(break_interval_min or 0))),
                        1 if dnd_enabled else 0,
                        str(source_interface or "web")[:32],
                        ts,
                    ),
                )
                row = conn.execute(
                    """
                    SELECT id, title, duration_sec, elapsed_sec, started_at_ms, segment_started_at_ms,
                           ends_at_ms, paused_at_ms, completed_at_ms, cancelled_at_ms, status,
                           project_id, task_id, objective, break_interval_min, dnd_enabled,
                           source_interface, revision, updated_at_ms
                    FROM aoi_focus_sessions WHERE id = ?
                    """,
                    (sid,),
                ).fetchone()
                conn.commit()
            finally:
                conn.close()
        session = self._serialize(row, now_ms=ts)
        self._emit("focus_session.started", session)
        return {"ok": True, "session": session}

    def _get_row(self, conn: sqlite3.Connection, session_id: str) -> sqlite3.Row | None:
        return conn.execute(
            """
            SELECT id, title, duration_sec, elapsed_sec, started_at_ms, segment_started_at_ms,
                   ends_at_ms, paused_at_ms, completed_at_ms, cancelled_at_ms, status,
                   project_id, task_id, objective, break_interval_min, dnd_enabled,
                   source_interface, revision, updated_at_ms
            FROM aoi_focus_sessions WHERE id = ?
            """,
            (session_id,),
        ).fetchone()

    def pause_session(self, session_id: str, *, source_interface: str = "web", now_ms: int | None = None) -> dict[str, Any]:
        self.ensure_schema()
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        with self._lock:
            conn = self._connect()
            try:
                row = self._get_row(conn, session_id)
                if not row:
                    raise KeyError(f"Focus session '{session_id}' not found")
                cur = self._serialize(row, now_ms=ts)
                if cur["status"] != "running":
                    return {"ok": True, "session": cur, "unchanged": True}
                rev = cur["revision"] + 1
                conn.execute(
                    """
                    UPDATE aoi_focus_sessions
                    SET status = 'paused', elapsed_sec = ?, segment_started_at_ms = NULL,
                        ends_at_ms = NULL, paused_at_ms = ?, revision = ?, updated_at_ms = ?
                    WHERE id = ?
                    """,
                    (cur["elapsed_sec"], ts, rev, ts, session_id),
                )
                updated = self._serialize(self._get_row(conn, session_id), now_ms=ts)
                conn.commit()
            finally:
                conn.close()
        self._emit("focus_session.paused", updated)
        return {"ok": True, "session": updated}

    def resume_session(self, session_id: str, *, source_interface: str = "web", now_ms: int | None = None) -> dict[str, Any]:
        self.ensure_schema()
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        with self._lock:
            conn = self._connect()
            try:
                row = self._get_row(conn, session_id)
                if not row:
                    raise KeyError(f"Focus session '{session_id}' not found")
                cur = self._serialize(row, now_ms=ts)
                if cur["status"] != "paused":
                    return {"ok": True, "session": cur, "unchanged": True}
                rem_ms = max(60_000, cur["remaining_sec"] * 1000)
                rev = cur["revision"] + 1
                conn.execute(
                    """
                    UPDATE aoi_focus_sessions
                    SET status = 'running', segment_started_at_ms = ?, ends_at_ms = ?,
                        paused_at_ms = NULL, revision = ?, updated_at_ms = ?
                    WHERE id = ?
                    """,
                    (ts, ts + rem_ms, rev, ts, session_id),
                )
                updated = self._serialize(self._get_row(conn, session_id), now_ms=ts)
                conn.commit()
            finally:
                conn.close()
        self._emit("focus_session.resumed", updated)
        return {"ok": True, "session": updated}

    def extend_session(self, session_id: str, *, add_minutes: int = 15, now_ms: int | None = None) -> dict[str, Any]:
        self.ensure_schema()
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        add_sec = max(1, min(180, int(add_minutes or 15))) * 60
        with self._lock:
            conn = self._connect()
            try:
                row = self._get_row(conn, session_id)
                if not row:
                    raise KeyError(f"Focus session '{session_id}' not found")
                cur = self._serialize(row, now_ms=ts)
                if cur["status"] not in ("running", "paused"):
                    raise ValueError(f"Cannot extend {cur['status']} session")
                new_dur = cur["duration_sec"] + add_sec
                new_ends = (cur["ends_at_ms"] + add_sec * 1000) if (cur["status"] == "running" and cur["ends_at_ms"]) else None
                rev = cur["revision"] + 1
                conn.execute(
                    """
                    UPDATE aoi_focus_sessions
                    SET duration_sec = ?, ends_at_ms = ?, revision = ?, updated_at_ms = ?
                    WHERE id = ?
                    """,
                    (new_dur, new_ends, rev, ts, session_id),
                )
                updated = self._serialize(self._get_row(conn, session_id), now_ms=ts)
                conn.commit()
            finally:
                conn.close()
        self._emit("focus_session.extended", updated)
        return {"ok": True, "session": updated}

    def complete_session(self, session_id: str, *, source_interface: str = "web", now_ms: int | None = None) -> dict[str, Any]:
        self.ensure_schema()
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        with self._lock:
            conn = self._connect()
            try:
                row = self._get_row(conn, session_id)
                if not row:
                    raise KeyError(f"Focus session '{session_id}' not found")
                cur = self._serialize(row, now_ms=ts)
                if cur["status"] == "completed":
                    return {"ok": True, "session": cur, "already_resolved": True}
                if cur["status"] == "cancelled":
                    raise ValueError("Cannot complete a cancelled session")
                final_elapsed = max(cur["elapsed_sec"], 1)
                rev = cur["revision"] + 1
                conn.execute(
                    """
                    UPDATE aoi_focus_sessions
                    SET status = 'completed', elapsed_sec = ?, segment_started_at_ms = NULL,
                        ends_at_ms = NULL, paused_at_ms = NULL, completed_at_ms = ?,
                        revision = ?, updated_at_ms = ?
                    WHERE id = ?
                    """,
                    (final_elapsed, ts, rev, ts, session_id),
                )
                updated = self._serialize(self._get_row(conn, session_id), now_ms=ts)
                conn.commit()
            finally:
                conn.close()
        self._emit("focus_session.completed", updated)
        return {"ok": True, "session": updated}

    def cancel_session(self, session_id: str, *, source_interface: str = "web", now_ms: int | None = None) -> dict[str, Any]:
        self.ensure_schema()
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        with self._lock:
            conn = self._connect()
            try:
                row = self._get_row(conn, session_id)
                if not row:
                    raise KeyError(f"Focus session '{session_id}' not found")
                cur = self._serialize(row, now_ms=ts)
                if cur["status"] in ("completed", "cancelled"):
                    return {"ok": True, "session": cur, "already_resolved": True}
                rev = cur["revision"] + 1
                conn.execute(
                    """
                    UPDATE aoi_focus_sessions
                    SET status = 'cancelled', elapsed_sec = ?, segment_started_at_ms = NULL,
                        ends_at_ms = NULL, paused_at_ms = NULL, cancelled_at_ms = ?,
                        revision = ?, updated_at_ms = ?
                    WHERE id = ?
                    """,
                    (cur["elapsed_sec"], ts, rev, ts, session_id),
                )
                updated = self._serialize(self._get_row(conn, session_id), now_ms=ts)
                conn.commit()
            finally:
                conn.close()
        self._emit("focus_session.cancelled", updated)
        return {"ok": True, "session": updated}

    def history_and_summary(self, *, days: int = 28, limit: int = 30, tz_name: str = "Asia/Jakarta") -> dict[str, Any]:
        self.ensure_schema()
        tz = ZoneInfo(tz_name)
        now_ms = int(time.time() * 1000)
        cutoff_ms = now_ms - max(1, int(days)) * 86_400_000
        week_cutoff_ms = now_ms - 7 * 86_400_000
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT id, title, duration_sec, elapsed_sec, started_at_ms, segment_started_at_ms,
                           ends_at_ms, paused_at_ms, completed_at_ms, cancelled_at_ms, status,
                           project_id, task_id, objective, break_interval_min, dnd_enabled,
                           source_interface, revision, updated_at_ms
                    FROM aoi_focus_sessions
                    ORDER BY started_at_ms DESC LIMIT ?
                    """,
                    (max(1, min(100, int(limit))),),
                ).fetchall()
                completed_rows = conn.execute(
                    """
                    SELECT elapsed_sec, completed_at_ms, project_id
                    FROM aoi_focus_sessions
                    WHERE status = 'completed' AND completed_at_ms >= ?
                    """,
                    (cutoff_ms,),
                ).fetchall()
            finally:
                conn.close()

        total_sec = sum(int(r[0] or 0) for r in completed_rows)
        week_sec = sum(int(r[0] or 0) for r in completed_rows if int(r[1] or 0) >= week_cutoff_ms)
        by_project: dict[str, int] = {}
        daily_min: dict[str, int] = {}
        for sec, comp_ms, proj in completed_rows:
            if proj:
                by_project[str(proj)] = by_project.get(str(proj), 0) + round(int(sec or 0) / 60)
            if comp_ms:
                day_key = datetime.fromtimestamp(int(comp_ms) / 1000, tz=timezone.utc).astimezone(tz).strftime("%Y-%m-%d")
                daily_min[day_key] = daily_min.get(day_key, 0) + round(int(sec or 0) / 60)

        # Build explicit 7-day trend (never invented values)
        today_local = datetime.fromtimestamp(now_ms / 1000, tz=timezone.utc).astimezone(tz).date()
        weekly_trend = [
            {
                "date": (today_local - timedelta(days=i)).isoformat(),
                "minutes": daily_min.get((today_local - timedelta(days=i)).isoformat(), 0),
            }
            for i in range(6, -1, -1)
        ]

        return {
            "active": self.get_active(now_ms=now_ms),
            "sessions": [self._serialize(r, now_ms=now_ms) for r in rows],
            "summary": {
                "completed_count": len(completed_rows),
                "total_minutes": round(total_sec / 60),
                "total_hours": round(total_sec / 3600, 1),
                "week_minutes": round(week_sec / 60),
                "week_hours": round(week_sec / 3600, 1),
                "by_project_minutes": by_project,
                "weekly_trend": weekly_trend,
                "definition": "Includes only completed focus sessions; cancelled or active sessions are excluded.",
            },
        }
