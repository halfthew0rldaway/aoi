"""
Phase N3 — Adaptive Reminder Intelligence & Inspectable Personalization (`reminder_intelligence.py`).

Pure domain module (never imports `friday_api` or `api.*`).
Reuses AOI's canonical `ops_state.db` with strictly additive tables:
- `pos_reminder_suggestions`
- `pos_reminder_personalization`

Core Safeguards:
- Strictly minimum-sample-gated: NEVER infers personal behavioral traits from < 3 snoozes,
  < 3 missed/expired occurrences, or < 5 completed samples.
- NEVER silently rewrites schedules: every suggestion stays `pending` until explicit user
  `accept`, `dismiss`, or `snooze`.
- Anti-fatigue controls: 7-day per-dedup-key cooldown, max 3 active pending suggestions at once,
  and a master `adaptive_suggestions_enabled` toggle.
- 100% inspectable, editable, and resettable learned preferences (`pos_reminder_personalization`).
"""

from __future__ import annotations

import json
import sqlite3
import statistics
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Callable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DEFAULT_PERSONALIZATION: dict[str, Any] = {
    "owner_key": "owner",
    "adaptive_suggestions_enabled": True,
    "learning_enabled": True,
    "preferred_snooze_minutes": None,
    "lead_time_by_category": {
        "academic": 30,
        "appointments": 30,
        "travel_commute": 60,
        "deadlines": 120,
    },
    "preferred_channels_by_priority": {
        "low": ["web", "desktop"],
        "normal": ["telegram", "desktop", "web"],
        "high": ["telegram", "desktop", "web"],
        "urgent": ["telegram", "desktop", "web"],
        "critical": ["telegram", "desktop", "web"],
    },
    "availability_blocks": [
        {"label": "Morning Study / Work", "days": ["MO", "TU", "WE", "TH", "FR"], "start": "08:00", "end": "17:00"},
        {"label": "Evening Focus", "days": ["MO", "TU", "WE", "TH", "FR"], "start": "19:30", "end": "22:00"},
    ],
    "observed_stats": {
        "sample_count_completed": 0,
        "sample_count_snoozed": 0,
        "median_snooze_minutes": None,
        "median_early_completion_minutes": None,
        "last_computed_at_ms": None,
    },
}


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


