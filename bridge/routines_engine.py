"""Canonical Routines & Habits Engine (`bridge/routines_engine.py`).

Backed by `personal_os.db` via a shared `connect_fn` and threading lock so AOI
remains the single canonical authority across Android PocketDock, Desktop, and
Friday Web. Supports daily, weekly, and flexible routines, supportive streaks
that never penalize explicit rest/skip days, completion history, and explicit
opt-in calendar time-block scheduling.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable

WIB = timezone(timedelta(hours=7))

VALID_SCHEDULE_TYPES = {"daily", "weekly", "flexible"}
VALID_CATEGORIES = {"study", "coding", "work", "personal", "rest", "health", "mindfulness", "general"}
VALID_LOG_STATUSES = {"completed", "skipped_rest"}


def _now_ms() -> int:
    return int(time.time() * 1000)


def _today_wib_str() -> str:
    return datetime.now(WIB).strftime("%Y-%m-%d")


def _normalize_date(raw: str | None) -> str:
    if not raw or not str(raw).strip():
        return _today_wib_str()
    clean = str(raw).strip()[:10]
    date.fromisoformat(clean)
    return clean


def _safe_json_list(raw: Any) -> list[Any]:
    if isinstance(raw, list):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                return parsed
        except json.JSONDecodeError:
            pass
    return []


class RoutinesEngine:
    """Canonical persistence and streak/history computation for routines & habits."""

    def __init__(
        self,
        *,
        connect_fn: Callable[[], sqlite3.Connection],
        lock: threading.RLock | threading.Lock,
        event_fabric: Any | None = None,
        auto_init: bool = True,
    ) -> None:
        self._connect = connect_fn
        self._lock = lock
        self._event_fabric = event_fabric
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
                    CREATE TABLE IF NOT EXISTS pos_routines (
                        id TEXT PRIMARY KEY,
                        title TEXT NOT NULL,
                        schedule_type TEXT NOT NULL DEFAULT 'daily',
                        days_of_week_json TEXT NOT NULL DEFAULT '[]',
                        target_per_week INTEGER NOT NULL DEFAULT 5,
                        category TEXT NOT NULL DEFAULT 'personal',
                        preferred_time TEXT NOT NULL DEFAULT '',
                        duration_min INTEGER NOT NULL DEFAULT 20,
                        linked_project_id TEXT NOT NULL DEFAULT '',
                        notes TEXT NOT NULL DEFAULT '',
                        active INTEGER NOT NULL DEFAULT 1,
                        revision INTEGER NOT NULL DEFAULT 1,
                        created_at_ms INTEGER NOT NULL,
                        updated_at_ms INTEGER NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS pos_routine_logs (
                        id TEXT PRIMARY KEY,
                        routine_id TEXT NOT NULL,
                        log_date TEXT NOT NULL,
                        status TEXT NOT NULL DEFAULT 'completed',
                        note TEXT NOT NULL DEFAULT '',
                        calendar_event_id TEXT NOT NULL DEFAULT '',
                        recorded_at_ms INTEGER NOT NULL,
                        UNIQUE(routine_id, log_date)
                    );

                    CREATE INDEX IF NOT EXISTS idx_pos_routine_logs_routine_date
                        ON pos_routine_logs(routine_id, log_date DESC);
                    """
                )
                conn.commit()
                self._schema_ready = True
            finally:
                conn.close()

    def _compute_stats(self, logs_by_date: dict[str, dict[str, Any]], today_iso: str) -> dict[str, Any]:
        today_dt = date.fromisoformat(today_iso)
        history_14d: list[dict[str, Any]] = []
        completed_7d = 0
        rest_7d = 0
        for offset in range(13, -1, -1):
            d_iso = (today_dt - timedelta(days=offset)).isoformat()
            entry = logs_by_date.get(d_iso)
            status = entry["status"] if entry else "pending"
            history_14d.append(
                {
                    "date": d_iso,
                    "status": status,
                    "note": entry.get("note", "") if entry else "",
                }
            )
            if offset < 7:
                if status == "completed":
                    completed_7d += 1
                elif status == "skipped_rest":
                    rest_7d += 1

        # Supportive streak: counts completed days; explicit rest/skip days bridge
        # without breaking the streak, and today being not-yet-done doesn't break yesterday's streak.
        streak = 0
        cursor = today_dt
        if today_iso not in logs_by_date:
            cursor = today_dt - timedelta(days=1)
        for _ in range(365):
            iso = cursor.isoformat()
            entry = logs_by_date.get(iso)
            if not entry:
                break
            if entry["status"] == "completed":
                streak += 1
            elif entry["status"] == "skipped_rest":
                pass
            else:
                break
            cursor -= timedelta(days=1)

        today_entry = logs_by_date.get(today_iso)
        return {
            "today_status": today_entry["status"] if today_entry else "pending",
            "today_calendar_event_id": today_entry.get("calendar_event_id", "") if today_entry else "",
            "streak_days": streak,
            "completed_last_7d": completed_7d,
            "rest_days_last_7d": rest_7d,
            "history_14d": history_14d,
        }

    def _hydrate_row(
        self,
        row: sqlite3.Row,
        logs_by_date: dict[str, dict[str, Any]],
        today_iso: str,
    ) -> dict[str, Any]:
        stats = self._compute_stats(logs_by_date, today_iso)
        return {
            "id": row["id"],
            "title": row["title"],
            "schedule_type": row["schedule_type"],
            "days_of_week": _safe_json_list(row["days_of_week_json"]),
            "target_per_week": int(row["target_per_week"]),
            "category": row["category"],
            "preferred_time": row["preferred_time"],
            "duration_min": int(row["duration_min"]),
            "linked_project_id": row["linked_project_id"],
            "notes": row["notes"],
            "active": bool(row["active"]),
            "revision": int(row["revision"]),
            "created_at_ms": int(row["created_at_ms"]),
            "updated_at_ms": int(row["updated_at_ms"]),
            **stats,
        }

    def list_routines(self, *, include_inactive: bool = False, on_date: str | None = None) -> dict[str, Any]:
        self.ensure_schema()
        today_iso = _normalize_date(on_date)
        with self._lock:
            conn = self._connect()
            try:
                query = "SELECT * FROM pos_routines"
                if not include_inactive:
                    query += " WHERE active = 1"
                query += " ORDER BY updated_at_ms DESC"
                rows = conn.execute(query).fetchall()
                log_rows = conn.execute(
                    "SELECT routine_id, log_date, status, note, calendar_event_id FROM pos_routine_logs ORDER BY log_date DESC"
                ).fetchall()
            finally:
                conn.close()

        logs_map: dict[str, dict[str, dict[str, Any]]] = {}
        for lr in log_rows:
            logs_map.setdefault(lr["routine_id"], {})[lr["log_date"]] = {
                "status": lr["status"],
                "note": lr["note"] or "",
                "calendar_event_id": lr["calendar_event_id"] or "",
            }

        items = [self._hydrate_row(r, logs_map.get(r["id"], {}), today_iso) for r in rows]
        completed_today = sum(1 for item in items if item["today_status"] == "completed")
        rest_today = sum(1 for item in items if item["today_status"] == "skipped_rest")
        return {
            "ok": True,
            "date": today_iso,
            "routines": items,
            "summary": {
                "total": len(items),
                "completed_today": completed_today,
                "rest_today": rest_today,
                "remaining_today": max(0, len(items) - completed_today - rest_today),
            },
        }

    def get_routine(self, routine_id: str, *, on_date: str | None = None) -> dict[str, Any] | None:
        self.ensure_schema()
        today_iso = _normalize_date(on_date)
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM pos_routines WHERE id = ?", (routine_id,)).fetchone()
                if row is None:
                    return None
                log_rows = conn.execute(
                    "SELECT log_date, status, note, calendar_event_id FROM pos_routine_logs WHERE routine_id = ?",
                    (routine_id,),
                ).fetchall()
            finally:
                conn.close()
        logs_by_date = {
            lr["log_date"]: {
                "status": lr["status"],
                "note": lr["note"] or "",
                "calendar_event_id": lr["calendar_event_id"] or "",
            }
            for lr in log_rows
        }
        return self._hydrate_row(row, logs_by_date, today_iso)

    def create_routine(
        self,
        *,
        title: str,
        schedule_type: str = "daily",
        days_of_week: list[str] | None = None,
        target_per_week: int = 5,
        category: str = "personal",
        preferred_time: str = "",
        duration_min: int = 20,
        linked_project_id: str = "",
        notes: str = "",
    ) -> dict[str, Any]:
        self.ensure_schema()
        clean_title = str(title or "").strip()[:140]
        if not clean_title:
            raise ValueError("Routine title is required")
        sched = str(schedule_type or "daily").strip().lower()
        if sched not in VALID_SCHEDULE_TYPES:
            raise ValueError(f"Unsupported schedule_type '{sched}'")
        cat = str(category or "personal").strip().lower()
        if cat not in VALID_CATEGORIES:
            cat = "personal"
        days = [str(d).strip().upper()[:3] for d in (days_of_week or []) if str(d).strip()]
        target = max(1, min(7, int(target_per_week or 5)))
        dur = max(5, min(240, int(duration_min or 20)))
        now = _now_ms()
        rid = f"rtn-{uuid.uuid4().hex[:12]}"

        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO pos_routines (
                        id, title, schedule_type, days_of_week_json, target_per_week,
                        category, preferred_time, duration_min, linked_project_id,
                        notes, active, revision, created_at_ms, updated_at_ms
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, 1, ?, ?)
                    """,
                    (
                        rid,
                        clean_title,
                        sched,
                        json.dumps(days),
                        target,
                        cat,
                        str(preferred_time or "").strip()[:16],
                        dur,
                        str(linked_project_id or "").strip()[:120],
                        str(notes or "").strip()[:500],
                        now,
                        now,
                    ),
                )
                conn.commit()
            finally:
                conn.close()
        routine = self.get_routine(rid)
        assert routine is not None
        return routine

    def update_routine(self, routine_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        self.ensure_schema()
        existing = self.get_routine(routine_id)
        if existing is None:
            raise KeyError(f"Routine '{routine_id}' not found")

        title = str(patch.get("title", existing["title"])).strip()[:140]
        if not title:
            raise ValueError("Routine title is required")
        sched = str(patch.get("schedule_type", existing["schedule_type"])).strip().lower()
        if sched not in VALID_SCHEDULE_TYPES:
            raise ValueError(f"Unsupported schedule_type '{sched}'")
        cat = str(patch.get("category", existing["category"])).strip().lower()
        if cat not in VALID_CATEGORIES:
            cat = existing["category"]
        days = patch.get("days_of_week", existing["days_of_week"])
        target = max(1, min(7, int(patch.get("target_per_week", existing["target_per_week"]))))
        pref_time = str(patch.get("preferred_time", existing["preferred_time"])).strip()[:16]
        dur = max(5, min(240, int(patch.get("duration_min", existing["duration_min"]))))
        proj = str(patch.get("linked_project_id", existing["linked_project_id"])).strip()[:120]
        notes = str(patch.get("notes", existing["notes"])).strip()[:500]
        active = 1 if bool(patch.get("active", existing["active"])) else 0
        now = _now_ms()

        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    UPDATE pos_routines
                    SET title = ?, schedule_type = ?, days_of_week_json = ?, target_per_week = ?,
                        category = ?, preferred_time = ?, duration_min = ?, linked_project_id = ?,
                        notes = ?, active = ?, revision = revision + 1, updated_at_ms = ?
                    WHERE id = ?
                    """,
                    (
                        title,
                        sched,
                        json.dumps(list(days)),
                        target,
                        cat,
                        pref_time,
                        dur,
                        proj,
                        notes,
                        active,
                        now,
                        routine_id,
                    ),
                )
                conn.commit()
            finally:
                conn.close()
        updated = self.get_routine(routine_id)
        assert updated is not None
        return updated

    def delete_routine(self, routine_id: str) -> bool:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("DELETE FROM pos_routine_logs WHERE routine_id = ?", (routine_id,))
                cur = conn.execute("DELETE FROM pos_routines WHERE id = ?", (routine_id,))
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    def checkin(
        self,
        routine_id: str,
        *,
        status: str = "completed",
        log_date: str | None = None,
        note: str = "",
        source_interface: str = "web",
        calendar_event_id: str = "",
    ) -> dict[str, Any]:
        self.ensure_schema()
        routine = self.get_routine(routine_id)
        if routine is None:
            raise KeyError(f"Routine '{routine_id}' not found")
        target_date = _normalize_date(log_date)
        norm_status = str(status or "completed").strip().lower()
        now = _now_ms()

        with self._lock:
            conn = self._connect()
            try:
                if norm_status in {"undo", "pending", "clear"}:
                    conn.execute(
                        "DELETE FROM pos_routine_logs WHERE routine_id = ? AND log_date = ?",
                        (routine_id, target_date),
                    )
                else:
                    if norm_status not in VALID_LOG_STATUSES:
                        raise ValueError(f"Unsupported checkin status '{norm_status}'")
                    conn.execute(
                        """
                        INSERT INTO pos_routine_logs (
                            id, routine_id, log_date, status, note, calendar_event_id, recorded_at_ms
                        ) VALUES (?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(routine_id, log_date) DO UPDATE SET
                            status = excluded.status,
                            note = excluded.note,
                            calendar_event_id = CASE
                                WHEN excluded.calendar_event_id != '' THEN excluded.calendar_event_id
                                ELSE pos_routine_logs.calendar_event_id
                            END,
                            recorded_at_ms = excluded.recorded_at_ms
                        """,
                        (
                            f"rlog-{uuid.uuid4().hex[:12]}",
                            routine_id,
                            target_date,
                            norm_status,
                            str(note or "").strip()[:300],
                            str(calendar_event_id or "").strip()[:120],
                            now,
                        ),
                    )
                conn.execute(
                    "UPDATE pos_routines SET revision = revision + 1, updated_at_ms = ? WHERE id = ?",
                    (now, routine_id),
                )
                conn.commit()
            finally:
                conn.close()

        updated = self.get_routine(routine_id, on_date=target_date)
        assert updated is not None
        if norm_status == "completed" and self._event_fabric is not None:
            try:
                self._event_fabric.publish(
                    event_type="routine.completed",
                    source=source_interface or "web",
                    entity_type="routine",
                    entity_id=routine_id,
                    revision=updated["revision"],
                    context={
                        "title": updated["title"],
                        "category": updated["category"],
                        "log_date": target_date,
                        "streak_days": updated["streak_days"],
                    },
                    idempotency_key=f"routine:{routine_id}:{target_date}:completed",
                )
            except Exception:
                pass
        return updated
