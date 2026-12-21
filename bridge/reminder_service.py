"""
Canonical Reminder Service — Single Source of Truth for Friday / AOI Reminders.

Pure domain module (never imports `friday_api` or `api.*`).
Reuses AOI's canonical SQLite database (`ops_state.db` via `PersonalOSEngine._connect()`)
with strictly additive, reversible schema extensions that preserve existing `pos_reminders`
rows and IDs.

Core invariants:
- One canonical reminder ID, one canonical lifecycle state, multiple delivery channels.
- Tasks (PocketDock) and Calendar events (ProactiveEngine) remain distinct entities that a
  reminder may optionally link to via `task_id` / `event_id` / `(entity_type, entity_id)`.
- Delivery status is strictly separated from acknowledgement and completion state.
- Optimistic `revision` locking prevents stale/offline clients from silently overwriting newer
  server state (`RevisionConflictError` -> HTTP 409 with latest canonical snapshot).
- Phone calling defaults to OFF and is never silently enabled by category classification.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Callable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from notification_contract import (
    DEFAULT_NOTIFICATION_EXPERIENCE_SETTINGS,
    build_notification_presentation,
)
from persistent_scheduler import (
    PersistentScheduler,
    compute_next_occurrence_ms,
    normalize_rrule_string,
)

VALID_LIFECYCLE_STATES = frozenset(
    {
        "draft",
        "scheduled",
        "due",
        "notification_pending",
        "notified",
        "acknowledged",
        "completed",
        "snoozed",
        "escalating",
        "partially_delivered",
        "delivery_failed",
        "cancelled",
        "expired",
    }
)

ACTIVE_LIFECYCLE_STATES = frozenset(
    {
        "scheduled",
        "due",
        "notification_pending",
        "notified",
        "snoozed",
        "escalating",
        "partially_delivered",
        "delivery_failed",
    }
)

TERMINAL_LIFECYCLE_STATES = frozenset({"acknowledged", "completed", "cancelled", "expired"})

VALID_PRIORITIES = frozenset({"low", "normal", "high", "urgent", "critical"})

VALID_REMINDER_TYPES = frozenset({"one_time", "recurring", "offset", "conditional", "wake_up"})

VALID_CHANNELS = frozenset({"telegram", "desktop", "web", "phone_call"})

DEFAULT_CATEGORIES: tuple[dict[str, Any], ...] = (
    {
        "id": "wake_up",
        "label": "Wake-Up",
        "color_token": "mustard",
        "default_priority": "urgent",
        "default_channels": ["telegram", "desktop", "web"],
        "default_escalation": [
            {"delay_min": 0, "channel": "telegram", "require_ack": True},
            {"delay_min": 3, "channel": "desktop", "require_ack": True},
            {"delay_min": 10, "channel": "telegram", "require_ack": False},
        ],
    },
    {
        "id": "personal",
        "label": "Personal",
        "color_token": "teal",
        "default_priority": "normal",
        "default_channels": ["telegram", "desktop", "web"],
        "default_escalation": [],
    },
    {
        "id": "work",
        "label": "Work",
        "color_token": "cobalt",
        "default_priority": "normal",
        "default_channels": ["desktop", "web", "telegram"],
        "default_escalation": [],
    },
    {
        "id": "academic",
        "label": "Academic",
        "color_token": "lavender",
        "default_priority": "high",
        "default_channels": ["telegram", "desktop", "web"],
        "default_escalation": [],
    },
    {
        "id": "health_habits",
        "label": "Health & Habits",
        "color_token": "mint",
        "default_priority": "low",
        "default_channels": ["desktop", "web"],
        "default_escalation": [],
    },
    {
        "id": "appointments",
        "label": "Appointments",
        "color_token": "cobalt",
        "default_priority": "high",
        "default_channels": ["telegram", "desktop", "web"],
        "default_escalation": [],
    },
    {
        "id": "deadlines",
        "label": "Deadlines",
        "color_token": "coral",
        "default_priority": "high",
        "default_channels": ["telegram", "desktop", "web"],
        "default_escalation": [],
    },
    {
        "id": "finance",
        "label": "Finance",
        "color_token": "mustard",
        "default_priority": "high",
        "default_channels": ["telegram", "web"],
        "default_escalation": [],
    },
    {
        "id": "travel_commute",
        "label": "Travel & Commute",
        "color_token": "teal",
        "default_priority": "high",
        "default_channels": ["telegram", "desktop", "web"],
        "default_escalation": [],
    },
    {
        "id": "conditional",
        "label": "Conditional",
        "color_token": "lavender",
        "default_priority": "normal",
        "default_channels": ["telegram", "desktop", "web"],
        "default_escalation": [],
    },
    {
        "id": "emergency",
        "label": "Emergency / Critical",
        "color_token": "coral",
        "default_priority": "critical",
        "default_channels": ["telegram", "desktop", "web"],
        "default_escalation": [
            {"delay_min": 0, "channel": "telegram", "require_ack": True},
            {"delay_min": 2, "channel": "desktop", "require_ack": True},
        ],
    },
)

DEFAULT_SETTINGS: dict[str, Any] = {
    "owner_key": "owner",
    "timezone": "Asia/Jakarta",
    "quiet_hours": {"enabled": True, "start": "23:00", "end": "06:00", "timezone": "Asia/Jakarta"},
    "default_channels": ["telegram", "desktop", "web"],
    "default_escalation": [],
    "default_snooze_minutes": 15,
    "retry_max_attempts": 4,
    "phone_call_enabled": False,
    "phone_provider": "twilio",
    "verified_phone_masked": None,
    "phone_verified": False,
    "phone_verified_at_ms": None,
    "ring_duration_sec": 15,
    "max_call_attempts": 2,
    "retry_interval_sec": 180,
    "daily_call_cap": 3,
    "monthly_call_cap": 30,
    "call_quiet_hours_policy": "block_unless_wakeup",
    "allowed_call_priorities": ["urgent", "critical"],
    "answer_counts_as_ack": True,
    "grouping_enabled": True,
    "grouping_window_min": 5,
    "cross_device_dedup_enabled": True,
    **DEFAULT_NOTIFICATION_EXPERIENCE_SETTINGS,
}

_REMINDER_SELECT_COLS = (
    "id, task_id, event_id, scheduled_at_ms, timezone, offset_minutes, status, muted, "
    "snoozed_until_ms, delivery_status, created_at_ms, updated_at_ms, "
    "title, description, owner_user_id, thread_id, source_interface, entity_type, entity_id, "
    "reminder_type, category, priority, lifecycle_state, rrule, recurrence_id, recurrence_paused, "
    "exceptions_json, channels_json, escalation_policy_json, allow_phone_call, ack_required, "
    "acknowledged_at_ms, acknowledged_via, completed_at_ms, cancelled_at_ms, snooze_count, "
    "revision, idempotency_key, last_synced_at_ms, metadata_json, "
    "project_id, parent_reminder_id, location_key, context_json, grouping_key"
)


class RevisionConflictError(Exception):
    """Raised when an update supplies a stale `expected_revision`."""

    def __init__(self, reminder_id: str, expected: int, current: dict[str, Any]) -> None:
        super().__init__(
            f"Revision conflict for reminder '{reminder_id}': expected {expected}, current {current.get('revision')}"
        )
        self.reminder_id = reminder_id
        self.expected_revision = expected
        self.current = current


def _json_loads(raw: Any, default: Any) -> Any:
    if raw is None or raw == "":
        return default
    try:
        return json.loads(raw)
    except Exception:
        return default


def _json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _validate_tz(tz_name: str | None, fallback: str = "Asia/Jakarta") -> str:
    candidate = (tz_name or "").strip() or fallback
    try:
        ZoneInfo(candidate)
        return candidate
    except ZoneInfoNotFoundError:
        return fallback


def _parse_datetime_ms(value: Any, tz_name: str = "Asia/Jakarta") -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        v = int(value)
        return v * 1000 if 0 < v < 10_000_000_000 else v
    s = str(value).strip()
    if s.isdigit():
        v = int(s)
        return v * 1000 if 0 < v < 10_000_000_000 else v
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=ZoneInfo(_validate_tz(tz_name)))
        return int(dt.astimezone(timezone.utc).timestamp() * 1000)
    except ValueError:
        raise ValueError(f"Invalid datetime value: {value!r}")


def _mask_phone(e164: str | None) -> str | None:
    if not e164:
        return None
    s = str(e164).strip()
    if len(s) <= 6:
        return "***"
    return f"{s[:3]}{'*' * max(4, len(s) - 6)}{s[-3:]}"


def _validate_hhmm(value: Any, fallback: str) -> str:
    raw = str(value or "").strip()
    parts = raw.split(":")
    if len(parts) != 2 or not (parts[0].isdigit() and parts[1].isdigit()):
        raise ValueError(f"Invalid HH:MM time value: {value!r}")
    hh, mm = int(parts[0]), int(parts[1])
    if not (0 <= hh <= 23 and 0 <= mm <= 59):
        raise ValueError(f"Out-of-range HH:MM time value: {value!r}")
    return f"{hh:02d}:{mm:02d}"


_RESERVED_METADATA_KEYS = frozenset(
    {
        "telegram_message_id",
        "telegram_chat_id",
        "telegram_last_step_idx",
        "telegram_bundle_id",
        "telegram_last_edit_status",
        "telegram_last_edit_at_ms",
        "telegram_last_edit_error",
        "active_notification_id",
        "active_notification_dismissed",
        "channel_delivery",
        "last_action",
        "last_action_at_ms",
        "last_action_via",
        "completed_count",
        "last_completed_at_ms",
        "anchor_scheduled_at_ms",
        "next_occurrence_ms",
    }
)


def _sanitize_channels(channels: Any, default: list[str] | None = None) -> list[str]:
    if not isinstance(channels, (list, tuple)):
        return list(default or ["telegram", "desktop", "web"])
    out: list[str] = []
    for ch in channels:
        c = str(ch).strip().lower()
        if c == "desktop_notch":
            c = "desktop"
        elif c == "aoi_web":
            c = "web"
        if c in VALID_CHANNELS and c not in out:
            out.append(c)
    return out or list(default or ["telegram", "desktop", "web"])


def _sanitize_escalation_policy(steps: Any) -> list[dict[str, Any]]:
    if not isinstance(steps, list):
        return []
    cleaned: list[dict[str, Any]] = []
    for idx, item in enumerate(steps[:8]):
        if not isinstance(item, dict):
            continue
        ch = str(item.get("channel") or "telegram").strip().lower()
        if ch == "desktop_notch":
            ch = "desktop"
        elif ch == "aoi_web":
            ch = "web"
        if ch not in VALID_CHANNELS:
            continue
        delay_min = max(0, min(1440, int(item.get("delay_min") or 0)))
        step: dict[str, Any] = {
            "step": idx,
            "delay_min": delay_min,
            "channel": ch,
            "require_ack": bool(item.get("require_ack", True)),
        }
        if ch == "phone_call":
            step["ring_duration_sec"] = max(6, min(30, int(item.get("ring_duration_sec") or 15)))
        cleaned.append(step)
    cleaned.sort(key=lambda s: s["delay_min"])
    for idx, s in enumerate(cleaned):
        s["step"] = idx
    return cleaned


class ReminderService:
    """Canonical reminder repository, lifecycle engine, settings store, and sync event log."""

    def __init__(
        self,
        *,
        connect_fn: Callable[[], sqlite3.Connection],
        lock: threading.RLock | None = None,
        scheduler: PersistentScheduler | None = None,
        default_tz: str = "Asia/Jakarta",
        auto_init: bool = True,
    ) -> None:
        self._connect = connect_fn
        self._lock = lock or threading.RLock()
        self.default_tz = _validate_tz(default_tz)
        self._schema_ready = False
        self._listeners: list[tuple[Callable[[dict[str, Any]], None], str]] = []
        self._listeners_lock = threading.Lock()
        self._resolve_hooks: list[Callable[[str], None]] = []
        self._channel_presence: dict[str, dict[str, Any]] = {}
        self._event_fabric: Any | None = None
        if auto_init:
            self.ensure_schema()
        if scheduler is not None:
            self.scheduler = scheduler
            if self.scheduler.quiet_hours_fn is None:
                self.scheduler.quiet_hours_fn = self.get_quiet_hours_config
        else:
            self.scheduler = PersistentScheduler(
                connect_fn=self._connect,
                lock=self._lock,
                tz=ZoneInfo(self.default_tz),
                quiet_hours_fn=self.get_quiet_hours_config,
                auto_init=auto_init,
            )

    # ── Schema & Reversible Additive Migrations ───────────────────────────────

    def ensure_schema(self) -> None:
        if self._schema_ready:
            return
        with self._lock:
            conn = self._connect()
            try:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS pos_reminders (
                        id TEXT PRIMARY KEY,
                        task_id TEXT,
                        event_id TEXT,
                        scheduled_at_ms INTEGER,
                        timezone TEXT NOT NULL DEFAULT 'Asia/Jakarta',
                        offset_minutes INTEGER NOT NULL DEFAULT 0,
                        status TEXT NOT NULL DEFAULT 'scheduled',
                        muted INTEGER NOT NULL DEFAULT 0,
                        snoozed_until_ms INTEGER,
                        delivery_status TEXT NOT NULL DEFAULT 'pending',
                        created_at_ms INTEGER NOT NULL,
                        updated_at_ms INTEGER NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_pos_rem_task ON pos_reminders(task_id);

                    CREATE TABLE IF NOT EXISTS pos_reminder_attempts (
                        id TEXT PRIMARY KEY,
                        reminder_id TEXT NOT NULL,
                        job_id TEXT,
                        escalation_step_idx INTEGER NOT NULL DEFAULT 0,
                        channel TEXT NOT NULL,
                        scheduled_at_ms INTEGER,
                        attempted_at_ms INTEGER NOT NULL,
                        completed_at_ms INTEGER,
                        provider TEXT,
                        provider_ref TEXT,
                        provider_status TEXT,
                        result TEXT NOT NULL,
                        failure_reason TEXT,
                        retry_count INTEGER NOT NULL DEFAULT 0,
                        cost_estimate_usd REAL,
                        acked_at_ms INTEGER,
                        metadata_json TEXT NOT NULL DEFAULT '{}'
                    );
                    CREATE INDEX IF NOT EXISTS idx_rem_attempts_rem ON pos_reminder_attempts(reminder_id, attempted_at_ms DESC);
                    CREATE INDEX IF NOT EXISTS idx_rem_attempts_channel ON pos_reminder_attempts(channel, attempted_at_ms DESC);

                    CREATE TABLE IF NOT EXISTS pos_reminder_events (
                        seq INTEGER PRIMARY KEY AUTOINCREMENT,
                        event_id TEXT UNIQUE NOT NULL,
                        reminder_id TEXT,
                        event_type TEXT NOT NULL,
                        source_interface TEXT NOT NULL DEFAULT 'system',
                        actor TEXT NOT NULL DEFAULT 'owner',
                        revision INTEGER NOT NULL DEFAULT 1,
                        payload_json TEXT NOT NULL DEFAULT '{}',
                        created_at_ms INTEGER NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_rem_events_rem ON pos_reminder_events(reminder_id, seq DESC);

                    CREATE TABLE IF NOT EXISTS pos_reminder_settings (
                        owner_key TEXT PRIMARY KEY,
                        timezone TEXT NOT NULL DEFAULT 'Asia/Jakarta',
                        quiet_hours_json TEXT NOT NULL,
                        default_channels_json TEXT NOT NULL,
                        default_escalation_json TEXT NOT NULL DEFAULT '[]',
                        default_snooze_minutes INTEGER NOT NULL DEFAULT 15,
                        retry_max_attempts INTEGER NOT NULL DEFAULT 4,
                        phone_call_enabled INTEGER NOT NULL DEFAULT 0,
                        phone_provider TEXT NOT NULL DEFAULT 'twilio',
                        verified_phone_e164_enc TEXT,
                        verified_phone_masked TEXT,
                        phone_verified_at_ms INTEGER,
                        phone_verification_code_hash TEXT,
                        ring_duration_sec INTEGER NOT NULL DEFAULT 15,
                        max_call_attempts INTEGER NOT NULL DEFAULT 2,
                        retry_interval_sec INTEGER NOT NULL DEFAULT 180,
                        daily_call_cap INTEGER NOT NULL DEFAULT 3,
                        monthly_call_cap INTEGER NOT NULL DEFAULT 30,
                        call_quiet_hours_policy TEXT NOT NULL DEFAULT 'block_unless_wakeup',
                        allowed_call_priorities_json TEXT NOT NULL DEFAULT '["urgent","critical"]',
                        answer_counts_as_ack INTEGER NOT NULL DEFAULT 1,
                        updated_at_ms INTEGER NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS pos_reminder_categories (
                        id TEXT PRIMARY KEY,
                        label TEXT NOT NULL,
                        color_token TEXT NOT NULL DEFAULT 'teal',
                        default_priority TEXT NOT NULL DEFAULT 'normal',
                        default_channels_json TEXT NOT NULL DEFAULT '["telegram","desktop","web"]',
                        default_escalation_json TEXT NOT NULL DEFAULT '[]',
                        is_custom INTEGER NOT NULL DEFAULT 0,
                        updated_at_ms INTEGER NOT NULL
                    );
                    """
                )
                # Guarded additive columns on existing pos_reminders table
                cols = {r[1] for r in conn.execute("PRAGMA table_info(pos_reminders)").fetchall()}
                additive_cols = [
                    ("title", "ALTER TABLE pos_reminders ADD COLUMN title TEXT NOT NULL DEFAULT ''"),
                    ("description", "ALTER TABLE pos_reminders ADD COLUMN description TEXT NOT NULL DEFAULT ''"),
                    ("owner_user_id", "ALTER TABLE pos_reminders ADD COLUMN owner_user_id TEXT NOT NULL DEFAULT 'owner'"),
                    ("thread_id", "ALTER TABLE pos_reminders ADD COLUMN thread_id TEXT"),
                    ("source_interface", "ALTER TABLE pos_reminders ADD COLUMN source_interface TEXT NOT NULL DEFAULT 'web'"),
                    ("entity_type", "ALTER TABLE pos_reminders ADD COLUMN entity_type TEXT"),
                    ("entity_id", "ALTER TABLE pos_reminders ADD COLUMN entity_id TEXT"),
                    ("reminder_type", "ALTER TABLE pos_reminders ADD COLUMN reminder_type TEXT NOT NULL DEFAULT 'one_time'"),
                    ("category", "ALTER TABLE pos_reminders ADD COLUMN category TEXT NOT NULL DEFAULT 'personal'"),
                    ("priority", "ALTER TABLE pos_reminders ADD COLUMN priority TEXT NOT NULL DEFAULT 'normal'"),
                    ("lifecycle_state", "ALTER TABLE pos_reminders ADD COLUMN lifecycle_state TEXT NOT NULL DEFAULT 'scheduled'"),
                    ("rrule", "ALTER TABLE pos_reminders ADD COLUMN rrule TEXT"),
                    ("recurrence_id", "ALTER TABLE pos_reminders ADD COLUMN recurrence_id TEXT"),
                    ("recurrence_paused", "ALTER TABLE pos_reminders ADD COLUMN recurrence_paused INTEGER NOT NULL DEFAULT 0"),
                    ("exceptions_json", "ALTER TABLE pos_reminders ADD COLUMN exceptions_json TEXT NOT NULL DEFAULT '[]'"),
                    ("channels_json", "ALTER TABLE pos_reminders ADD COLUMN channels_json TEXT NOT NULL DEFAULT '[\"telegram\",\"desktop\",\"web\"]'"),
                    ("escalation_policy_json", "ALTER TABLE pos_reminders ADD COLUMN escalation_policy_json TEXT NOT NULL DEFAULT '[]'"),
                    ("allow_phone_call", "ALTER TABLE pos_reminders ADD COLUMN allow_phone_call INTEGER NOT NULL DEFAULT 0"),
                    ("ack_required", "ALTER TABLE pos_reminders ADD COLUMN ack_required INTEGER NOT NULL DEFAULT 0"),
                    ("acknowledged_at_ms", "ALTER TABLE pos_reminders ADD COLUMN acknowledged_at_ms INTEGER"),
                    ("acknowledged_via", "ALTER TABLE pos_reminders ADD COLUMN acknowledged_via TEXT"),
                    ("completed_at_ms", "ALTER TABLE pos_reminders ADD COLUMN completed_at_ms INTEGER"),
                    ("cancelled_at_ms", "ALTER TABLE pos_reminders ADD COLUMN cancelled_at_ms INTEGER"),
                    ("snooze_count", "ALTER TABLE pos_reminders ADD COLUMN snooze_count INTEGER NOT NULL DEFAULT 0"),
                    ("revision", "ALTER TABLE pos_reminders ADD COLUMN revision INTEGER NOT NULL DEFAULT 1"),
                    ("idempotency_key", "ALTER TABLE pos_reminders ADD COLUMN idempotency_key TEXT"),
                    ("last_synced_at_ms", "ALTER TABLE pos_reminders ADD COLUMN last_synced_at_ms INTEGER"),
                    ("metadata_json", "ALTER TABLE pos_reminders ADD COLUMN metadata_json TEXT NOT NULL DEFAULT '{}'"),
                    ("project_id", "ALTER TABLE pos_reminders ADD COLUMN project_id TEXT"),
                    ("parent_reminder_id", "ALTER TABLE pos_reminders ADD COLUMN parent_reminder_id TEXT"),
                    ("location_key", "ALTER TABLE pos_reminders ADD COLUMN location_key TEXT"),
                    ("context_json", "ALTER TABLE pos_reminders ADD COLUMN context_json TEXT NOT NULL DEFAULT '{}'"),
                    ("grouping_key", "ALTER TABLE pos_reminders ADD COLUMN grouping_key TEXT"),
                ]
                migrated_existing = False
                for col_name, alter_sql in additive_cols:
                    if col_name not in cols:
                        conn.execute(alter_sql)
                        migrated_existing = True

                # Guarded additive columns on pos_reminder_settings (Phase N5 + Unified Notification Experience)
                s_cols = {r[1] for r in conn.execute("PRAGMA table_info(pos_reminder_settings)").fetchall()}
                for scol, ssql in (
                    ("grouping_enabled", "ALTER TABLE pos_reminder_settings ADD COLUMN grouping_enabled INTEGER NOT NULL DEFAULT 1"),
                    ("grouping_window_min", "ALTER TABLE pos_reminder_settings ADD COLUMN grouping_window_min INTEGER NOT NULL DEFAULT 5"),
                    ("cross_device_dedup_enabled", "ALTER TABLE pos_reminder_settings ADD COLUMN cross_device_dedup_enabled INTEGER NOT NULL DEFAULT 1"),
                    ("notification_animation_enabled", "ALTER TABLE pos_reminder_settings ADD COLUMN notification_animation_enabled INTEGER NOT NULL DEFAULT 1"),
                    ("notch_shake_enabled", "ALTER TABLE pos_reminder_settings ADD COLUMN notch_shake_enabled INTEGER NOT NULL DEFAULT 1"),
                    ("animation_intensity", "ALTER TABLE pos_reminder_settings ADD COLUMN animation_intensity TEXT NOT NULL DEFAULT 'balanced'"),
                    ("sound_enabled", "ALTER TABLE pos_reminder_settings ADD COLUMN sound_enabled INTEGER NOT NULL DEFAULT 0"),
                    ("browser_notifications_enabled", "ALTER TABLE pos_reminder_settings ADD COLUMN browser_notifications_enabled INTEGER NOT NULL DEFAULT 1"),
                    ("desktop_notch_enabled", "ALTER TABLE pos_reminder_settings ADD COLUMN desktop_notch_enabled INTEGER NOT NULL DEFAULT 1"),
                    ("telegram_delivery_enabled", "ALTER TABLE pos_reminder_settings ADD COLUMN telegram_delivery_enabled INTEGER NOT NULL DEFAULT 1"),
                    ("reduced_motion_override", "ALTER TABLE pos_reminder_settings ADD COLUMN reduced_motion_override TEXT NOT NULL DEFAULT 'system'"),
                    ("severity_attention_json", "ALTER TABLE pos_reminder_settings ADD COLUMN severity_attention_json TEXT NOT NULL DEFAULT '{}'"),
                ):
                    if scol not in s_cols:
                        conn.execute(ssql)

                # Phase N2 / N6 / Action Dedup additive tables
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS pos_reminder_action_dedup (
                        idempotency_key TEXT PRIMARY KEY,
                        reminder_id TEXT NOT NULL,
                        action TEXT NOT NULL,
                        result_json TEXT NOT NULL,
                        created_at_ms INTEGER NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_pos_rem_act_dedup_ts ON pos_reminder_action_dedup(created_at_ms DESC);

                    CREATE TABLE IF NOT EXISTS pos_reminder_dependencies (
                        id TEXT PRIMARY KEY,
                        reminder_id TEXT NOT NULL,
                        depends_on_type TEXT NOT NULL DEFAULT 'reminder',
                        depends_on_id TEXT NOT NULL,
                        relation_type TEXT NOT NULL DEFAULT 'blocks',
                        status TEXT NOT NULL DEFAULT 'waiting',
                        note TEXT NOT NULL DEFAULT '',
                        created_at_ms INTEGER NOT NULL,
                        updated_at_ms INTEGER NOT NULL,
                        UNIQUE(reminder_id, depends_on_type, depends_on_id)
                    );
                    CREATE INDEX IF NOT EXISTS idx_pos_rem_dep_rem ON pos_reminder_dependencies(reminder_id, status);
                    CREATE INDEX IF NOT EXISTS idx_pos_rem_dep_target ON pos_reminder_dependencies(depends_on_type, depends_on_id, status);

                    CREATE TABLE IF NOT EXISTS pos_reminder_saved_views (
                        id TEXT PRIMARY KEY,
                        name TEXT NOT NULL,
                        filters_json TEXT NOT NULL DEFAULT '{}',
                        is_pinned INTEGER NOT NULL DEFAULT 1,
                        sort_order INTEGER NOT NULL DEFAULT 0,
                        created_at_ms INTEGER NOT NULL,
                        updated_at_ms INTEGER NOT NULL
                    );
                    """
                )

                conn.execute(
                    "CREATE UNIQUE INDEX IF NOT EXISTS idx_pos_rem_idemp ON pos_reminders(idempotency_key) WHERE idempotency_key IS NOT NULL"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_pos_rem_state_due ON pos_reminders(lifecycle_state, scheduled_at_ms)"
                )
                conn.execute("CREATE INDEX IF NOT EXISTS idx_pos_rem_event ON pos_reminders(event_id)")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_pos_rem_updated ON pos_reminders(updated_at_ms DESC)")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_pos_rem_category ON pos_reminders(category)")
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_rem_attempts_ref ON pos_reminder_attempts(provider_ref)"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_rem_attempts_res_ts ON pos_reminder_attempts(result, attempted_at_ms DESC)"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_rem_attempts_ts ON pos_reminder_attempts(attempted_at_ms DESC)"
                )

                # Preserve and backfill legacy pos_reminders rows cleanly
                if migrated_existing:
                    conn.execute(
                        """
                        UPDATE pos_reminders
                        SET lifecycle_state = CASE
                                WHEN muted = 1 OR status = 'muted' THEN 'cancelled'
                                WHEN delivery_status = 'acknowledged' THEN 'acknowledged'
                                WHEN delivery_status = 'delivered' THEN 'notified'
                                ELSE 'scheduled'
                            END,
                            title = CASE WHEN title = '' THEN 'Reminder ' || id ELSE title END,
                            entity_type = CASE
                                WHEN entity_type IS NOT NULL THEN entity_type
                                WHEN task_id IS NOT NULL THEN 'task'
                                WHEN event_id IS NOT NULL THEN 'event'
                                ELSE NULL
                            END,
                            entity_id = COALESCE(entity_id, task_id, event_id)
                        WHERE title = '' OR lifecycle_state IS NULL
                        """
                    )

                # Seed built-in categories idempotently
                now_ms = int(time.time() * 1000)
                for cat in DEFAULT_CATEGORIES:
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO pos_reminder_categories
                        (id, label, color_token, default_priority, default_channels_json, default_escalation_json, is_custom, updated_at_ms)
                        VALUES (?, ?, ?, ?, ?, ?, 0, ?)
                        """,
                        (
                            cat["id"],
                            cat["label"],
                            cat["color_token"],
                            cat["default_priority"],
                            _json_dumps(cat["default_channels"]),
                            _json_dumps(cat["default_escalation"]),
                            now_ms,
                        ),
                    )
                conn.commit()
                self._schema_ready = True
            finally:
                conn.close()

    # ── Event Subscribers (consumed by Phase B SSE Stream) ────────────────────

    def has_active_subscribers(self, channel: str | None = None) -> bool:
        """Return True iff at least one real client UI subscriber (never internal listeners) is connected."""
        with self._listeners_lock:
            client_kinds = [kind for _cb, kind in self._listeners if kind != "internal"]
        if not client_kinds:
            return False
        if not channel:
            return True
        ch = channel.strip().lower()
        if ch in ("desktop", "desktop_notch"):
            return "desktop" in client_kinds
        if ch in ("web", "aoi_web"):
            return any(k in ("web", "client") for k in client_kinds)
        return ch in client_kinds

    def subscribe(
        self,
        callback: Callable[[dict[str, Any]], None],
        *,
        client_kind: str = "web",
        client_id: str | None = None,
    ) -> Callable[[], None]:
        kind = (client_kind or "web").strip().lower()
        entry = (callback, kind)
        now_ms = int(time.time() * 1000)
        with self._listeners_lock:
            self._listeners.append(entry)
            if kind != "internal":
                norm_ch = "desktop" if kind in ("desktop", "desktop_notch") else "web"
                cur = self._channel_presence.setdefault(norm_ch, {"last_seen_ms": now_ms, "focused": False, "client_ids": set()})
                cur["last_seen_ms"] = now_ms
                if client_id:
                    cur["client_ids"].add(client_id)

        def _unsub() -> None:
            with self._listeners_lock:
                if entry in self._listeners:
                    self._listeners.remove(entry)
                if kind != "internal" and client_id:
                    norm_ch = "desktop" if kind in ("desktop", "desktop_notch") else "web"
                    cur = self._channel_presence.get(norm_ch)
                    if cur and isinstance(cur.get("client_ids"), set):
                        cur["client_ids"].discard(client_id)

        return _unsub

    def record_client_presence(
        self,
        channel: str,
        *,
        client_id: str | None = None,
        focused: bool = True,
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        """Record a live presence/focus heartbeat from Web or Desktop clients (Phase N5)."""
        ch = (channel or "web").strip().lower()
        if ch in ("desktop_notch", "desktop"):
            ch = "desktop"
        elif ch in ("aoi_web", "web", "client"):
            ch = "web"
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        with self._listeners_lock:
            cur = self._channel_presence.setdefault(ch, {"last_seen_ms": ts, "focused": False, "client_ids": set()})
            cur["last_seen_ms"] = ts
            cur["focused"] = bool(focused)
            if client_id:
                cur["client_ids"].add(str(client_id)[:64])
        return self.get_channel_presence(now_ms=ts)

    def get_channel_presence(self, *, now_ms: int | None = None, active_window_ms: int = 45_000) -> dict[str, Any]:
        """Return honest per-channel connection & focus availability (Phase N5)."""
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        with self._listeners_lock:
            web_subs = sum(1 for _cb, k in self._listeners if k in ("web", "client"))
            desk_subs = sum(1 for _cb, k in self._listeners if k in ("desktop", "desktop_notch"))
            web_p = dict(self._channel_presence.get("web") or {})
            desk_p = dict(self._channel_presence.get("desktop") or {})
        web_seen = int(web_p.get("last_seen_ms") or 0)
        desk_seen = int(desk_p.get("last_seen_ms") or 0)
        web_recent = bool(web_seen and (ts - web_seen) <= active_window_ms)
        desk_recent = bool(desk_seen and (ts - desk_seen) <= active_window_ms)
        return {
            "web": {
                "connected_subscribers": web_subs,
                "available": web_subs > 0 or web_recent,
                "focused": bool(web_p.get("focused")) and web_recent,
                "last_seen_ms": web_seen or None,
            },
            "desktop": {
                "connected_subscribers": desk_subs,
                "available": desk_subs > 0 or desk_recent,
                "focused": bool(desk_p.get("focused")) and desk_recent,
                "last_seen_ms": desk_seen or None,
            },
            "telegram": {
                "connected_subscribers": 0,
                "available": True,
                "focused": False,
                "last_seen_ms": None,
            },
        }

    def register_resolve_hook(self, hook: Callable[[str], None]) -> None:
        """Register a hook invoked whenever a reminder is acknowledged, completed, or cancelled."""
        with self._listeners_lock:
            if hook not in self._resolve_hooks:
                self._resolve_hooks.append(hook)

    def _run_resolve_hooks(self, reminder_id: str) -> None:
        with self._listeners_lock:
            hooks = list(self._resolve_hooks)
        for hook in hooks:
            try:
                hook(reminder_id)
            except Exception:
                pass

    def _emit_event(
        self,
        conn: sqlite3.Connection,
        *,
        reminder_id: str | None,
        event_type: str,
        source_interface: str = "system",
        actor: str = "owner",
        revision: int = 1,
        payload: dict[str, Any] | None = None,
        ts_ms: int | None = None,
    ) -> dict[str, Any]:
        ts = ts_ms if ts_ms is not None else int(time.time() * 1000)
        eid = f"revt-{uuid.uuid4().hex[:12]}"
        p_obj = dict(payload or {})
        # Attach canonical notification presentation on every reminder event
        rem_in_payload = p_obj.get("reminder")
        if isinstance(rem_in_payload, dict) and "notification" not in p_obj:
            p_obj["notification"] = build_notification_presentation(rem_in_payload, now_ms=ts)
        cur = conn.execute(
            """
            INSERT INTO pos_reminder_events
            (event_id, reminder_id, event_type, source_interface, actor, revision, payload_json, created_at_ms)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (eid, reminder_id, event_type, source_interface, actor, int(revision), _json_dumps(p_obj), ts),
        )
        return {
            "seq": int(cur.lastrowid or 0),
            "event_id": eid,
            "reminder_id": reminder_id,
            "event_type": event_type,
            "source_interface": source_interface,
            "actor": actor,
            "revision": int(revision),
            "payload": p_obj,
            "created_at_ms": ts,
        }

    def _notify_listeners(self, event: dict[str, Any]) -> None:
        self._emit_to_fabric(event)
        with self._listeners_lock:
            listeners = list(self._listeners)
        for cb, _kind in listeners:
            try:
                cb(event)
            except Exception:
                pass

    # ── Row Mapping ───────────────────────────────────────────────────────────

    @staticmethod
    def _row_to_reminder(row: tuple[Any, ...]) -> dict[str, Any]:
        scheduled_at_ms = row[3]
        tz_str = str(row[4] or "Asia/Jakarta")
        scheduled_iso: str | None = None
        if scheduled_at_ms is not None:
            try:
                scheduled_iso = (
                    datetime.fromtimestamp(int(scheduled_at_ms) / 1000, tz=timezone.utc)
                    .astimezone(ZoneInfo(_validate_tz(tz_str)))
                    .isoformat()
                )
            except Exception:
                scheduled_iso = None
        rem_dict = {
            "id": row[0],
            "task_id": row[1],
            "event_id": row[2],
            "scheduled_at_ms": scheduled_at_ms,
            "scheduled_at_iso": scheduled_iso,
            "timezone": tz_str,
            "offset_minutes": int(row[5] or 0),
            "status": row[6],
            "muted": bool(row[7]),
            "snoozed_until_ms": row[8],
            "delivery_status": row[9],
            "created_at_ms": row[10],
            "updated_at_ms": row[11],
            "title": row[12] or "",
            "description": row[13] or "",
            "owner_user_id": row[14] or "owner",
            "thread_id": row[15],
            "source_interface": row[16] or "web",
            "entity_type": row[17],
            "entity_id": row[18],
            "reminder_type": row[19] or "one_time",
            "category": row[20] or "personal",
            "priority": row[21] or "normal",
            "lifecycle_state": row[22] or "scheduled",
            "rrule": row[23],
            "recurrence_id": row[24],
            "recurrence_paused": bool(row[25]),
            "exceptions": _json_loads(row[26], []),
            "channels": _json_loads(row[27], ["telegram", "desktop", "web"]),
            "escalation_policy": _json_loads(row[28], []),
            "allow_phone_call": bool(row[29]),
            "ack_required": bool(row[30]),
            "acknowledged_at_ms": row[31],
            "acknowledged_via": row[32],
            "completed_at_ms": row[33],
            "cancelled_at_ms": row[34],
            "snooze_count": int(row[35] or 0),
            "revision": int(row[36] or 1),
            "idempotency_key": row[37],
            "last_synced_at_ms": row[38],
            "metadata": _json_loads(row[39], {}),
            "project_id": row[40] if len(row) > 40 else None,
            "parent_reminder_id": row[41] if len(row) > 41 else None,
            "location_key": row[42] if len(row) > 42 else None,
            "context": _json_loads(row[43], {}) if len(row) > 43 else {},
            "grouping_key": row[44] if len(row) > 44 else None,
        }
        rem_dict["notification_presentation"] = build_notification_presentation(rem_dict)
        return rem_dict

    # ── Settings & Categories ─────────────────────────────────────────────────

    def get_settings(self, owner_key: str = "owner") -> dict[str, Any]:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    """
                    SELECT owner_key, timezone, quiet_hours_json, default_channels_json, default_escalation_json,
                           default_snooze_minutes, retry_max_attempts, phone_call_enabled, phone_provider,
                           verified_phone_masked, phone_verified_at_ms, ring_duration_sec, max_call_attempts,
                           retry_interval_sec, daily_call_cap, monthly_call_cap, call_quiet_hours_policy,
                           allowed_call_priorities_json, answer_counts_as_ack, updated_at_ms,
                           grouping_enabled, grouping_window_min, cross_device_dedup_enabled,
                           notification_animation_enabled, notch_shake_enabled, animation_intensity,
                           sound_enabled, browser_notifications_enabled, desktop_notch_enabled,
                           telegram_delivery_enabled, reduced_motion_override, severity_attention_json
                    FROM pos_reminder_settings WHERE owner_key = ?
                    """,
                    (owner_key,),
                ).fetchone()
            finally:
                conn.close()
        if not row:
            return dict(DEFAULT_SETTINGS)
        return {
            "owner_key": row[0],
            "timezone": _validate_tz(row[1], self.default_tz),
            "quiet_hours": _json_loads(row[2], DEFAULT_SETTINGS["quiet_hours"]),
            "default_channels": _sanitize_channels(_json_loads(row[3], DEFAULT_SETTINGS["default_channels"])),
            "default_escalation": _sanitize_escalation_policy(_json_loads(row[4], [])),
            "default_snooze_minutes": int(row[5] or 15),
            "retry_max_attempts": int(row[6] or 4),
            "phone_call_enabled": bool(row[7]),
            "phone_provider": row[8] or "twilio",
            "verified_phone_masked": row[9],
            "phone_verified": bool(row[9] and row[10]),
            "phone_verified_at_ms": row[10],
            "ring_duration_sec": int(row[11] or 15),
            "max_call_attempts": int(row[12] or 2),
            "retry_interval_sec": int(row[13] or 180),
            "daily_call_cap": int(row[14] or 3),
            "monthly_call_cap": int(row[15] or 30),
            "call_quiet_hours_policy": row[16] or "block_unless_wakeup",
            "allowed_call_priorities": _json_loads(row[17], ["urgent", "critical"]),
            "answer_counts_as_ack": bool(row[18]),
            "updated_at_ms": row[19],
            "grouping_enabled": bool(row[20]) if len(row) > 20 and row[20] is not None else True,
            "grouping_window_min": int(row[21] or 5) if len(row) > 21 else 5,
            "cross_device_dedup_enabled": bool(row[22]) if len(row) > 22 and row[22] is not None else True,
            "notification_animation_enabled": bool(row[23]) if len(row) > 23 and row[23] is not None else True,
            "notch_shake_enabled": bool(row[24]) if len(row) > 24 and row[24] is not None else True,
            "animation_intensity": str(row[25] or "balanced") if len(row) > 25 else "balanced",
            "sound_enabled": bool(row[26]) if len(row) > 26 and row[26] is not None else False,
            "browser_notifications_enabled": bool(row[27]) if len(row) > 27 and row[27] is not None else True,
            "desktop_notch_enabled": bool(row[28]) if len(row) > 28 and row[28] is not None else True,
            "telegram_delivery_enabled": bool(row[29]) if len(row) > 29 and row[29] is not None else True,
            "reduced_motion_override": str(row[30] or "system") if len(row) > 30 else "system",
            "severity_attention_overrides": _json_loads(row[31], {}) if len(row) > 31 else {},
        }

    def get_quiet_hours_config(self) -> dict[str, Any] | None:
        settings = self.get_settings()
        qh = settings.get("quiet_hours")
        return qh if isinstance(qh, dict) else None

    def update_settings(
        self,
        patch: dict[str, Any],
        *,
        owner_key: str = "owner",
        source_interface: str = "web",
        actor: str = "owner",
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        self.ensure_schema()
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        cur = self.get_settings(owner_key)

        tz_name = _validate_tz(patch.get("timezone"), cur["timezone"])
        qh = cur["quiet_hours"]
        if isinstance(patch.get("quiet_hours"), dict):
            qh = {
                "enabled": bool(patch["quiet_hours"].get("enabled", qh.get("enabled", True))),
                "start": _validate_hhmm(patch["quiet_hours"].get("start", qh.get("start") or "23:00"), "23:00"),
                "end": _validate_hhmm(patch["quiet_hours"].get("end", qh.get("end") or "06:00"), "06:00"),
                "timezone": _validate_tz(patch["quiet_hours"].get("timezone"), tz_name),
            }
        def_channels = (
            _sanitize_channels(patch["default_channels"])
            if "default_channels" in patch
            else cur["default_channels"]
        )
        def_esc = (
            _sanitize_escalation_policy(patch["default_escalation"])
            if "default_escalation" in patch
            else cur["default_escalation"]
        )
        def_snooze = max(1, min(240, int(patch.get("default_snooze_minutes", cur["default_snooze_minutes"]))))
        retry_max = max(1, min(6, int(patch.get("retry_max_attempts", cur["retry_max_attempts"]))))

        # Phone call cannot be enabled unless a verified phone exists (safety guardrail)
        phone_enabled = bool(patch.get("phone_call_enabled", cur["phone_call_enabled"]))
        if phone_enabled and not cur["phone_verified"]:
            raise ValueError("Cannot enable phone_call_enabled before verifying a destination phone number.")

        phone_provider = str(patch.get("phone_provider") or cur["phone_provider"]).strip().lower()
        if phone_provider not in ("twilio", "plivo", "vonage", "dry_run"):
            raise ValueError(f"Unsupported phone_provider: {phone_provider}")
        ring_sec = max(6, min(30, int(patch.get("ring_duration_sec", cur["ring_duration_sec"]))))
        max_calls = max(1, min(3, int(patch.get("max_call_attempts", cur["max_call_attempts"]))))
        retry_int = max(120, min(3600, int(patch.get("retry_interval_sec", cur["retry_interval_sec"]))))
        daily_cap = max(1, min(20, int(patch.get("daily_call_cap", cur["daily_call_cap"]))))
        monthly_cap = max(1, min(200, int(patch.get("monthly_call_cap", cur["monthly_call_cap"]))))
        call_qh_policy = str(patch.get("call_quiet_hours_policy") or cur["call_quiet_hours_policy"])
        if call_qh_policy not in ("block_all", "block_unless_wakeup", "allow_urgent"):
            call_qh_policy = "block_unless_wakeup"
        allowed_prios = cur["allowed_call_priorities"]
        if isinstance(patch.get("allowed_call_priorities"), list):
            allowed_prios = [
                str(p).lower() for p in patch["allowed_call_priorities"] if str(p).lower() in VALID_PRIORITIES
            ] or ["urgent", "critical"]
        answer_ack = bool(patch.get("answer_counts_as_ack", cur["answer_counts_as_ack"]))
        grouping_enabled = bool(patch.get("grouping_enabled", cur.get("grouping_enabled", True)))
        grouping_window_min = max(1, min(30, int(patch.get("grouping_window_min", cur.get("grouping_window_min", 5)))))
        cross_device_dedup = bool(patch.get("cross_device_dedup_enabled", cur.get("cross_device_dedup_enabled", True)))
        notif_anim = bool(patch.get("notification_animation_enabled", cur.get("notification_animation_enabled", True)))
        notch_shake = bool(patch.get("notch_shake_enabled", cur.get("notch_shake_enabled", True)))
        anim_intensity = str(patch.get("animation_intensity") or cur.get("animation_intensity") or "balanced").strip().lower()
        if anim_intensity not in ("subtle", "balanced", "strong"):
            anim_intensity = "balanced"
        sound_en = bool(patch.get("sound_enabled", cur.get("sound_enabled", False)))
        browser_notifs = bool(patch.get("browser_notifications_enabled", cur.get("browser_notifications_enabled", True)))
        desktop_notch_en = bool(patch.get("desktop_notch_enabled", cur.get("desktop_notch_enabled", True)))
        tg_deliv_en = bool(patch.get("telegram_delivery_enabled", cur.get("telegram_delivery_enabled", True)))
        rm_override = str(patch.get("reduced_motion_override") or cur.get("reduced_motion_override") or "system").strip().lower()
        if rm_override not in ("system", "always", "never"):
            rm_override = "system"
        sev_overrides = (
            dict(patch["severity_attention_overrides"])
            if isinstance(patch.get("severity_attention_overrides"), dict)
            else dict(cur.get("severity_attention_overrides") or {})
        )

        event: dict[str, Any]
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                existing_phone = conn.execute(
                    "SELECT verified_phone_e164_enc, verified_phone_masked, phone_verified_at_ms, phone_verification_code_hash FROM pos_reminder_settings WHERE owner_key = ?",
                    (owner_key,),
                ).fetchone()
                enc_phone = existing_phone[0] if existing_phone else None
                masked_phone = existing_phone[1] if existing_phone else None
                verified_at = existing_phone[2] if existing_phone else None
                code_hash = existing_phone[3] if existing_phone else None

                conn.execute(
                    """
                    INSERT INTO pos_reminder_settings
                    (owner_key, timezone, quiet_hours_json, default_channels_json, default_escalation_json,
                     default_snooze_minutes, retry_max_attempts, phone_call_enabled, phone_provider,
                     verified_phone_e164_enc, verified_phone_masked, phone_verified_at_ms, phone_verification_code_hash,
                     ring_duration_sec, max_call_attempts, retry_interval_sec, daily_call_cap, monthly_call_cap,
                     call_quiet_hours_policy, allowed_call_priorities_json, answer_counts_as_ack, updated_at_ms,
                     grouping_enabled, grouping_window_min, cross_device_dedup_enabled,
                     notification_animation_enabled, notch_shake_enabled, animation_intensity,
                     sound_enabled, browser_notifications_enabled, desktop_notch_enabled,
                     telegram_delivery_enabled, reduced_motion_override, severity_attention_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(owner_key) DO UPDATE SET
                        timezone = excluded.timezone,
                        quiet_hours_json = excluded.quiet_hours_json,
                        default_channels_json = excluded.default_channels_json,
                        default_escalation_json = excluded.default_escalation_json,
                        default_snooze_minutes = excluded.default_snooze_minutes,
                        retry_max_attempts = excluded.retry_max_attempts,
                        phone_call_enabled = excluded.phone_call_enabled,
                        phone_provider = excluded.phone_provider,
                        ring_duration_sec = excluded.ring_duration_sec,
                        max_call_attempts = excluded.max_call_attempts,
                        retry_interval_sec = excluded.retry_interval_sec,
                        daily_call_cap = excluded.daily_call_cap,
                        monthly_call_cap = excluded.monthly_call_cap,
                        call_quiet_hours_policy = excluded.call_quiet_hours_policy,
                        allowed_call_priorities_json = excluded.allowed_call_priorities_json,
                        answer_counts_as_ack = excluded.answer_counts_as_ack,
                        updated_at_ms = excluded.updated_at_ms,
                        grouping_enabled = excluded.grouping_enabled,
                        grouping_window_min = excluded.grouping_window_min,
                        cross_device_dedup_enabled = excluded.cross_device_dedup_enabled,
                        notification_animation_enabled = excluded.notification_animation_enabled,
                        notch_shake_enabled = excluded.notch_shake_enabled,
                        animation_intensity = excluded.animation_intensity,
                        sound_enabled = excluded.sound_enabled,
                        browser_notifications_enabled = excluded.browser_notifications_enabled,
                        desktop_notch_enabled = excluded.desktop_notch_enabled,
                        telegram_delivery_enabled = excluded.telegram_delivery_enabled,
                        reduced_motion_override = excluded.reduced_motion_override,
                        severity_attention_json = excluded.severity_attention_json
                    """,
                    (
                        owner_key,
                        tz_name,
                        _json_dumps(qh),
                        _json_dumps(def_channels),
                        _json_dumps(def_esc),
                        def_snooze,
                        retry_max,
                        1 if phone_enabled else 0,
                        phone_provider,
                        enc_phone,
                        masked_phone,
                        verified_at,
                        code_hash,
                        ring_sec,
                        max_calls,
                        retry_int,
                        daily_cap,
                        monthly_cap,
                        call_qh_policy,
                        _json_dumps(allowed_prios),
                        1 if answer_ack else 0,
                        ts,
                        1 if grouping_enabled else 0,
                        grouping_window_min,
                        1 if cross_device_dedup else 0,
                        1 if notif_anim else 0,
                        1 if notch_shake else 0,
                        anim_intensity,
                        1 if sound_en else 0,
                        1 if browser_notifs else 0,
                        1 if desktop_notch_en else 0,
                        1 if tg_deliv_en else 0,
                        rm_override,
                        _json_dumps(sev_overrides),
                    ),
                )
                updated = self.get_settings(owner_key) if False else None  # populated after commit
                event = self._emit_event(
                    conn,
                    reminder_id=None,
                    event_type="settings_updated",
                    source_interface=source_interface,
                    actor=actor,
                    revision=1,
                    payload={
                        "owner_key": owner_key,
                        "phone_call_enabled": phone_enabled,
                        "timezone": tz_name,
                        "notification_animation_enabled": notif_anim,
                        "notch_shake_enabled": notch_shake,
                        "animation_intensity": anim_intensity,
                        "sound_enabled": sound_en,
                        "browser_notifications_enabled": browser_notifs,
                        "desktop_notch_enabled": desktop_notch_en,
                        "telegram_delivery_enabled": tg_deliv_en,
                        "reduced_motion_override": rm_override,
                    },
                    ts_ms=ts,
                )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()
        self._notify_listeners(event)
        return self.get_settings(owner_key)

    def list_categories(self) -> list[dict[str, Any]]:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT id, label, color_token, default_priority, default_channels_json,
                           default_escalation_json, is_custom, updated_at_ms
                    FROM pos_reminder_categories ORDER BY is_custom ASC, label ASC
                    """
                ).fetchall()
            finally:
                conn.close()
        return [
            {
                "id": r[0],
                "label": r[1],
                "color_token": r[2],
                "default_priority": r[3],
                "default_channels": _json_loads(r[4], ["telegram", "desktop", "web"]),
                "default_escalation": _json_loads(r[5], []),
                "is_custom": bool(r[6]),
                "updated_at_ms": r[7],
            }
            for r in rows
        ]

    def upsert_category(
        self,
        *,
        category_id: str,
        label: str,
        color_token: str = "teal",
        default_priority: str = "normal",
        default_channels: list[str] | None = None,
        default_escalation: list[dict[str, Any]] | None = None,
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        self.ensure_schema()
        cid = "".join(ch for ch in category_id.strip().lower().replace(" ", "_") if ch.isalnum() or ch == "_")[:40]
        if not cid:
            raise ValueError("category_id is required")
        clean_label = label.strip()[:60]
        if not clean_label:
            raise ValueError("label is required")
        prio = default_priority.lower() if default_priority.lower() in VALID_PRIORITIES else "normal"
        # Categories may recommend channels, NEVER silently include phone_call by default
        chans = [c for c in _sanitize_channels(default_channels) if c != "phone_call"] or ["telegram", "desktop", "web"]
        esc = [s for s in _sanitize_escalation_policy(default_escalation or []) if s["channel"] != "phone_call"]
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        builtin_ids = {c["id"] for c in DEFAULT_CATEGORIES}
        is_custom = 0 if cid in builtin_ids else 1
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO pos_reminder_categories
                    (id, label, color_token, default_priority, default_channels_json, default_escalation_json, is_custom, updated_at_ms)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        label = excluded.label,
                        color_token = excluded.color_token,
                        default_priority = excluded.default_priority,
                        default_channels_json = excluded.default_channels_json,
                        default_escalation_json = excluded.default_escalation_json,
                        updated_at_ms = excluded.updated_at_ms
                    """,
                    (cid, clean_label, color_token[:24], prio, _json_dumps(chans), _json_dumps(esc), is_custom, ts),
                )
                conn.commit()
            finally:
                conn.close()
        return next(c for c in self.list_categories() if c["id"] == cid)

    # ── Core CRUD & Lifecycle Operations ──────────────────────────────────────

    def _schedule_reminder_job(
        self,
        reminder: dict[str, Any],
        *,
        run_at_ms: int | None = None,
        escalation_step_idx: int = 0,
        idempotency_suffix: str | None = None,
        now_ms: int | None = None,
    ) -> dict[str, Any] | None:
        target_ms = run_at_ms if run_at_ms is not None else reminder.get("scheduled_at_ms")
        if target_ms is None:
            return None
        if reminder.get("lifecycle_state") in ("draft", "completed", "cancelled", "expired") or reminder.get("muted"):
            return None
        settings = self.get_settings()
        rid = reminder["id"]
        bypass_quiet = (
            reminder.get("reminder_type") == "wake_up"
            or reminder.get("category") == "wake_up"
            or reminder.get("priority") in ("urgent", "critical")
        )
        step_channels = list(reminder.get("channels") or settings["default_channels"])
        esc_steps = reminder.get("escalation_policy") or []
        step_ring_sec: int | None = None
        if esc_steps and 0 <= escalation_step_idx < len(esc_steps):
            step_channels = [esc_steps[escalation_step_idx]["channel"]]
            if esc_steps[escalation_step_idx].get("ring_duration_sec"):
                step_ring_sec = int(esc_steps[escalation_step_idx]["ring_duration_sec"])
        # Phone call never scheduled unless explicitly allowed on reminder AND globally enabled
        if "phone_call" in step_channels and not (reminder.get("allow_phone_call") and settings.get("phone_call_enabled")):
            step_channels = [c for c in step_channels if c != "phone_call"]
            if not step_channels:
                step_channels = ["telegram", "desktop", "web"]

        idemp = (
            f"rem:{rid}:s{escalation_step_idx}:{idempotency_suffix}"
            if idempotency_suffix
            else f"rem:{rid}:s{escalation_step_idx}:{int(target_ms)}"
        )
        payload_data: dict[str, Any] = {
            "reminder_id": rid,
            "title": reminder.get("title") or "Reminder",
            "description": reminder.get("description") or "",
            "task_id": reminder.get("task_id"),
            "event_id": reminder.get("event_id"),
            "category": reminder.get("category") or "personal",
            "priority": reminder.get("priority") or "normal",
            "reminder_type": reminder.get("reminder_type") or "one_time",
            "channels": step_channels,
            "escalation_step_idx": escalation_step_idx,
            "ack_required": bool(reminder.get("ack_required")),
            "allow_phone_call": bool(reminder.get("allow_phone_call")),
            "bypass_quiet_hours": bypass_quiet,
            "offset_minutes": int(reminder.get("offset_minutes") or 0),
            "anchor_scheduled_at_ms": int(reminder.get("scheduled_at_ms") or target_ms),
        }
        if step_ring_sec is not None:
            payload_data["ring_duration_sec"] = step_ring_sec
        res = self.scheduler.schedule_job(
            job_type="reminder",
            entity_id=rid,
            reminder_id=rid,
            run_at_ms=int(target_ms),
            payload=payload_data,
            idempotency_key=idemp,
            rrule=reminder.get("rrule") if escalation_step_idx == 0 else None,
            priority=str(reminder.get("priority") or "normal"),
            max_attempts=int(settings.get("retry_max_attempts") or 4),
            now_ms=now_ms,
            timezone_name=reminder.get("timezone") or settings["timezone"],
            escalation_step_idx=escalation_step_idx,
            misfire_policy="coalesce",
        )
        return res.get("job")

    def create_reminder(
        self,
        *,
        title: str,
        description: str = "",
        scheduled_at: Any = None,
        scheduled_at_ms: int | None = None,
        timezone_name: str | None = None,
        offset_minutes: int = 0,
        task_id: str | None = None,
        event_id: str | None = None,
        entity_type: str | None = None,
        entity_id: str | None = None,
        reminder_type: str = "one_time",
        category: str = "personal",
        priority: str = "normal",
        rrule: str | None = None,
        channels: list[str] | None = None,
        escalation_policy: list[dict[str, Any]] | None = None,
        allow_phone_call: bool = False,
        ack_required: bool | None = None,
        draft: bool = False,
        thread_id: str | None = None,
        owner_user_id: str = "owner",
        source_interface: str = "web",
        idempotency_key: str | None = None,
        metadata: dict[str, Any] | None = None,
        project_id: str | None = None,
        parent_reminder_id: str | None = None,
        location_key: str | None = None,
        context: dict[str, Any] | None = None,
        grouping_key: str | None = None,
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        self.ensure_schema()
        clean_title = (title or "").strip()
        if not clean_title:
            raise ValueError("Reminder title is required.")
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        settings = self.get_settings()
        tz_str = _validate_tz(timezone_name, settings["timezone"])
        sched_ms = scheduled_at_ms if scheduled_at_ms is not None else _parse_datetime_ms(scheduled_at, tz_str)
        norm_rrule = normalize_rrule_string(rrule) if rrule else None
        r_type = reminder_type.strip().lower()
        if r_type not in VALID_REMINDER_TYPES:
            r_type = "recurring" if norm_rrule else "one_time"
        elif norm_rrule and r_type == "one_time":
            r_type = "recurring"
        prio = priority.strip().lower() if priority.strip().lower() in VALID_PRIORITIES else "normal"
        cat = (category or "personal").strip().lower() or "personal"
        chans = _sanitize_channels(channels, settings["default_channels"])
        esc = _sanitize_escalation_policy(escalation_policy if escalation_policy is not None else [])
        # Guardrail: never silently enable phone_call if allow_phone_call is False
        if not allow_phone_call:
            chans = [c for c in chans if c != "phone_call"] or ["telegram", "desktop", "web"]
            esc = [s for s in esc if s["channel"] != "phone_call"]
        needs_ack = bool(ack_required) if ack_required is not None else bool(esc or allow_phone_call or r_type == "wake_up")
        state = "draft" if (draft or sched_ms is None) else "scheduled"
        legacy_status = "scheduled"
        res_entity_type = entity_type or ("task" if task_id else ("event" if event_id else None))
        res_entity_id = entity_id or task_id or event_id
        clean_idemp = idempotency_key.strip() if isinstance(idempotency_key, str) and idempotency_key.strip() else None

        rid = f"rem-{uuid.uuid4().hex[:10]}"
        event: dict[str, Any] | None = None
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                if clean_idemp:
                    existing = conn.execute(
                        f"SELECT {_REMINDER_SELECT_COLS} FROM pos_reminders WHERE idempotency_key = ?",
                        (clean_idemp,),
                    ).fetchone()
                    if existing:
                        conn.commit()
                        return {"ok": True, "deduplicated": True, "reminder": self._row_to_reminder(existing)}

                conn.execute(
                    """
                    INSERT INTO pos_reminders
                    (id, task_id, event_id, scheduled_at_ms, timezone, offset_minutes, status, muted,
                     snoozed_until_ms, delivery_status, created_at_ms, updated_at_ms,
                     title, description, owner_user_id, thread_id, source_interface, entity_type, entity_id,
                     reminder_type, category, priority, lifecycle_state, rrule, recurrence_id, recurrence_paused,
                     exceptions_json, channels_json, escalation_policy_json, allow_phone_call, ack_required,
                     acknowledged_at_ms, acknowledged_via, completed_at_ms, cancelled_at_ms, snooze_count,
                     revision, idempotency_key, last_synced_at_ms, metadata_json,
                     project_id, parent_reminder_id, location_key, context_json, grouping_key)
                    VALUES (?, ?, ?, ?, ?, ?, ?, 0, NULL, 'pending', ?, ?,
                            ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, 0,
                            '[]', ?, ?, ?, ?,
                            NULL, NULL, NULL, NULL, 0,
                            1, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        rid,
                        task_id,
                        event_id,
                        sched_ms,
                        tz_str,
                        int(offset_minutes or 0),
                        legacy_status,
                        ts,
                        ts,
                        clean_title,
                        (description or "").strip(),
                        owner_user_id,
                        thread_id,
                        source_interface,
                        res_entity_type,
                        res_entity_id,
                        r_type,
                        cat,
                        prio,
                        state,
                        norm_rrule,
                        _json_dumps(chans),
                        _json_dumps(esc),
                        1 if allow_phone_call else 0,
                        1 if needs_ack else 0,
                        clean_idemp,
                        ts,
                        _json_dumps(metadata or {}),
                        (project_id or "").strip() or None,
                        (parent_reminder_id or "").strip() or None,
                        (location_key or "").strip().lower() or None,
                        _json_dumps(context or {}),
                        (grouping_key or "").strip() or None,
                    ),
                )
                row = conn.execute(
                    f"SELECT {_REMINDER_SELECT_COLS} FROM pos_reminders WHERE id = ?",
                    (rid,),
                ).fetchone()
                reminder = self._row_to_reminder(row)
                event = self._emit_event(
                    conn,
                    reminder_id=rid,
                    event_type="created",
                    source_interface=source_interface,
                    actor=owner_user_id,
                    revision=1,
                    payload={"reminder": reminder},
                    ts_ms=ts,
                )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

        scheduled_job = self._schedule_reminder_job(reminder, now_ms=ts)
        if event:
            self._notify_listeners(event)
        return {
            "ok": True,
            "deduplicated": False,
            "reminder": reminder,
            "scheduled_job": scheduled_job,
            "event": event,
        }

    def get_reminder(
        self,
        reminder_id: str,
        *,
        include_attempts: bool = False,
        include_events: bool = False,
    ) -> dict[str, Any] | None:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    f"SELECT {_REMINDER_SELECT_COLS} FROM pos_reminders WHERE id = ?",
                    (reminder_id,),
                ).fetchone()
                if not row:
                    return None
                rem = self._row_to_reminder(row)
                if include_attempts:
                    rem["attempts"] = self._list_attempts_conn(conn, reminder_id)
                if include_events:
                    rem["history"] = self._list_events_for_reminder_conn(conn, reminder_id)
                return rem
            finally:
                conn.close()

    def _list_attempts_conn(self, conn: sqlite3.Connection, reminder_id: str, limit: int = 50) -> list[dict[str, Any]]:
        rows = conn.execute(
            """
            SELECT id, reminder_id, job_id, escalation_step_idx, channel, scheduled_at_ms,
                   attempted_at_ms, completed_at_ms, provider, provider_ref, provider_status,
                   result, failure_reason, retry_count, cost_estimate_usd, acked_at_ms, metadata_json
            FROM pos_reminder_attempts
            WHERE reminder_id = ?
            ORDER BY attempted_at_ms DESC LIMIT ?
            """,
            (reminder_id, limit),
        ).fetchall()
        return [
            {
                "id": r[0],
                "reminder_id": r[1],
                "job_id": r[2],
                "escalation_step_idx": int(r[3] or 0),
                "channel": r[4],
                "scheduled_at_ms": r[5],
                "attempted_at_ms": r[6],
                "completed_at_ms": r[7],
                "provider": r[8],
                "provider_ref": r[9],
                "provider_status": r[10],
                "result": r[11],
                "failure_reason": r[12],
                "retry_count": int(r[13] or 0),
                "cost_estimate_usd": r[14],
                "acked_at_ms": r[15],
                "metadata": _json_loads(r[16], {}),
            }
            for r in rows
        ]

    def _list_events_for_reminder_conn(self, conn: sqlite3.Connection, reminder_id: str, limit: int = 50) -> list[dict[str, Any]]:
        rows = conn.execute(
            """
            SELECT seq, event_id, reminder_id, event_type, source_interface, actor, revision, payload_json, created_at_ms
            FROM pos_reminder_events
            WHERE reminder_id = ?
            ORDER BY seq DESC LIMIT ?
            """,
            (reminder_id, limit),
        ).fetchall()
        return [
            {
                "seq": r[0],
                "event_id": r[1],
                "reminder_id": r[2],
                "event_type": r[3],
                "source_interface": r[4],
                "actor": r[5],
                "revision": r[6],
                "payload": _json_loads(r[7], {}),
                "created_at_ms": r[8],
            }
            for r in rows
        ]

    def list_reminders(
        self,
        *,
        view: str = "all",
        category: str | None = None,
        priority: str | None = None,
        channel: str | None = None,
        task_id: str | None = None,
        event_id: str | None = None,
        q: str | None = None,
        include_muted: bool = True,
        page: int = 1,
        page_size: int = 25,
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        self.ensure_schema()
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        due_window_ms = 15 * 60_000

        def _matches_tuple(st: str, sched: int | None, rrule: str | None, deliv: str, muted: bool, v: str) -> bool:
            if v == "active":
                return st in ACTIVE_LIFECYCLE_STATES and not muted
            if v == "upcoming":
                return st in ("scheduled", "snoozed") and not muted and (sched is None or sched > ts + due_window_ms)
            if v == "due":
                return (
                    st in ("due", "notification_pending", "notified", "escalating", "partially_delivered")
                    or (st in ("scheduled", "snoozed") and not muted and sched is not None and ts - due_window_ms <= sched <= ts + due_window_ms)
                )
            if v == "overdue":
                return st in ("scheduled", "snoozed", "due", "notified", "escalating") and not muted and sched is not None and sched < ts - due_window_ms
            if v == "snoozed":
                return st == "snoozed"
            if v == "completed":
                return st in ("completed", "acknowledged")
            if v == "recurring":
                return bool(rrule) and st != "cancelled"
            if v == "failed":
                return st in ("delivery_failed", "partially_delivered") or deliv == "failed"
            if v == "history":
                return st in TERMINAL_LIFECYCLE_STATES
            return True

        with self._lock:
            conn = self._connect()
            try:
                # Fast lightweight scan for counts across all views (avoids JSON deserialization on 5k+ rows)
                meta_rows = conn.execute(
                    "SELECT lifecycle_state, scheduled_at_ms, rrule, delivery_status, muted FROM pos_reminders"
                ).fetchall()
                counts: dict[str, int] = {
                    v: 0
                    for v in (
                        "all",
                        "active",
                        "upcoming",
                        "due",
                        "overdue",
                        "attention",
                        "snoozed",
                        "recurring",
                        "completed",
                        "failed",
                        "history",
                    )
                }
                for st_r, sched_r, rrule_r, deliv_r, muted_r in meta_rows:
                    st_s = str(st_r or "scheduled")
                    deliv_s = str(deliv_r or "pending")
                    muted_b = bool(muted_r)
                    counts["all"] += 1
                    is_due = _matches_tuple(st_s, sched_r, rrule_r, deliv_s, muted_b, "due")
                    is_overdue = _matches_tuple(st_s, sched_r, rrule_r, deliv_s, muted_b, "overdue")
                    if is_due:
                        counts["due"] += 1
                    if is_overdue:
                        counts["overdue"] += 1
                    if is_due or is_overdue:
                        counts["attention"] += 1
                    for vk in ("active", "upcoming", "snoozed", "recurring", "completed", "failed", "history"):
                        if _matches_tuple(st_s, sched_r, rrule_r, deliv_s, muted_b, vk):
                            counts[vk] += 1

                # Push selective predicates into SQL to keep large-queue queries fast
                sql_where: list[str] = []
                sql_params: list[Any] = []
                if not include_muted:
                    sql_where.append("muted = 0 AND lifecycle_state != 'cancelled'")
                if category:
                    sql_where.append("category = ?")
                    sql_params.append(category.strip().lower())
                if priority:
                    sql_where.append("priority = ?")
                    sql_params.append(priority.strip().lower())
                if task_id:
                    sql_where.append("task_id = ?")
                    sql_params.append(task_id)
                if event_id:
                    sql_where.append("event_id = ?")
                    sql_params.append(event_id)
                if view == "active":
                    sql_where.append("muted = 0 AND lifecycle_state IN ('scheduled','due','notification_pending','notified','snoozed','escalating','partially_delivered','delivery_failed')")
                elif view == "snoozed":
                    sql_where.append("lifecycle_state = 'snoozed'")
                elif view == "completed":
                    sql_where.append("lifecycle_state IN ('completed','acknowledged')")
                elif view == "history":
                    sql_where.append("lifecycle_state IN ('acknowledged','completed','cancelled','expired')")
                elif view == "recurring":
                    sql_where.append("rrule IS NOT NULL AND rrule != '' AND lifecycle_state != 'cancelled'")
                elif view == "failed":
                    sql_where.append("(lifecycle_state IN ('delivery_failed','partially_delivered') OR delivery_status = 'failed')")

                where_clause = f"WHERE {' AND '.join(sql_where)}" if sql_where else ""
                rows = conn.execute(
                    f"SELECT {_REMINDER_SELECT_COLS} FROM pos_reminders {where_clause} ORDER BY COALESCE(scheduled_at_ms, created_at_ms) ASC",
                    tuple(sql_params),
                ).fetchall()
            finally:
                conn.close()

        filtered = [self._row_to_reminder(r) for r in rows]
        if view in ("upcoming", "due", "overdue"):
            filtered = [
                it
                for it in filtered
                if _matches_tuple(
                    it["lifecycle_state"],
                    it.get("scheduled_at_ms"),
                    it.get("rrule"),
                    str(it.get("delivery_status") or "pending"),
                    bool(it.get("muted")),
                    view,
                )
            ]
        if channel:
            ch = channel.strip().lower()
            filtered = [it for it in filtered if ch in (it.get("channels") or [])]
        if q and q.strip():
            needle = q.strip().lower()
            filtered = [
                it for it in filtered
                if needle in (it.get("title") or "").lower() or needle in (it.get("description") or "").lower()
            ]

        p_size = max(1, min(200, int(page_size)))
        total = len(filtered)
        total_pages = max(1, (total + p_size - 1) // p_size)
        cur_page = max(1, min(total_pages, int(page)))
        start = (cur_page - 1) * p_size
        page_items = filtered[start : start + p_size]
        return {
            "ok": True,
            "view": view,
            "items": page_items,
            "total": total,
            "page": cur_page,
            "page_size": p_size,
            "total_pages": total_pages,
            "counts": counts,
            "latest_seq": self.get_latest_event_seq(),
        }

    def update_reminder(
        self,
        reminder_id: str,
        patch: dict[str, Any],
        *,
        expected_revision: int | None = None,
        source_interface: str = "web",
        actor: str = "owner",
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        self.ensure_schema()
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        reschedule_needed = False
        event_type = "updated"
        event: dict[str, Any]
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute(
                    f"SELECT {_REMINDER_SELECT_COLS} FROM pos_reminders WHERE id = ?",
                    (reminder_id,),
                ).fetchone()
                if not row:
                    conn.rollback()
                    raise KeyError(f"Reminder '{reminder_id}' not found.")
                current = self._row_to_reminder(row)
                if expected_revision is not None and int(expected_revision) != int(current["revision"]):
                    conn.rollback()
                    raise RevisionConflictError(reminder_id, int(expected_revision), current)

                tz_str = _validate_tz(patch.get("timezone"), current["timezone"])
                new_title = str(patch["title"]).strip() if "title" in patch and patch["title"] is not None else current["title"]
                if not new_title:
                    conn.rollback()
                    raise ValueError("Reminder title cannot be empty.")
                new_desc = str(patch["description"]).strip() if "description" in patch and patch["description"] is not None else current["description"]
                new_sched = current["scheduled_at_ms"]
                if "scheduled_at_ms" in patch:
                    new_sched = int(patch["scheduled_at_ms"]) if patch["scheduled_at_ms"] is not None else None
                elif "scheduled_at" in patch:
                    new_sched = _parse_datetime_ms(patch["scheduled_at"], tz_str)
                if new_sched != current["scheduled_at_ms"] or tz_str != current["timezone"]:
                    reschedule_needed = True
                    event_type = "rescheduled"

                new_rrule = current["rrule"]
                if "rrule" in patch:
                    new_rrule = normalize_rrule_string(patch["rrule"]) if patch["rrule"] else None
                    reschedule_needed = True
                new_prio = (
                    str(patch["priority"]).lower()
                    if "priority" in patch and str(patch["priority"]).lower() in VALID_PRIORITIES
                    else current["priority"]
                )
                new_cat = str(patch.get("category") or current["category"]).strip().lower()
                new_type = (
                    str(patch["reminder_type"]).lower()
                    if "reminder_type" in patch and str(patch["reminder_type"]).lower() in VALID_REMINDER_TYPES
                    else current["reminder_type"]
                )
                new_allow_call = bool(patch.get("allow_phone_call", current["allow_phone_call"]))
                new_channels = (
                    _sanitize_channels(patch["channels"])
                    if "channels" in patch
                    else list(current["channels"])
                )
                new_esc = (
                    _sanitize_escalation_policy(patch["escalation_policy"])
                    if "escalation_policy" in patch
                    else list(current["escalation_policy"])
                )
                if not new_allow_call:
                    new_channels = [c for c in new_channels if c != "phone_call"] or ["telegram", "desktop", "web"]
                    new_esc = [s for s in new_esc if s["channel"] != "phone_call"]
                if (
                    new_channels != current["channels"]
                    or new_esc != current["escalation_policy"]
                    or new_prio != current["priority"]
                    or new_type != current["reminder_type"]
                    or new_cat != current["category"]
                    or new_allow_call != current["allow_phone_call"]
                ):
                    reschedule_needed = True
                new_muted = bool(patch["muted"]) if "muted" in patch and patch["muted"] is not None else bool(current["muted"])
                mute_changed = new_muted != bool(current["muted"])
                if mute_changed:
                    reschedule_needed = True
                new_legacy_status = "muted" if new_muted else ("scheduled" if current["status"] == "muted" else current["status"])
                new_ack_req = bool(patch.get("ack_required", current["ack_required"]))
                new_state = current["lifecycle_state"]
                if new_state == "draft" and new_sched is not None and not patch.get("draft"):
                    new_state = "scheduled"
                    reschedule_needed = True
                elif reschedule_needed and new_state in ("notified", "delivery_failed", "snoozed", "expired"):
                    new_state = "scheduled"

                new_rev = int(current["revision"]) + 1
                new_meta = dict(current["metadata"])
                if isinstance(patch.get("metadata"), dict):
                    is_trusted_source = source_interface in ("system", "scheduler", "telegram")
                    for mk, mv in patch["metadata"].items():
                        if not is_trusted_source and mk in _RESERVED_METADATA_KEYS:
                            continue
                        new_meta[mk] = mv
                if event_type == "rescheduled":
                    new_meta.pop("active_notification_dismissed", None)
                    new_meta["last_action"] = "rescheduled"
                    new_meta["last_action_at_ms"] = ts
                    new_meta["last_action_via"] = source_interface

                new_project_id = patch["project_id"] if "project_id" in patch else current.get("project_id")
                new_parent_id = patch["parent_reminder_id"] if "parent_reminder_id" in patch else current.get("parent_reminder_id")
                new_loc_key = patch["location_key"] if "location_key" in patch else current.get("location_key")
                new_context = dict(current.get("context") or {})
                if isinstance(patch.get("context"), dict):
                    new_context.update(patch["context"])
                new_group_key = patch["grouping_key"] if "grouping_key" in patch else current.get("grouping_key")

                conn.execute(
                    """
                    UPDATE pos_reminders
                    SET title = ?, description = ?, scheduled_at_ms = ?, timezone = ?,
                        status = ?, muted = ?,
                        reminder_type = ?, category = ?, priority = ?, lifecycle_state = ?,
                        rrule = ?, channels_json = ?, escalation_policy_json = ?,
                        allow_phone_call = ?, ack_required = ?, revision = ?,
                        updated_at_ms = ?, last_synced_at_ms = ?, metadata_json = ?,
                        project_id = ?, parent_reminder_id = ?, location_key = ?,
                        context_json = ?, grouping_key = ?
                    WHERE id = ?
                    """,
                    (
                        new_title,
                        new_desc,
                        new_sched,
                        tz_str,
                        new_legacy_status,
                        1 if new_muted else 0,
                        new_type,
                        new_cat,
                        new_prio,
                        new_state,
                        new_rrule,
                        _json_dumps(new_channels),
                        _json_dumps(new_esc),
                        1 if new_allow_call else 0,
                        1 if new_ack_req else 0,
                        new_rev,
                        ts,
                        ts,
                        _json_dumps(new_meta),
                        new_project_id,
                        new_parent_id,
                        new_loc_key,
                        _json_dumps(new_context),
                        new_group_key,
                        reminder_id,
                    ),
                )
                updated_row = conn.execute(
                    f"SELECT {_REMINDER_SELECT_COLS} FROM pos_reminders WHERE id = ?",
                    (reminder_id,),
                ).fetchone()
                updated = self._row_to_reminder(updated_row)
                event = self._emit_event(
                    conn,
                    reminder_id=reminder_id,
                    event_type="muted" if (mute_changed and new_muted) else event_type,
                    source_interface=source_interface,
                    actor=actor,
                    revision=new_rev,
                    payload={"reminder": updated},
                    ts_ms=ts,
                )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

        scheduled_job = None
        if reschedule_needed and updated["muted"]:
            self.scheduler.cancel_jobs_for_reminder(reminder_id, now_ms=ts)
        elif reschedule_needed and updated["lifecycle_state"] not in TERMINAL_LIFECYCLE_STATES:
            self.scheduler.cancel_jobs_for_reminder(reminder_id, now_ms=ts)
            scheduled_job = self._schedule_reminder_job(
                updated,
                idempotency_suffix=f"rev{updated['revision']}",
                now_ms=ts,
            )
        self._notify_listeners(event)
        return {"ok": True, "reminder": updated, "scheduled_job": scheduled_job, "event": event}

    def _check_action_dedup(self, conn: sqlite3.Connection, idempotency_key: str | None) -> dict[str, Any] | None:
        key = (idempotency_key or "").strip()
        if not key:
            return None
        row = conn.execute(
            "SELECT result_json FROM pos_reminder_action_dedup WHERE idempotency_key = ?",
            (key,),
        ).fetchone()
        if not row:
            return None
        parsed = _json_loads(row[0], None)
        if isinstance(parsed, dict):
            return {**parsed, "deduplicated": True}
        return None

    def _record_action_dedup(
        self,
        conn: sqlite3.Connection,
        idempotency_key: str | None,
        reminder_id: str,
        action: str,
        result: dict[str, Any],
        ts_ms: int,
    ) -> None:
        key = (idempotency_key or "").strip()
        if not key:
            return
        conn.execute(
            """
            INSERT OR IGNORE INTO pos_reminder_action_dedup
            (idempotency_key, reminder_id, action, result_json, created_at_ms)
            VALUES (?, ?, ?, ?, ?)
            """,
            (key, reminder_id, action, _json_dumps(result), ts_ms),
        )

    def attach_event_fabric(self, event_fabric: Any) -> None:
        """Attach the shared AOI Event Fabric so reminder actions emit canonical lifecycle events."""
        self._event_fabric = event_fabric

    def _emit_to_fabric(self, event_dict: dict[str, Any]) -> None:
        ef = getattr(self, "_event_fabric", None)
        if ef is None:
            return
        et_map = {
            "created": "reminder.created",
            "updated": "reminder.updated",
            "completed": "reminder.completed",
            "acknowledged": "reminder.acknowledged",
            "dismissed": "reminder.dismissed",
            "snoozed": "reminder.snoozed",
            "rescheduled": "reminder.rescheduled",
            "cancelled": "reminder.cancelled",
            "undone": "reminder.undone",
        }
        mapped = et_map.get(str(event_dict.get("event_type") or ""))
        rid = str(event_dict.get("reminder_id") or "")
        if not mapped or not rid:
            return
        rem = (event_dict.get("payload") or {}).get("reminder") or {}
        try:
            ef.publish(
                event_type=mapped,
                source=str(event_dict.get("source_interface") or "reminders"),
                entity_type="reminder",
                entity_id=rid,
                actor=str(event_dict.get("actor") or "owner"),
                revision=int(event_dict.get("revision") or 1),
                context={
                    "title": rem.get("title") or rid,
                    "priority": rem.get("priority"),
                    "lifecycle_state": rem.get("lifecycle_state"),
                },
                provenance={"kind": "canonical", "verified": True},
                occurred_at_ms=int(event_dict.get("created_at_ms") or time.time() * 1000),
            )
        except Exception:
            pass

    def undo_reminder_action(
        self,
        reminder_id: str,
        *,
        previous_state: str,
        expected_revision: int | None = None,
        window_ms: int = 10_000,
        via: str = "web",
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        """Safely undo an accidental recent Done or Dismiss within the grace window."""
        self.ensure_schema()
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        safe_prev = previous_state if previous_state in ("scheduled", "due", "notified", "escalating", "snoozed") else "due"
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute(
                    f"SELECT {_REMINDER_SELECT_COLS} FROM pos_reminders WHERE id = ?",
                    (reminder_id,),
                ).fetchone()
                if not row:
                    conn.rollback()
                    raise KeyError(f"Reminder '{reminder_id}' not found.")
                current = self._row_to_reminder(row)
                if expected_revision is not None and int(expected_revision) != int(current["revision"]):
                    conn.rollback()
                    raise RevisionConflictError(reminder_id, int(expected_revision), current)
                last_at = int((current.get("metadata") or {}).get("last_action_at_ms") or current["updated_at_ms"])
                if ts - last_at > max(5_000, int(window_ms)):
                    conn.rollback()
                    raise ValueError("Undo grace window expired.")
                meta = dict(current.get("metadata") or {})
                meta.pop("active_notification_dismissed", None)
                meta["last_action"] = "undone"
                meta["last_action_at_ms"] = ts
                meta["last_action_via"] = via
                new_rev = int(current["revision"]) + 1
                conn.execute(
                    """
                    UPDATE pos_reminders
                    SET lifecycle_state = ?, completed_at_ms = NULL, acknowledged_at_ms = NULL,
                        acknowledged_via = NULL, delivery_status = 'pending',
                        revision = ?, updated_at_ms = ?, last_synced_at_ms = ?, metadata_json = ?
                    WHERE id = ?
                    """,
                    (safe_prev, new_rev, ts, ts, _json_dumps(meta), reminder_id),
                )
                updated = self._row_to_reminder(
                    conn.execute(
                        f"SELECT {_REMINDER_SELECT_COLS} FROM pos_reminders WHERE id = ?",
                        (reminder_id,),
                    ).fetchone()
                )
                event = self._emit_event(
                    conn,
                    reminder_id=reminder_id,
                    event_type="undone",
                    source_interface=via,
                    actor="owner",
                    revision=new_rev,
                    payload={"reminder": updated, "restored_state": safe_prev},
                    ts_ms=ts,
                )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()
        self._notify_listeners(event)
        return {"ok": True, "reminder": updated, "event": event}

    def set_presentation_override(
        self,
        reminder_id: str,
        override: dict[str, Any],
        *,
        via: str = "web",
    ) -> dict[str, Any]:
        """Set validated per-reminder visual/sound override without altering global defaults."""
        self.ensure_schema()
        allowed_motion = {"default", "none", "fade", "slide", "pulse", "shake_medium", "shake_strong"}
        allowed_sound = {"default", "none", "soft", "chime", "alert", "urgent"}
        clean: dict[str, Any] = {}
        if "motion_profile" in override and str(override["motion_profile"]) in allowed_motion:
            if override["motion_profile"] != "default":
                clean["motion_profile"] = str(override["motion_profile"])
        if "sound_cue" in override and str(override["sound_cue"]) in allowed_sound:
            if override["sound_cue"] != "default":
                clean["sound_cue"] = str(override["sound_cue"])
        if "silent" in override:
            clean["silent"] = bool(override["silent"])
        if "shake_repeats" in override and isinstance(override["shake_repeats"], int):
            clean["shake_repeats"] = max(0, min(4, override["shake_repeats"]))
        ts = int(time.time() * 1000)
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    f"SELECT {_REMINDER_SELECT_COLS} FROM pos_reminders WHERE id = ?",
                    (reminder_id,),
                ).fetchone()
                if not row:
                    raise KeyError(f"Reminder '{reminder_id}' not found.")
                current = self._row_to_reminder(row)
                meta = dict(current.get("metadata") or {})
                if clean:
                    meta["presentation_override"] = clean
                else:
                    meta.pop("presentation_override", None)
                new_rev = int(current["revision"]) + 1
                conn.execute(
                    "UPDATE pos_reminders SET metadata_json = ?, revision = ?, updated_at_ms = ? WHERE id = ?",
                    (_json_dumps(meta), new_rev, ts, reminder_id),
                )
                updated = self._row_to_reminder(
                    conn.execute(
                        f"SELECT {_REMINDER_SELECT_COLS} FROM pos_reminders WHERE id = ?",
                        (reminder_id,),
                    ).fetchone()
                )
                event = self._emit_event(
                    conn,
                    reminder_id=reminder_id,
                    event_type="updated",
                    source_interface=via,
                    actor="owner",
                    revision=new_rev,
                    payload={"reminder": updated, "presentation_override": clean},
                    ts_ms=ts,
                )
                conn.commit()
            finally:
                conn.close()
        self._notify_listeners(event)
        return {"ok": True, "reminder": updated, "presentation_override": clean}

    def get_missed_while_away(self, *, since_ms: int, now_ms: int | None = None) -> dict[str, Any]:
        """Return one compact grouped summary of reminders missed since `since_ms` with CURRENT canonical state."""
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        listed = self.list_reminders(view="all", page_size=200)
        items = listed.get("items") or []
        missed = []
        for rem in items:
            sched = rem.get("scheduled_at_ms")
            if not isinstance(sched, (int, float)):
                continue
            if int(since_ms) <= int(sched) <= ts:
                state = str(rem.get("lifecycle_state") or "")
                if state in ("due", "notified", "escalating", "partially_delivered", "delivery_failed", "snoozed", "acknowledged"):
                    missed.append({
                        "id": rem["id"],
                        "title": rem["title"],
                        "priority": rem["priority"],
                        "lifecycle_state": state,
                        "scheduled_at_ms": int(sched),
                        "actionable": bool((rem.get("notification_presentation") or {}).get("actionable", False)),
                    })
        rank = {"critical": 4, "urgent": 3, "high": 2, "normal": 1, "low": 0}
        missed.sort(key=lambda x: (-rank.get(str(x["priority"]), 0), x["scheduled_at_ms"]))
        return {
            "ok": True,
            "since_ms": int(since_ms),
            "checked_at_ms": ts,
            "total": len(missed),
            "critical_count": sum(1 for x in missed if x["priority"] in ("critical", "urgent")),
            "items": missed[:15],
        }

    def record_telegram_message_ref(
        self,
        reminder_id: str,
        *,
        message_id: int | str,
        step_idx: int = 0,
        is_bundle: bool = False,
        bundle_id: str | None = None,
    ) -> None:
        """Persist Telegram message reference (including grouped bundles) so future edits invalidate stale buttons."""
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute(
                    "SELECT metadata_json FROM pos_reminders WHERE id = ?",
                    (reminder_id,),
                ).fetchone()
                if not row:
                    return
                meta = _json_loads(row[0], {})
                meta["telegram_message_id"] = message_id
                meta["telegram_last_step_idx"] = int(step_idx)
                if is_bundle:
                    meta["telegram_is_bundle"] = True
                    if bundle_id:
                        meta["telegram_bundle_id"] = bundle_id
                cd = dict(meta.get("channel_delivery") or {})
                cd["telegram"] = "delivered"
                meta["channel_delivery"] = cd
                conn.execute(
                    "UPDATE pos_reminders SET metadata_json = ? WHERE id = ?",
                    (_json_dumps(meta), reminder_id),
                )
                conn.commit()
            finally:
                conn.close()

    def record_telegram_edit_status(self, reminder_id: str, *, ok: bool, detail: str = "") -> None:
        """Record latest Telegram edit-in-place health without modifying lifecycle state or revision."""
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute("SELECT metadata_json FROM pos_reminders WHERE id = ?", (reminder_id,)).fetchone()
                if not row:
                    return
                meta = _json_loads(row[0], {})
                meta["telegram_last_edit_status"] = "ok" if ok else "failed"
                meta["telegram_last_edit_detail"] = str(detail or "")[:160]
                meta["telegram_last_edit_at_ms"] = int(time.time() * 1000)
                conn.execute("UPDATE pos_reminders SET metadata_json = ? WHERE id = ?", (_json_dumps(meta), reminder_id))
                conn.commit()
            finally:
                conn.close()

    def acknowledge_reminder(
        self,
        reminder_id: str,
        *,
        via: str = "web",
        actor: str = "owner",
        expected_revision: int | None = None,
        idempotency_key: str | None = None,
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        """Acknowledge a reminder and immediately halt any pending retries or escalation steps.

        For active recurring reminders, acknowledging stops the current occurrence's escalation
        and advances the reminder cleanly to its next scheduled occurrence without destroying
        the recurring series.
        """
        self.ensure_schema()
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        next_occurrence_ms: int | None = None
        event: dict[str, Any]
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                dup = self._check_action_dedup(conn, idempotency_key)
                if dup is not None:
                    conn.commit()
                    return dup
                row = conn.execute(
                    f"SELECT {_REMINDER_SELECT_COLS} FROM pos_reminders WHERE id = ?",
                    (reminder_id,),
                ).fetchone()
                if not row:
                    conn.rollback()
                    raise KeyError(f"Reminder '{reminder_id}' not found.")
                current = self._row_to_reminder(row)
                if expected_revision is not None and int(expected_revision) != int(current["revision"]):
                    conn.rollback()
                    raise RevisionConflictError(reminder_id, int(expected_revision), current)
                if current["lifecycle_state"] in ("completed", "cancelled"):
                    conn.commit()
                    return {"ok": True, "already_resolved": True, "reminder": current, "cancelled_jobs": 0}
                if current["lifecycle_state"] == "acknowledged" and not current.get("rrule"):
                    conn.commit()
                    return {"ok": True, "already_resolved": True, "reminder": current, "cancelled_jobs": 0}
                new_rev = int(current["revision"]) + 1
                meta = dict(current.get("metadata") or {})
                meta["last_action"] = "acknowledged"
                meta["last_action_at_ms"] = ts
                meta["last_action_via"] = via
                meta["active_notification_dismissed"] = True

                if current.get("rrule") and not current.get("recurrence_paused"):
                    meta_next = (current.get("metadata") or {}).get("next_occurrence_ms")
                    if isinstance(meta_next, (int, float)) and int(meta_next) > ts:
                        next_occurrence_ms = int(meta_next)
                    elif current.get("scheduled_at_ms") is not None:
                        next_occurrence_ms = compute_next_occurrence_ms(
                            int(current["scheduled_at_ms"]),
                            current["rrule"],
                            tz=current["timezone"],
                            skipped_dates=current.get("exceptions") or [],
                            after_ms=max(ts, int(current["scheduled_at_ms"])),
                            misfire_policy="coalesce",
                        )

                if next_occurrence_ms is not None:
                    meta.pop("active_notification_dismissed", None)
                    conn.execute(
                        """
                        UPDATE pos_reminders
                        SET lifecycle_state = 'scheduled', delivery_status = 'acknowledged',
                            scheduled_at_ms = ?, snoozed_until_ms = NULL,
                            acknowledged_at_ms = ?, acknowledged_via = ?, revision = ?,
                            updated_at_ms = ?, last_synced_at_ms = ?, metadata_json = ?
                        WHERE id = ?
                        """,
                        (next_occurrence_ms, ts, via, new_rev, ts, ts, _json_dumps(meta), reminder_id),
                    )
                else:
                    conn.execute(
                        """
                        UPDATE pos_reminders
                        SET lifecycle_state = 'acknowledged', delivery_status = 'acknowledged',
                            acknowledged_at_ms = ?, acknowledged_via = ?, revision = ?,
                            updated_at_ms = ?, last_synced_at_ms = ?, metadata_json = ?
                        WHERE id = ?
                        """,
                        (ts, via, new_rev, ts, ts, _json_dumps(meta), reminder_id),
                    )
                conn.execute(
                    """
                    UPDATE pos_reminder_attempts
                    SET acked_at_ms = ?
                    WHERE reminder_id = ? AND acked_at_ms IS NULL
                    """,
                    (ts, reminder_id),
                )
                updated = self._row_to_reminder(
                    conn.execute(
                        f"SELECT {_REMINDER_SELECT_COLS} FROM pos_reminders WHERE id = ?",
                        (reminder_id,),
                    ).fetchone()
                )
                event = self._emit_event(
                    conn,
                    reminder_id=reminder_id,
                    event_type="acknowledged",
                    source_interface=via,
                    actor=actor,
                    revision=new_rev,
                    payload={
                        "reminder": updated,
                        "via": via,
                        "next_occurrence_ms": next_occurrence_ms,
                        "recurring_preserved": next_occurrence_ms is not None,
                    },
                    ts_ms=ts,
                )
                self._record_action_dedup(
                    conn,
                    idempotency_key,
                    reminder_id,
                    "ack",
                    {"ok": True, "reminder": updated, "next_occurrence_ms": next_occurrence_ms, "event": event},
                    ts,
                )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

        scheduled_job = None
        if next_occurrence_ms is not None:
            cancelled_jobs = self.scheduler.cancel_occurrence_jobs_for_reminder(
                reminder_id,
                preserve_future_after_ms=ts,
                now_ms=ts,
            )
            if not self.scheduler.has_queued_job_for_reminder(
                reminder_id,
                min_run_at_ms=ts + 1,
                escalation_step_idx=0,
            ):
                scheduled_job = self._schedule_reminder_job(
                    updated,
                    run_at_ms=next_occurrence_ms,
                    idempotency_suffix=f"rec_ack_{next_occurrence_ms}",
                    now_ms=ts,
                )
        else:
            cancelled_jobs = self.scheduler.cancel_jobs_for_reminder(reminder_id, now_ms=ts)
        self._run_resolve_hooks(reminder_id)
        self._notify_listeners(event)
        return {
            "ok": True,
            "reminder": updated,
            "cancelled_jobs": cancelled_jobs,
            "next_occurrence_ms": next_occurrence_ms,
            "scheduled_job": scheduled_job,
            "event": event,
        }

    def dismiss_reminder(
        self,
        reminder_id: str,
        *,
        via: str = "web",
        actor: str = "owner",
        expected_revision: int | None = None,
        idempotency_key: str | None = None,
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        """Dismiss the active notification across all platforms without deleting future recurring occurrences."""
        self.ensure_schema()
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        next_occurrence_ms: int | None = None
        event: dict[str, Any]
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                dup = self._check_action_dedup(conn, idempotency_key)
                if dup is not None:
                    conn.commit()
                    return dup
                row = conn.execute(
                    f"SELECT {_REMINDER_SELECT_COLS} FROM pos_reminders WHERE id = ?",
                    (reminder_id,),
                ).fetchone()
                if not row:
                    conn.rollback()
                    raise KeyError(f"Reminder '{reminder_id}' not found.")
                current = self._row_to_reminder(row)
                if expected_revision is not None and int(expected_revision) != int(current["revision"]):
                    conn.rollback()
                    raise RevisionConflictError(reminder_id, int(expected_revision), current)
                if current["lifecycle_state"] in ("completed", "cancelled"):
                    conn.commit()
                    return {"ok": True, "already_resolved": True, "reminder": current, "cancelled_jobs": 0}
                new_rev = int(current["revision"]) + 1
                meta = dict(current.get("metadata") or {})
                meta["active_notification_dismissed"] = True
                meta["dismissed_at_ms"] = ts
                meta["dismissed_via"] = via
                meta["last_action"] = "dismissed"
                meta["last_action_at_ms"] = ts
                meta["last_action_via"] = via

                if current.get("rrule") and not current.get("recurrence_paused") and current.get("scheduled_at_ms"):
                    meta_next = meta.get("next_occurrence_ms")
                    if isinstance(meta_next, (int, float)) and int(meta_next) > ts:
                        next_occurrence_ms = int(meta_next)
                    else:
                        next_occurrence_ms = compute_next_occurrence_ms(
                            int(current["scheduled_at_ms"]),
                            current["rrule"],
                            tz=current["timezone"],
                            skipped_dates=current.get("exceptions") or [],
                            after_ms=max(ts, int(current["scheduled_at_ms"])),
                            misfire_policy="coalesce",
                        )

                if next_occurrence_ms is not None:
                    meta.pop("active_notification_dismissed", None)
                    conn.execute(
                        """
                        UPDATE pos_reminders
                        SET lifecycle_state = 'scheduled', delivery_status = 'dismissed',
                            scheduled_at_ms = ?, snoozed_until_ms = NULL,
                            acknowledged_at_ms = ?, acknowledged_via = ?, revision = ?,
                            updated_at_ms = ?, last_synced_at_ms = ?, metadata_json = ?
                        WHERE id = ?
                        """,
                        (next_occurrence_ms, ts, via, new_rev, ts, ts, _json_dumps(meta), reminder_id),
                    )
                else:
                    conn.execute(
                        """
                        UPDATE pos_reminders
                        SET lifecycle_state = 'acknowledged', delivery_status = 'dismissed',
                            acknowledged_at_ms = COALESCE(acknowledged_at_ms, ?),
                            acknowledged_via = COALESCE(acknowledged_via, ?),
                            revision = ?, updated_at_ms = ?, last_synced_at_ms = ?, metadata_json = ?
                        WHERE id = ?
                        """,
                        (ts, via, new_rev, ts, ts, _json_dumps(meta), reminder_id),
                    )
                updated = self._row_to_reminder(
                    conn.execute(
                        f"SELECT {_REMINDER_SELECT_COLS} FROM pos_reminders WHERE id = ?",
                        (reminder_id,),
                    ).fetchone()
                )
                event = self._emit_event(
                    conn,
                    reminder_id=reminder_id,
                    event_type="dismissed",
                    source_interface=via,
                    actor=actor,
                    revision=new_rev,
                    payload={"reminder": updated, "via": via, "next_occurrence_ms": next_occurrence_ms},
                    ts_ms=ts,
                )
                self._record_action_dedup(
                    conn,
                    idempotency_key,
                    reminder_id,
                    "dismiss",
                    {"ok": True, "reminder": updated, "next_occurrence_ms": next_occurrence_ms, "event": event},
                    ts,
                )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

        scheduled_job = None
        if next_occurrence_ms is not None:
            cancelled_jobs = self.scheduler.cancel_occurrence_jobs_for_reminder(
                reminder_id, preserve_future_after_ms=ts, now_ms=ts
            )
            if not self.scheduler.has_queued_job_for_reminder(reminder_id, min_run_at_ms=ts + 1, escalation_step_idx=0):
                scheduled_job = self._schedule_reminder_job(
                    updated, run_at_ms=next_occurrence_ms, idempotency_suffix=f"rec_dis_{next_occurrence_ms}", now_ms=ts
                )
        else:
            cancelled_jobs = self.scheduler.cancel_jobs_for_reminder(reminder_id, now_ms=ts)
        self._run_resolve_hooks(reminder_id)
        self._notify_listeners(event)
        return {
            "ok": True,
            "reminder": updated,
            "cancelled_jobs": cancelled_jobs,
            "next_occurrence_ms": next_occurrence_ms,
            "scheduled_job": scheduled_job,
            "event": event,
        }

    def snooze_reminder(
        self,
        reminder_id: str,
        *,
        minutes: int | None = None,
        until_ms: int | None = None,
        until_iso: str | None = None,
        source_interface: str = "web",
        actor: str = "owner",
        expected_revision: int | None = None,
        idempotency_key: str | None = None,
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        self.ensure_schema()
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        settings = self.get_settings()
        event: dict[str, Any]
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                dup = self._check_action_dedup(conn, idempotency_key)
                if dup is not None:
                    conn.commit()
                    return dup
                row = conn.execute(
                    f"SELECT {_REMINDER_SELECT_COLS} FROM pos_reminders WHERE id = ?",
                    (reminder_id,),
                ).fetchone()
                if not row:
                    conn.rollback()
                    raise KeyError(f"Reminder '{reminder_id}' not found.")
                current = self._row_to_reminder(row)
                if expected_revision is not None and int(expected_revision) != int(current["revision"]):
                    conn.rollback()
                    raise RevisionConflictError(reminder_id, int(expected_revision), current)
                if current["lifecycle_state"] in ("cancelled", "completed"):
                    conn.rollback()
                    raise ValueError(f"Cannot snooze reminder in terminal state '{current['lifecycle_state']}'.")
                if until_ms is not None:
                    target_ms = int(until_ms)
                elif until_iso:
                    parsed = _parse_datetime_ms(until_iso, current["timezone"])
                    if parsed is None:
                        conn.rollback()
                        raise ValueError("Invalid snooze until_iso")
                    target_ms = parsed
                else:
                    mins = max(1, min(10_080, int(minutes if minutes is not None else settings["default_snooze_minutes"])))
                    target_ms = ts + mins * 60_000

                new_rev = int(current["revision"]) + 1
                new_count = int(current["snooze_count"]) + 1
                meta = dict(current.get("metadata") or {})
                meta.pop("active_notification_dismissed", None)
                meta["last_action"] = "snoozed"
                meta["last_action_at_ms"] = ts
                meta["last_action_via"] = source_interface
                conn.execute(
                    """
                    UPDATE pos_reminders
                    SET lifecycle_state = 'snoozed', status = 'scheduled', muted = 0,
                        delivery_status = 'pending', scheduled_at_ms = ?, snoozed_until_ms = ?,
                        acknowledged_at_ms = NULL, acknowledged_via = NULL,
                        snooze_count = ?, revision = ?, updated_at_ms = ?, last_synced_at_ms = ?,
                        metadata_json = ?
                    WHERE id = ?
                    """,
                    (target_ms, target_ms, new_count, new_rev, ts, ts, _json_dumps(meta), reminder_id),
                )
                updated = self._row_to_reminder(
                    conn.execute(
                        f"SELECT {_REMINDER_SELECT_COLS} FROM pos_reminders WHERE id = ?",
                        (reminder_id,),
                    ).fetchone()
                )
                event = self._emit_event(
                    conn,
                    reminder_id=reminder_id,
                    event_type="snoozed",
                    source_interface=source_interface,
                    actor=actor,
                    revision=new_rev,
                    payload={"reminder": updated, "snoozed_until_ms": target_ms},
                    ts_ms=ts,
                )
                self._record_action_dedup(
                    conn,
                    idempotency_key,
                    reminder_id,
                    "snooze",
                    {"ok": True, "reminder": updated, "event": event},
                    ts,
                )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

        self.scheduler.cancel_jobs_for_reminder(reminder_id, now_ms=ts)
        scheduled_job = self._schedule_reminder_job(
            updated,
            run_at_ms=target_ms,
            escalation_step_idx=0,
            idempotency_suffix=f"snooze{updated['snooze_count']}_{target_ms}",
            now_ms=ts,
        )
        self._notify_listeners(event)
        return {"ok": True, "reminder": updated, "scheduled_job": scheduled_job, "event": event}

    def complete_reminder(
        self,
        reminder_id: str,
        *,
        source_interface: str = "web",
        actor: str = "owner",
        expected_revision: int | None = None,
        idempotency_key: str | None = None,
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        self.ensure_schema()
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        next_occurrence_ms: int | None = None
        event: dict[str, Any]
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                dup = self._check_action_dedup(conn, idempotency_key)
                if dup is not None:
                    conn.commit()
                    return dup
                row = conn.execute(
                    f"SELECT {_REMINDER_SELECT_COLS} FROM pos_reminders WHERE id = ?",
                    (reminder_id,),
                ).fetchone()
                if not row:
                    conn.rollback()
                    raise KeyError(f"Reminder '{reminder_id}' not found.")
                current = self._row_to_reminder(row)
                if expected_revision is not None and int(expected_revision) != int(current["revision"]):
                    conn.rollback()
                    raise RevisionConflictError(reminder_id, int(expected_revision), current)
                if current["lifecycle_state"] in ("completed", "cancelled"):
                    conn.commit()
                    return {"ok": True, "already_resolved": True, "reminder": current, "next_occurrence_ms": None, "unblocked_reminder_ids": []}
                new_rev = int(current["revision"]) + 1
                meta = dict(current["metadata"])
                meta["last_completed_at_ms"] = ts
                meta["completed_count"] = int(meta.get("completed_count") or 0) + 1
                meta["last_action"] = "completed"
                meta["last_action_at_ms"] = ts
                meta["last_action_via"] = source_interface
                meta["active_notification_dismissed"] = True

                if current.get("rrule") and not current.get("recurrence_paused") and current.get("scheduled_at_ms"):
                    next_occurrence_ms = compute_next_occurrence_ms(
                        int(current["scheduled_at_ms"]),
                        current["rrule"],
                        tz=current["timezone"],
                        skipped_dates=current.get("exceptions") or [],
                        after_ms=ts,
                        misfire_policy="coalesce",
                    )

                if next_occurrence_ms is not None:
                    meta.pop("active_notification_dismissed", None)
                    conn.execute(
                        """
                        UPDATE pos_reminders
                        SET lifecycle_state = 'scheduled', delivery_status = 'pending',
                            scheduled_at_ms = ?, snoozed_until_ms = NULL,
                            acknowledged_at_ms = NULL, acknowledged_via = NULL,
                            completed_at_ms = ?, revision = ?, updated_at_ms = ?,
                            last_synced_at_ms = ?, metadata_json = ?
                        WHERE id = ?
                        """,
                        (next_occurrence_ms, ts, new_rev, ts, ts, _json_dumps(meta), reminder_id),
                    )
                else:
                    conn.execute(
                        """
                        UPDATE pos_reminders
                        SET lifecycle_state = 'completed', completed_at_ms = ?,
                            acknowledged_at_ms = COALESCE(acknowledged_at_ms, ?),
                            acknowledged_via = COALESCE(acknowledged_via, ?),
                            revision = ?, updated_at_ms = ?, last_synced_at_ms = ?, metadata_json = ?
                        WHERE id = ?
                        """,
                        (ts, ts, source_interface, new_rev, ts, ts, _json_dumps(meta), reminder_id),
                    )
                updated = self._row_to_reminder(
                    conn.execute(
                        f"SELECT {_REMINDER_SELECT_COLS} FROM pos_reminders WHERE id = ?",
                        (reminder_id,),
                    ).fetchone()
                )
                event = self._emit_event(
                    conn,
                    reminder_id=reminder_id,
                    event_type="completed",
                    source_interface=source_interface,
                    actor=actor,
                    revision=new_rev,
                    payload={"reminder": updated, "next_occurrence_ms": next_occurrence_ms},
                    ts_ms=ts,
                )
                # Phase N2: Satisfy outgoing dependency edges without EVER auto-completing dependent children!
                unblocked_ids: list[str] = []
                unblocked_events: list[dict[str, Any]] = []
                dep_rows = conn.execute(
                    """
                    SELECT id, reminder_id FROM pos_reminder_dependencies
                    WHERE depends_on_type = 'reminder' AND depends_on_id = ? AND status = 'waiting'
                    """,
                    (reminder_id,),
                ).fetchall()
                if dep_rows:
                    conn.execute(
                        """
                        UPDATE pos_reminder_dependencies
                        SET status = 'satisfied', updated_at_ms = ?
                        WHERE depends_on_type = 'reminder' AND depends_on_id = ? AND status = 'waiting'
                        """,
                        (ts, reminder_id),
                    )
                    for _did, child_rid in dep_rows:
                        rem_wait = conn.execute(
                            "SELECT COUNT(*) FROM pos_reminder_dependencies WHERE reminder_id = ? AND status = 'waiting'",
                            (child_rid,),
                        ).fetchone()
                        if rem_wait and int(rem_wait[0]) == 0:
                            unblocked_ids.append(str(child_rid))
                            unblocked_events.append(
                                self._emit_event(
                                    conn,
                                    reminder_id=str(child_rid),
                                    event_type="dependency_unblocked",
                                    source_interface=source_interface,
                                    actor=actor,
                                    revision=1,
                                    payload={"unblocked_by_reminder_id": reminder_id, "ready": True},
                                    ts_ms=ts,
                                )
                            )
                self._record_action_dedup(
                    conn,
                    idempotency_key,
                    reminder_id,
                    "complete",
                    {"ok": True, "reminder": updated, "next_occurrence_ms": next_occurrence_ms, "unblocked_reminder_ids": unblocked_ids, "event": event},
                    ts,
                )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

        self.scheduler.cancel_jobs_for_reminder(reminder_id, now_ms=ts)
        scheduled_job = None
        if next_occurrence_ms is not None:
            scheduled_job = self._schedule_reminder_job(
                updated,
                run_at_ms=next_occurrence_ms,
                idempotency_suffix=f"next_{next_occurrence_ms}",
                now_ms=ts,
            )
        self._run_resolve_hooks(reminder_id)
        self._notify_listeners(event)
        for uev in unblocked_events:
            self._notify_listeners(uev)
        return {
            "ok": True,
            "reminder": updated,
            "next_occurrence_ms": next_occurrence_ms,
            "scheduled_job": scheduled_job,
            "unblocked_reminder_ids": unblocked_ids,
            "event": event,
        }

    def cancel_reminder(
        self,
        reminder_id: str,
        *,
        scope: str = "series",
        occurrence_date: str | None = None,
        source_interface: str = "web",
        actor: str = "owner",
        expected_revision: int | None = None,
        idempotency_key: str | None = None,
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        self.ensure_schema()
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        if scope == "single":
            return self.manage_recurrence(
                reminder_id,
                action="skip_next",
                skip_date=occurrence_date,
                source_interface=source_interface,
                actor=actor,
                now_ms=ts,
            )
        event: dict[str, Any]
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                dup = self._check_action_dedup(conn, idempotency_key)
                if dup is not None:
                    conn.commit()
                    return dup
                row = conn.execute(
                    f"SELECT {_REMINDER_SELECT_COLS} FROM pos_reminders WHERE id = ?",
                    (reminder_id,),
                ).fetchone()
                if not row:
                    conn.rollback()
                    raise KeyError(f"Reminder '{reminder_id}' not found.")
                current = self._row_to_reminder(row)
                if expected_revision is not None and int(expected_revision) != int(current["revision"]):
                    conn.rollback()
                    raise RevisionConflictError(reminder_id, int(expected_revision), current)
                if current["lifecycle_state"] == "cancelled":
                    conn.commit()
                    return {"ok": True, "already_resolved": True, "reminder": current, "cancelled_jobs": 0}
                new_rev = int(current["revision"]) + 1
                meta = dict(current.get("metadata") or {})
                meta["active_notification_dismissed"] = True
                meta["last_action"] = "cancelled"
                meta["last_action_at_ms"] = ts
                meta["last_action_via"] = source_interface
                conn.execute(
                    """
                    UPDATE pos_reminders
                    SET lifecycle_state = 'cancelled', status = 'muted', muted = 1,
                        delivery_status = 'muted', recurrence_paused = 1,
                        cancelled_at_ms = ?, revision = ?, updated_at_ms = ?, last_synced_at_ms = ?,
                        metadata_json = ?
                    WHERE id = ?
                    """,
                    (ts, new_rev, ts, ts, _json_dumps(meta), reminder_id),
                )
                updated = self._row_to_reminder(
                    conn.execute(
                        f"SELECT {_REMINDER_SELECT_COLS} FROM pos_reminders WHERE id = ?",
                        (reminder_id,),
                    ).fetchone()
                )
                event = self._emit_event(
                    conn,
                    reminder_id=reminder_id,
                    event_type="cancelled",
                    source_interface=source_interface,
                    actor=actor,
                    revision=new_rev,
                    payload={"reminder": updated, "scope": scope},
                    ts_ms=ts,
                )
                self._record_action_dedup(
                    conn,
                    idempotency_key,
                    reminder_id,
                    "cancel",
                    {"ok": True, "reminder": updated, "cancelled_jobs": 0, "event": event},
                    ts,
                )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

        cancelled_jobs = self.scheduler.cancel_jobs_for_reminder(reminder_id, now_ms=ts)
        self._run_resolve_hooks(reminder_id)
        self._notify_listeners(event)
        return {"ok": True, "reminder": updated, "cancelled_jobs": cancelled_jobs, "event": event}

    def manage_recurrence(
        self,
        reminder_id: str,
        *,
        action: str,
        rrule: str | None = None,
        skip_date: str | None = None,
        source_interface: str = "web",
        actor: str = "owner",
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        self.ensure_schema()
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        act = action.strip().lower()
        if act not in ("pause", "resume", "skip_next", "modify_future"):
            raise ValueError(f"Unsupported recurrence action: {action}")
        reschedule_ms: int | None = None
        cancel_jobs = False
        event: dict[str, Any]
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute(
                    f"SELECT {_REMINDER_SELECT_COLS} FROM pos_reminders WHERE id = ?",
                    (reminder_id,),
                ).fetchone()
                if not row:
                    conn.rollback()
                    raise KeyError(f"Reminder '{reminder_id}' not found.")
                current = self._row_to_reminder(row)
                if not current.get("rrule") and act != "modify_future":
                    conn.rollback()
                    raise ValueError(f"Reminder '{reminder_id}' is not recurring.")
                new_rev = int(current["revision"]) + 1
                exceptions = list(current.get("exceptions") or [])
                cur_rrule = current.get("rrule")
                paused = bool(current.get("recurrence_paused"))
                new_sched = current.get("scheduled_at_ms")
                new_state = current["lifecycle_state"]

                if act == "pause":
                    paused = True
                    cancel_jobs = True
                elif act == "resume":
                    paused = False
                    new_state = "scheduled"
                    if new_sched is None or new_sched <= ts:
                        nxt = compute_next_occurrence_ms(
                            int(new_sched or ts),
                            cur_rrule,
                            tz=current["timezone"],
                            skipped_dates=exceptions,
                            after_ms=ts,
                            misfire_policy="coalesce",
                        )
                        new_sched = nxt or (ts + 60_000)
                    reschedule_ms = new_sched
                elif act == "skip_next":
                    cur_date_key: str | None = None
                    if new_sched is not None:
                        cur_date_key = (
                            datetime.fromtimestamp(int(new_sched) / 1000, tz=timezone.utc)
                            .astimezone(ZoneInfo(_validate_tz(current["timezone"])))
                            .strftime("%Y-%m-%d")
                        )
                    if skip_date:
                        date_key = skip_date.strip()
                    elif cur_date_key is not None:
                        date_key = cur_date_key
                    else:
                        date_key = datetime.fromtimestamp(ts / 1000, tz=timezone.utc).strftime("%Y-%m-%d")
                    if date_key not in exceptions:
                        exceptions.append(date_key)
                    # Only advance scheduled_at_ms and cancel jobs when skipping the immediate occurrence
                    if skip_date is None or cur_date_key is None or date_key == cur_date_key:
                        nxt = compute_next_occurrence_ms(
                            int(new_sched or ts),
                            cur_rrule,
                            tz=current["timezone"],
                            skipped_dates=exceptions,
                            after_ms=int(new_sched or ts),
                            misfire_policy="fire_once",
                        )
                        new_sched = nxt
                        cancel_jobs = True
                        if nxt is not None and not paused:
                            reschedule_ms = nxt
                            new_state = "scheduled"
                        elif nxt is None:
                            new_state = "completed"
                elif act == "modify_future":
                    norm = normalize_rrule_string(rrule)
                    if not norm:
                        conn.rollback()
                        raise ValueError("rrule is required for modify_future")
                    cur_rrule = norm
                    cancel_jobs = True
                    if not paused and new_sched is not None:
                        reschedule_ms = new_sched

                conn.execute(
                    """
                    UPDATE pos_reminders
                    SET rrule = ?, recurrence_paused = ?, exceptions_json = ?,
                        scheduled_at_ms = ?, lifecycle_state = ?, revision = ?,
                        updated_at_ms = ?, last_synced_at_ms = ?
                    WHERE id = ?
                    """,
                    (
                        cur_rrule,
                        1 if paused else 0,
                        _json_dumps(exceptions),
                        new_sched,
                        new_state,
                        new_rev,
                        ts,
                        ts,
                        reminder_id,
                    ),
                )
                updated = self._row_to_reminder(
                    conn.execute(
                        f"SELECT {_REMINDER_SELECT_COLS} FROM pos_reminders WHERE id = ?",
                        (reminder_id,),
                    ).fetchone()
                )
                event = self._emit_event(
                    conn,
                    reminder_id=reminder_id,
                    event_type="recurrence_updated",
                    source_interface=source_interface,
                    actor=actor,
                    revision=new_rev,
                    payload={"reminder": updated, "recurrence_action": act},
                    ts_ms=ts,
                )
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

        scheduled_job = None
        if cancel_jobs:
            self.scheduler.cancel_jobs_for_reminder(reminder_id, now_ms=ts)
        if reschedule_ms is not None:
            scheduled_job = self._schedule_reminder_job(
                updated,
                run_at_ms=reschedule_ms,
                idempotency_suffix=f"rec_{act}_{updated['revision']}",
                now_ms=ts,
            )
        self._notify_listeners(event)
        return {"ok": True, "reminder": updated, "scheduled_job": scheduled_job, "event": event}

    def retry_delivery(
        self,
        reminder_id: str,
        *,
        source_interface: str = "web",
        actor: str = "owner",
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        self.ensure_schema()
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        rem = self.get_reminder(reminder_id)
        if not rem:
            raise KeyError(f"Reminder '{reminder_id}' not found.")
        if rem["lifecycle_state"] in ("cancelled", "completed"):
            raise ValueError(f"Cannot retry reminder in terminal state '{rem['lifecycle_state']}'.")
        dlqs = [d for d in self.scheduler.list_dead_letters(include_requeued=False) if d["entity_id"] == reminder_id]
        requeued = [self.scheduler.requeue_dead_letter(d["id"], now_ms=ts) for d in dlqs]
        scheduled_job = None
        if not requeued:
            scheduled_job = self._schedule_reminder_job(
                rem,
                run_at_ms=ts,
                idempotency_suffix=f"retry_{ts}",
                now_ms=ts,
            )
        event: dict[str, Any]
        with self._lock:
            conn = self._connect()
            try:
                new_rev = int(rem["revision"]) + 1
                conn.execute(
                    """
                    UPDATE pos_reminders
                    SET lifecycle_state = 'scheduled', delivery_status = 'pending',
                        revision = ?, updated_at_ms = ?, last_synced_at_ms = ?
                    WHERE id = ?
                    """,
                    (new_rev, ts, ts, reminder_id),
                )
                updated = self._row_to_reminder(
                    conn.execute(
                        f"SELECT {_REMINDER_SELECT_COLS} FROM pos_reminders WHERE id = ?",
                        (reminder_id,),
                    ).fetchone()
                )
                event = self._emit_event(
                    conn,
                    reminder_id=reminder_id,
                    event_type="delivery_updated",
                    source_interface=source_interface,
                    actor=actor,
                    revision=new_rev,
                    payload={"reminder": updated, "retried": True},
                    ts_ms=ts,
                )
                conn.commit()
            finally:
                conn.close()
        self._notify_listeners(event)
        return {"ok": True, "reminder": updated, "requeued_dlq": requeued, "scheduled_job": scheduled_job}

    def requeue_dead_letter(
        self,
        dlq_id: str,
        *,
        source_interface: str = "web",
        actor: str = "owner",
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        """Requeue a dead-lettered scheduler job only if its canonical reminder is still active."""
        self.ensure_schema()
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        dlqs = self.scheduler.list_dead_letters(include_requeued=True, limit=200)
        entry = next((d for d in dlqs if d["id"] == dlq_id), None)
        if not entry:
            return {"ok": False, "error": f"Dead-letter entry '{dlq_id}' not found."}
        rid = str(entry.get("entity_id") or "")
        rem = self.get_reminder(rid) if rid else None
        if rem is not None and rem["lifecycle_state"] in ("cancelled", "completed"):
            return {
                "ok": False,
                "error": f"Cannot requeue dead-letter for reminder '{rid}' in terminal state '{rem['lifecycle_state']}'.",
            }
        res = self.scheduler.requeue_dead_letter(dlq_id, now_ms=ts)
        if not res.get("ok"):
            return res
        if rem is not None:
            event: dict[str, Any]
            with self._lock:
                conn = self._connect()
                try:
                    new_rev = int(rem["revision"]) + 1
                    conn.execute(
                        """
                        UPDATE pos_reminders
                        SET lifecycle_state = 'scheduled', delivery_status = 'pending',
                            revision = ?, updated_at_ms = ?, last_synced_at_ms = ?
                        WHERE id = ? AND lifecycle_state NOT IN ('cancelled', 'completed')
                        """,
                        (new_rev, ts, ts, rid),
                    )
                    updated = self._row_to_reminder(
                        conn.execute(
                            f"SELECT {_REMINDER_SELECT_COLS} FROM pos_reminders WHERE id = ?",
                            (rid,),
                        ).fetchone()
                    )
                    event = self._emit_event(
                        conn,
                        reminder_id=rid,
                        event_type="delivery_updated",
                        source_interface=source_interface,
                        actor=actor,
                        revision=new_rev,
                        payload={"reminder": updated, "requeued_dlq_id": dlq_id},
                        ts_ms=ts,
                    )
                    conn.commit()
                finally:
                    conn.close()
            self._notify_listeners(event)
            res["reminder"] = updated
        return res

    def bulk_action(
        self,
        reminder_ids: list[str],
        *,
        action: str,
        minutes: int | None = None,
        source_interface: str = "web",
        actor: str = "owner",
    ) -> dict[str, Any]:
        act = action.strip().lower()
        if act not in ("ack", "dismiss", "snooze", "complete", "cancel"):
            raise ValueError(f"Unsupported bulk action: {action}")
        results: list[dict[str, Any]] = []
        succeeded = 0
        for rid in reminder_ids[:100]:
            try:
                if act == "ack":
                    r = self.acknowledge_reminder(rid, via=source_interface, actor=actor)
                elif act == "dismiss":
                    r = self.dismiss_reminder(rid, via=source_interface, actor=actor)
                elif act == "snooze":
                    r = self.snooze_reminder(rid, minutes=minutes, source_interface=source_interface, actor=actor)
                elif act == "complete":
                    r = self.complete_reminder(rid, source_interface=source_interface, actor=actor)
                else:
                    r = self.cancel_reminder(rid, source_interface=source_interface, actor=actor)
                succeeded += 1
                results.append({"id": rid, "ok": True, "lifecycle_state": r["reminder"]["lifecycle_state"]})
            except Exception as exc:
                results.append({"id": rid, "ok": False, "error": str(exc)})
        return {"ok": True, "action": act, "succeeded": succeeded, "total": len(results), "results": results}

    # ── Scheduler Outcome Bridge & Delivery Ledger ────────────────────────────

    def handle_scheduler_outcome(
        self,
        job: dict[str, Any],
        outcome: str,
        info: dict[str, Any],
    ) -> None:
        """
        Persist delivery attempt telemetry and advance canonical `pos_reminders` state
        whenever `PersistentScheduler.run_due_jobs` finishes a reminder job.
        """
        payload = job.get("payload") or {}
        rid = str(job.get("reminder_id") or payload.get("reminder_id") or job.get("entity_id") or "")
        if not rid:
            return
        ts = int(info.get("ts_ms") or int(time.time() * 1000))
        step_idx = int(job.get("escalation_step_idx") or payload.get("escalation_step_idx") or 0)
        event: dict[str, Any] | None = None
        next_esc_args: tuple[dict[str, Any], int, int] | None = None

        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    f"SELECT {_REMINDER_SELECT_COLS} FROM pos_reminders WHERE id = ?",
                    (rid,),
                ).fetchone()
                if not row:
                    return
                current = self._row_to_reminder(row)
                # Never overwrite a reminder already acknowledged/completed/cancelled concurrently
                if current["lifecycle_state"] in ("acknowledged", "completed", "cancelled"):
                    return

                attempts_detail = info.get("attempts_detail") or []
                updated_meta = dict(current.get("metadata") or {})
                meta_changed = False
                any_provider_accepted_only = False
                any_non_phone_delivered = False
                ch_delivery = dict(updated_meta.get("channel_delivery") or {})
                for det in attempts_detail:
                    pres = det.get("result") if isinstance(det.get("result"), dict) else {}
                    ch_name = str(det.get("channel") or "unknown")
                    ch_delivery[ch_name] = str(pres.get("status") or ("delivered" if det.get("ok") else "failed"))
                    meta_changed = True
                    if ch_name == "telegram" and det.get("ok") and pres.get("message_id"):
                        updated_meta["telegram_message_id"] = pres.get("message_id")
                        updated_meta["telegram_last_step_idx"] = step_idx
                updated_meta["channel_delivery"] = ch_delivery
                if outcome == "delivered":
                    updated_meta["active_notification_id"] = f"notif-{rid}-r{int(current['revision']) + 1}"
                    updated_meta.pop("active_notification_dismissed", None)
                    meta_changed = True
                for det in attempts_detail:
                    pres = det.get("result") if isinstance(det.get("result"), dict) else {}
                    ch_name = str(det.get("channel") or "unknown")
                    if det.get("ok"):
                        if ch_name == "phone_call" and str(pres.get("status") or "") == "queued":
                            any_provider_accepted_only = True
                        else:
                            any_non_phone_delivered = True
                    # Avoid double-logging attempts already persisted atomically by TelephonyRingService
                    if pres.get("attempt_id"):
                        continue
                    conn.execute(
                        """
                        INSERT INTO pos_reminder_attempts
                        (id, reminder_id, job_id, escalation_step_idx, channel, scheduled_at_ms,
                         attempted_at_ms, completed_at_ms, provider, provider_ref, provider_status,
                         result, failure_reason, retry_count, cost_estimate_usd, acked_at_ms, metadata_json)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?)
                        """,
                        (
                            f"att-{uuid.uuid4().hex[:10]}",
                            rid,
                            job.get("id"),
                            step_idx,
                            ch_name,
                            job.get("run_at_ms"),
                            ts,
                            ts,
                            str(pres.get("provider") or ch_name),
                            str(pres.get("message_id") or pres.get("call_sid") or "") or None,
                            str(pres.get("status") or ("sent" if det.get("ok") else "failed")),
                            "sent" if det.get("ok") else "failed",
                            det.get("error"),
                            int(job.get("attempts") or 0),
                            pres.get("cost_estimate_usd"),
                            _json_dumps(pres),
                        ),
                    )

                new_state = current["lifecycle_state"]
                new_deliv = current["delivery_status"]
                new_sched_ms = current["scheduled_at_ms"]
                next_occ = info.get("next_occurrence_ms")
                if isinstance(next_occ, (int, float)) and int(next_occ) > 0:
                    updated_meta["next_occurrence_ms"] = int(next_occ)
                    meta_changed = True

                if outcome == "delivered":
                    esc = current.get("escalation_policy") or []
                    if current.get("ack_required") and esc and (step_idx + 1) < len(esc):
                        new_state = "escalating"
                        next_step = esc[step_idx + 1]
                        prev_delay = int(esc[step_idx].get("delay_min") or 0) if step_idx < len(esc) else 0
                        delta_min = max(1, int(next_step.get("delay_min") or 0) - prev_delay)
                        next_esc_args = (current, step_idx + 1, ts + delta_min * 60_000)
                    else:
                        new_state = "notified"
                    if any_provider_accepted_only and not any_non_phone_delivered:
                        new_deliv = "provider_accepted"
                    else:
                        new_deliv = str(info.get("delivery_status") or "delivered")
                elif outcome == "cancelled_policy":
                    new_state = "scheduled"
                    new_deliv = str(info.get("delivery_status") or "policy_blocked")
                elif outcome == "dead_letter":
                    new_state = "delivery_failed"
                    new_deliv = "failed"
                    if isinstance(next_occ, (int, float)) and int(next_occ) > ts:
                        new_sched_ms = int(next_occ)
                elif outcome == "retrying":
                    new_state = "notification_pending"
                    new_deliv = "retrying"
                elif outcome == "deferred_quiet_hours":
                    new_state = "scheduled"
                    new_deliv = "deferred_quiet_hours"
                    conn.execute(
                        """
                        INSERT INTO pos_reminder_attempts
                        (id, reminder_id, job_id, escalation_step_idx, channel, scheduled_at_ms,
                         attempted_at_ms, completed_at_ms, provider, provider_ref, provider_status,
                         result, failure_reason, retry_count, cost_estimate_usd, acked_at_ms, metadata_json)
                        VALUES (?, ?, ?, ?, 'scheduler', ?, ?, ?, 'scheduler', NULL, 'deferred',
                                'suppressed_quiet_hours', 'quiet_hours', 0, NULL, NULL, ?)
                        """,
                        (
                            f"att-{uuid.uuid4().hex[:10]}",
                            rid,
                            job.get("id"),
                            step_idx,
                            job.get("run_at_ms"),
                            ts,
                            ts,
                            _json_dumps({"wake_at_ms": info.get("wake_at_ms")}),
                        ),
                    )
                elif outcome == "expired":
                    new_state = "expired"
                    new_deliv = "expired"

                new_rev = int(current["revision"]) + 1
                if meta_changed:
                    conn.execute(
                        """
                        UPDATE pos_reminders
                        SET lifecycle_state = ?, delivery_status = ?, scheduled_at_ms = ?, revision = ?,
                            updated_at_ms = ?, last_synced_at_ms = ?, metadata_json = ?
                        WHERE id = ?
                        """,
                        (new_state, new_deliv, new_sched_ms, new_rev, ts, ts, _json_dumps(updated_meta), rid),
                    )
                else:
                    conn.execute(
                        """
                        UPDATE pos_reminders
                        SET lifecycle_state = ?, delivery_status = ?, scheduled_at_ms = ?, revision = ?,
                            updated_at_ms = ?, last_synced_at_ms = ?
                        WHERE id = ?
                        """,
                        (new_state, new_deliv, new_sched_ms, new_rev, ts, ts, rid),
                    )
                updated = self._row_to_reminder(
                    conn.execute(
                        f"SELECT {_REMINDER_SELECT_COLS} FROM pos_reminders WHERE id = ?",
                        (rid,),
                    ).fetchone()
                )
                event = self._emit_event(
                    conn,
                    reminder_id=rid,
                    event_type="escalation_step" if new_state == "escalating" else "delivery_updated",
                    source_interface="scheduler",
                    actor="system",
                    revision=new_rev,
                    payload={"reminder": updated, "outcome": outcome, "step_idx": step_idx},
                    ts_ms=ts,
                )
                conn.commit()
            finally:
                conn.close()

            # Schedule next escalation step while still holding self._lock so a concurrent
            # acknowledge/cancel cannot interleave and leave an orphaned escalation job.
            if next_esc_args is not None:
                rem_obj, next_idx, next_run_ms = next_esc_args
                self._schedule_reminder_job(
                    rem_obj,
                    run_at_ms=next_run_ms,
                    escalation_step_idx=next_idx,
                    idempotency_suffix=f"esc_{next_idx}_{next_run_ms}",
                    now_ms=ts,
                )

        if event:
            self._notify_listeners(event)

    # ── Escalation Preview ────────────────────────────────────────────────────

    def preview_escalation(
        self,
        *,
        scheduled_at: str | int | float | None = None,
        scheduled_at_ms: int | None = None,
        timezone_name: str | None = None,
        escalation_policy: list[dict[str, Any]] | None = None,
        allow_phone_call: bool = False,
        priority: str = "normal",
        category: str = "personal",
        telephony_status: dict[str, Any] | None = None,
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        """Compute exact wall-clock step schedule and honest channel gating for an escalation policy."""
        self.ensure_schema()
        settings = self.get_settings()
        tz_name = _validate_tz(timezone_name, fallback=settings["timezone"])
        tz_obj = ZoneInfo(tz_name)
        base_ms = (
            int(scheduled_at_ms)
            if scheduled_at_ms is not None
            else (_parse_datetime_ms(scheduled_at, tz_name) if scheduled_at is not None else None)
        )
        if base_ms is None:
            base_ms = int(now_ms if now_ms is not None else time.time() * 1000)

        steps_raw = _sanitize_escalation_policy(escalation_policy)
        prio_norm = (priority or "normal").strip().lower()
        cat_norm = (category or "personal").strip().lower()
        allowed_prios = [str(p).lower() for p in (settings.get("allowed_call_priorities") or ["urgent", "critical"])]
        tel = telephony_status or {}
        env_kill_on = tel.get("env_kill_switch_enabled", True) if tel else True
        provider_ready = tel.get("provider_configured", True) if tel else True
        phone_ready = bool(
            settings.get("phone_call_enabled")
            and settings.get("phone_verified")
            and env_kill_on
            and provider_ready
        )
        ring_default = int(settings.get("ring_duration_sec") or 15)
        resolved_steps: list[dict[str, Any]] = []
        warnings: list[str] = []

        for idx, step in enumerate(steps_raw):
            delay_min = int(step.get("delay_min") or 0)
            fire_ms = base_ms + delay_min * 60_000
            fire_local = datetime.fromtimestamp(fire_ms / 1000, tz=timezone.utc).astimezone(tz_obj)
            ch = str(step.get("channel") or "telegram")
            eff_ch = ch
            gated_reason: str | None = None
            ring_sec: int | None = None

            if ch == "phone_call":
                ring_sec = max(6, min(30, int(step.get("ring_duration_sec") or ring_default)))
                if not allow_phone_call:
                    eff_ch = "telegram"
                    gated_reason = "per_reminder_phone_call_disabled"
                    warnings.append(f"Step {idx + 1} (phone_call) will fall back to Telegram because per-reminder phone call override is off.")
                elif not settings.get("phone_call_enabled"):
                    eff_ch = "telegram"
                    gated_reason = "global_phone_call_disabled"
                    warnings.append(f"Step {idx + 1} (phone_call) will fall back to Telegram until Phone Wake-Up Calls are enabled in Settings.")
                elif not settings.get("phone_verified"):
                    eff_ch = "telegram"
                    gated_reason = "phone_number_unverified"
                    warnings.append(f"Step {idx + 1} (phone_call) will fall back to Telegram until a destination phone number is verified.")
                elif not env_kill_on:
                    eff_ch = "telegram"
                    gated_reason = "env_kill_switch_off"
                    warnings.append(f"Step {idx + 1} (phone_call) will fall back to Telegram because server kill-switch AOI_TELEPHONY_ENABLED is off.")
                elif not provider_ready:
                    eff_ch = "telegram"
                    gated_reason = "provider_not_configured"
                    warnings.append(f"Step {idx + 1} (phone_call) will fall back to Telegram because telephony provider credentials are not configured.")
                elif prio_norm not in allowed_prios and cat_norm != "wake_up":
                    eff_ch = "telegram"
                    gated_reason = "priority_not_allowed"
                    warnings.append(
                        f"Step {idx + 1} (phone_call) will fall back to Telegram because priority '{prio_norm}' is not in allowed call priorities ({', '.join(allowed_prios)})."
                    )

            resolved_steps.append(
                {
                    "step_idx": idx,
                    "delay_min": delay_min,
                    "fire_at_ms": fire_ms,
                    "fire_at_iso": fire_local.isoformat(timespec="minutes"),
                    "fire_at_label": fire_local.strftime("%H:%M %Z"),
                    "channel": ch,
                    "effective_channel": eff_ch,
                    "require_ack": bool(step.get("require_ack", True)),
                    "ring_duration_sec": ring_sec,
                    "gated_reason": gated_reason,
                }
            )

        return {
            "ok": True,
            "timezone": tz_name,
            "base_at_ms": base_ms,
            "base_at_iso": datetime.fromtimestamp(base_ms / 1000, tz=timezone.utc).astimezone(tz_obj).isoformat(timespec="minutes"),
            "phone_ready": phone_ready,
            "stops_immediately_on_ack": True,
            "steps": resolved_steps,
            "warnings": warnings,
        }

    # ── Sync Events & Diagnostics ─────────────────────────────────────────────

    def get_latest_event_seq(self) -> int:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT COALESCE(MAX(seq), 0) FROM pos_reminder_events").fetchone()
                return int(row[0] or 0)
            finally:
                conn.close()

    def list_events_since(self, since_seq: int = 0, limit: int = 100) -> list[dict[str, Any]]:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT seq, event_id, reminder_id, event_type, source_interface, actor,
                           revision, payload_json, created_at_ms
                    FROM pos_reminder_events
                    WHERE seq > ?
                    ORDER BY seq ASC LIMIT ?
                    """,
                    (int(since_seq), max(1, min(500, int(limit)))),
                ).fetchall()
            finally:
                conn.close()
        return [
            {
                "seq": r[0],
                "event_id": r[1],
                "reminder_id": r[2],
                "event_type": r[3],
                "source_interface": r[4],
                "actor": r[5],
                "revision": r[6],
                "payload": _json_loads(r[7], {}),
                "created_at_ms": r[8],
            }
            for r in rows
        ]

    def get_diagnostics(self, *, now_ms: int | None = None) -> dict[str, Any]:
        self.ensure_schema()
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        sched_health = self.scheduler.get_health(now_ms=ts)
        settings = self.get_settings()
        with self._lock:
            conn = self._connect()
            try:
                state_counts = dict(
                    conn.execute("SELECT lifecycle_state, COUNT(*) FROM pos_reminders GROUP BY lifecycle_state").fetchall()
                )
                channel_stats = conn.execute(
                    """
                    SELECT channel, result, COUNT(*)
                    FROM pos_reminder_attempts
                    WHERE attempted_at_ms >= ?
                    GROUP BY channel, result
                    """,
                    (ts - 7 * 86_400_000,),
                ).fetchall()
                last_call = conn.execute(
                    """
                    SELECT id, reminder_id, provider, provider_status, result, failure_reason, attempted_at_ms
                    FROM pos_reminder_attempts
                    WHERE channel = 'phone_call'
                    ORDER BY attempted_at_ms DESC LIMIT 1
                    """
                ).fetchone()
                recent_failures = conn.execute(
                    """
                    SELECT id, reminder_id, channel, result, failure_reason, attempted_at_ms
                    FROM pos_reminder_attempts
                    WHERE result = 'failed'
                    ORDER BY attempted_at_ms DESC LIMIT 10
                    """
                ).fetchall()
            finally:
                conn.close()

        channels_7d: dict[str, dict[str, int]] = {}
        for ch, res, cnt in channel_stats:
            channels_7d.setdefault(str(ch), {})[str(res)] = int(cnt)

        return {
            "ok": True,
            "scheduler": sched_health,
            "reminder_counts": state_counts,
            "channels_7d": channels_7d,
            "dead_letters": self.scheduler.list_dead_letters(include_requeued=False, limit=20),
            "recent_failures": [
                {
                    "id": r[0],
                    "reminder_id": r[1],
                    "channel": r[2],
                    "result": r[3],
                    "failure_reason": r[4],
                    "attempted_at_ms": r[5],
                }
                for r in recent_failures
            ],
            "last_phone_call": (
                {
                    "id": last_call[0],
                    "reminder_id": last_call[1],
                    "provider": last_call[2],
                    "provider_status": last_call[3],
                    "result": last_call[4],
                    "failure_reason": last_call[5],
                    "attempted_at_ms": last_call[6],
                }
                if last_call
                else None
            ),
            "phone_call_enabled": settings["phone_call_enabled"],
            "phone_verified": settings["phone_verified"],
            "verified_phone_masked": settings["verified_phone_masked"],
            "channel_presence": self.get_channel_presence(now_ms=ts),
            "grouping_enabled": settings.get("grouping_enabled", True),
            "grouping_window_min": settings.get("grouping_window_min", 5),
            "cross_device_dedup_enabled": settings.get("cross_device_dedup_enabled", True),
            "latest_event_seq": self.get_latest_event_seq(),
        }

    # ── Phase N2: Dependency Graph & Prep Checklists ──────────────────────────

    def _has_dependency_path(self, conn: sqlite3.Connection, start_id: str, target_id: str) -> bool:
        """DFS cycle check across reminder-to-reminder dependency edges."""
        if start_id == target_id:
            return True
        visited: set[str] = set()
        stack: list[str] = [start_id]
        while stack:
            cur = stack.pop()
            if cur in visited:
                continue
            visited.add(cur)
            rows = conn.execute(
                "SELECT depends_on_id FROM pos_reminder_dependencies WHERE reminder_id = ? AND depends_on_type = 'reminder'",
                (cur,),
            ).fetchall()
            for (nxt,) in rows:
                if str(nxt) == target_id:
                    return True
                if str(nxt) not in visited:
                    stack.append(str(nxt))
        return False

    def add_dependency(
        self,
        reminder_id: str,
        *,
        depends_on_type: str = "reminder",
        depends_on_id: str,
        relation_type: str = "blocks",
        note: str = "",
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        self.ensure_schema()
        dep_type = (depends_on_type or "reminder").strip().lower()
        if dep_type not in ("reminder", "task", "event", "milestone"):
            raise ValueError(f"Unsupported depends_on_type: {depends_on_type}")
        rel_type = (relation_type or "blocks").strip().lower()
        if rel_type not in ("blocks", "prep_for", "child_of", "milestone_for"):
            raise ValueError(f"Unsupported relation_type: {relation_type}")
        target_id = (depends_on_id or "").strip()
        if not target_id:
            raise ValueError("depends_on_id is required.")
        if dep_type == "reminder" and target_id == reminder_id:
            raise ValueError("Circular dependency detected: a reminder cannot depend on itself.")

        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        dep_id = f"rdep-{uuid.uuid4().hex[:10]}"
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                rem_row = conn.execute("SELECT id FROM pos_reminders WHERE id = ?", (reminder_id,)).fetchone()
                if not rem_row:
                    conn.rollback()
                    raise KeyError(f"Reminder '{reminder_id}' not found.")
                if dep_type == "reminder":
                    parent_row = conn.execute(
                        "SELECT id, lifecycle_state FROM pos_reminders WHERE id = ?",
                        (target_id,),
                    ).fetchone()
                    if not parent_row:
                        conn.rollback()
                        raise KeyError(f"Dependency reminder '{target_id}' not found.")
                    if self._has_dependency_path(conn, target_id, reminder_id):
                        conn.rollback()
                        raise ValueError("Circular dependency detected.")
                    init_status = "satisfied" if str(parent_row[1]) == "completed" else "waiting"
                else:
                    init_status = "waiting"

                conn.execute(
                    """
                    INSERT INTO pos_reminder_dependencies
                    (id, reminder_id, depends_on_type, depends_on_id, relation_type, status, note, created_at_ms, updated_at_ms)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(reminder_id, depends_on_type, depends_on_id) DO UPDATE SET
                        relation_type = excluded.relation_type,
                        status = excluded.status,
                        note = excluded.note,
                        updated_at_ms = excluded.updated_at_ms
                    """,
                    (dep_id, reminder_id, dep_type, target_id, rel_type, init_status, (note or "").strip()[:240], ts, ts),
                )
                row = conn.execute(
                    "SELECT id, reminder_id, depends_on_type, depends_on_id, relation_type, status, note, created_at_ms, updated_at_ms "
                    "FROM pos_reminder_dependencies WHERE reminder_id = ? AND depends_on_type = ? AND depends_on_id = ?",
                    (reminder_id, dep_type, target_id),
                ).fetchone()
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()
        return {
            "ok": True,
            "dependency": {
                "id": row[0],
                "reminder_id": row[1],
                "depends_on_type": row[2],
                "depends_on_id": row[3],
                "relation_type": row[4],
                "status": row[5],
                "note": row[6],
                "created_at_ms": int(row[7]),
                "updated_at_ms": int(row[8]),
            },
        }

    def remove_dependency(self, reminder_id: str, dep_id: str) -> bool:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    "DELETE FROM pos_reminder_dependencies WHERE id = ? AND reminder_id = ?",
                    (dep_id, reminder_id),
                )
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    def get_blocking_status(self, reminder_id: str) -> dict[str, Any]:
        """Return blocking prerequisites, downstream dependents, and prep checklist progress."""
        self.ensure_schema()
        rem = self.get_reminder(reminder_id)
        if rem is None:
            raise KeyError(f"Reminder '{reminder_id}' not found.")
        with self._lock:
            conn = self._connect()
            try:
                prereqs = conn.execute(
                    """
                    SELECT d.id, d.depends_on_type, d.depends_on_id, d.relation_type, d.status, d.note, r.title, r.lifecycle_state
                    FROM pos_reminder_dependencies d
                    LEFT JOIN pos_reminders r ON d.depends_on_type = 'reminder' AND d.depends_on_id = r.id
                    WHERE d.reminder_id = ?
                    ORDER BY d.created_at_ms ASC
                    """,
                    (reminder_id,),
                ).fetchall()
                dependents = conn.execute(
                    """
                    SELECT d.id, d.reminder_id, d.relation_type, d.status, r.title, r.lifecycle_state
                    FROM pos_reminder_dependencies d
                    LEFT JOIN pos_reminders r ON d.reminder_id = r.id
                    WHERE d.depends_on_type = 'reminder' AND d.depends_on_id = ?
                    ORDER BY d.created_at_ms ASC
                    """,
                    (reminder_id,),
                ).fetchall()
            finally:
                conn.close()

        prereq_list = [
            {
                "id": p[0],
                "depends_on_type": p[1],
                "depends_on_id": p[2],
                "relation_type": p[3],
                "status": p[4],
                "note": p[5],
                "target_title": p[6] or p[2],
                "target_state": p[7],
            }
            for p in prereqs
        ]
        blocking = [p for p in prereq_list if p["status"] == "waiting"]
        dep_list = [
            {
                "id": d[0],
                "reminder_id": d[1],
                "relation_type": d[2],
                "status": d[3],
                "title": d[4] or d[1],
                "lifecycle_state": d[5],
            }
            for d in dependents
        ]
        checklist = (rem.get("metadata") or {}).get("prep_checklist") or []
        done_checks = sum(1 for item in checklist if isinstance(item, dict) and item.get("done"))
        return {
            "ok": True,
            "reminder_id": reminder_id,
            "is_blocked": len(blocking) > 0,
            "blocking_count": len(blocking),
            "prerequisites": prereq_list,
            "blocking_items": blocking,
            "dependents": dep_list,
            "checklist": checklist,
            "checklist_done": done_checks,
            "checklist_total": len(checklist),
        }

    def toggle_checklist_item(
        self,
        reminder_id: str,
        *,
        item_id: str | None = None,
        label: str | None = None,
        done: bool | None = None,
        source_interface: str = "web",
    ) -> dict[str, Any]:
        """Add or toggle a pre-departure / preparation checklist item on a reminder."""
        rem = self.get_reminder(reminder_id)
        if rem is None:
            raise KeyError(f"Reminder '{reminder_id}' not found.")
        meta = dict(rem.get("metadata") or {})
        items = [dict(x) for x in (meta.get("prep_checklist") or []) if isinstance(x, dict)]
        if item_id:
            for it in items:
                if str(it.get("id")) == str(item_id):
                    it["done"] = (not bool(it.get("done"))) if done is None else bool(done)
                    if label is not None and label.strip():
                        it["label"] = label.strip()[:120]
                    break
        elif label and label.strip():
            items.append({"id": f"chk-{uuid.uuid4().hex[:6]}", "label": label.strip()[:120], "done": bool(done)})
        meta["prep_checklist"] = items[:25]
        return self.update_reminder(reminder_id, {"metadata": meta}, source_interface=source_interface)

    # ── Phase N6: Saved Views / Smart Filter Presets ──────────────────────────

    def list_saved_views(self) -> list[dict[str, Any]]:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT id, name, filters_json, is_pinned, sort_order, created_at_ms, updated_at_ms "
                    "FROM pos_reminder_saved_views ORDER BY sort_order ASC, created_at_ms ASC"
                ).fetchall()
            finally:
                conn.close()
        return [
            {
                "id": r[0],
                "name": r[1],
                "filters": _json_loads(r[2], {}),
                "is_pinned": bool(r[3]),
                "sort_order": int(r[4]),
                "created_at_ms": int(r[5]),
                "updated_at_ms": int(r[6]),
            }
            for r in rows
        ]

    def upsert_saved_view(
        self,
        *,
        view_id: str | None = None,
        name: str,
        filters: dict[str, Any],
        is_pinned: bool = True,
        sort_order: int = 0,
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        self.ensure_schema()
        clean_name = (name or "").strip()
        if not clean_name:
            raise ValueError("Saved view name is required.")
        vid = (view_id or "").strip() or f"sview-{uuid.uuid4().hex[:8]}"
        ts = now_ms if now_ms is not None else int(time.time() * 1000)
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO pos_reminder_saved_views
                    (id, name, filters_json, is_pinned, sort_order, created_at_ms, updated_at_ms)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        name = excluded.name,
                        filters_json = excluded.filters_json,
                        is_pinned = excluded.is_pinned,
                        sort_order = excluded.sort_order,
                        updated_at_ms = excluded.updated_at_ms
                    """,
                    (vid, clean_name[:80], _json_dumps(filters or {}), 1 if is_pinned else 0, int(sort_order), ts, ts),
                )
                conn.commit()
            finally:
                conn.close()
        return next(v for v in self.list_saved_views() if v["id"] == vid)

    def delete_saved_view(self, view_id: str) -> bool:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("DELETE FROM pos_reminder_saved_views WHERE id = ?", (view_id,))
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    # ── Legacy Compatibility Helpers (Tasks & Calendar Unification) ───────────

    def sync_task_reminder(
        self,
        *,
        task_id: str,
        title: str,
        scheduled_at_ms: int | None,
        rrule: str | None = None,
        source_interface: str = "pocketdock",
        now_ms: int | None = None,
    ) -> dict[str, Any] | None:
        """Ensure a PocketDock task with a reminder timestamp has a matching canonical reminder."""
        if not task_id or scheduled_at_ms is None:
            return None
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                existing = conn.execute(
                    f"SELECT {_REMINDER_SELECT_COLS} FROM pos_reminders WHERE task_id = ? AND lifecycle_state NOT IN ('completed', 'cancelled') ORDER BY updated_at_ms DESC LIMIT 1",
                    (str(task_id),),
                ).fetchone()
            finally:
                conn.close()
        if existing:
            rem = self._row_to_reminder(existing)
            if rem["scheduled_at_ms"] == scheduled_at_ms and rem["title"] == title and rem["rrule"] == normalize_rrule_string(rrule):
                return rem
            return self.update_reminder(
                rem["id"],
                {"title": title, "scheduled_at_ms": scheduled_at_ms, "rrule": rrule},
                source_interface=source_interface,
                now_ms=now_ms,
            )["reminder"]
        ts_key = now_ms if now_ms is not None else int(time.time() * 1000)
        base_idemp = f"task-rem:{task_id}:{int(scheduled_at_ms)}"
        with self._lock:
            conn = self._connect()
            try:
                colliding = conn.execute(
                    "SELECT lifecycle_state FROM pos_reminders WHERE idempotency_key = ?",
                    (base_idemp,),
                ).fetchone()
            finally:
                conn.close()
        idemp_key = f"{base_idemp}:v{ts_key}" if (colliding and colliding[0] in ("completed", "cancelled")) else base_idemp
        return self.create_reminder(
            title=title,
            task_id=str(task_id),
            scheduled_at_ms=int(scheduled_at_ms),
            rrule=rrule,
            source_interface=source_interface,
            idempotency_key=idemp_key,
            now_ms=now_ms,
        )["reminder"]

    def cancel_reminders_for_task(self, task_id: str, *, source_interface: str = "pocketdock") -> int:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT id FROM pos_reminders WHERE task_id = ? AND lifecycle_state NOT IN ('completed', 'cancelled')",
                    (str(task_id),),
                ).fetchall()
            finally:
                conn.close()
        count = 0
        for (rid,) in rows:
            self.cancel_reminder(str(rid), source_interface=source_interface)
            count += 1
        return count

    def cancel_reminders_for_event(self, event_id: str, *, source_interface: str = "calendar") -> int:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT id FROM pos_reminders WHERE event_id = ? AND lifecycle_state NOT IN ('completed', 'cancelled')",
                    (str(event_id),),
                ).fetchall()
            finally:
                conn.close()
        count = 0
        for (rid,) in rows:
            self.cancel_reminder(str(rid), source_interface=source_interface)
            count += 1
        return count

    def sync_event_reminders(
        self,
        *,
        event_id: str,
        title: str,
        start_ms: int | None,
        source_interface: str = "calendar",
        now_ms: int | None = None,
    ) -> int:
        """Update active reminders linked to a calendar event when its title or start time changes."""
        if not event_id:
            return 0
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    f"SELECT {_REMINDER_SELECT_COLS} FROM pos_reminders WHERE event_id = ? AND lifecycle_state NOT IN ('completed', 'cancelled')",
                    (str(event_id),),
                ).fetchall()
            finally:
                conn.close()
        updated_cnt = 0
        for row in rows:
            rem = self._row_to_reminder(row)
            patch: dict[str, Any] = {}
            if title and title.strip() and rem["title"] != title.strip():
                patch["title"] = title.strip()
            if start_ms is not None:
                offset = int(rem.get("offset_minutes") or 0)
                new_sched = int(start_ms) - offset * 60_000
                if rem.get("scheduled_at_ms") != new_sched:
                    patch["scheduled_at_ms"] = new_sched
            if patch:
                self.update_reminder(rem["id"], patch, source_interface=source_interface, now_ms=now_ms)
                updated_cnt += 1
        return updated_cnt

    def migrate_legacy_pos_calendar_events(self, proactive_engine: Any) -> dict[str, Any]:
        """
        Idempotently mirror any legacy `ops_state.db:pos_calendar_events` rows into
        `ProactiveEngine`'s canonical `custom_calendar_events` table without deleting source rows.
        """
        if proactive_engine is None or not hasattr(proactive_engine, "list_calendar_events"):
            return {"ok": False, "migrated": 0}
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                tbl = conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name='pos_calendar_events'"
                ).fetchone()
                if not tbl:
                    return {"ok": True, "migrated": 0}
                legacy_rows = conn.execute(
                    "SELECT id, title, start_at, end_at, notes, status FROM pos_calendar_events WHERE status != 'cancelled'"
                ).fetchall()
            finally:
                conn.close()
        if not legacy_rows:
            return {"ok": True, "migrated": 0}
        existing = proactive_engine.list_calendar_events()
        existing_sigs = {(str(e.get("title") or "").strip().lower(), str(e.get("start_iso") or "")[:16]) for e in existing}
        migrated = 0
        for _eid, title, start_at, end_at, notes, _status in legacy_rows:
            sig = (str(title or "").strip().lower(), str(start_at or "")[:16])
            if sig in existing_sigs:
                continue
            try:
                proactive_engine.add_calendar_event(
                    title=str(title),
                    start_iso=str(start_at),
                    end_iso=str(end_at or ""),
                    notes=str(notes or ""),
                )
                existing_sigs.add(sig)
                migrated += 1
            except Exception:
                continue
        return {"ok": True, "migrated": migrated}