class ReminderIntelligenceEngine:
    """Adaptive pattern detector, schedule conflict analyzer, and inspectable personalization store."""

    MIN_SNOOZE_SAMPLES = 3
    MIN_MISSED_SAMPLES = 3
    MIN_RESCHEDULE_SAMPLES = 3
    MIN_COMPLETED_PREF_SAMPLES = 5
    SUGGESTION_COOLDOWN_MS = 7 * 86_400_000
    MAX_ACTIVE_SUGGESTIONS = 3

    def __init__(
        self,
        *,
        reminder_service: Any,
        connect_fn: Callable[[], sqlite3.Connection] | None = None,
        lock: threading.RLock | None = None,
        proactive_engine: Any | None = None,
        store: Any | None = None,
        auto_init: bool = True,
    ) -> None:
        self.reminder_service = reminder_service
        self._connect = connect_fn or reminder_service._connect
        self._lock = lock or reminder_service._lock
        self.proactive_engine = proactive_engine
        self.store = store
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
                    CREATE TABLE IF NOT EXISTS pos_reminder_suggestions (
                        id TEXT PRIMARY KEY,
                        suggestion_type TEXT NOT NULL,
                        reminder_id TEXT,
                        title TEXT NOT NULL,
                        message TEXT NOT NULL,
                        rationale_json TEXT NOT NULL DEFAULT '{}',
                        proposed_action_json TEXT NOT NULL DEFAULT '{}',
                        evidence_count INTEGER NOT NULL DEFAULT 0,
                        confidence REAL NOT NULL DEFAULT 0.0,
                        status TEXT NOT NULL DEFAULT 'pending',
                        cooldown_until_ms INTEGER,
                        dedup_key TEXT UNIQUE,
                        created_at_ms INTEGER NOT NULL,
                        updated_at_ms INTEGER NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_pos_rem_sugg_status ON pos_reminder_suggestions(status, updated_at_ms DESC);

                    CREATE TABLE IF NOT EXISTS pos_reminder_personalization (
                        owner_key TEXT PRIMARY KEY,
                        adaptive_suggestions_enabled INTEGER NOT NULL DEFAULT 1,
                        learning_enabled INTEGER NOT NULL DEFAULT 1,
                        preferred_snooze_minutes INTEGER,
                        lead_time_by_category_json TEXT NOT NULL DEFAULT '{}',
                        preferred_channels_by_priority_json TEXT NOT NULL DEFAULT '{}',
                        availability_blocks_json TEXT NOT NULL DEFAULT '[]',
                        observed_stats_json TEXT NOT NULL DEFAULT '{}',
                        updated_at_ms INTEGER NOT NULL
                    );
                    """
                )
                conn.commit()
                self._schema_ready = True
            finally:
                conn.close()

    # ── Inspectable, Editable, Resettable Personalization ────────────────────

    def get_personalization(self, owner_key: str = "owner") -> dict[str, Any]:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    """
                    SELECT owner_key, adaptive_suggestions_enabled, learning_enabled,
                           preferred_snooze_minutes, lead_time_by_category_json,
                           preferred_channels_by_priority_json, availability_blocks_json,
                           observed_stats_json, updated_at_ms
                    FROM pos_reminder_personalization WHERE owner_key = ?
                    """,
                    (owner_key,),
                ).fetchone()
            finally:
                conn.close()
        if not row:
            return {**DEFAULT_PERSONALIZATION, "owner_key": owner_key, "updated_at_ms": None}
        return {
            "owner_key": row[0],
            "adaptive_suggestions_enabled": bool(row[1]),
            "learning_enabled": bool(row[2]),
            "preferred_snooze_minutes": int(row[3]) if row[3] is not None else None,
            "lead_time_by_category": _json_loads(row[4], DEFAULT_PERSONALIZATION["lead_time_by_category"]),
            "preferred_channels_by_priority": _json_loads(row[5], DEFAULT_PERSONALIZATION["preferred_channels_by_priority"]),
            "availability_blocks": _json_loads(row[6], DEFAULT_PERSONALIZATION["availability_blocks"]),
            "observed_stats": _json_loads(row[7], DEFAULT_PERSONALIZATION["observed_stats"]),
            "updated_at_ms": int(row[8]),
        }

    def update_personalization(
        self,
        patch: dict[str, Any],
        *,
        owner_key: str = "owner",
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        self.ensure_schema()
        cur = self.get_personalization(owner_key)
        ts = now_ms if now_ms is not None else int(time.time() * 1000)

        adaptive_enabled = bool(patch.get("adaptive_suggestions_enabled", cur["adaptive_suggestions_enabled"]))
        learning_enabled = bool(patch.get("learning_enabled", cur["learning_enabled"]))
        pref_snooze = cur["preferred_snooze_minutes"]
        if "preferred_snooze_minutes" in patch:
            v = patch["preferred_snooze_minutes"]
            pref_snooze = max(1, min(240, int(v))) if v is not None else None
        lead_map = dict(cur["lead_time_by_category"])
        if isinstance(patch.get("lead_time_by_category"), dict):
            for k, v in patch["lead_time_by_category"].items():
                try:
                    lead_map[str(k).strip().lower()[:40]] = max(0, min(1440, int(v)))
                except (TypeError, ValueError):
                    continue
        chan_map = dict(cur["preferred_channels_by_priority"])
        if isinstance(patch.get("preferred_channels_by_priority"), dict):
            for prio, chans in patch["preferred_channels_by_priority"].items():
                if isinstance(chans, list):
                    chan_map[str(prio).strip().lower()[:20]] = [str(c).strip().lower() for c in chans[:4]]
        avail = cur["availability_blocks"]
        if isinstance(patch.get("availability_blocks"), list):
            avail = [b for b in patch["availability_blocks"][:14] if isinstance(b, dict)]
        obs = cur["observed_stats"]
        if isinstance(patch.get("observed_stats"), dict):
            obs = patch["observed_stats"]

        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO pos_reminder_personalization
                    (owner_key, adaptive_suggestions_enabled, learning_enabled, preferred_snooze_minutes,
                     lead_time_by_category_json, preferred_channels_by_priority_json,
                     availability_blocks_json, observed_stats_json, updated_at_ms)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(owner_key) DO UPDATE SET
                        adaptive_suggestions_enabled = excluded.adaptive_suggestions_enabled,
                        learning_enabled = excluded.learning_enabled,
                        preferred_snooze_minutes = excluded.preferred_snooze_minutes,
                        lead_time_by_category_json = excluded.lead_time_by_category_json,
                        preferred_channels_by_priority_json = excluded.preferred_channels_by_priority_json,
                        availability_blocks_json = excluded.availability_blocks_json,
                        observed_stats_json = excluded.observed_stats_json,
                        updated_at_ms = excluded.updated_at_ms
                    """,
                    (
                        owner_key,
                        1 if adaptive_enabled else 0,
                        1 if learning_enabled else 0,
                        pref_snooze,
                        _json_dumps(lead_map),
                        _json_dumps(chan_map),
                        _json_dumps(avail),
                        _json_dumps(obs),
                        ts,
                    ),
                )
                # Disabling adaptive suggestions immediately dismisses pending active nudges
                if not adaptive_enabled:
                    conn.execute(
                        "UPDATE pos_reminder_suggestions SET status = 'dismissed', updated_at_ms = ? WHERE status = 'pending'",
                        (ts,),
                    )
                conn.commit()
            finally:
                conn.close()
        return self.get_personalization(owner_key)

    def reset_personalization(self, owner_key: str = "owner", *, now_ms: int | None = None) -> dict[str, Any]:
        self.ensure_schema()
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("DELETE FROM pos_reminder_personalization WHERE owner_key = ?", (owner_key,))
                conn.execute(
                    "UPDATE pos_reminder_suggestions SET status = 'dismissed', updated_at_ms = ? WHERE status = 'pending'",
                    (ts,),
                )
                conn.commit()
            finally:
                conn.close()
        return self.get_personalization(owner_key)

    def refresh_observed_preferences(self, *, owner_key: str = "owner", now_ms: int | None = None) -> dict[str, Any]:
        """
        Compute transparent, minimum-sample-gated observed preference statistics.
        NEVER infers or overwrites preferred_snooze_minutes unless >= 5 evidence samples exist.
        """
        self.ensure_schema()
        pers = self.get_personalization(owner_key)
        if not pers.get("learning_enabled", True):
            return pers
        ts = now_ms if now_ms is not None else int(time.time() * 1000)

        snooze_deltas_min: list[int] = []
        early_comp_min: list[int] = []
        with self._lock:
            conn = self._connect()
            try:
                ev_rows = conn.execute(
                    "SELECT event_type, payload_json FROM pos_reminder_events WHERE event_type IN ('snoozed', 'completed') ORDER BY seq DESC LIMIT 300"
                ).fetchall()
                comp_rows = conn.execute(
                    "SELECT scheduled_at_ms, completed_at_ms FROM pos_reminders WHERE completed_at_ms IS NOT NULL AND scheduled_at_ms IS NOT NULL ORDER BY completed_at_ms DESC LIMIT 200"
                ).fetchall()
            finally:
                conn.close()

        for ev_type, raw_p in ev_rows:
            if ev_type == "snoozed":
                p = _json_loads(raw_p, {})
                mins = p.get("minutes")
                if isinstance(mins, (int, float)) and 1 <= int(mins) <= 240:
                    snooze_deltas_min.append(int(mins))

        for sched_ms, comp_ms in comp_rows:
            diff_min = int((int(sched_ms) - int(comp_ms)) / 60_000)
            if 5 <= diff_min <= 720:
                early_comp_min.append(diff_min)

        observed = {
            "sample_count_completed": len(comp_rows),
            "sample_count_snoozed": len(snooze_deltas_min),
            "median_snooze_minutes": int(statistics.median(snooze_deltas_min)) if len(snooze_deltas_min) >= self.MIN_COMPLETED_PREF_SAMPLES else None,
            "median_early_completion_minutes": int(statistics.median(early_comp_min)) if len(early_comp_min) >= self.MIN_COMPLETED_PREF_SAMPLES else None,
            "min_samples_required": self.MIN_COMPLETED_PREF_SAMPLES,
            "last_computed_at_ms": ts,
        }
        return self.update_personalization({"observed_stats": observed}, owner_key=owner_key, now_ms=ts)

    # ── Schedule Conflict & Overload Detection ───────────────────────────────

    def detect_schedule_conflicts(
        self,
        *,
        horizon_days: int = 7,
        now_ms: int | None = None,
        timezone_name: str = "Asia/Jakarta",
        campus_data: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """Detect direct timing overlaps and deadline-vs-class/event day clustering."""
        self.ensure_schema()
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        end_ms = ts + max(1, int(horizon_days)) * 86_400_000
        _, tz_obj = _safe_tz(timezone_name)

        active = self.reminder_service.list_reminders(view="active", page=1, page_size=200).get("items") or []
        upcoming_rems = [
            r for r in active
            if r.get("scheduled_at_ms") is not None and ts - 3_600_000 <= int(r["scheduled_at_ms"]) <= end_ms
        ]

        # Collect calendar events + KULON classes
        schedule_blocks: list[dict[str, Any]] = []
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
                        s_ms = int(dt.astimezone(timezone.utc).timestamp() * 1000)
                    except ValueError:
                        continue
                    if ts - 3_600_000 <= s_ms <= end_ms:
                        schedule_blocks.append(
                            {
                                "source": "calendar",
                                "id": str(ev.get("id") or ""),
                                "title": str(ev.get("title") or "Event"),
                                "start_ms": s_ms,
                                "day_iso": dt.astimezone(tz_obj).date().isoformat(),
                            }
                        )
            except Exception:
                pass

        # Optional KULON classes
        raw_campus = campus_data
        if raw_campus is None and self.store is not None and hasattr(self.store, "read_campus_cache"):
            try:
                raw_campus = self.store.read_campus_cache()
            except Exception:
                raw_campus = None
        if isinstance(raw_campus, dict) and raw_campus.get("courses"):
            try:
                from campus_engine import build_campus_briefing
                from reminder_context import _parse_hhmm_on_date

                start_day = datetime.fromtimestamp(ts / 1000, tz=timezone.utc).astimezone(tz_obj).date()
                for d_off in range(min(7, max(1, int(horizon_days)))):
                    day = start_day + timedelta(days=d_off)
                    ref_dt = datetime(day.year, day.month, day.day, 7, 0, tzinfo=tz_obj)
                    br = build_campus_briefing(raw_campus, query=day.isoformat(), now=ref_dt)
                    for cls in br.get("classes") or []:
                        c_ms = _parse_hhmm_on_date(str(cls.get("time") or ""), day, tz_obj)
                        if c_ms is not None:
                            schedule_blocks.append(
                                {
                                    "source": "campus_kulon",
                                    "id": str(cls.get("code") or cls.get("subject") or ""),
                                    "title": str(cls.get("subject") or "Kelas KULON"),
                                    "start_ms": c_ms,
                                    "day_iso": day.isoformat(),
                                }
                            )
            except Exception:
                pass

        conflicts: list[dict[str, Any]] = []
        blocks_by_day: dict[str, list[dict[str, Any]]] = {}
        for blk in schedule_blocks:
            blocks_by_day.setdefault(blk["day_iso"], []).append(blk)

        # 1. Direct overlap between two active reminders (within 20 minutes)
        sorted_rems = sorted(upcoming_rems, key=lambda r: int(r["scheduled_at_ms"]))
        for i in range(len(sorted_rems) - 1):
            a = sorted_rems[i]
            b = sorted_rems[i + 1]
            gap_min = abs(int(b["scheduled_at_ms"]) - int(a["scheduled_at_ms"])) / 60_000.0
            if gap_min <= 20 and a.get("priority") in ("high", "urgent", "critical") and b.get("priority") in ("high", "urgent", "critical"):
                conflicts.append(
                    {
                        "kind": "reminder_overlap",
                        "severity": "medium",
                        "reminder_id": a["id"],
                        "other_reminder_id": b["id"],
                        "day_iso": datetime.fromtimestamp(int(a["scheduled_at_ms"]) / 1000, tz=timezone.utc).astimezone(tz_obj).date().isoformat(),
                        "summary": f"'{a['title']}' dan '{b['title']}' berdekatan ({int(gap_min)} menit).",
                    }
                )

        # 2. Deadline / high-priority reminder colliding with >= 2 classes/events on same day
        for rem in upcoming_rems:
            day_iso = datetime.fromtimestamp(int(rem["scheduled_at_ms"]) / 1000, tz=timezone.utc).astimezone(tz_obj).date().isoformat()
            day_blocks = blocks_by_day.get(day_iso) or []
            if len(day_blocks) >= 2 and (rem.get("category") in ("deadlines", "academic", "work") or rem.get("priority") in ("high", "urgent", "critical")):
                conflicts.append(
                    {
                        "kind": "deadline_cluster_with_schedule",
                        "severity": "high",
                        "reminder_id": rem["id"],
                        "reminder_title": rem["title"],
                        "day_iso": day_iso,
                        "colliding_events": [b["title"] for b in day_blocks[:4]],
                        "colliding_count": len(day_blocks),
                        "summary": f"'{rem['title']}' berdekatan dengan {len(day_blocks)} jadwal ({', '.join(b['title'] for b in day_blocks[:2])}).",
                    }
                )
        return conflicts

    # ── Adaptive Pattern Analysis & Suggestion Inbox ─────────────────────────

    def _row_to_suggestion(self, row: Any) -> dict[str, Any]:
        return {
            "id": row[0],
            "suggestion_type": row[1],
            "reminder_id": row[2],
            "title": row[3],
            "message": row[4],
            "rationale": _json_loads(row[5], {}),
            "proposed_action": _json_loads(row[6], {}),
            "evidence_count": int(row[7]),
            "confidence": float(row[8]),
            "status": row[9],
            "cooldown_until_ms": int(row[10]) if row[10] is not None else None,
            "dedup_key": row[11],
            "created_at_ms": int(row[12]),
            "updated_at_ms": int(row[13]),
        }

    def list_suggestions(self, *, status: str = "pending", limit: int = 20) -> list[dict[str, Any]]:
        self.ensure_schema()
        pers = self.get_personalization()
        if status == "pending" and not pers.get("adaptive_suggestions_enabled", True):
            return []
        clauses: list[str] = []
        params: list[Any] = []
        if status and status != "all":
            clauses.append("status = ?")
            params.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(100, int(limit))))
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    f"""
                    SELECT id, suggestion_type, reminder_id, title, message, rationale_json,
                           proposed_action_json, evidence_count, confidence, status,
                           cooldown_until_ms, dedup_key, created_at_ms, updated_at_ms
                    FROM pos_reminder_suggestions {where}
                    ORDER BY confidence DESC, updated_at_ms DESC LIMIT ?
                    """,
                    params,
                ).fetchall()
            finally:
                conn.close()
        return [self._row_to_suggestion(r) for r in rows]

    def analyze_and_generate_suggestions(
        self,
        *,
        now_ms: int | None = None,
        timezone_name: str = "Asia/Jakarta",
        campus_data: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """
        Inspect canonical reminder history and schedule conflicts to produce transparent,
        evidence-thresholded suggestions. NEVER mutates any reminder automatically.
        """
        self.ensure_schema()
        pers = self.get_personalization()
        if not pers.get("adaptive_suggestions_enabled", True):
            return {"ok": True, "enabled": False, "generated": 0, "suggestions": []}

        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        self.refresh_observed_preferences(now_ms=ts)
        active_items = self.reminder_service.list_reminders(view="active", page=1, page_size=200).get("items") or []
        candidates: list[dict[str, Any]] = []

        # 1. Frequently snoozed reminder (>= 3 snoozes)
        for rem in active_items:
            snoozes = int(rem.get("snooze_count") or 0)
            if snoozes >= self.MIN_SNOOZE_SAMPLES and rem.get("scheduled_at_ms"):
                shift_min = int(pers.get("preferred_snooze_minutes") or 30)
                new_sched = int(rem["scheduled_at_ms"]) + shift_min * 60_000
                candidates.append(
                    {
                        "suggestion_type": "reschedule_snoozed",
                        "reminder_id": rem["id"],
                        "title": f"Geser jadwal: {rem['title']}",
                        "message": f"Lu udah {snoozes} kali snooze '{rem['title']}'. Mau gw geser +{shift_min} menit ke waktu yang lebih realistis?",
                        "rationale": {"snooze_count": snoozes, "shift_minutes": shift_min, "threshold": self.MIN_SNOOZE_SAMPLES},
                        "proposed_action": {
                            "action": "reschedule",
                            "reminder_id": rem["id"],
                            "scheduled_at_ms": new_sched,
                            "shift_minutes": shift_min,
                        },
                        "evidence_count": snoozes,
                        "confidence": min(0.95, 0.72 + 0.05 * snoozes),
                        "dedup_key": f"snoozed:{rem['id']}",
                    }
                )

        # 2. Repeatedly rescheduled reminder (>= 3 reschedule events)
        with self._lock:
            conn = self._connect()
            try:
                resched_rows = conn.execute(
                    """
                    SELECT reminder_id, COUNT(*) FROM pos_reminder_events
                    WHERE event_type = 'rescheduled' AND reminder_id IS NOT NULL
                    GROUP BY reminder_id HAVING COUNT(*) >= ?
                    """,
                    (self.MIN_RESCHEDULE_SAMPLES,),
                ).fetchall()
                missed_rows = conn.execute(
                    """
                    SELECT category, COUNT(*) FROM pos_reminders
                    WHERE lifecycle_state IN ('expired', 'delivery_failed')
                    GROUP BY category HAVING COUNT(*) >= ?
                    """,
                    (self.MIN_MISSED_SAMPLES,),
                ).fetchall()
            finally:
                conn.close()

        active_by_id = {r["id"]: r for r in active_items}
        for rid, cnt in resched_rows:
            if rid in active_by_id:
                rem = active_by_id[rid]
                candidates.append(
                    {
                        "suggestion_type": "repeated_reschedule",
                        "reminder_id": rid,
                        "title": f"Evaluasi ulang waktu: {rem['title']}",
                        "message": f"Reminder '{rem['title']}' sudah digeser {cnt} kali. Mau gw pindahkan ke jam fokus kamu?",
                        "rationale": {"reschedule_count": int(cnt), "threshold": self.MIN_RESCHEDULE_SAMPLES},
                        "proposed_action": {
                            "action": "reschedule",
                            "reminder_id": rid,
                            "scheduled_at_ms": int(rem["scheduled_at_ms"] or ts) + 60 * 60_000,
                        },
                        "evidence_count": int(cnt),
                        "confidence": 0.80,
                        "dedup_key": f"resched:{rid}",
                    }
                )

        for cat, cnt in missed_rows:
            candidates.append(
                {
                    "suggestion_type": "repeated_missed_category",
                    "reminder_id": None,
                    "title": f"Reminder kategori '{cat}' sering terlewat",
                    "message": f"Ada {cnt} reminder kategori '{cat}' yang terlewat/expired. Mau tambah lead time +15 menit untuk kategori ini?",
                    "rationale": {"category": cat, "missed_count": int(cnt), "threshold": self.MIN_MISSED_SAMPLES},
                    "proposed_action": {
                        "action": "update_lead_time",
                        "category": cat,
                        "lead_time_minutes": int((pers.get("lead_time_by_category") or {}).get(cat, 15)) + 15,
                    },
                    "evidence_count": int(cnt),
                    "confidence": 0.78,
                    "dedup_key": f"missed_cat:{cat}",
                }
            )

        # 3. Deadline colliding with >= 2 classes/events -> suggest milestone split
        conflicts = self.detect_schedule_conflicts(now_ms=ts, timezone_name=timezone_name, campus_data=campus_data)
        for conf in conflicts:
            if conf["kind"] == "deadline_cluster_with_schedule":
                rid = conf["reminder_id"]
                rem = active_by_id.get(rid)
                if rem and rem.get("scheduled_at_ms"):
                    candidates.append(
                        {
                            "suggestion_type": "milestone_split",
                            "reminder_id": rid,
                            "title": f"Pecah milestone: {rem['title']}",
                            "message": f"Deadline '{rem['title']}' berdekatan dengan {conf['colliding_count']} jadwal ({', '.join(conf['colliding_events'][:2])}). Mau gw pecah jadi beberapa milestone sebelumnya?",
                            "rationale": conf,
                            "proposed_action": {
                                "action": "create_milestones",
                                "reminder_id": rid,
                                "milestones": [
                                    {"title": f"[Milestone 1] Draft: {rem['title']}", "offset_hours_before": 48},
                                    {"title": f"[Milestone 2] Final check: {rem['title']}", "offset_hours_before": 12},
                                ],
                            },
                            "evidence_count": int(conf["colliding_count"]),
                            "confidence": 0.86,
                            "dedup_key": f"milestone:{rid}:{conf['day_iso']}",
                        }
                    )

        # Persist up to MAX_ACTIVE_SUGGESTIONS respecting cooldowns
        generated = 0
        with self._lock:
            conn = self._connect()
            try:
                cur_pending = conn.execute(
                    "SELECT COUNT(*) FROM pos_reminder_suggestions WHERE status = 'pending'"
                ).fetchone()
                pending_slots = max(0, self.MAX_ACTIVE_SUGGESTIONS - int(cur_pending[0] if cur_pending else 0))
                candidates.sort(key=lambda c: float(c["confidence"]), reverse=True)
                for cand in candidates:
                    if pending_slots <= 0:
                        break
                    existing = conn.execute(
                        "SELECT id, status, cooldown_until_ms FROM pos_reminder_suggestions WHERE dedup_key = ?",
                        (cand["dedup_key"],),
                    ).fetchone()
                    if existing:
                        st, cd = existing[1], existing[2]
                        if st == "pending":
                            continue
                        if cd is not None and ts < int(cd):
                            continue
                        conn.execute(
                            """
                            UPDATE pos_reminder_suggestions
                            SET title = ?, message = ?, rationale_json = ?, proposed_action_json = ?,
                                evidence_count = ?, confidence = ?, status = 'pending', updated_at_ms = ?
                            WHERE id = ?
                            """,
                            (
                                cand["title"],
                                cand["message"],
                                _json_dumps(cand["rationale"]),
                                _json_dumps(cand["proposed_action"]),
                                int(cand["evidence_count"]),
                                float(cand["confidence"]),
                                ts,
                                existing[0],
                            ),
                        )
                    else:
                        sid = f"sugg-{uuid.uuid4().hex[:10]}"
                        conn.execute(
                            """
                            INSERT INTO pos_reminder_suggestions
                            (id, suggestion_type, reminder_id, title, message, rationale_json,
                             proposed_action_json, evidence_count, confidence, status,
                             cooldown_until_ms, dedup_key, created_at_ms, updated_at_ms)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', NULL, ?, ?, ?)
                            """,
                            (
                                sid,
                                cand["suggestion_type"],
                                cand["reminder_id"],
                                cand["title"],
                                cand["message"],
                                _json_dumps(cand["rationale"]),
                                _json_dumps(cand["proposed_action"]),
                                int(cand["evidence_count"]),
                                float(cand["confidence"]),
                                cand["dedup_key"],
                                ts,
                                ts,
                            ),
                        )
                    generated += 1
                    pending_slots -= 1
                conn.commit()
            finally:
                conn.close()

        return {
            "ok": True,
            "enabled": True,
            "generated": generated,
            "conflicts": conflicts,
            "suggestions": self.list_suggestions(status="pending"),
        }

    def respond_to_suggestion(
        self,
        suggestion_id: str,
        *,
        action: str,
        source_interface: str = "web",
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        """Explicit user decision on an adaptive suggestion (`accept` | `dismiss` | `snooze`)."""
        self.ensure_schema()
        act = (action or "").strip().lower()
        if act not in ("accept", "dismiss", "snooze"):
            raise ValueError(f"Unsupported suggestion action: {action}")
        ts = now_ms if now_ms is not None else int(time.time() * 1000)

        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    """
                    SELECT id, suggestion_type, reminder_id, title, message, rationale_json,
                           proposed_action_json, evidence_count, confidence, status,
                           cooldown_until_ms, dedup_key, created_at_ms, updated_at_ms
                    FROM pos_reminder_suggestions WHERE id = ?
                    """,
                    (suggestion_id,),
                ).fetchone()
            finally:
                conn.close()
        if not row:
            raise KeyError(f"Suggestion '{suggestion_id}' not found.")
        sugg = self._row_to_suggestion(row)

        applied_result: dict[str, Any] = {}
        if act == "accept":
            prop = sugg.get("proposed_action") or {}
            p_act = prop.get("action")
            if p_act == "reschedule" and prop.get("reminder_id") and prop.get("scheduled_at_ms"):
                applied_result = self.reminder_service.update_reminder(
                    str(prop["reminder_id"]),
                    {"scheduled_at_ms": int(prop["scheduled_at_ms"])},
                    source_interface=source_interface,
                    now_ms=ts,
                )
            elif p_act == "update_lead_time" and prop.get("category"):
                pers = self.get_personalization()
                leads = dict(pers.get("lead_time_by_category") or {})
                leads[str(prop["category"])] = int(prop.get("lead_time_minutes") or 30)
                applied_result = {"personalization": self.update_personalization({"lead_time_by_category": leads}, now_ms=ts)}
            elif p_act == "create_milestones" and prop.get("reminder_id"):
                parent = self.reminder_service.get_reminder(str(prop["reminder_id"]))
                created_ids: list[str] = []
                if parent and parent.get("scheduled_at_ms"):
                    due_ms = int(parent["scheduled_at_ms"])
                    for idx, ms_spec in enumerate(prop.get("milestones") or []):
                        off_h = int(ms_spec.get("offset_hours_before") or 24)
                        m_sched = max(ts + 300_000, due_ms - off_h * 3_600_000)
                        c_res = self.reminder_service.create_reminder(
                            title=str(ms_spec.get("title") or f"Milestone {idx + 1}: {parent['title']}"),
                            scheduled_at_ms=m_sched,
                            category=parent.get("category") or "deadlines",
                            priority="normal",
                            parent_reminder_id=parent["id"],
                            project_id=parent.get("project_id"),
                            source_interface=source_interface,
                            idempotency_key=f"sugg-ms:{suggestion_id}:{idx}",
                            now_ms=ts,
                        )
                        mid = c_res["reminder"]["id"]
                        created_ids.append(mid)
                        # Parent deadline waits on milestone preparation (never auto-completes child!)
                        try:
                            self.reminder_service.add_dependency(
                                parent["id"],
                                depends_on_type="reminder",
                                depends_on_id=mid,
                                relation_type="milestone_for",
                                note="Created from adaptive milestone split suggestion",
                                now_ms=ts,
                            )
                        except ValueError:
                            pass
                applied_result = {"created_milestone_ids": created_ids}

        new_status = "accepted" if act == "accept" else ("snoozed" if act == "snooze" else "dismissed")
        cooldown_until = ts + (86_400_000 if act == "snooze" else self.SUGGESTION_COOLDOWN_MS)
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "UPDATE pos_reminder_suggestions SET status = ?, cooldown_until_ms = ?, updated_at_ms = ? WHERE id = ?",
                    (new_status, cooldown_until, ts, suggestion_id),
                )
                conn.commit()
            finally:
                conn.close()
        return {"ok": True, "suggestion_id": suggestion_id, "status": new_status, "applied": applied_result}
