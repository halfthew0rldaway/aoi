"""AOI Mission Control & Scheduler Engine — Real Feature Gating, Active-Hours Windows & Token Safeguards.

Pure domain engine: NEVER imports `friday_api` or `api.*`.
Persists per-feature schedules, pause/resume state, runtime counters, and daily token caps
in `memory/control_center.db` (WAL mode) and enforces them in real time across AOI loops.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

WIB = timezone(timedelta(hours=7))
ALL_DAYS: tuple[str, ...] = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_WEEKDAY_TO_KEY = {0: "mon", 1: "tue", 2: "wed", 3: "thu", 4: "fri", 5: "sat", 6: "sun"}


def _now_utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _now_wib() -> datetime:
    return datetime.now(WIB)


def _parse_hhmm(raw: str, fallback_minutes: int) -> int:
    try:
        parts = raw.strip().split(":")
        h, m = int(parts[0]), int(parts[1])
        if 0 <= h <= 23 and 0 <= m <= 59:
            return h * 60 + m
    except Exception:
        pass
    return fallback_minutes


def _format_hhmm(minutes: int) -> str:
    m = max(0, min(23 * 60 + 59, int(minutes)))
    return f"{m // 60:02d}:{m % 60:02d}"


# Canonical catalog of ALL core AOI engines/features with technical + humanizer labels
CORE_FEATURE_CATALOG: tuple[dict[str, Any], ...] = (
    {
        "feature_id": "friday_chat",
        "function_name": "friday_chat.stream_friday_chat",
        "human_name": "Friday Chat & Reasoning Core",
        "human_desc": "Interactive AI chat, tool calling, vision & multi-step reasoning via Ariaseta router.",
        "category": "ai_core",
        "uses_llm_tokens": True,
        "token_sources": ["chat", "regenerate", "friday_chat"],
        "default_enabled": True,
        "default_schedule_enabled": False,
        "default_start": "00:00",
        "default_end": "23:59",
        "default_interval_min": 0,
        "can_run_now": False,
    },
    {
        "feature_id": "intel_crawler",
        "function_name": "IntelEngine.toggle_auto_scheduler",
        "human_name": "Autonomous Intel & News Crawler",
        "human_desc": "Periodically crawls AI/tech/security feeds, deduplicates articles, and synthesizes canonical knowledge nodes.",
        "category": "crawler",
        "uses_llm_tokens": True,
        "token_sources": ["intel", "intel_crawl", "intel_synthesis"],
        "default_enabled": True,
        "default_schedule_enabled": True,
        "default_start": "07:00",
        "default_end": "23:00",
        "default_interval_min": 45,
        "can_run_now": True,
    },
    {
        "feature_id": "personal_os_cycle",
        "function_name": "run_autonomous_personal_os_cycle",
        "human_name": "Personal OS Autonomous Loop",
        "human_desc": "Background heartbeat syncing goals, proactive triggers, memory snapshots, and workspace intelligence.",
        "category": "automation",
        "uses_llm_tokens": True,
        "token_sources": ["personal_os", "proactive", "background"],
        "default_enabled": True,
        "default_schedule_enabled": True,
        "default_start": "07:00",
        "default_end": "23:30",
        "default_interval_min": 15,
        "can_run_now": True,
    },
    {
        "feature_id": "learning_dream",
        "function_name": "SelfLearningEngine.run_dream_consolidation",
        "human_name": "Self-Learning & Dream Consolidation",
        "human_desc": "Extracts personal facts, reflexion lessons, and consolidates memory graphs from conversations.",
        "category": "memory",
        "uses_llm_tokens": True,
        "token_sources": ["learning", "dream", "reflection"],
        "default_enabled": True,
        "default_schedule_enabled": True,
        "default_start": "01:00",
        "default_end": "05:00",
        "default_interval_min": 360,
        "can_run_now": True,
    },
    {
        "feature_id": "openclaw_delegation",
        "function_name": "OpenClawBridge.invoke_tool",
        "human_name": "OpenClaw Gateway & Plugin Bridge",
        "human_desc": "Routes delegated agent sessions, Telegram gateway events, and authorized OpenClaw plugins.",
        "category": "ai_core",
        "uses_llm_tokens": True,
        "token_sources": ["openclaw", "openclaw_delegated"],
        "default_enabled": True,
        "default_schedule_enabled": False,
        "default_start": "00:00",
        "default_end": "23:59",
        "default_interval_min": 0,
        "can_run_now": False,
    },
    {
        "feature_id": "web_browser",
        "function_name": "web_intel.browser (Playwright Chromium)",
        "human_name": "Headless Browser Research (Playwright)",
        "human_desc": "Launches on-demand sandboxed Chromium for JS-heavy pages, docs, and screenshots (12 GB RAM ready).",
        "category": "crawler",
        "uses_llm_tokens": False,
        "token_sources": ["web_research"],
        "default_enabled": True,
        "default_schedule_enabled": False,
        "default_start": "00:00",
        "default_end": "23:59",
        "default_interval_min": 0,
        "can_run_now": False,
    },
    {
        "feature_id": "vector_sync",
        "function_name": "VectorRecallEngine.sync_all (Qdrant)",
        "human_name": "Qdrant Semantic Vector Indexing",
        "human_desc": "Embeds notes, learning facts, and intel nodes into Qdrant using local ONNX FastEmbed (0 LLM tokens).",
        "category": "memory",
        "uses_llm_tokens": False,
        "token_sources": [],
        "default_enabled": True,
        "default_schedule_enabled": True,
        "default_start": "06:00",
        "default_end": "23:59",
        "default_interval_min": 60,
        "can_run_now": True,
    },
    {
        "feature_id": "kulon_autopilot",
        "function_name": "AutomationHubEngine.kulon_autopilot",
        "human_name": "UNDIRA Kulon 24/7 Campus Sync",
        "human_desc": "Monitors kuliahonline.undira.ac.id directly from Oracle Batam IP for new materials, quizzes & forums.",
        "category": "campus",
        "uses_llm_tokens": False,
        "token_sources": [],
        "default_enabled": True,
        "default_schedule_enabled": True,
        "default_start": "06:30",
        "default_end": "22:30",
        "default_interval_min": 45,
        "can_run_now": True,
    },
    {
        "feature_id": "web_watchers",
        "function_name": "AutomationHubEngine.check_watcher",
        "human_name": "Polite Web & Price Watchers",
        "human_desc": "Checks watched URLs with ETag/If-None-Match diffing and alerts Telegram only when content changes.",
        "category": "crawler",
        "uses_llm_tokens": False,
        "token_sources": [],
        "default_enabled": True,
        "default_schedule_enabled": True,
        "default_start": "07:00",
        "default_end": "23:00",
        "default_interval_min": 60,
        "can_run_now": True,
    },
    {
        "feature_id": "beam_telegram_sync",
        "function_name": "BeamTransferEngine.sync_openclaw_inbound_media",
        "human_name": "AOI Beam 2-Way Telegram Bridge",
        "human_desc": "Ingests inbound Telegram media into Beam and purges expired temporary files/uploads.",
        "category": "automation",
        "uses_llm_tokens": False,
        "token_sources": [],
        "default_enabled": True,
        "default_schedule_enabled": False,
        "default_start": "00:00",
        "default_end": "23:59",
        "default_interval_min": 15,
        "can_run_now": True,
    },
)

CATALOG_BY_ID: dict[str, dict[str, Any]] = {f["feature_id"]: f for f in CORE_FEATURE_CATALOG}


class ControlCenterEngine:
    """Real scheduler, active-hours gatekeeper, pause/resume controller, and token-cap guard."""

    def __init__(self, workspace_dir: Path | str, *, auto_init: bool = False) -> None:
        self.workspace_dir = Path(workspace_dir)
        self._memory_dir = self.workspace_dir / "memory"
        self.db_path = self._memory_dir / "control_center.db"
        self._lock = threading.Lock()
        self._active_runs: dict[str, float] = {}
        self._initialized = False
        if auto_init:
            self._ensure_init()

    def _connect(self) -> sqlite3.Connection:
        self._memory_dir.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    def _ensure_init(self) -> None:
        if self._initialized and self.db_path.exists():
            return
        with self._lock:
            if self._initialized and self.db_path.exists():
                return
            now = _now_utc_iso()
            with self._connect() as conn:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS feature_controls (
                        feature_id TEXT PRIMARY KEY,
                        enabled INTEGER NOT NULL DEFAULT 1,
                        schedule_enabled INTEGER NOT NULL DEFAULT 0,
                        active_start_wib TEXT NOT NULL DEFAULT '07:00',
                        active_end_wib TEXT NOT NULL DEFAULT '23:00',
                        days_json TEXT NOT NULL DEFAULT '["mon","tue","wed","thu","fri","sat","sun"]',
                        interval_minutes INTEGER NOT NULL DEFAULT 30,
                        daily_token_cap INTEGER NOT NULL DEFAULT 0,
                        last_started_at TEXT NOT NULL DEFAULT '',
                        paused_at TEXT NOT NULL DEFAULT '',
                        paused_reason TEXT NOT NULL DEFAULT '',
                        last_run_at TEXT NOT NULL DEFAULT '',
                        last_run_duration_ms INTEGER NOT NULL DEFAULT 0,
                        last_run_status TEXT NOT NULL DEFAULT 'idle',
                        last_run_note TEXT NOT NULL DEFAULT '',
                        total_runs INTEGER NOT NULL DEFAULT 0,
                        total_runtime_seconds REAL NOT NULL DEFAULT 0.0,
                        updated_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS control_events (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        feature_id TEXT NOT NULL,
                        action TEXT NOT NULL,
                        detail TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL
                    );
                    """
                )
                for spec in CORE_FEATURE_CATALOG:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO feature_controls (
                            feature_id, enabled, schedule_enabled, active_start_wib, active_end_wib,
                            days_json, interval_minutes, daily_token_cap, last_started_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
                        """,
                        (
                            spec["feature_id"],
                            1 if spec["default_enabled"] else 0,
                            1 if spec["default_schedule_enabled"] else 0,
                            spec["default_start"],
                            spec["default_end"],
                            json.dumps(list(ALL_DAYS)),
                            int(spec["default_interval_min"]),
                            now if spec["default_enabled"] else "",
                            now,
                        ),
                    )
            self._initialized = True

    def _log_event(self, conn: sqlite3.Connection, feature_id: str, action: str, detail: str = "") -> None:
        conn.execute(
            "INSERT INTO control_events (feature_id, action, detail, created_at) VALUES (?, ?, ?, ?)",
            (feature_id, action, detail[:240], _now_utc_iso()),
        )
        conn.execute(
            "DELETE FROM control_events WHERE id NOT IN (SELECT id FROM control_events ORDER BY id DESC LIMIT 400)"
        )

    @staticmethod
    def is_within_schedule(
        *,
        schedule_enabled: bool,
        active_start_wib: str,
        active_end_wib: str,
        days: list[str],
        now_wib: datetime | None = None,
    ) -> bool:
        if not schedule_enabled:
            return True
        dt = now_wib or _now_wib()
        day_key = _WEEKDAY_TO_KEY[dt.weekday()]
        if days and day_key not in days:
            return False
        cur_min = dt.hour * 60 + dt.minute
        start_min = _parse_hhmm(active_start_wib, 0)
        end_min = _parse_hhmm(active_end_wib, 23 * 60 + 59)
        if start_min <= end_min:
            return start_min <= cur_min <= end_min
        # Overnight window (e.g., 22:00 -> 06:00)
        return cur_min >= start_min or cur_min <= end_min

    def should_run_now(
        self,
        feature_id: str,
        *,
        today_tokens_by_source: dict[str, int] | None = None,
        now_wib: datetime | None = None,
    ) -> tuple[bool, str]:
        """Authoritative gatekeeper called by real AOI loops before executing work."""
        self._ensure_init()
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM feature_controls WHERE feature_id = ?", (feature_id,)).fetchone()
        if not row:
            return True, "unmanaged"
        if not row["enabled"]:
            return False, "paused_by_user"

        days = json.loads(row["days_json"] or "[]")
        if not self.is_within_schedule(
            schedule_enabled=bool(row["schedule_enabled"]),
            active_start_wib=row["active_start_wib"],
            active_end_wib=row["active_end_wib"],
            days=days,
            now_wib=now_wib,
        ):
            return False, f"outside_schedule ({row['active_start_wib']}-{row['active_end_wib']} WIB)"

        cap = int(row["daily_token_cap"] or 0)
        if cap > 0 and today_tokens_by_source is not None:
            spec = CATALOG_BY_ID.get(feature_id) or {}
            used_today = sum(int(today_tokens_by_source.get(s, 0)) for s in spec.get("token_sources", []))
            if used_today >= cap:
                return False, f"daily_token_cap_reached ({used_today}/{cap})"

        return True, "allowed"

    def get_interval_seconds(self, feature_id: str, default_seconds: int = 900) -> int:
        self._ensure_init()
        with self._connect() as conn:
            row = conn.execute(
                "SELECT interval_minutes FROM feature_controls WHERE feature_id = ?", (feature_id,)
            ).fetchone()
        if not row or int(row["interval_minutes"] or 0) <= 0:
            return default_seconds
        return max(60, int(row["interval_minutes"]) * 60)

    def mark_run_started(self, feature_id: str) -> float:
        start_ts = time.monotonic()
        self._active_runs[feature_id] = start_ts
        return start_ts

    def mark_run_finished(
        self,
        feature_id: str,
        start_ts: float,
        *,
        ok: bool = True,
        note: str = "",
    ) -> None:
        self._ensure_init()
        self._active_runs.pop(feature_id, None)
        elapsed_s = max(0.0, time.monotonic() - start_ts)
        elapsed_ms = int(elapsed_s * 1000)
        now = _now_utc_iso()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE feature_controls SET
                    last_run_at = ?,
                    last_run_duration_ms = ?,
                    last_run_status = ?,
                    last_run_note = ?,
                    total_runs = total_runs + 1,
                    total_runtime_seconds = total_runtime_seconds + ?,
                    updated_at = ?
                WHERE feature_id = ?
                """,
                (now, elapsed_ms, "ok" if ok else "error", note[:240], elapsed_s, now, feature_id),
            )

    def update_feature(self, feature_id: str, patch: dict[str, Any]) -> dict[str, Any]:
        self._ensure_init()
        if feature_id not in CATALOG_BY_ID:
            raise KeyError(f"Unknown feature '{feature_id}'")
        now = _now_utc_iso()
        with self._connect() as conn:
            cur = conn.execute("SELECT * FROM feature_controls WHERE feature_id = ?", (feature_id,)).fetchone()
            assert cur is not None
            new_enabled = int(bool(patch["enabled"])) if "enabled" in patch else int(cur["enabled"])
            new_sched = int(bool(patch["schedule_enabled"])) if "schedule_enabled" in patch else int(cur["schedule_enabled"])
            new_start = (
                _format_hhmm(_parse_hhmm(str(patch["active_start_wib"]), 7 * 60))
                if "active_start_wib" in patch
                else cur["active_start_wib"]
            )
            new_end = (
                _format_hhmm(_parse_hhmm(str(patch["active_end_wib"]), 23 * 60))
                if "active_end_wib" in patch
                else cur["active_end_wib"]
            )
            if "days_of_week" in patch and isinstance(patch["days_of_week"], list):
                cleaned_days = [d for d in patch["days_of_week"] if d in ALL_DAYS] or list(ALL_DAYS)
                new_days_json = json.dumps(cleaned_days)
            else:
                new_days_json = cur["days_json"]
            new_interval = (
                max(0, min(1440, int(patch["interval_minutes"] or 0)))
                if "interval_minutes" in patch
                else int(cur["interval_minutes"])
            )
            new_cap = (
                max(0, int(patch["daily_token_cap"] or 0))
                if "daily_token_cap" in patch
                else int(cur["daily_token_cap"])
            )

            last_started_at = cur["last_started_at"]
            paused_at = cur["paused_at"]
            paused_reason = cur["paused_reason"]
            if new_enabled != int(cur["enabled"]):
                if new_enabled:
                    last_started_at = now
                    paused_at = ""
                    paused_reason = ""
                    self._log_event(conn, feature_id, "resumed", "Manually resumed by owner")
                else:
                    paused_at = now
                    paused_reason = str(patch.get("paused_reason") or "Paused by owner")[:160]
                    self._log_event(conn, feature_id, "paused", paused_reason)
            else:
                self._log_event(
                    conn,
                    feature_id,
                    "schedule_updated",
                    f"sched={bool(new_sched)} {new_start}-{new_end} WIB every {new_interval}m cap={new_cap}",
                )

            conn.execute(
                """
                UPDATE feature_controls SET
                    enabled = ?, schedule_enabled = ?, active_start_wib = ?, active_end_wib = ?,
                    days_json = ?, interval_minutes = ?, daily_token_cap = ?,
                    last_started_at = ?, paused_at = ?, paused_reason = ?, updated_at = ?
                WHERE feature_id = ?
                """,
                (
                    new_enabled,
                    new_sched,
                    new_start,
                    new_end,
                    new_days_json,
                    new_interval,
                    new_cap,
                    last_started_at,
                    paused_at,
                    paused_reason,
                    now,
                    feature_id,
                ),
            )
        return self.get_feature(feature_id)

    def freeze_all_background(self, *, paused: bool) -> list[str]:
        """Emergency global pause/resume for all background/crawler features (keeps Friday Chat active)."""
        self._ensure_init()
        affected: list[str] = []
        for spec in CORE_FEATURE_CATALOG:
            fid = spec["feature_id"]
            if fid == "friday_chat":
                continue
            self.update_feature(
                fid,
                {
                    "enabled": not paused,
                    "paused_reason": "Global Freeze All Background AI" if paused else "",
                },
            )
            affected.append(fid)
        return affected

    def get_feature(
        self,
        feature_id: str,
        *,
        today_tokens_by_source: dict[str, int] | None = None,
        month_tokens_by_source: dict[str, int] | None = None,
    ) -> dict[str, Any]:
        self._ensure_init()
        spec = CATALOG_BY_ID.get(feature_id)
        if not spec:
            raise KeyError(f"Unknown feature '{feature_id}'")
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM feature_controls WHERE feature_id = ?", (feature_id,)).fetchone()
        assert row is not None
        return self._format_feature(
            spec,
            row,
            today_tokens_by_source=today_tokens_by_source or {},
            month_tokens_by_source=month_tokens_by_source or {},
        )

    def _format_feature(
        self,
        spec: dict[str, Any],
        row: sqlite3.Row,
        *,
        today_tokens_by_source: dict[str, int],
        month_tokens_by_source: dict[str, int],
    ) -> dict[str, Any]:
        days = json.loads(row["days_json"] or "[]")
        enabled = bool(row["enabled"])
        sched_enabled = bool(row["schedule_enabled"])
        in_window = self.is_within_schedule(
            schedule_enabled=sched_enabled,
            active_start_wib=row["active_start_wib"],
            active_end_wib=row["active_end_wib"],
            days=days,
        )
        sources = spec.get("token_sources", [])
        tokens_today = sum(int(today_tokens_by_source.get(s, 0)) for s in sources)
        tokens_month = sum(int(month_tokens_by_source.get(s, 0)) for s in sources)
        cap = int(row["daily_token_cap"] or 0)
        budget_capped = bool(cap > 0 and tokens_today >= cap)

        if row["feature_id"] in self._active_runs:
            live_state = "running"
        elif not enabled:
            live_state = "paused"
        elif budget_capped:
            live_state = "budget_capped"
        elif not in_window:
            live_state = "sleeping"
        else:
            live_state = "active"

        uptime_s = 0
        if enabled and row["last_started_at"]:
            try:
                started = datetime.fromisoformat(row["last_started_at"].replace("Z", "+00:00"))
                uptime_s = max(0, int((datetime.now(timezone.utc) - started).total_seconds()))
            except Exception:
                pass

        return {
            **spec,
            "enabled": enabled,
            "live_state": live_state,
            "in_schedule_window": in_window,
            "schedule_enabled": sched_enabled,
            "active_start_wib": row["active_start_wib"],
            "active_end_wib": row["active_end_wib"],
            "days_of_week": days,
            "interval_minutes": int(row["interval_minutes"] or 0),
            "daily_token_cap": cap,
            "tokens_today": tokens_today,
            "tokens_month": tokens_month,
            "uptime_seconds": uptime_s,
            "last_started_at": row["last_started_at"],
            "paused_at": row["paused_at"],
            "paused_reason": row["paused_reason"],
            "last_run_at": row["last_run_at"],
            "last_run_duration_ms": int(row["last_run_duration_ms"] or 0),
            "last_run_status": row["last_run_status"],
            "last_run_note": row["last_run_note"],
            "total_runs": int(row["total_runs"] or 0),
            "total_runtime_seconds": round(float(row["total_runtime_seconds"] or 0.0), 1),
        }

    def list_features(
        self,
        *,
        today_tokens_by_source: dict[str, int] | None = None,
        month_tokens_by_source: dict[str, int] | None = None,
    ) -> list[dict[str, Any]]:
        self._ensure_init()
        with self._connect() as conn:
            rows = {
                str(r["feature_id"]): r
                for r in conn.execute("SELECT * FROM feature_controls").fetchall()
            }
        today_map = today_tokens_by_source or {}
        month_map = month_tokens_by_source or {}
        return [
            self._format_feature(
                spec,
                rows[spec["feature_id"]],
                today_tokens_by_source=today_map,
                month_tokens_by_source=month_map,
            )
            for spec in CORE_FEATURE_CATALOG
            if spec["feature_id"] in rows
        ]

    def recent_events(self, *, limit: int = 30) -> list[dict[str, Any]]:
        self._ensure_init()
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM control_events ORDER BY id DESC LIMIT ?",
                (max(1, min(100, int(limit))),),
            ).fetchall()
        return [dict(r) for r in rows]
