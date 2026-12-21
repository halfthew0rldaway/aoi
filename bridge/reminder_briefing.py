"""
Phase N4b — Intelligent Daily & Weekly Briefing Composer (`reminder_briefing.py`).

Pure domain module (never imports `friday_api` or `api.*`).
Unifies canonical reminders, PocketDock tasks, calendar/campus schedule, detected conflicts,
weather/commute advisories, and adaptive suggestions into ranked, concise, human-readable
Daily and Weekly briefings with strict item caps, configurable preferences, and dedup.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Callable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DEFAULT_BRIEFING_PREFS: dict[str, Any] = {
    "owner_key": "owner",
    "daily_enabled": True,
    "daily_time": "07:30",
    "weekly_enabled": True,
    "weekly_day": "sun",
    "weekly_time": "19:00",
    "timezone": "Asia/Jakarta",
    "channels": ["telegram", "web"],
    "categories": [
        "commitments",
        "appointments",
        "overdue",
        "conflicts",
        "weather_commute",
        "suggestions",
    ],
    "max_items_per_section": 4,
}

_PRIORITY_RANK = {"critical": 5, "urgent": 4, "high": 3, "normal": 2, "low": 1}
_VALID_DAYS = frozenset({"mon", "tue", "wed", "thu", "fri", "sat", "sun"})


def _json_loads(raw: Any, default: Any) -> Any:
    if raw is None or raw == "":
        return default
    try:
        return json.loads(raw)
    except Exception:
        return default


def _json_dumps(val: Any) -> str:
    return json.dumps(val, ensure_ascii=False, default=str)


def _safe_tz(tz_name: str | None) -> tuple[str, ZoneInfo]:
    candidate = (tz_name or "").strip() or "Asia/Jakarta"
    try:
        return candidate, ZoneInfo(candidate)
    except ZoneInfoNotFoundError:
        return "Asia/Jakarta", ZoneInfo("Asia/Jakarta")


def _validate_hhmm(raw: str, fallback: str) -> str:
    s = (raw or "").strip()
    parts = s.split(":")
    if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
        h, m = int(parts[0]), int(parts[1])
        if 0 <= h <= 23 and 0 <= m <= 59:
            return f"{h:02d}:{m:02d}"
    return fallback


class ReminderBriefingEngine:
    """Composes and delivers ranked, concise Daily and Weekly personal intelligence briefings."""

    def __init__(
        self,
        *,
        reminder_service: Any,
        connect_fn: Callable[[], sqlite3.Connection] | None = None,
        lock: threading.RLock | None = None,
        intelligence_engine: Any | None = None,
        commitment_inbox: Any | None = None,
        proactive_engine: Any | None = None,
        ops_engine: Any | None = None,
        store: Any | None = None,
        tasks_provider_fn: Callable[[], list[dict[str, Any]]] | None = None,
        auto_init: bool = True,
    ) -> None:
        self.reminder_service = reminder_service
        self._connect = connect_fn or reminder_service._connect
        self._lock = lock or reminder_service._lock
        self.intelligence_engine = intelligence_engine
        self.commitment_inbox = commitment_inbox
        self.proactive_engine = proactive_engine
        self.ops_engine = ops_engine
        self.store = store
        self.tasks_provider_fn = tasks_provider_fn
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
                    CREATE TABLE IF NOT EXISTS pos_briefing_preferences (
                        owner_key TEXT PRIMARY KEY,
                        daily_enabled INTEGER NOT NULL DEFAULT 1,
                        daily_time TEXT NOT NULL DEFAULT '07:30',
                        weekly_enabled INTEGER NOT NULL DEFAULT 1,
                        weekly_day TEXT NOT NULL DEFAULT 'sun',
                        weekly_time TEXT NOT NULL DEFAULT '19:00',
                        timezone TEXT NOT NULL DEFAULT 'Asia/Jakarta',
                        channels_json TEXT NOT NULL DEFAULT '["telegram","web"]',
                        categories_json TEXT NOT NULL DEFAULT '["commitments","appointments","overdue","conflicts","weather_commute","suggestions"]',
                        max_items_per_section INTEGER NOT NULL DEFAULT 4,
                        updated_at_ms INTEGER NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS pos_briefing_runs (
                        id TEXT PRIMARY KEY,
                        briefing_type TEXT NOT NULL,
                        window_key TEXT UNIQUE NOT NULL,
                        delivered_channels_json TEXT NOT NULL DEFAULT '[]',
                        status TEXT NOT NULL DEFAULT 'composed',
                        summary_text TEXT NOT NULL DEFAULT '',
                        payload_json TEXT NOT NULL DEFAULT '{}',
                        created_at_ms INTEGER NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_pos_briefing_runs_ts ON pos_briefing_runs(created_at_ms DESC);
                    """
                )
                conn.commit()
                self._schema_ready = True
            finally:
                conn.close()

    def get_preferences(self, owner_key: str = "owner") -> dict[str, Any]:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    """
                    SELECT owner_key, daily_enabled, daily_time, weekly_enabled, weekly_day,
                           weekly_time, timezone, channels_json, categories_json,
                           max_items_per_section, updated_at_ms
                    FROM pos_briefing_preferences WHERE owner_key = ?
                    """,
                    (owner_key,),
                ).fetchone()
            finally:
                conn.close()
        if not row:
            return {**DEFAULT_BRIEFING_PREFS, "owner_key": owner_key, "updated_at_ms": None}
        return {
            "owner_key": row[0],
            "daily_enabled": bool(row[1]),
            "daily_time": row[2],
            "weekly_enabled": bool(row[3]),
            "weekly_day": row[4],
            "weekly_time": row[5],
            "timezone": row[6],
            "channels": _json_loads(row[7], DEFAULT_BRIEFING_PREFS["channels"]),
            "categories": _json_loads(row[8], DEFAULT_BRIEFING_PREFS["categories"]),
            "max_items_per_section": int(row[9] or 4),
            "updated_at_ms": int(row[10]),
        }

    def update_preferences(
        self,
        patch: dict[str, Any],
        *,
        owner_key: str = "owner",
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        self.ensure_schema()
        cur = self.get_preferences(owner_key)
        ts = now_ms if now_ms is not None else int(time.time() * 1000)

        daily_en = bool(patch.get("daily_enabled", cur["daily_enabled"]))
        daily_t = _validate_hhmm(str(patch.get("daily_time", cur["daily_time"])), cur["daily_time"])
        weekly_en = bool(patch.get("weekly_enabled", cur["weekly_enabled"]))
        weekly_d = str(patch.get("weekly_day", cur["weekly_day"])).strip().lower()
        if weekly_d not in _VALID_DAYS:
            weekly_d = cur["weekly_day"]
        weekly_t = _validate_hhmm(str(patch.get("weekly_time", cur["weekly_time"])), cur["weekly_time"])
        tz_str, _ = _safe_tz(patch.get("timezone") or cur["timezone"])
        chans = cur["channels"]
        if isinstance(patch.get("channels"), list):
            chans = [str(c).strip().lower() for c in patch["channels"] if str(c).strip().lower() in ("telegram", "web", "desktop")] or ["web"]
        cats = cur["categories"]
        if isinstance(patch.get("categories"), list):
            cats = [str(c).strip().lower() for c in patch["categories"] if str(c).strip()] or DEFAULT_BRIEFING_PREFS["categories"]
        max_items = max(1, min(8, int(patch.get("max_items_per_section", cur["max_items_per_section"]))))

        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO pos_briefing_preferences
                    (owner_key, daily_enabled, daily_time, weekly_enabled, weekly_day, weekly_time,
                     timezone, channels_json, categories_json, max_items_per_section, updated_at_ms)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(owner_key) DO UPDATE SET
                        daily_enabled = excluded.daily_enabled,
                        daily_time = excluded.daily_time,
                        weekly_enabled = excluded.weekly_enabled,
                        weekly_day = excluded.weekly_day,
                        weekly_time = excluded.weekly_time,
                        timezone = excluded.timezone,
                        channels_json = excluded.channels_json,
                        categories_json = excluded.categories_json,
                        max_items_per_section = excluded.max_items_per_section,
                        updated_at_ms = excluded.updated_at_ms
                    """,
                    (
                        owner_key,
                        1 if daily_en else 0,
                        daily_t,
                        1 if weekly_en else 0,
                        weekly_d,
                        weekly_t,
                        tz_str,
                        _json_dumps(chans),
                        _json_dumps(cats),
                        max_items,
                        ts,
                    ),
                )
                conn.commit()
            finally:
                conn.close()
        return self.get_preferences(owner_key)

    def _collect_overdue_tasks(self, now_ms: int) -> list[dict[str, Any]]:
        tasks = self.tasks_provider_fn() if callable(self.tasks_provider_fn) else []
        overdue: list[dict[str, Any]] = []
        for t in tasks or []:
            st = str(t.get("statusName") or t.get("status") or "").upper()
            if st in ("DONE", "COMPLETED", "CANCELLED"):
                continue
            due = t.get("dueDate") or t.get("due_at_ms")
            if isinstance(due, (int, float)) and int(due) < now_ms:
                overdue.append({"id": t.get("id"), "title": t.get("title") or "Task", "due_ms": int(due), "priority": t.get("priority") or "normal"})
        overdue.sort(key=lambda x: x["due_ms"])
        return overdue

    def _collect_calendar_events(self, start_ms: int, end_ms: int, tz_obj: ZoneInfo) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        if self.proactive_engine is not None and hasattr(self.proactive_engine, "list_calendar_events"):
            try:
                for ev in self.proactive_engine.list_calendar_events() or []:
                    s_iso = ev.get("start_iso") or ev.get("start_time")
                    if not s_iso:
                        continue
                    try:
                        dt = datetime.fromisoformat(str(s_iso).replace("Z", "+00:00"))
                        if dt.tzinfo is None:
                            dt = dt.replace(tzinfo=tz_obj)
                        ms = int(dt.astimezone(timezone.utc).timestamp() * 1000)
                    except ValueError:
                        continue
                    if start_ms <= ms <= end_ms:
                        out.append(
                            {
                                "id": ev.get("id"),
                                "title": ev.get("title") or "Event",
                                "start_ms": ms,
                                "start_local": dt.astimezone(tz_obj).strftime("%a %H:%M"),
                            }
                        )
            except Exception:
                pass
        out.sort(key=lambda e: e["start_ms"])
        return out

    def compose_daily_briefing(
        self,
        *,
        now_ms: int | None = None,
        weather_snapshot: dict[str, Any] | None = None,
        campus_data: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Compose a ranked, concise Daily Briefing capped strictly by `max_items_per_section`."""
        self.ensure_schema()
        prefs = self.get_preferences()
        tz_str, tz_obj = _safe_tz(prefs["timezone"])
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        local_now = datetime.fromtimestamp(ts / 1000, tz=timezone.utc).astimezone(tz_obj)
        day_end = local_now.replace(hour=23, minute=59, second=59, microsecond=999000)
        day_end_ms = int(day_end.astimezone(timezone.utc).timestamp() * 1000)
        cap = int(prefs.get("max_items_per_section") or 4)
        enabled_cats = set(prefs.get("categories") or [])

        active = self.reminder_service.list_reminders(view="active", page=1, page_size=200).get("items") or []
        overdue_rems = [r for r in active if r.get("scheduled_at_ms") and int(r["scheduled_at_ms"]) < ts]
        today_rems = [r for r in active if r.get("scheduled_at_ms") and ts <= int(r["scheduled_at_ms"]) <= day_end_ms]
        critical_rems = [r for r in (overdue_rems + today_rems) if r.get("priority") in ("urgent", "critical") or r.get("category") == "wake_up"]

        today_rems.sort(key=lambda r: (-_PRIORITY_RANK.get(str(r.get("priority")), 2), int(r["scheduled_at_ms"])))
        overdue_rems.sort(key=lambda r: (-_PRIORITY_RANK.get(str(r.get("priority")), 2), int(r["scheduled_at_ms"])))

        overdue_tasks = self._collect_overdue_tasks(ts) if "overdue" in enabled_cats else []
        appointments = self._collect_calendar_events(ts, day_end_ms, tz_obj) if "appointments" in enabled_cats else []

        conflicts: list[dict[str, Any]] = []
        suggestions: list[dict[str, Any]] = []
        if self.intelligence_engine is not None:
            if "conflicts" in enabled_cats:
                conflicts = self.intelligence_engine.detect_schedule_conflicts(
                    horizon_days=2, now_ms=ts, timezone_name=tz_str, campus_data=campus_data
                )
            if "suggestions" in enabled_cats:
                suggestions = self.intelligence_engine.list_suggestions(status="pending", limit=cap)

        pending_commitments = (
            self.commitment_inbox.list_inbox(status="pending", limit=cap)
            if self.commitment_inbox is not None and "commitments" in enabled_cats
            else []
        )

        # Weather / commute advisory
        weather = weather_snapshot
        if weather is None and self.ops_engine is not None:
            cached = getattr(self.ops_engine, "_commute_mem_cache", None)
            if isinstance(cached, dict) and cached.get("ok"):
                weather = cached
        weather_advisory: str | None = None
        if "weather_commute" in enabled_cats:
            if isinstance(weather, dict) and weather.get("advisory"):
                weather_advisory = str(weather["advisory"])
            elif isinstance(weather, dict) and weather.get("overall_risk"):
                weather_advisory = f"Corridor rain risk: {weather['overall_risk']}."

        sections = {
            "critical_reminders": [
                {"id": r["id"], "title": r["title"], "priority": r["priority"], "scheduled_at_iso": r.get("scheduled_at_iso")}
                for r in critical_rems[:cap]
            ],
            "today_commitments": [
                {"id": r["id"], "title": r["title"], "priority": r["priority"], "category": r["category"], "scheduled_at_iso": r.get("scheduled_at_iso")}
                for r in today_rems[:cap]
            ] if "commitments" in enabled_cats else [],
            "appointments": appointments[:cap],
            "overdue_items": (
                [{"kind": "reminder", "id": r["id"], "title": r["title"], "priority": r["priority"]} for r in overdue_rems[:cap]]
                + [{"kind": "task", "id": t["id"], "title": t["title"], "priority": t["priority"]} for t in overdue_tasks[:cap]]
            )[:cap] if "overdue" in enabled_cats else [],
            "conflicts": conflicts[:cap],
            "pending_inbox_commitments": [
                {"id": c["id"], "title": c["title"], "classification": c["classification"]}
                for c in pending_commitments[:cap]
            ],
            "suggestions": [
                {"id": s["id"], "title": s["title"], "message": s["message"]}
                for s in suggestions[:cap]
            ],
            "weather_commute": weather_advisory,
        }

        lines: list[str] = [f"Daily Briefing — {local_now.strftime('%A, %d %b %Y')}"]
        if sections["critical_reminders"]:
            lines.append("Critical: " + "; ".join(x["title"] for x in sections["critical_reminders"]))
        if sections["today_commitments"]:
            lines.append("Today: " + "; ".join(f"{x['title']} ({str(x.get('scheduled_at_iso') or '')[11:16]})" for x in sections["today_commitments"]))
        if sections["appointments"]:
            lines.append("Schedule: " + "; ".join(f"{a['title']} ({a['start_local']})" for a in sections["appointments"]))
        if sections["overdue_items"]:
            lines.append(f"Overdue ({len(sections['overdue_items'])}): " + "; ".join(x["title"] for x in sections["overdue_items"]))
        if sections["conflicts"]:
            lines.append("Conflicts: " + "; ".join(c["summary"] for c in sections["conflicts"]))
        if weather_advisory:
            lines.append(f"Weather/Commute: {weather_advisory}")
        if sections["suggestions"]:
            lines.append("Suggested adjustment: " + sections["suggestions"][0]["message"])
        if len(lines) == 1:
            lines.append("All clear today — no overdue items or urgent conflicts.")

        return {
            "ok": True,
            "briefing_type": "daily",
            "window_key": f"daily:{local_now.strftime('%Y-%m-%d')}",
            "generated_at_ms": ts,
            "timezone": tz_str,
            "max_items_per_section": cap,
            "summary_text": "\n".join(lines),
            "sections": sections,
            "counts": {
                "critical": len(critical_rems),
                "today": len(today_rems),
                "overdue": len(overdue_rems) + len(overdue_tasks),
                "appointments": len(appointments),
                "conflicts": len(conflicts),
                "suggestions": len(suggestions),
            },
        }

    def compose_weekly_briefing(
        self,
        *,
        now_ms: int | None = None,
        campus_data: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Compose a ranked, concise 7-day Weekly Planning Briefing."""
        self.ensure_schema()
        prefs = self.get_preferences()
        tz_str, tz_obj = _safe_tz(prefs["timezone"])
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        local_now = datetime.fromtimestamp(ts / 1000, tz=timezone.utc).astimezone(tz_obj)
        week_end_ms = ts + 7 * 86_400_000
        cap = int(prefs.get("max_items_per_section") or 4)

        active = self.reminder_service.list_reminders(view="active", page=1, page_size=250).get("items") or []
        upcoming_deadlines = [
            r for r in active
            if r.get("scheduled_at_ms")
            and ts <= int(r["scheduled_at_ms"]) <= week_end_ms
            and (r.get("category") in ("deadlines", "academic", "finance", "work") or r.get("priority") in ("high", "urgent", "critical"))
        ]
        upcoming_deadlines.sort(key=lambda r: (-_PRIORITY_RANK.get(str(r.get("priority")), 2), int(r["scheduled_at_ms"])))
        recurring = [r for r in active if r.get("rrule") and not r.get("recurrence_paused")]
        overdue_tasks = self._collect_overdue_tasks(ts)
        events = self._collect_calendar_events(ts, week_end_ms, tz_obj)
        conflicts = (
            self.intelligence_engine.detect_schedule_conflicts(horizon_days=7, now_ms=ts, timezone_name=tz_str, campus_data=campus_data)
            if self.intelligence_engine is not None
            else []
        )
        suggestions = (
            self.intelligence_engine.list_suggestions(status="pending", limit=cap)
            if self.intelligence_engine is not None
            else []
        )

        sections = {
            "upcoming_deadlines": [
                {"id": r["id"], "title": r["title"], "priority": r["priority"], "scheduled_at_iso": r.get("scheduled_at_iso")}
                for r in upcoming_deadlines[:cap]
            ],
            "recurring_commitments": [
                {"id": r["id"], "title": r["title"], "rrule": r.get("rrule"), "scheduled_at_iso": r.get("scheduled_at_iso")}
                for r in recurring[:cap]
            ],
            "unfinished_tasks": overdue_tasks[:cap],
            "upcoming_events": events[:cap],
            "conflicts": conflicts[:cap],
            "planning_adjustments": [
                {"id": s["id"], "title": s["title"], "message": s["message"]}
                for s in suggestions[:cap]
            ],
        }

        iso_yr, iso_wk, _ = local_now.isocalendar()
        lines: list[str] = [f"Weekly Briefing — Week {iso_wk}, {iso_yr}"]
        if sections["upcoming_deadlines"]:
            lines.append("Deadlines (7d): " + "; ".join(x["title"] for x in sections["upcoming_deadlines"]))
        if sections["recurring_commitments"]:
            lines.append(f"Recurring active ({len(recurring)}): " + "; ".join(x["title"] for x in sections["recurring_commitments"]))
        if sections["unfinished_tasks"]:
            lines.append(f"Unfinished tasks ({len(overdue_tasks)}): " + "; ".join(x["title"] for x in sections["unfinished_tasks"]))
        if sections["conflicts"]:
            lines.append("Schedule conflicts: " + "; ".join(c["summary"] for c in sections["conflicts"]))
        if sections["planning_adjustments"]:
            lines.append("Suggested adjustment: " + sections["planning_adjustments"][0]["message"])
        if len(lines) == 1:
            lines.append("Your upcoming week looks balanced with no detected conflicts.")

        return {
            "ok": True,
            "briefing_type": "weekly",
            "window_key": f"weekly:{iso_yr}-W{iso_wk:02d}",
            "generated_at_ms": ts,
            "timezone": tz_str,
            "max_items_per_section": cap,
            "summary_text": "\n".join(lines),
            "sections": sections,
            "counts": {
                "deadlines": len(upcoming_deadlines),
                "recurring": len(recurring),
                "unfinished_tasks": len(overdue_tasks),
                "events": len(events),
                "conflicts": len(conflicts),
                "suggestions": len(suggestions),
            },
        }

    def deliver_briefing(
        self,
        briefing_type: str = "daily",
        *,
        send_fn: Callable[[str], dict[str, Any]] | None = None,
        dry_run: bool = False,
        force: bool = False,
        protocol_mode: str = "normal",
        respect_quiet_hours: bool = True,
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        """Deliver a Daily or Weekly briefing respecting quiet hours, protocol mode, and window dedup."""
        self.ensure_schema()
        btype = (briefing_type or "daily").strip().lower()
        if btype not in ("daily", "weekly"):
            raise ValueError(f"Unsupported briefing_type: {briefing_type}")
        ts = now_ms if now_ms is not None else int(time.time() * 1000)

        # Protocol mode guard (ghost / barndoor suppresses non-emergency outbound briefings)
        if not dry_run and protocol_mode.strip().lower() in ("ghost", "barndoor"):
            return {"ok": True, "delivered": False, "skipped_reason": f"protocol_mode_{protocol_mode}"}

        # Quiet hours guard
        if not dry_run and respect_quiet_hours and hasattr(self.reminder_service, "scheduler"):
            if self.reminder_service.scheduler.is_in_quiet_hours(ts):
                return {"ok": True, "delivered": False, "skipped_reason": "quiet_hours"}

        briefing = (
            self.compose_daily_briefing(now_ms=ts)
            if btype == "daily"
            else self.compose_weekly_briefing(now_ms=ts)
        )
        wkey = briefing["window_key"]

        if dry_run:
            return {"ok": True, "dry_run": True, "delivered": False, "briefing": briefing}

        with self._lock:
            conn = self._connect()
            try:
                existing = conn.execute(
                    "SELECT id, status FROM pos_briefing_runs WHERE window_key = ?",
                    (wkey,),
                ).fetchone()
            finally:
                conn.close()
        if existing and not force:
            return {"ok": True, "delivered": False, "deduplicated": True, "window_key": wkey, "briefing": briefing}

        delivered_channels: list[str] = []
        status = "composed"
        prefs = self.get_preferences()
        if "telegram" in (prefs.get("channels") or []) and callable(send_fn):
            res = send_fn(briefing["summary_text"])
            if isinstance(res, dict) and res.get("ok"):
                delivered_channels.append("telegram")
                status = "delivered"
            else:
                status = "failed"
        if "web" in (prefs.get("channels") or []):
            delivered_channels.append("web")
            if status == "composed":
                status = "delivered"

        run_id = f"brf-{uuid.uuid4().hex[:10]}"
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO pos_briefing_runs
                    (id, briefing_type, window_key, delivered_channels_json, status, summary_text, payload_json, created_at_ms)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(window_key) DO UPDATE SET
                        delivered_channels_json = excluded.delivered_channels_json,
                        status = excluded.status,
                        summary_text = excluded.summary_text,
                        payload_json = excluded.payload_json,
                        created_at_ms = excluded.created_at_ms
                    """,
                    (
                        run_id,
                        btype,
                        wkey,
                        _json_dumps(delivered_channels),
                        status,
                        briefing["summary_text"],
                        _json_dumps(briefing["sections"]),
                        ts,
                    ),
                )
                conn.commit()
            finally:
                conn.close()
        return {
            "ok": status != "failed",
            "delivered": status == "delivered",
            "deduplicated": False,
            "run_id": run_id,
            "window_key": wkey,
            "delivered_channels": delivered_channels,
            "briefing": briefing,
        }

    def list_runs(self, *, limit: int = 10) -> list[dict[str, Any]]:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT id, briefing_type, window_key, delivered_channels_json, status, summary_text, created_at_ms "
                    "FROM pos_briefing_runs ORDER BY created_at_ms DESC LIMIT ?",
                    (max(1, min(50, int(limit))),),
                ).fetchall()
            finally:
                conn.close()
        return [
            {
                "id": r[0],
                "briefing_type": r[1],
                "window_key": r[2],
                "delivered_channels": _json_loads(r[3], []),
                "status": r[4],
                "summary_text": r[5],
                "created_at_ms": int(r[6]),
            }
            for r in rows
        ]
