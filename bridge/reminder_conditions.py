"""
Phase N2 — Unified Event-Driven Conditional Reminder Engine (`reminder_conditions.py`).

Pure domain module (never imports `friday_api` or `api.*`).
Extends AOI's canonical `pos_conditional_rules` table in `ops_state.db` with strictly
additive columns and adds `pos_condition_evaluations` for durable evaluation history.

Supported trigger types:
- `weather_rain_before_departure`: evaluates cached/budgeted weather risk before departure
- `calendar_event_changed`: detects start-time/title/status changes on a calendar event
- `task_incomplete_near_deadline` / `deadline_incomplete`: checks linked PocketDock task
- `price_threshold_crossed`: reads IntelEngine market/watchlist records (zero extra scraping)
- `gmail_response_received`: reads opt-in Google Workspace monitor metadata when connected
- `custom_condition`: structured predicate against world_state / supplied metrics

Guarantees:
- Bounded per-rule evaluation intervals (`min 300s`), cooldowns, expiration windows, and `max_fires`.
- Per-cycle live external fetch budget (`max_external_calls_per_cycle`) — never polls unboundedly.
- Source freshness verification with single degraded-source fallback notice (zero spam).
- Materializes notifications strictly through canonical `ReminderService` with deterministic
  idempotency keys so retries never create duplicate reminders.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Callable

VALID_CONDITION_TYPES = frozenset(
    {
        "weather_rain_before_departure",
        "calendar_event_changed",
        "task_incomplete_near_deadline",
        "deadline_incomplete",
        "price_threshold_crossed",
        "gmail_response_received",
        "custom_condition",
    }
)

VALID_CONDITION_STATUSES = frozenset({"active", "paused", "satisfied", "expired", "exhausted", "cancelled"})


def _json_loads(raw: Any, default: Any) -> Any:
    if raw is None or raw == "":
        return default
    try:
        return json.loads(raw)
    except Exception:
        return default


def _json_dumps(val: Any) -> str:
    return json.dumps(val, ensure_ascii=False, default=str)


def _compare_numeric(observed: float, operator: str, threshold: float) -> bool:
    op = (operator or "gte").strip().lower()
    if op in ("gt", ">"):
        return observed > threshold
    if op in ("gte", ">="):
        return observed >= threshold
    if op in ("lt", "<"):
        return observed < threshold
    if op in ("lte", "<="):
        return observed <= threshold
    if op in ("eq", "=="):
        return abs(observed - threshold) < 1e-9
    return False


class ReminderConditionEngine:
    """Evaluates durable event-driven reminder conditions with budgets, freshness, and history."""

    def __init__(
        self,
        *,
        reminder_service: Any,
        connect_fn: Callable[[], sqlite3.Connection] | None = None,
        lock: threading.RLock | None = None,
        proactive_engine: Any | None = None,
        ops_engine: Any | None = None,
        intel_engine: Any | None = None,
        google_workspace: Any | None = None,
        personal_os: Any | None = None,
        task_lookup_fn: Callable[[str], dict[str, Any] | None] | None = None,
        weather_provider_fn: Callable[[str], dict[str, Any] | None] | None = None,
        max_external_calls_per_cycle: int = 4,
        auto_init: bool = True,
    ) -> None:
        self.reminder_service = reminder_service
        self._connect = connect_fn or reminder_service._connect
        self._lock = lock or reminder_service._lock
        self.proactive_engine = proactive_engine
        self.ops_engine = ops_engine
        self.intel_engine = intel_engine
        self.google_workspace = google_workspace
        self.personal_os = personal_os
        self.task_lookup_fn = task_lookup_fn
        self.weather_provider_fn = weather_provider_fn
        self.max_external_calls_per_cycle = max(1, int(max_external_calls_per_cycle))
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
                    CREATE TABLE IF NOT EXISTS pos_conditional_rules (
                        id TEXT PRIMARY KEY,
                        task_id TEXT NOT NULL DEFAULT '',
                        trigger_type TEXT NOT NULL DEFAULT 'deadline_incomplete',
                        evaluate_at_ms INTEGER NOT NULL,
                        action_type TEXT NOT NULL DEFAULT 'remind',
                        action_payload_json TEXT NOT NULL DEFAULT '{}',
                        status TEXT NOT NULL DEFAULT 'active',
                        fired_count INTEGER NOT NULL DEFAULT 0,
                        max_fires INTEGER NOT NULL DEFAULT 1,
                        expires_at_ms INTEGER NOT NULL,
                        created_at_ms INTEGER NOT NULL,
                        updated_at_ms INTEGER NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_pos_cond_eval ON pos_conditional_rules(status, evaluate_at_ms);

                    CREATE TABLE IF NOT EXISTS pos_condition_evaluations (
                        id TEXT PRIMARY KEY,
                        rule_id TEXT NOT NULL,
                        evaluated_at_ms INTEGER NOT NULL,
                        outcome TEXT NOT NULL,
                        source_freshness_sec INTEGER,
                        evidence_json TEXT NOT NULL DEFAULT '{}',
                        triggered_reminder_id TEXT,
                        error TEXT
                    );
                    CREATE INDEX IF NOT EXISTS idx_pos_cond_hist_rule ON pos_condition_evaluations(rule_id, evaluated_at_ms DESC);
                    """
                )
                cols = {r[1] for r in conn.execute("PRAGMA table_info(pos_conditional_rules)").fetchall()}
                additive = [
                    ("title", "ALTER TABLE pos_conditional_rules ADD COLUMN title TEXT NOT NULL DEFAULT ''"),
                    ("reminder_id", "ALTER TABLE pos_conditional_rules ADD COLUMN reminder_id TEXT"),
                    ("condition_config_json", "ALTER TABLE pos_conditional_rules ADD COLUMN condition_config_json TEXT NOT NULL DEFAULT '{}'"),
                    ("eval_interval_sec", "ALTER TABLE pos_conditional_rules ADD COLUMN eval_interval_sec INTEGER NOT NULL DEFAULT 900"),
                    ("cooldown_sec", "ALTER TABLE pos_conditional_rules ADD COLUMN cooldown_sec INTEGER NOT NULL DEFAULT 3600"),
                    ("last_evaluated_at_ms", "ALTER TABLE pos_conditional_rules ADD COLUMN last_evaluated_at_ms INTEGER"),
                    ("last_triggered_at_ms", "ALTER TABLE pos_conditional_rules ADD COLUMN last_triggered_at_ms INTEGER"),
                    ("max_freshness_sec", "ALTER TABLE pos_conditional_rules ADD COLUMN max_freshness_sec INTEGER NOT NULL DEFAULT 3600"),
                    ("fallback_notified", "ALTER TABLE pos_conditional_rules ADD COLUMN fallback_notified INTEGER NOT NULL DEFAULT 0"),
                    ("source_interface", "ALTER TABLE pos_conditional_rules ADD COLUMN source_interface TEXT NOT NULL DEFAULT 'web'"),
                ]
                for cname, sql in additive:
                    if cname not in cols:
                        conn.execute(sql)
                conn.commit()
                self._schema_ready = True
            finally:
                conn.close()

    def _row_to_rule(self, row: Any) -> dict[str, Any]:
        return {
            "id": row[0],
            "task_id": row[1] or None,
            "trigger_type": row[2],
            "evaluate_at_ms": int(row[3]),
            "action_type": row[4],
            "action_payload": _json_loads(row[5], {}),
            "status": row[6],
            "fired_count": int(row[7]),
            "max_fires": int(row[8]),
            "expires_at_ms": int(row[9]),
            "created_at_ms": int(row[10]),
            "updated_at_ms": int(row[11]),
            "title": row[12] or row[2],
            "reminder_id": row[13],
            "condition_config": _json_loads(row[14], {}),
            "eval_interval_sec": int(row[15] or 900),
            "cooldown_sec": int(row[16] or 3600),
            "last_evaluated_at_ms": int(row[17]) if row[17] is not None else None,
            "last_triggered_at_ms": int(row[18]) if row[18] is not None else None,
            "max_freshness_sec": int(row[19] or 3600),
            "fallback_notified": bool(row[20]),
            "source_interface": row[21] or "web",
        }

    _RULE_COLS = (
        "id, task_id, trigger_type, evaluate_at_ms, action_type, action_payload_json, status, "
        "fired_count, max_fires, expires_at_ms, created_at_ms, updated_at_ms, title, reminder_id, "
        "condition_config_json, eval_interval_sec, cooldown_sec, last_evaluated_at_ms, "
        "last_triggered_at_ms, max_freshness_sec, fallback_notified, source_interface"
    )

    def create_rule(
        self,
        *,
        title: str,
        trigger_type: str,
        condition_config: dict[str, Any] | None = None,
        task_id: str | None = None,
        reminder_id: str | None = None,
        evaluate_at_ms: int | None = None,
        eval_interval_sec: int = 900,
        cooldown_sec: int = 3600,
        max_fires: int = 1,
        ttl_hours: int = 48,
        max_freshness_sec: int = 3600,
        action_type: str = "remind",
        action_payload: dict[str, Any] | None = None,
        source_interface: str = "web",
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        self.ensure_schema()
        clean_title = (title or "").strip()
        if not clean_title:
            raise ValueError("Condition title is required.")
        ttype = (trigger_type or "").strip().lower()
        if ttype not in VALID_CONDITION_TYPES:
            raise ValueError(f"Unsupported trigger_type: {trigger_type}")
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        eval_ms = int(evaluate_at_ms) if evaluate_at_ms is not None else ts
        bounded_interval = max(300, min(86_400, int(eval_interval_sec)))
        bounded_cooldown = max(300, min(604_800, int(cooldown_sec)))
        bounded_max_fires = max(1, min(10, int(max_fires)))
        bounded_freshness = max(60, min(86_400, int(max_freshness_sec)))
        exp_ms = max(eval_ms, ts) + max(1, min(2160, int(ttl_hours))) * 3_600_000
        rid = f"cond-{uuid.uuid4().hex[:10]}"
        cfg = dict(condition_config or {})

        # Capture baseline snapshot automatically for calendar_event_changed when event exists
        if ttype == "calendar_event_changed" and cfg.get("event_id") and "baseline_start_iso" not in cfg:
            ev = self._lookup_calendar_event(str(cfg["event_id"]))
            if ev is not None:
                cfg["baseline_start_iso"] = ev.get("start_iso") or ev.get("start_time")
                cfg["baseline_title"] = ev.get("title")
                cfg["baseline_status"] = ev.get("status") or "confirmed"

        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO pos_conditional_rules
                    (id, task_id, trigger_type, evaluate_at_ms, action_type, action_payload_json,
                     status, fired_count, max_fires, expires_at_ms, created_at_ms, updated_at_ms,
                     title, reminder_id, condition_config_json, eval_interval_sec, cooldown_sec,
                     last_evaluated_at_ms, last_triggered_at_ms, max_freshness_sec, fallback_notified, source_interface)
                    VALUES (?, ?, ?, ?, ?, ?, 'active', 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, ?, 0, ?)
                    """,
                    (
                        rid,
                        (task_id or "").strip(),
                        ttype,
                        eval_ms,
                        (action_type or "remind").strip().lower(),
                        _json_dumps(action_payload or {}),
                        bounded_max_fires,
                        exp_ms,
                        ts,
                        ts,
                        clean_title[:200],
                        reminder_id,
                        _json_dumps(cfg),
                        bounded_interval,
                        bounded_cooldown,
                        bounded_freshness,
                        source_interface[:32],
                    ),
                )
                conn.commit()
            finally:
                conn.close()
        rule = self.get_rule(rid)
        assert rule is not None
        return {"ok": True, "rule": rule}

    def get_rule(self, rule_id: str) -> dict[str, Any] | None:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    f"SELECT {self._RULE_COLS} FROM pos_conditional_rules WHERE id = ?",
                    (rule_id,),
                ).fetchone()
            finally:
                conn.close()
        return self._row_to_rule(row) if row else None

    def list_rules(
        self,
        *,
        status: str | None = None,
        trigger_type: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        self.ensure_schema()
        clauses: list[str] = []
        params: list[Any] = []
        if status and status != "all":
            clauses.append("status = ?")
            params.append(status)
        if trigger_type:
            clauses.append("trigger_type = ?")
            params.append(trigger_type)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(200, int(limit))))
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    f"SELECT {self._RULE_COLS} FROM pos_conditional_rules {where} "
                    "ORDER BY CASE WHEN status = 'active' THEN 0 ELSE 1 END, updated_at_ms DESC LIMIT ?",
                    params,
                ).fetchall()
            finally:
                conn.close()
        return [self._row_to_rule(r) for r in rows]

    def update_rule(
        self,
        rule_id: str,
        patch: dict[str, Any],
        *,
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        self.ensure_schema()
        cur = self.get_rule(rule_id)
        if cur is None:
            raise KeyError(f"Conditional rule '{rule_id}' not found.")
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        new_status = str(patch.get("status") or cur["status"]).strip().lower()
        if new_status not in VALID_CONDITION_STATUSES:
            raise ValueError(f"Invalid status: {new_status}")
        new_title = str(patch.get("title") or cur["title"]).strip()[:200]
        new_interval = max(300, min(86_400, int(patch.get("eval_interval_sec") or cur["eval_interval_sec"])))
        new_cooldown = max(300, min(604_800, int(patch.get("cooldown_sec") or cur["cooldown_sec"])))
        new_max_fires = max(1, min(10, int(patch.get("max_fires") or cur["max_fires"])))
        new_cfg = dict(patch["condition_config"]) if isinstance(patch.get("condition_config"), dict) else cur["condition_config"]
        new_payload = dict(patch["action_payload"]) if isinstance(patch.get("action_payload"), dict) else cur["action_payload"]

        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    UPDATE pos_conditional_rules
                    SET title = ?, status = ?, eval_interval_sec = ?, cooldown_sec = ?,
                        max_fires = ?, condition_config_json = ?, action_payload_json = ?,
                        updated_at_ms = ?
                    WHERE id = ?
                    """,
                    (
                        new_title,
                        new_status,
                        new_interval,
                        new_cooldown,
                        new_max_fires,
                        _json_dumps(new_cfg),
                        _json_dumps(new_payload),
                        ts,
                        rule_id,
                    ),
                )
                conn.commit()
            finally:
                conn.close()
        updated = self.get_rule(rule_id)
        assert updated is not None
        return {"ok": True, "rule": updated}

    def delete_rule(self, rule_id: str) -> bool:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("DELETE FROM pos_condition_evaluations WHERE rule_id = ?", (rule_id,))
                cur = conn.execute("DELETE FROM pos_conditional_rules WHERE id = ?", (rule_id,))
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    def list_evaluations(self, rule_id: str, *, limit: int = 30) -> list[dict[str, Any]]:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT id, rule_id, evaluated_at_ms, outcome, source_freshness_sec,
                           evidence_json, triggered_reminder_id, error
                    FROM pos_condition_evaluations
                    WHERE rule_id = ?
                    ORDER BY evaluated_at_ms DESC LIMIT ?
                    """,
                    (rule_id, max(1, min(100, int(limit)))),
                ).fetchall()
            finally:
                conn.close()
        return [
            {
                "id": r[0],
                "rule_id": r[1],
                "evaluated_at_ms": int(r[2]),
                "outcome": r[3],
                "source_freshness_sec": int(r[4]) if r[4] is not None else None,
                "evidence": _json_loads(r[5], {}),
                "triggered_reminder_id": r[6],
                "error": r[7],
            }
            for r in rows
        ]

    def _record_evaluation(
        self,
        conn: sqlite3.Connection,
        *,
        rule_id: str,
        ts_ms: int,
        outcome: str,
        source_freshness_sec: int | None = None,
        evidence: dict[str, Any] | None = None,
        triggered_reminder_id: str | None = None,
        error: str | None = None,
    ) -> str:
        eid = f"ceval-{uuid.uuid4().hex[:10]}"
        conn.execute(
            """
            INSERT INTO pos_condition_evaluations
            (id, rule_id, evaluated_at_ms, outcome, source_freshness_sec, evidence_json, triggered_reminder_id, error)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                eid,
                rule_id,
                ts_ms,
                outcome,
                source_freshness_sec,
                _json_dumps(evidence or {}),
                triggered_reminder_id,
                error,
            ),
        )
        return eid

    def _lookup_calendar_event(self, event_id: str) -> dict[str, Any] | None:
        if self.proactive_engine is None or not hasattr(self.proactive_engine, "list_calendar_events"):
            return None
        try:
            for ev in self.proactive_engine.list_calendar_events() or []:
                if str(ev.get("id") or "") == event_id:
                    return ev
        except Exception:
            return None
        return None

    def _evaluate_single_condition(
        self,
        rule: dict[str, Any],
        *,
        ts_ms: int,
        budget_remaining: int,
    ) -> dict[str, Any]:
        ttype = rule["trigger_type"]
        cfg = rule.get("condition_config") or {}
        max_fresh = int(rule.get("max_freshness_sec") or 3600)

        # 1. Weather rain before departure
        if ttype == "weather_rain_before_departure":
            loc_key = str(cfg.get("location_key") or "pekayon")
            snap: dict[str, Any] | None = None
            used_external = False
            if self.ops_engine is not None:
                cached = getattr(self.ops_engine, "_commute_mem_cache", None)
                if isinstance(cached, dict) and cached.get("ok"):
                    snap = cached
            if snap is None and self.weather_provider_fn is not None:
                if budget_remaining <= 0:
                    return {"outcome": "skipped_budget", "used_external": False, "evidence": {"reason": "external_budget_exhausted"}}
                used_external = True
                try:
                    snap = self.weather_provider_fn(loc_key)
                except Exception as exc:
                    return {"outcome": "degraded_fallback", "used_external": True, "error": f"weather_error:{type(exc).__name__}", "evidence": {"location_key": loc_key}}

            if not isinstance(snap, dict) or not snap.get("ok", True):
                return {
                    "outcome": "degraded_fallback",
                    "used_external": used_external,
                    "error": "weather_source_unavailable",
                    "evidence": {"location_key": loc_key},
                }

            fresh_sec = snap.get("cache_age_seconds")
            if isinstance(fresh_sec, (int, float)) and int(fresh_sec) > max_fresh:
                return {
                    "outcome": "degraded_fallback",
                    "used_external": used_external,
                    "source_freshness_sec": int(fresh_sec),
                    "error": f"weather_source_stale_{int(fresh_sec)}s",
                    "evidence": {"location_key": loc_key, "max_freshness_sec": max_fresh},
                }

            risk = str(snap.get("overall_risk") or snap.get("rain_risk") or "low").lower()
            prob = float(snap.get("max_rain_prob_pct") or snap.get("precipitation_probability_pct") or 0.0)
            rain_mm = float(snap.get("max_rain_mm") or snap.get("rain_mm") or 0.0)
            thr_prob = float(cfg.get("threshold_prob_pct") or 50.0)
            thr_mm = float(cfg.get("threshold_rain_mm") or 0.5)
            matched = risk in ("high", "moderate") or prob >= thr_prob or rain_mm >= thr_mm
            return {
                "outcome": "matched" if matched else "not_matched",
                "used_external": used_external,
                "source_freshness_sec": int(fresh_sec) if isinstance(fresh_sec, (int, float)) else 0,
                "evidence": {
                    "location_key": loc_key,
                    "rain_risk": risk,
                    "max_rain_prob_pct": prob,
                    "max_rain_mm": rain_mm,
                },
                "message": f"Prakiraan hujan ({risk}, {prob:.0f}% / {rain_mm:.1f}mm) — berangkat lebih awal & bawa pelindung hujan.",
            }

        # 2. Calendar event changed
        if ttype == "calendar_event_changed":
            ev_id = str(cfg.get("event_id") or "").strip()
            if not ev_id:
                return {"outcome": "degraded_fallback", "used_external": False, "error": "missing_event_id"}
            ev = self._lookup_calendar_event(ev_id)
            if ev is None:
                # Event was deleted/cancelled from calendar
                return {
                    "outcome": "matched",
                    "used_external": False,
                    "source_freshness_sec": 0,
                    "evidence": {"event_id": ev_id, "change": "event_removed_or_cancelled"},
                    "message": f"Jadwal '{cfg.get('baseline_title') or ev_id}' sudah dihapus atau dibatalkan dari kalender.",
                }
            cur_start = ev.get("start_iso") or ev.get("start_time")
            cur_title = ev.get("title")
            base_start = cfg.get("baseline_start_iso")
            base_title = cfg.get("baseline_title")
            changed = (base_start and cur_start != base_start) or (base_title and cur_title != base_title)
            return {
                "outcome": "matched" if changed else "not_matched",
                "used_external": False,
                "source_freshness_sec": 0,
                "evidence": {
                    "event_id": ev_id,
                    "baseline_start_iso": base_start,
                    "current_start_iso": cur_start,
                    "baseline_title": base_title,
                    "current_title": cur_title,
                },
                "message": f"Jadwal '{cur_title}' berubah waktu dari {base_start} ke {cur_start}.",
            }

        # 3. Task incomplete near deadline
        if ttype in ("task_incomplete_near_deadline", "deadline_incomplete"):
            tid = str(rule.get("task_id") or cfg.get("task_id") or "").strip()
            if not tid:
                return {"outcome": "degraded_fallback", "used_external": False, "error": "missing_task_id"}
            task = self.task_lookup_fn(tid) if self.task_lookup_fn is not None else None
            if task is None:
                return {"outcome": "degraded_fallback", "used_external": False, "error": "task_lookup_unavailable"}
            st = str(task.get("statusName") or task.get("status") or "").upper()
            if st in ("DONE", "COMPLETED", "CANCELLED"):
                return {
                    "outcome": "satisfied",
                    "used_external": False,
                    "source_freshness_sec": 0,
                    "evidence": {"task_id": tid, "task_status": st},
                }
            lead_min = int(cfg.get("lead_minutes") or 0)
            due_ms = task.get("dueDate") or task.get("due_at_ms")
            if lead_min > 0 and isinstance(due_ms, (int, float)) and ts_ms < int(due_ms) - lead_min * 60_000:
                return {
                    "outcome": "not_matched",
                    "used_external": False,
                    "source_freshness_sec": 0,
                    "evidence": {"task_id": tid, "task_status": st, "due_ms": int(due_ms), "waiting_window": True},
                }
            return {
                "outcome": "matched",
                "used_external": False,
                "source_freshness_sec": 0,
                "evidence": {"task_id": tid, "task_title": task.get("title"), "task_status": st},
                "message": f"Task '{task.get('title') or tid}' masih belum selesai ({st or 'TODO'}).",
            }

        # 4. Price threshold crossed (reads existing IntelEngine watchlist/market records — zero extra scraping)
        if ttype == "price_threshold_crossed":
            symbol = str(cfg.get("symbol") or cfg.get("item_query") or "").strip().lower()
            op = str(cfg.get("operator") or "lte").strip().lower()
            threshold = cfg.get("threshold")
            if not symbol or threshold is None:
                return {"outcome": "degraded_fallback", "used_external": False, "error": "invalid_price_rule_config"}
            observed_price: float | None = None
            observed_age_sec: int | None = None
            source_name = "intel_cache"
            if isinstance(cfg.get("observed_price"), (int, float)):
                observed_price = float(cfg["observed_price"])
                observed_age_sec = int(cfg.get("observed_age_sec") or 0)
                source_name = "injected_snapshot"
            elif self.intel_engine is not None and hasattr(self.intel_engine, "list_market_watchlist"):
                try:
                    items = self.intel_engine.list_market_watchlist() or []
                    for it in items:
                        hay = f"{it.get('symbol', '')} {it.get('name', '')} {it.get('label', '')}".lower()
                        if symbol in hay and isinstance(it.get("price"), (int, float)):
                            observed_price = float(it["price"])
                            observed_age_sec = int(it.get("age_seconds") or 0)
                            break
                except Exception:
                    observed_price = None
            if observed_price is None:
                return {
                    "outcome": "degraded_fallback",
                    "used_external": False,
                    "error": "price_source_unavailable",
                    "evidence": {"symbol": symbol},
                }
            if observed_age_sec is not None and observed_age_sec > max_fresh:
                return {
                    "outcome": "degraded_fallback",
                    "used_external": False,
                    "source_freshness_sec": observed_age_sec,
                    "error": f"price_source_stale_{observed_age_sec}s",
                    "evidence": {"symbol": symbol, "observed_price": observed_price},
                }
            matched = _compare_numeric(observed_price, op, float(threshold))
            return {
                "outcome": "matched" if matched else "not_matched",
                "used_external": False,
                "source_freshness_sec": observed_age_sec or 0,
                "evidence": {
                    "symbol": symbol,
                    "observed_price": observed_price,
                    "operator": op,
                    "threshold": float(threshold),
                    "source": source_name,
                },
                "message": f"Harga {symbol.upper()} menyentuh {observed_price:g} (target {op} {float(threshold):g}).",
            }

        # 5. Gmail response received (opt-in Google Workspace monitor cache only)
        if ttype == "gmail_response_received":
            sender_q = str(cfg.get("sender_contains") or "").strip().lower()
            subj_q = str(cfg.get("subject_contains") or "").strip().lower()
            account_key = str(cfg.get("account_key") or "college_workspace").strip()
            if self.google_workspace is None:
                return {
                    "outcome": "degraded_fallback",
                    "used_external": False,
                    "error": "integration_disconnected",
                    "evidence": {"account_key": account_key},
                }
            try:
                status_fn = getattr(self.google_workspace, "get_account_status", None)
                acc_status = status_fn(account_key) if callable(status_fn) else None
                if isinstance(acc_status, dict) and not acc_status.get("connected", True):
                    return {
                        "outcome": "degraded_fallback",
                        "used_external": False,
                        "error": "integration_disconnected",
                        "evidence": {"account_key": account_key},
                    }
                list_fn = getattr(self.google_workspace, "list_monitored_gmail_metadata", None)
                messages = list_fn(account_key=account_key, limit=25) if callable(list_fn) else []
            except Exception as exc:
                return {
                    "outcome": "degraded_fallback",
                    "used_external": False,
                    "error": f"gmail_monitor_error:{type(exc).__name__}",
                    "evidence": {"account_key": account_key},
                }
            for msg in messages or []:
                frm = str(msg.get("from") or msg.get("sender") or "").lower()
                sub = str(msg.get("subject") or "").lower()
                if (not sender_q or sender_q in frm) and (not subj_q or subj_q in sub):
                    return {
                        "outcome": "matched",
                        "used_external": False,
                        "source_freshness_sec": 0,
                        "evidence": {"account_key": account_key, "matched_subject": msg.get("subject"), "from": msg.get("from")},
                        "message": f"Ada balasan email yang cocok: '{msg.get('subject') or 'Email'}'.",
                    }
            return {
                "outcome": "not_matched",
                "used_external": False,
                "source_freshness_sec": 0,
                "evidence": {"account_key": account_key, "checked_messages": len(messages or [])},
            }

        # 6. Custom structured condition
        if ttype == "custom_condition":
            metric_key = str(cfg.get("metric_key") or "").strip()
            op = str(cfg.get("operator") or "eq").strip().lower()
            threshold = cfg.get("threshold")
            observed = cfg.get("observed_value")
            if observed is None and metric_key and self.personal_os is not None and hasattr(self.personal_os, "get_world_state"):
                try:
                    ws = self.personal_os.get_world_state() or {}
                    observed = ws.get(metric_key)
                except Exception:
                    observed = None
            if observed is None:
                return {
                    "outcome": "not_matched",
                    "used_external": False,
                    "source_freshness_sec": 0,
                    "evidence": {"metric_key": metric_key, "observed": None},
                }
            if op == "contains":
                matched = str(threshold or "").lower() in str(observed).lower()
            elif isinstance(observed, (int, float)) and isinstance(threshold, (int, float)):
                matched = _compare_numeric(float(observed), op, float(threshold))
            else:
                matched = str(observed).strip().lower() == str(threshold).strip().lower()
            return {
                "outcome": "matched" if matched else "not_matched",
                "used_external": False,
                "source_freshness_sec": 0,
                "evidence": {"metric_key": metric_key, "observed": observed, "operator": op, "threshold": threshold},
                "message": f"Kondisi '{rule['title']}' terpenuhi ({metric_key}={observed}).",
            }

        return {"outcome": "error", "used_external": False, "error": f"unsupported_trigger:{ttype}"}

    def evaluate_due_rules(self, *, now_ms: int | None = None) -> dict[str, Any]:
        """
        Evaluate all active conditional rules whose interval & schedule are due.
        Enforces expiration, cooldowns, max_fires, per-cycle external fetch budget,
        source freshness checks, and canonical ReminderService materialization.
        """
        self.ensure_schema()
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        rules = self.list_rules(status="active", limit=200)
        budget_remaining = self.max_external_calls_per_cycle
        summary: dict[str, Any] = {
            "ok": True,
            "evaluated": 0,
            "triggered": 0,
            "satisfied": 0,
            "expired": 0,
            "degraded_fallbacks": 0,
            "skipped_cooldown": 0,
            "skipped_interval": 0,
            "skipped_budget": 0,
            "details": [],
        }

        for rule in rules:
            rid = rule["id"]
            if ts > int(rule["expires_at_ms"]):
                with self._lock:
                    conn = self._connect()
                    try:
                        conn.execute(
                            "UPDATE pos_conditional_rules SET status = 'expired', last_evaluated_at_ms = ?, updated_at_ms = ? WHERE id = ?",
                            (ts, ts, rid),
                        )
                        self._record_evaluation(conn, rule_id=rid, ts_ms=ts, outcome="expired")
                        conn.commit()
                    finally:
                        conn.close()
                summary["expired"] += 1
                continue

            if ts < int(rule["evaluate_at_ms"]):
                continue

            # Respect eval_interval_sec between checks
            last_eval = rule.get("last_evaluated_at_ms")
            if last_eval is not None and (ts - int(last_eval)) < int(rule["eval_interval_sec"]) * 1000:
                summary["skipped_interval"] += 1
                continue

            # Respect max notification frequency (cooldown_sec)
            last_trig = rule.get("last_triggered_at_ms")
            if last_trig is not None and (ts - int(last_trig)) < int(rule["cooldown_sec"]) * 1000:
                summary["skipped_cooldown"] += 1
                with self._lock:
                    conn = self._connect()
                    try:
                        conn.execute(
                            "UPDATE pos_conditional_rules SET last_evaluated_at_ms = ?, updated_at_ms = ? WHERE id = ?",
                            (ts, ts, rid),
                        )
                        self._record_evaluation(conn, rule_id=rid, ts_ms=ts, outcome="skipped_cooldown")
                        conn.commit()
                    finally:
                        conn.close()
                continue

            res = self._evaluate_single_condition(rule, ts_ms=ts, budget_remaining=budget_remaining)
            if res.get("used_external"):
                budget_remaining = max(0, budget_remaining - 1)
            outcome = str(res.get("outcome") or "not_matched")
            summary["evaluated"] += 1

            if outcome == "skipped_budget":
                summary["skipped_budget"] += 1
                with self._lock:
                    conn = self._connect()
                    try:
                        self._record_evaluation(conn, rule_id=rid, ts_ms=ts, outcome="skipped_budget", evidence=res.get("evidence"))
                        conn.commit()
                    finally:
                        conn.close()
                continue

            if outcome == "satisfied":
                summary["satisfied"] += 1
                with self._lock:
                    conn = self._connect()
                    try:
                        conn.execute(
                            "UPDATE pos_conditional_rules SET status = 'satisfied', last_evaluated_at_ms = ?, updated_at_ms = ? WHERE id = ?",
                            (ts, ts, rid),
                        )
                        self._record_evaluation(
                            conn,
                            rule_id=rid,
                            ts_ms=ts,
                            outcome="satisfied",
                            source_freshness_sec=res.get("source_freshness_sec"),
                            evidence=res.get("evidence"),
                        )
                        conn.commit()
                    finally:
                        conn.close()
                summary["details"].append({"rule_id": rid, "outcome": "satisfied"})
                continue

            if outcome == "degraded_fallback":
                summary["degraded_fallbacks"] += 1
                fb_rem_id: str | None = None
                # Send at most ONE honest fallback notification per rule so external outages never spam
                if not rule.get("fallback_notified") and self.reminder_service is not None:
                    fb_res = self.reminder_service.create_reminder(
                        title=f"[Fallback] Cek manual: {rule['title']}",
                        description=f"Sumber kondisi ({rule['trigger_type']}) tidak tersedia / stale ({res.get('error')}). Cek manual jika perlu.",
                        scheduled_at_ms=ts,
                        category="conditional",
                        priority="normal",
                        reminder_type="conditional",
                        source_interface="condition_engine",
                        idempotency_key=f"cond-fb:{rid}",
                        metadata={"condition_rule_id": rid, "degraded_error": res.get("error")},
                        now_ms=ts,
                    )
                    fb_rem_id = (fb_res.get("reminder") or {}).get("id")
                with self._lock:
                    conn = self._connect()
                    try:
                        conn.execute(
                            "UPDATE pos_conditional_rules SET last_evaluated_at_ms = ?, fallback_notified = 1, updated_at_ms = ? WHERE id = ?",
                            (ts, ts, rid),
                        )
                        self._record_evaluation(
                            conn,
                            rule_id=rid,
                            ts_ms=ts,
                            outcome="degraded_fallback",
                            source_freshness_sec=res.get("source_freshness_sec"),
                            evidence=res.get("evidence"),
                            triggered_reminder_id=fb_rem_id,
                            error=res.get("error"),
                        )
                        conn.commit()
                    finally:
                        conn.close()
                summary["details"].append({"rule_id": rid, "outcome": "degraded_fallback", "error": res.get("error"), "fallback_reminder_id": fb_rem_id})
                continue

            if outcome == "matched":
                next_fired = int(rule["fired_count"]) + 1
                new_status = "exhausted" if next_fired >= int(rule["max_fires"]) else "active"
                trig_rem_id: str | None = None
                if self.reminder_service is not None:
                    act_payload = rule.get("action_payload") or {}
                    cat = str(act_payload.get("category") or ("travel_commute" if rule["trigger_type"] == "weather_rain_before_departure" else "conditional"))
                    prio = str(act_payload.get("priority") or "high")
                    created = self.reminder_service.create_reminder(
                        title=str(act_payload.get("title") or rule["title"]),
                        description=str(res.get("message") or act_payload.get("description") or f"Triggered by {rule['trigger_type']}"),
                        scheduled_at_ms=ts,
                        task_id=rule.get("task_id"),
                        category=cat,
                        priority=prio,
                        reminder_type="conditional",
                        source_interface="condition_engine",
                        idempotency_key=f"cond-fire:{rid}:n{next_fired}",
                        metadata={
                            "condition_rule_id": rid,
                            "trigger_type": rule["trigger_type"],
                            "evidence": res.get("evidence") or {},
                        },
                        now_ms=ts,
                    )
                    trig_rem_id = (created.get("reminder") or {}).get("id")
                with self._lock:
                    conn = self._connect()
                    try:
                        conn.execute(
                            """
                            UPDATE pos_conditional_rules
                            SET status = ?, fired_count = ?, last_evaluated_at_ms = ?,
                                last_triggered_at_ms = ?, updated_at_ms = ?
                            WHERE id = ?
                            """,
                            (new_status, next_fired, ts, ts, ts, rid),
                        )
                        self._record_evaluation(
                            conn,
                            rule_id=rid,
                            ts_ms=ts,
                            outcome="matched",
                            source_freshness_sec=res.get("source_freshness_sec"),
                            evidence=res.get("evidence"),
                            triggered_reminder_id=trig_rem_id,
                        )
                        conn.commit()
                    finally:
                        conn.close()
                summary["triggered"] += 1
                summary["details"].append({"rule_id": rid, "outcome": "matched", "triggered_reminder_id": trig_rem_id})
                continue

            # not_matched or error
            with self._lock:
                conn = self._connect()
                try:
                    conn.execute(
                        "UPDATE pos_conditional_rules SET last_evaluated_at_ms = ?, updated_at_ms = ? WHERE id = ?",
                        (ts, ts, rid),
                    )
                    self._record_evaluation(
                        conn,
                        rule_id=rid,
                        ts_ms=ts,
                        outcome=outcome,
                        source_freshness_sec=res.get("source_freshness_sec"),
                        evidence=res.get("evidence"),
                        error=res.get("error"),
                    )
                    conn.commit()
                finally:
                    conn.close()
            summary["details"].append({"rule_id": rid, "outcome": outcome})

        return summary
