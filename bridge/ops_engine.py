"""AOI Operations, Cloud Sync, Kulon Studio, Commute Radar, Telegram & Backup Engine."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import html as html_lib
import hmac
import json
import mimetypes
import os
import re
import sqlite3
import subprocess
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

import httpx
from runtime_resources import ResourceAdmissionDenied, ResourceCoordinator

WIB = timezone(timedelta(hours=7))
TELEGRAM_DOCUMENT_MAX_BYTES = 50 * 1024 * 1024

ALLOWLISTED_SERVICES: dict[str, dict[str, Any]] = {
    "aoi": {"label": "AOI Bridge", "unit": "aoi.service", "kind": "systemd"},
    "aoi-tunnel": {"label": "Cloudflare Tunnel", "unit": "aoi-tunnel.service", "kind": "systemd"},
    "caddy": {"label": "Caddy TLS Gateway", "unit": "caddy.service", "kind": "systemd"},
    "undira-reminder": {"label": "UNDIRA Reminder", "unit": "undira-reminder.service", "kind": "systemd"},
    "openclaw": {"label": "OpenClaw Gateway", "unit": "openclaw", "kind": "process"},
}

_ICS_WEEKDAYS = {
    "MO": 0,
    "TU": 1,
    "WE": 2,
    "TH": 3,
    "FR": 4,
    "SA": 5,
    "SU": 6,
}

_SECRET_REDACT_RE = re.compile(
    r"(bot\d+:[A-Za-z0-9_-]{20,}|Bearer\s+[A-Za-z0-9._-]{12,}|AIza[0-9A-Za-z_-]{20,}|sk-[A-Za-z0-9_-]{16,}|Basic\s+[A-Za-z0-9+/=]{8,})",
    re.IGNORECASE,
)


def _now_wib() -> datetime:
    return datetime.now(WIB)


def _now_wib_str() -> str:
    return _now_wib().strftime("%Y-%m-%d %H:%M:%S WIB")


def _parse_wib_datetime(raw: str | None) -> datetime | None:
    value = str(raw or "").strip()
    if not value:
        return None
    if value.endswith(" WIB"):
        value = value[:-4]
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=WIB)
    return parsed.astimezone(WIB)


def _redact_secrets(text: str) -> str:
    return _SECRET_REDACT_RE.sub("[REDACTED]", text)


def _safe_filename(name: str, default_ext: str = ".json") -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", name.strip()).strip("._")
    if not cleaned:
        cleaned = f"draft_{int(time.time())}{default_ext}"
    if "." not in cleaned:
        cleaned += default_ext
    return cleaned[:96]


def _read_openclaw_telegram_defaults(workspace_dir: Path) -> tuple[str, str]:
    """Read Telegram bot token & owner chat ID from openclaw.json as safe fallback."""
    candidates = [
        workspace_dir.parent / "openclaw.json",
        Path("/home/openclaw/.openclaw/openclaw.json"),
    ]
    for path in candidates:
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            tg = (data.get("channels") or {}).get("telegram") or {}
            token = str(tg.get("botToken") or "").strip()
            allow = tg.get("allowFrom") or []
            chat_id = str(allow[0]).strip() if allow else ""
            if token or chat_id:
                return token, chat_id
        except (OSError, json.JSONDecodeError):
            continue
    return "", ""


def _parse_ics_schedule(ics_path: Path, now: datetime | None = None) -> list[dict[str, Any]]:
    """Parse UNDIRA .ics calendar into upcoming class countdown items."""
    if not ics_path.is_file():
        return []
    try:
        raw = ics_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []

    # Unfold RFC5545 folded lines
    unfolded = re.sub(r"\r?\n[ \t]", "", raw)
    events: list[dict[str, Any]] = []
    cur: dict[str, str] | None = None
    for line in unfolded.splitlines():
        line = line.strip()
        if line == "BEGIN:VEVENT":
            cur = {}
            continue
        if line == "END:VEVENT" and cur is not None:
            events.append(cur)
            cur = None
            continue
        if cur is not None and ":" in line:
            key_raw, val = line.split(":", 1)
            key = key_raw.split(";", 1)[0].upper()
            cur[key] = val.replace("\\n", "\n").replace("\\,", ",").strip()

    ref = now or _now_wib()
    parsed: list[dict[str, Any]] = []

    for idx, ev in enumerate(events):
        summary = ev.get("SUMMARY", "").strip()
        dtstart_raw = ev.get("DTSTART", "")
        dtend_raw = ev.get("DTEND", "")
        rrule = ev.get("RRULE", "")
        desc = ev.get("DESCRIPTION", "")
        location = ev.get("LOCATION", "")

        m_start = re.search(r"(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})", dtstart_raw)
        m_end = re.search(r"(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})", dtend_raw)
        if not summary or not m_start:
            continue

        start_h, start_min = int(m_start.group(4)), int(m_start.group(5))
        end_h = int(m_end.group(4)) if m_end else (start_h + 2) % 24
        end_min = int(m_end.group(5)) if m_end else start_min

        byday_m = re.search(r"BYDAY=([A-Z]{2})", rrule)
        if byday_m and byday_m.group(1) in _ICS_WEEKDAYS:
            target_wd = _ICS_WEEKDAYS[byday_m.group(1)]
            days_ahead = (target_wd - ref.weekday()) % 7
            cand = ref.replace(hour=start_h, minute=start_min, second=0, microsecond=0) + timedelta(days=days_ahead)
            if cand + timedelta(hours=2) < ref:
                cand += timedelta(days=7)
            day_label = cand.strftime("%a")
        else:
            cand = datetime(
                int(m_start.group(1)),
                int(m_start.group(2)),
                int(m_start.group(3)),
                start_h,
                start_min,
                tzinfo=WIB,
            )
            day_label = cand.strftime("%a")

        delta_min = int((cand - ref).total_seconds() // 60)
        lecturer = ""
        portal_url = ""
        meet_url = ""
        for dline in desc.splitlines():
            low = dline.lower()
            if low.startswith("dosen:"):
                lecturer = dline.split(":", 1)[1].strip()
            elif low.startswith("portal:"):
                portal_url = dline.split(":", 1)[1].strip()
            elif "meet.google.com" in low or low.startswith("google meet:"):
                meet_url = dline.split(":", 1)[1].strip() if ":" in dline and not dline.startswith("http") else dline.strip()
        if not meet_url and location.startswith("http"):
            meet_url = location

        parsed.append(
            {
                "id": ev.get("UID") or f"ics-{idx}",
                "course": summary,
                "lecturer": lecturer,
                "day": day_label,
                "time_window": f"{start_h:02d}:{start_min:02d}–{end_h:02d}:{end_min:02d} WIB",
                "next_start_iso": cand.isoformat(),
                "minutes_until": delta_min,
                "is_live_now": -120 <= delta_min <= 15,
                "portal_url": portal_url,
                "meet_url": meet_url,
            }
        )

    parsed.sort(key=lambda x: x["minutes_until"])
    return parsed


class OpsEngine:
    """Unified AOI ops store: Cloud Chat Sync, Quick Drop, Kulon Studio, Commute Radar, Telegram, Automations & Backups."""

    def __init__(
        self,
        workspace_dir: Path | str,
        auto_init: bool = True,
        resource_coordinator: ResourceCoordinator | None = None,
    ) -> None:
        self.workspace_dir = Path(workspace_dir)
        self.resource_coordinator = resource_coordinator
        self.db_path = self.workspace_dir / "memory" / "aoi_ops.db"
        self.drops_dir = self.workspace_dir / "memory" / "quick_drops"
        self.kulon_dir = self.workspace_dir / "kulon_drafts"
        self._lock = threading.Lock()
        self._schema_ready = False
        self._commute_mem_cache: dict[str, Any] | None = None
        self._commute_mem_ts: float = 0.0
        self._weather_intelligence: Any | None = None
        self._chat_event_lock = threading.Lock()
        self._chat_event_seq: int = 0
        self._chat_event_log: list[dict[str, Any]] = []
        self._chat_listeners: list[Callable[[dict[str, Any]], None]] = []
        if auto_init:
            self.ensure_schema()

    def subscribe_chat_events(self, callback: Callable[[dict[str, Any]], None]) -> Callable[[], None]:
        with self._chat_event_lock:
            self._chat_listeners.append(callback)

        def _unsub() -> None:
            with self._chat_event_lock:
                try:
                    self._chat_listeners.remove(callback)
                except ValueError:
                    pass

        return _unsub

    def get_latest_chat_event_seq(self) -> int:
        with self._chat_event_lock:
            return self._chat_event_seq

    def list_chat_events_since(self, since_seq: int = 0, limit: int = 100) -> list[dict[str, Any]]:
        with self._chat_event_lock:
            matched = [ev for ev in self._chat_event_log if int(ev.get("seq") or 0) > since_seq]
            return matched[: max(1, min(200, int(limit)))]

    def _emit_chat_event(
        self,
        event_type: str,
        *,
        thread_id: str,
        title: str = "",
        updated_at: int | None = None,
        message_count: int | None = None,
        source_interface: str = "",
        device_id: str | None = None,
        turn_id: str | None = None,
    ) -> dict[str, Any]:
        with self._chat_event_lock:
            self._chat_event_seq += 1
            ev = {
                "seq": self._chat_event_seq,
                "event_type": event_type,
                "thread_id": thread_id,
                "title": title,
                "updated_at": int(updated_at or int(time.time() * 1000)),
                "message_count": message_count,
                "source_interface": source_interface,
                "device_id": device_id,
                "turn_id": turn_id,
                "recorded_at_ms": int(time.time() * 1000),
            }
            self._chat_event_log.append(ev)
            if len(self._chat_event_log) > 250:
                self._chat_event_log = self._chat_event_log[-250:]
            listeners = list(self._chat_listeners)
        for cb in listeners:
            try:
                cb(ev)
            except Exception:
                pass
        return ev

    def attach_weather_intelligence(self, weather_intelligence: Any) -> None:
        """Use the app's shared weather adapter and Web Intelligence cache."""
        self._weather_intelligence = weather_intelligence

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.db_path, timeout=8.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    def ensure_schema(self) -> None:
        if self._schema_ready and self.db_path.is_file():
            return
        with self._lock:
            if self._schema_ready and self.db_path.is_file():
                return
            conn = self._connect()
            try:
                had_activity_table = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'worker_activity_days'"
                ).fetchone() is not None
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS chat_threads (
                        id TEXT PRIMARY KEY,
                        title TEXT NOT NULL,
                        updated_at INTEGER NOT NULL,
                        messages_json TEXT NOT NULL,
                        message_count INTEGER NOT NULL DEFAULT 0,
                        synced_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS quick_drops (
                        id TEXT PRIMARY KEY,
                        kind TEXT NOT NULL DEFAULT 'text',
                        title TEXT NOT NULL,
                        content TEXT NOT NULL DEFAULT '',
                        source_device TEXT NOT NULL DEFAULT 'web',
                        file_name TEXT,
                        mime_type TEXT,
                        file_path TEXT,
                        preview_data_url TEXT,
                        pinned_to_brain INTEGER NOT NULL DEFAULT 0,
                        created_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS telegram_events (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        direction TEXT NOT NULL,
                        kind TEXT NOT NULL,
                        summary TEXT NOT NULL,
                        ok INTEGER NOT NULL DEFAULT 1,
                        error TEXT,
                        delivery_method TEXT,
                        artifact_id TEXT,
                        created_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS telegram_inbound_seen (
                        item_key TEXT PRIMARY KEY,
                        source TEXT NOT NULL,
                        ingested_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS automation_runs (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        job_id TEXT NOT NULL,
                        status TEXT NOT NULL,
                        summary TEXT NOT NULL,
                        duration_ms INTEGER NOT NULL DEFAULT 0,
                        ran_at TEXT NOT NULL,
                        source TEXT NOT NULL DEFAULT 'manual',
                        started_at TEXT NOT NULL DEFAULT '',
                        finished_at TEXT
                    );
                    CREATE TABLE IF NOT EXISTS ops_kv (
                        key TEXT PRIMARY KEY,
                        value TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS worker_activity_days (
                        day TEXT NOT NULL,
                        category TEXT NOT NULL,
                        count INTEGER NOT NULL DEFAULT 0,
                        PRIMARY KEY (day, category)
                    );
                    CREATE TABLE IF NOT EXISTS pocketdock_tasks (
                        id TEXT PRIMARY KEY,
                        payload_json TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );
                    """
                )
                automation_columns = {
                    str(row["name"])
                    for row in conn.execute("PRAGMA table_info(automation_runs)").fetchall()
                }
                if "source" not in automation_columns:
                    conn.execute("ALTER TABLE automation_runs ADD COLUMN source TEXT NOT NULL DEFAULT 'manual'")
                if "started_at" not in automation_columns:
                    conn.execute("ALTER TABLE automation_runs ADD COLUMN started_at TEXT NOT NULL DEFAULT ''")
                if "finished_at" not in automation_columns:
                    conn.execute("ALTER TABLE automation_runs ADD COLUMN finished_at TEXT")
                conn.execute("UPDATE automation_runs SET started_at = ran_at WHERE started_at = ''")
                now_iso = _now_wib().isoformat(timespec="seconds")
                interrupted_rows = conn.execute(
                    "SELECT id, started_at FROM automation_runs WHERE status = 'running'"
                ).fetchall()
                for row in interrupted_rows:
                    started = _parse_wib_datetime(str(row["started_at"] or ""))
                    elapsed = int(max(0.0, (_now_wib() - started).total_seconds() * 1000)) if started else 0
                    conn.execute(
                        "UPDATE automation_runs SET status = 'interrupted', summary = 'Process exited before run completed', duration_ms = ?, finished_at = ? WHERE id = ?",
                        (elapsed, now_iso, row["id"]),
                    )
                conn.execute(
                    "CREATE UNIQUE INDEX IF NOT EXISTS idx_automation_runs_active_job ON automation_runs(job_id) WHERE status = 'running'"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_automation_runs_started ON automation_runs(started_at DESC)"
                )
                if not had_activity_table:
                    historical_runs = conn.execute(
                        "SELECT started_at, ran_at FROM automation_runs"
                    ).fetchall()
                    for row in historical_runs:
                        started = _parse_wib_datetime(str(row["started_at"] or row["ran_at"] or ""))
                        if started:
                            self._increment_activity_day(conn, started.date().isoformat(), "automations")
                telegram_columns = {
                    str(row["name"])
                    for row in conn.execute("PRAGMA table_info(telegram_events)").fetchall()
                }
                if "delivery_method" not in telegram_columns:
                    conn.execute("ALTER TABLE telegram_events ADD COLUMN delivery_method TEXT")
                if "artifact_id" not in telegram_columns:
                    conn.execute("ALTER TABLE telegram_events ADD COLUMN artifact_id TEXT")
                conn.commit()
                self._schema_ready = True
            finally:
                conn.close()

    @staticmethod
    def _increment_activity_day(conn: sqlite3.Connection, day: str, category: str) -> None:
        conn.execute(
            "INSERT INTO worker_activity_days (day, category, count) VALUES (?, ?, 1) ON CONFLICT(day, category) DO UPDATE SET count = count + 1",
            (day, category),
        )

    # ── 0. Persistent Local PocketDock Fallback Queue (Live VPS Mode) ─────────

    def list_pocketdock_tasks(self) -> list[dict[str, Any]]:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT payload_json FROM pocketdock_tasks ORDER BY rowid ASC"
                ).fetchall()
            finally:
                conn.close()
        out: list[dict[str, Any]] = []
        for r in rows:
            try:
                item = json.loads(r["payload_json"])
                if isinstance(item, dict):
                    out.append(item)
            except json.JSONDecodeError:
                continue
        return out

    def upsert_pocketdock_tasks(self, normalized_tasks: list[dict[str, Any]]) -> tuple[int, list[dict[str, Any]]]:
        self.ensure_schema()
        now_s = _now_wib_str()
        with self._lock:
            conn = self._connect()
            try:
                for task in normalized_tasks:
                    tid = str(task.get("id") or f"task-{uuid.uuid4().hex[:10]}")
                    task_copy = {**task, "id": tid}
                    if bool(task_copy.get("deleted")):
                        conn.execute("DELETE FROM pocketdock_tasks WHERE id = ?", (tid,))
                    else:
                        conn.execute(
                            """
                            INSERT INTO pocketdock_tasks (id, payload_json, updated_at)
                            VALUES (?, ?, ?)
                            ON CONFLICT(id) DO UPDATE SET
                                payload_json = excluded.payload_json,
                                updated_at = excluded.updated_at
                            """,
                            (tid, json.dumps(task_copy, ensure_ascii=False), now_s),
                        )
                conn.commit()
            finally:
                conn.close()
        return len(normalized_tasks), self.list_pocketdock_tasks()

    # ── 1. Chat Thread Cloud Sync ─────────────────────────────────────────────

    def list_chat_threads(self, limit: int | None = None) -> list[dict[str, Any]]:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                if limit is not None:
                    rows = conn.execute(
                        "SELECT id, title, updated_at, messages_json, synced_at FROM chat_threads ORDER BY updated_at DESC LIMIT ?",
                        (max(1, int(limit)),),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT id, title, updated_at, messages_json, synced_at FROM chat_threads ORDER BY updated_at DESC"
                    ).fetchall()
            finally:
                conn.close()
        out: list[dict[str, Any]] = []
        for r in rows:
            try:
                msgs = json.loads(r["messages_json"])
            except json.JSONDecodeError:
                msgs = []
            if not isinstance(msgs, list):
                msgs = []
            out.append(
                {
                    "id": r["id"],
                    "title": r["title"],
                    "updatedAt": int(r["updated_at"]),
                    "messages": msgs,
                    "syncedAt": r["synced_at"],
                }
            )
        return out

    def upsert_chat_thread(self, thread: dict[str, Any]) -> dict[str, Any]:
        self.ensure_schema()
        tid = str(thread.get("id") or "").strip()[:80]
        if not tid:
            raise ValueError("Thread id is required")
        title = str(thread.get("title") or "New conversation").strip()[:120] or "New conversation"
        updated_at = int(thread.get("updatedAt") or int(time.time() * 1000))
        messages = thread.get("messages") if isinstance(thread.get("messages"), list) else []
        # Load existing messages so edited messages preserve original created_at & track updated_at separately
        existing_thread = self.get_chat_thread(tid)
        existing_by_id: dict[str, dict[str, Any]] = {}
        if existing_thread and isinstance(existing_thread.get("messages"), list):
            for em in existing_thread["messages"]:
                if isinstance(em, dict) and em.get("id"):
                    existing_by_id[str(em["id"])] = em

        # Strip massive inline base64 previews over 120KB to keep SQLite nimble
        now_edit_ms = int(time.time() * 1000)
        now_edit_utc = datetime.fromtimestamp(now_edit_ms / 1000, tz=timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
        sanitized_msgs: list[dict[str, Any]] = []
        for idx, msg in enumerate(messages, start=1):
            if not isinstance(msg, dict):
                continue
            item = dict(msg)
            mid = str(item.get("id") or "")
            if mid and mid in existing_by_id:
                prev = existing_by_id[mid]
                # Never overwrite authoritative original creation timestamp on edit
                for k in ("createdAt", "created_at_ms", "created_at", "timezone", "recorded_at_ms", "source_surface", "sourceInterface"):
                    if prev.get(k) is not None:
                        item[k] = prev[k]
                if str(item.get("content") or "") != str(prev.get("content") or ""):
                    item["updated_at_ms"] = now_edit_ms
                    item["updated_at"] = now_edit_utc
            # Preserve sequence without fabricating unknown historical timestamps
            item.setdefault("sequence", idx)
            item.setdefault("conversation_id", tid)
            if item.get("createdAt") is not None and not item.get("created_at"):
                try:
                    c_ms = int(item["createdAt"])
                    item["created_at_ms"] = c_ms
                    item["created_at"] = datetime.fromtimestamp(c_ms / 1000, tz=timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
                except (TypeError, ValueError, OSError):
                    pass
            atts = item.get("attachments")
            if isinstance(atts, list):
                clean_atts = []
                for a in atts[:6]:
                    if not isinstance(a, dict):
                        continue
                    ca = dict(a)
                    if isinstance(ca.get("previewUrl"), str) and len(ca["previewUrl"]) > 120_000:
                        ca.pop("previewUrl", None)
                    clean_atts.append(ca)
                item["attachments"] = clean_atts
            sanitized_msgs.append(item)

        synced_at = _now_wib_str()
        with self._lock:
            conn = self._connect()
            try:
                existing = conn.execute(
                    "SELECT updated_at, message_count FROM chat_threads WHERE id = ?",
                    (tid,),
                ).fetchone()
                # Preserve newer or richer version if client sends stale snapshot
                if existing and int(existing["updated_at"]) > updated_at and int(existing["message_count"]) > len(sanitized_msgs):
                    pass
                else:
                    conn.execute(
                        """
                        INSERT INTO chat_threads (id, title, updated_at, messages_json, message_count, synced_at)
                        VALUES (?, ?, ?, ?, ?, ?)
                        ON CONFLICT(id) DO UPDATE SET
                            title = excluded.title,
                            updated_at = excluded.updated_at,
                            messages_json = excluded.messages_json,
                            message_count = excluded.message_count,
                            synced_at = excluded.synced_at
                        """,
                        (tid, title, updated_at, json.dumps(sanitized_msgs), len(sanitized_msgs), synced_at),
                    )
                    conn.commit()
            finally:
                conn.close()
        result = {
            "id": tid,
            "title": title,
            "updatedAt": updated_at,
            "messages": sanitized_msgs,
            "syncedAt": synced_at,
        }
        last_msg = sanitized_msgs[-1] if sanitized_msgs else {}
        self._emit_chat_event(
            "thread_updated",
            thread_id=tid,
            title=title,
            updated_at=updated_at,
            message_count=len(sanitized_msgs),
            source_interface=str(last_msg.get("sourceInterface") or last_msg.get("source_surface") or ""),
            device_id=last_msg.get("deviceId"),
            turn_id=last_msg.get("turnId"),
        )
        return result

    def sync_chat_threads(self, client_threads: list[dict[str, Any]]) -> list[dict[str, Any]]:
        self.ensure_schema()
        for t in client_threads:
            if isinstance(t, dict) and t.get("id"):
                try:
                    self.upsert_chat_thread(t)
                except ValueError:
                    continue
        return self.list_chat_threads(limit=None)

    def get_chat_thread(self, thread_id: str) -> dict[str, Any] | None:
        self.ensure_schema()
        tid = str(thread_id or "").strip()[:80]
        if not tid:
            return None
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT id, title, updated_at, messages_json, synced_at FROM chat_threads WHERE id = ?",
                    (tid,),
                ).fetchone()
            finally:
                conn.close()
        if not row:
            return None
        try:
            msgs = json.loads(row["messages_json"])
        except json.JSONDecodeError:
            msgs = []
        if not isinstance(msgs, list):
            msgs = []
        return {
            "id": row["id"],
            "title": row["title"],
            "updatedAt": int(row["updated_at"]),
            "messages": msgs,
            "syncedAt": row["synced_at"],
        }

    def append_chat_turn(
        self,
        thread_id: str,
        *,
        user_content: str,
        assistant_content: str,
        source_interface: str = "aoi_web",
        device_id: str | None = None,
        turn_id: str | None = None,
        title_hint: str | None = None,
        timezone_name: str = "Asia/Jakarta",
        recorded_at_ms: int | None = None,
    ) -> dict[str, Any]:
        """Authoritatively append a user+assistant turn into a canonical chat_thread with full temporal metadata."""
        tid = str(thread_id or "").strip()[:80]
        if not tid:
            raise ValueError("Thread id is required")
        existing = self.get_chat_thread(tid)
        now_ms = int(time.time() * 1000)
        u_ms = now_ms - 1
        u_utc = datetime.fromtimestamp(u_ms / 1000, tz=timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
        a_utc = datetime.fromtimestamp(now_ms / 1000, tz=timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
        msgs: list[dict[str, Any]] = list(existing["messages"]) if existing else []
        existing_ids = {str(m.get("id") or "") for m in msgs if isinstance(m, dict) and m.get("id")}
        base_turn = (turn_id or f"turn-{now_ms}").strip()[:80]
        user_msg_id = f"{base_turn}-u"
        asst_msg_id = f"{base_turn}-a"

        u_text = str(user_content or "").strip()
        a_text = str(assistant_content or "").strip()
        meta: dict[str, Any] = {
            "conversation_id": tid,
            "sourceInterface": source_interface,
            "source_surface": source_interface,
            "timezone": timezone_name or "Asia/Jakarta",
            "turnId": base_turn,
        }
        if device_id:
            meta["deviceId"] = str(device_id).strip()[:96]

        if u_text and user_msg_id not in existing_ids:
            # Avoid duplicating if the last message is already the exact same user message from this turn
            last_m = msgs[-1] if msgs else None
            if not (
                isinstance(last_m, dict)
                and last_m.get("role") == "user"
                and str(last_m.get("content") or "").strip() == u_text
            ):
                u_record: dict[str, Any] = {
                    "id": user_msg_id,
                    "message_id": user_msg_id,
                    "role": "user",
                    "content": u_text,
                    "createdAt": u_ms,
                    "created_at_ms": u_ms,
                    "created_at": u_utc,
                    "sequence": len(msgs) + 1,
                    **meta,
                }
                if recorded_at_ms is not None:
                    u_record["recorded_at_ms"] = int(recorded_at_ms)
                    u_record["recorded_at"] = datetime.fromtimestamp(int(recorded_at_ms) / 1000, tz=timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
                msgs.append(u_record)
        if a_text and asst_msg_id not in existing_ids:
            msgs.append(
                {
                    "id": asst_msg_id,
                    "message_id": asst_msg_id,
                    "role": "assistant",
                    "content": a_text,
                    "createdAt": now_ms,
                    "created_at_ms": now_ms,
                    "created_at": a_utc,
                    "sequence": len(msgs) + 1,
                    **meta,
                }
            )

        title = (
            existing["title"]
            if existing and existing.get("title") and existing["title"] != "New conversation"
            else (title_hint or u_text[:64] or "New conversation").strip()[:120]
        )
        return self.upsert_chat_thread(
            {
                "id": tid,
                "title": title,
                "updatedAt": now_ms,
                "messages": msgs,
            }
        )

    def delete_chat_thread(self, thread_id: str) -> bool:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("DELETE FROM chat_threads WHERE id = ?", (thread_id,))
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    # ── 2. Cross-Device Quick Drop & Clipboard ────────────────────────────────

    def list_drops(self, limit: int | None = None) -> list[dict[str, Any]]:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                if limit is not None:
                    rows = conn.execute(
                        "SELECT * FROM quick_drops ORDER BY created_at DESC LIMIT ?",
                        (max(1, int(limit)),),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT * FROM quick_drops ORDER BY created_at DESC"
                    ).fetchall()
            finally:
                conn.close()
        return [
            {
                "id": r["id"],
                "kind": r["kind"],
                "title": r["title"],
                "content": r["content"],
                "source_device": r["source_device"],
                "file_name": r["file_name"],
                "mime_type": r["mime_type"],
                "preview_data_url": r["preview_data_url"],
                "pinned_to_brain": bool(r["pinned_to_brain"]),
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    def create_drop(
        self,
        *,
        content: str = "",
        title: str = "",
        kind: str = "text",
        source_device: str = "web",
        file_name: str | None = None,
        mime_type: str | None = None,
        data_base64: str | None = None,
        second_brain: Any | None = None,
        pin_to_brain: bool = False,
    ) -> dict[str, Any]:
        self.ensure_schema()
        clean_content = content.strip()
        if not clean_content and not data_base64:
            raise ValueError("Drop content or file attachment is required")

        resolved_kind = kind if kind in {"text", "link", "code", "file"} else "text"
        if resolved_kind == "text" and re.match(r"^https?://\S+$", clean_content):
            resolved_kind = "link"
        elif data_base64 and not clean_content:
            resolved_kind = "file"

        drop_id = uuid.uuid4().hex[:16]
        saved_path = ""
        preview_url: str | None = None

        if data_base64:
            raw_b64 = data_base64.split(",", 1)[1] if "," in data_base64 else data_base64
            raw_bytes = base64.b64decode(raw_b64)
            if len(raw_bytes) > 6 * 1024 * 1024:
                raise ValueError("Drop file exceeds 6MB limit")
            safe_fn = _safe_filename(file_name or f"drop_{drop_id}.bin", default_ext=".bin")
            ocr_txt = ""
            if mime_type and mime_type.startswith("image/"):
                try:
                    from ocr_engine import ocr_image_bytes

                    ocr_res = ocr_image_bytes(
                        raw_bytes,
                        resource_coordinator=self.resource_coordinator,
                    )
                    ocr_txt = str(ocr_res.get("text") or "").strip()
                except ResourceAdmissionDenied:
                    raise
                except Exception:
                    pass

            self.drops_dir.mkdir(parents=True, exist_ok=True)
            dest = self.drops_dir / f"{drop_id}_{safe_fn}"
            dest.write_bytes(raw_bytes)
            saved_path = str(dest)
            if mime_type and mime_type.startswith("image/"):
                if len(raw_b64) <= 180_000:
                    preview_url = f"data:{mime_type};base64,{raw_b64}"
                else:
                    try:
                        import io as _io
                        from PIL import Image as _Image, ImageOps as _ImageOps

                        im = _ImageOps.exif_transpose(_Image.open(_io.BytesIO(raw_bytes)))
                        if im.mode != "RGB":
                            im = im.convert("RGB")
                        im.thumbnail((900, 900))
                        buf = _io.BytesIO()
                        im.save(buf, format="JPEG", quality=80, optimize=True)
                        thumb_b64 = base64.b64encode(buf.getvalue()).decode("ascii")
                        preview_url = f"data:image/jpeg;base64,{thumb_b64}"
                    except Exception:
                        pass
            if ocr_txt:
                clean_content = (
                    f"{clean_content}\n\n[OCR Text]\n{ocr_txt}".strip()
                    if clean_content
                    else f"Image OCR ({safe_fn}):\n{ocr_txt}"
                )
            if not clean_content:
                clean_content = f"Uploaded file: {safe_fn} ({len(raw_bytes)} bytes)"

        clean_title = (title or "").strip()[:120]
        if not clean_title:
            if file_name:
                clean_title = file_name[:96]
            else:
                first_line = clean_content.splitlines()[0].strip() if clean_content else "Quick Drop"
                clean_title = first_line[:72] + ("…" if len(first_line) > 72 else "")

        created_at = _now_wib_str()
        pinned = 0
        if pin_to_brain and second_brain is not None:
            try:
                second_brain.upsert_note(
                    note_key=f"drop:{drop_id}",
                    source_type="quick_drop",
                    title=clean_title,
                    folder_label="Quick Drop",
                    file_path=saved_path or f"drop://{drop_id}",
                    content=clean_content,
                    extra_tags=["quick-drop", resolved_kind],
                )
                pinned = 1
            except Exception:
                pinned = 0

        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO quick_drops (
                        id, kind, title, content, source_device,
                        file_name, mime_type, file_path, preview_data_url,
                        pinned_to_brain, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        drop_id,
                        resolved_kind,
                        clean_title,
                        clean_content[:40_000],
                        (source_device or "web")[:40],
                        file_name,
                        mime_type,
                        saved_path or None,
                        preview_url,
                        pinned,
                        created_at,
                    ),
                )
                conn.commit()
            finally:
                conn.close()

        return {
            "id": drop_id,
            "kind": resolved_kind,
            "title": clean_title,
            "content": clean_content[:40_000],
            "source_device": (source_device or "web")[:40],
            "file_name": file_name,
            "mime_type": mime_type,
            "preview_data_url": preview_url,
            "pinned_to_brain": bool(pinned),
            "created_at": created_at,
        }

    def pin_drop_to_brain(self, drop_id: str, second_brain: Any) -> dict[str, Any]:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM quick_drops WHERE id = ?", (drop_id,)).fetchone()
            finally:
                conn.close()
        if not row:
            raise ValueError("Drop not found")
        note = second_brain.upsert_note(
            note_key=f"drop:{drop_id}",
            source_type="quick_drop",
            title=row["title"],
            folder_label="Quick Drop",
            file_path=row["file_path"] or f"drop://{drop_id}",
            content=row["content"],
            extra_tags=["quick-drop", row["kind"]],
        )
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("UPDATE quick_drops SET pinned_to_brain = 1 WHERE id = ?", (drop_id,))
                conn.commit()
            finally:
                conn.close()
        return {"ok": True, "drop_id": drop_id, "note": note}

    def delete_drop(self, drop_id: str) -> bool:
        self.ensure_schema()
        file_to_rm: str | None = None
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT file_path FROM quick_drops WHERE id = ?", (drop_id,)).fetchone()
                if row:
                    file_to_rm = row["file_path"]
                cur = conn.execute("DELETE FROM quick_drops WHERE id = ?", (drop_id,))
                conn.commit()
                deleted = cur.rowcount > 0
            finally:
                conn.close()
        if file_to_rm:
            try:
                p = Path(file_to_rm).resolve()
                if p.is_file() and str(p).startswith(str(self.drops_dir.resolve())):
                    p.unlink(missing_ok=True)
            except OSError:
                pass
        return deleted

    # ── 3. Kulon Drafts & UNDIRA Assignment Studio ────────────────────────────

    def get_kulon_studio(self, campus_cache: dict[str, Any] | None = None) -> dict[str, Any]:
        ics_path = self.workspace_dir / "undira_schedule.ics"
        upcoming_classes = _parse_ics_schedule(ics_path)

        deadlines: list[dict[str, Any]] = []
        if isinstance(campus_cache, dict):
            # 1. Real Kulon UNDIRA schema: courses[].assignments / quizzes / forums with needs_action
            from campus_engine import collect_pending_tasks

            for idx, p in enumerate(collect_pending_tasks(campus_cache)):
                deadlines.append(
                    {
                        "id": f"pending-{idx}",
                        "kind": p["kind"],
                        "title": p["title"],
                        "course": p["course"],
                        "due": p["due"],
                        "status": p["status"],
                        "url": p["url"],
                    }
                )
            # 2. Legacy flat lists fallback
            for key in ("tasks", "assignments", "deadlines", "quizzes", "pending", "forums"):
                arr = campus_cache.get(key)
                if not isinstance(arr, list):
                    continue
                for idx, item in enumerate(arr[:20]):
                    if isinstance(item, dict):
                        deadlines.append(
                            {
                                "id": f"{key}-{idx}",
                                "kind": key,
                                "title": str(item.get("title") or item.get("name") or item.get("course") or "Kulon Item"),
                                "course": str(item.get("course") or item.get("subject") or ""),
                                "due": str(item.get("due") or item.get("deadline") or item.get("time") or ""),
                                "status": str(item.get("status") or "pending"),
                                "url": str(item.get("url") or ""),
                            }
                        )
                    elif isinstance(item, str) and item.strip():
                        deadlines.append(
                            {
                                "id": f"{key}-{idx}",
                                "kind": key,
                                "title": item.strip(),
                                "course": "",
                                "due": "",
                                "status": "pending",
                                "url": "",
                            }
                        )

        drafts: list[dict[str, Any]] = []
        if self.kulon_dir.is_dir():
            files = sorted(
                self.kulon_dir.iterdir(),
                key=lambda p: p.stat().st_mtime if p.is_file() else 0,
                reverse=True,
            )
            for path in files[:40]:
                if not path.is_file():
                    continue
                mtime_str = datetime.fromtimestamp(path.stat().st_mtime, tz=WIB).strftime("%Y-%m-%d %H:%M WIB")
                if path.suffix.lower() == ".json":
                    try:
                        obj = json.loads(path.read_text(encoding="utf-8"))
                    except (OSError, json.JSONDecodeError):
                        continue
                    if not isinstance(obj, dict):
                        continue
                    drafts.append(
                        {
                            "filename": path.name,
                            "format": "json",
                            "course": str(obj.get("course") or "UNDIRA"),
                            "lecturer": str(obj.get("lecturer") or ""),
                            "title": str(obj.get("forum_title") or obj.get("title") or path.stem),
                            "prompt": str(obj.get("prompt") or ""),
                            "subject": str(obj.get("subject") or ""),
                            "message": str(obj.get("message") or obj.get("content") or ""),
                            "url": str(obj.get("url") or ""),
                            "updated_at": mtime_str,
                        }
                    )
                elif path.suffix.lower() in {".md", ".txt"}:
                    try:
                        text = path.read_text(encoding="utf-8", errors="replace")
                    except OSError:
                        continue
                    first_h = path.stem
                    for ln in text.splitlines()[:5]:
                        if ln.strip().startswith("#"):
                            first_h = ln.strip().lstrip("#").strip()
                            break
                    drafts.append(
                        {
                            "filename": path.name,
                            "format": "markdown",
                            "course": "Kulon Draft",
                            "lecturer": "",
                            "title": first_h,
                            "prompt": "",
                            "subject": first_h,
                            "message": text,
                            "url": "",
                            "updated_at": mtime_str,
                        }
                    )

        return {
            "ok": True,
            "ics_found": ics_path.is_file(),
            "drafts_dir": str(self.kulon_dir),
            "upcoming_classes": upcoming_classes,
            "deadlines": deadlines,
            "drafts": drafts,
            "checked_at": _now_wib_str(),
        }

    def save_kulon_draft(
        self,
        *,
        filename: str | None,
        course: str,
        title: str,
        message: str,
        lecturer: str = "",
        prompt: str = "",
        subject: str = "",
        url: str = "",
    ) -> dict[str, Any]:
        self.kulon_dir.mkdir(parents=True, exist_ok=True)
        safe_fn = _safe_filename(filename or f"draft_{title or course}", default_ext=".json")
        target = (self.kulon_dir / safe_fn).resolve()
        if not target.is_relative_to(self.kulon_dir.resolve()):
            raise ValueError("Invalid draft filename")

        if target.suffix.lower() in {".md", ".txt"}:
            target.write_text(message, encoding="utf-8")
        else:
            payload: dict[str, Any] = {}
            if target.is_file():
                try:
                    existing = json.loads(target.read_text(encoding="utf-8"))
                    if isinstance(existing, dict):
                        payload.update(existing)
                except (OSError, json.JSONDecodeError):
                    pass
            payload.update(
                {
                    "course": course or payload.get("course") or "UNDIRA",
                    "lecturer": lecturer or payload.get("lecturer") or "",
                    "forum_title": title or payload.get("forum_title") or target.stem,
                    "prompt": prompt or payload.get("prompt") or "",
                    "subject": subject or payload.get("subject") or title,
                    "message": message,
                    "url": url or payload.get("url") or "",
                }
            )
            target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

        return {"ok": True, "filename": target.name, "saved_at": _now_wib_str()}

    def delete_kulon_draft(self, filename: str) -> bool:
        if not self.kulon_dir.is_dir():
            return False
        safe_fn = Path(filename).name
        target = (self.kulon_dir / safe_fn).resolve()
        if not target.is_relative_to(self.kulon_dir.resolve()) or not target.is_file():
            return False
        target.unlink()
        return True

    # ── 4. Live Commute Radar (Pekayon ↔ Cikarang Utara) ──────────────────────

    @staticmethod
    def _classify_rain_risk(max_prob: float | None, max_rain_mm: float | None) -> tuple[str, str]:
        if max_prob is None and max_rain_mm is None:
            return "unknown", "Weather risk could not be assessed because forecast measurements are unavailable."
        if (max_rain_mm is not None and max_rain_mm >= 2.0) or (max_prob is not None and max_prob >= 70):
            return "high", "Elevated rain risk in the available forecast; bring rain protection."
        if (max_rain_mm is not None and max_rain_mm >= 0.3) or (max_prob is not None and max_prob >= 40):
            return "moderate", "Rain is possible in the available forecast; carry rain protection."
        return "low", "Lower rain signal in the available forecast window."

    async def get_commute_radar(self, force: bool = False) -> dict[str, Any]:
        now_ts = time.monotonic()
        if not force and self._commute_mem_cache and (now_ts - self._commute_mem_ts) < 900:
            return dict(self._commute_mem_cache)

        def unavailable(error: str) -> dict[str, Any]:
            stops = [
                {
                    "id": key,
                    "label": label,
                    "current_temp_c": None,
                    "current_rain_mm": None,
                    "current_valid_at": None,
                    "current_rain_validity": None,
                    "wind_kmh": None,
                    "max_rain_prob_6h": None,
                    "risk": "unknown",
                    "risk_source": None,
                    "risk_basis": None,
                    "hourly": [],
                    "providers": {},
                    "error": error,
                }
                for key, label in (
                    ("pekayon", "Pekayon Jaya, Bekasi Selatan"),
                    ("simpangan", "Simpangan, Cikarang Utara"),
                    ("waluya", "Waluya, Cikarang Utara"),
                )
            ]
            return {
                "ok": False,
                "source": "unavailable",
                "stale": False,
                "corridor": "Pekayon ↔ Cikarang Utara",
                "overall_risk": "unknown",
                "advisory": "Weather conditions could not be verified.",
                "traffic_status": "unavailable",
                "campus_weather": {
                    "ok": False,
                    "location": "UNDIRA, Tanjung Duren",
                    "temperature_c": None,
                    "rain_mm": None,
                    "valid_at": None,
                    "provider": None,
                    "freshness": "unavailable",
                },
                "error": error,
                "stops": stops,
                "checked_at": _now_wib_str(),
            }

        if os.getenv("PYTEST_CURRENT_TEST") or os.getenv("FRIDAY_DISABLE_LIVE_PROBES") == "1":
            return unavailable("Live weather probe disabled in test/offline mode.")
        weather = self._weather_intelligence
        if weather is None:
            return unavailable("Shared weather provider adapter is not attached.")

        try:
            route = await weather.get_commute_weather("Pekayon", "Cikarang Utara", refresh=force)
            route_window = route.get("window") or {}
            try:
                campus_result = await weather.get_weather(
                    "UNDIRA",
                    window_start=route_window.get("evaluated_from"),
                    window_end=route_window.get("evaluated_through"),
                    refresh=force,
                )
            except Exception as campus_exc:
                campus_result = {"ok": False, "error": f"{type(campus_exc).__name__}: {str(campus_exc)[:120]}", "providers": {}}
            stops: list[dict[str, Any]] = []
            for index, item in enumerate(route.get("stops") or []):
                location = item.get("location") or {}
                providers = item.get("providers") or {}
                open_meteo = providers.get("open_meteo") or {}
                current = open_meteo.get("current") or {}
                forecast_hours = open_meteo.get("hourly") or []
                rain_values = [
                    h.get("precipitation_probability_pct")
                    for h in forecast_hours
                    if isinstance(h.get("precipitation_probability_pct"), (float, int))
                ]
                rain_mm_values = [
                    h.get("rain_mm")
                    for h in forecast_hours
                    if isinstance(h.get("rain_mm"), (float, int))
                ]
                max_probability = max(rain_values) if rain_values else None
                max_rain_mm = max(rain_mm_values) if rain_mm_values else None
                risk, _ = self._classify_rain_risk(max_probability, max_rain_mm)
                requested = str(item.get("requested_location") or location.get("name") or f"stop-{index + 1}")
                stops.append(
                    {
                        "id": re.sub(r"[^a-z0-9]+", "-", requested.casefold()).strip("-"),
                        "label": location.get("resolved") or requested,
                        "current_temp_c": current.get("temperature_c"),
                        "current_rain_mm": current.get("rain_mm"),
                        "current_valid_at": current.get("valid_at"),
                        "current_rain_validity": current.get("precipitation_validity"),
                        "wind_kmh": current.get("wind_speed_kmh"),
                        "max_rain_prob_6h": max_probability,
                        "risk": risk,
                        "risk_source": "Open-Meteo" if open_meteo.get("ok") else None,
                        "risk_basis": "Open-Meteo hourly precipitation probability and rain amount in the requested window",
                        "hourly": [
                            {
                                "hour": str(hour.get("valid_at") or "")[11:16] or "—",
                                "valid_at": hour.get("valid_at"),
                                "temp_c": hour.get("temperature_c"),
                                "rain_prob": hour.get("precipitation_probability_pct"),
                                "rain_mm": hour.get("rain_mm"),
                            }
                            for hour in forecast_hours[:6]
                        ],
                        "providers": {
                            key: {
                                field: provider.get(field)
                                for field in ("source", "source_url", "source_status", "retrieved_at", "validated_at", "cache_age_seconds", "freshness")
                            }
                            | (
                                {
                                    "current": {
                                        field: current[field]
                                        for field in (
                                            "valid_at", "temperature_c", "apparent_temperature_c", "precipitation_mm",
                                            "precipitation_validity", "rain_mm", "rain_validity", "wind_speed_kmh",
                                        )
                                        if field in current and current[field] is not None
                                    }
                                }
                                if key == "open_meteo"
                                else {
                                    "forecast": [
                                        {
                                            field: row[field]
                                            for field in (
                                                "analysis_at", "valid_at_local", "temperature_c", "condition",
                                                "wind_speed_kmh", "wind_direction",
                                            )
                                            if field in row and row[field] is not None
                                        }
                                        for row in (provider.get("forecast") or [])[:3]
                                    ]
                                }
                            )
                            for key, provider in providers.items()
                        },
                        "error": item.get("error"),
                    }
                )

            probabilities = [s["max_rain_prob_6h"] for s in stops if s["max_rain_prob_6h"] is not None]
            rain_amounts = [
                hour["rain_mm"] for stop in stops for hour in stop["hourly"]
                if hour["rain_mm"] is not None
            ]
            if any(stop["risk"] == "unknown" for stop in stops):
                overall_risk = "unknown"
                advisory = "Weather could not be verified at every route point; check the per-stop readings."
            else:
                overall_risk, advisory = self._classify_rain_risk(
                    max(probabilities) if probabilities else None,
                    max(rain_amounts) if rain_amounts else None,
                )
            source_names = sorted(
                {
                    str(provider.get("source"))
                    for stop in stops
                    for provider in (stop.get("providers") or {}).values()
                    if provider.get("source_status") not in {"unavailable", None}
                    if provider.get("source")
                }
            )
            provider_freshness = [
                str(provider.get("freshness"))
                for stop in stops
                for provider in (stop.get("providers") or {}).values()
                if provider.get("source_status") not in {"unavailable", None}
            ]
            campus_providers = campus_result.get("providers") or {}
            campus_open = campus_providers.get("open_meteo") or {}
            campus_current = campus_open.get("current") or {}
            if campus_open.get("source_status") not in {"unavailable", None}:
                provider_freshness.append(str(campus_open.get("freshness") or "unknown"))
            retrieved_times = [
                    str(provider.get("retrieved_at"))
                    for stop in stops
                    for provider in (stop.get("providers") or {}).values()
                    if provider.get("retrieved_at")
            ]
            if campus_open.get("retrieved_at"):
                retrieved_times.append(str(campus_open["retrieved_at"]))
            provider_retrieved_at = max(retrieved_times, default=None)
            campus_weather = {
                "ok": bool(campus_result.get("ok") and campus_open.get("ok")),
                "location": (campus_result.get("location") or {}).get("resolved") or "UNDIRA, Tanjung Duren",
                "temperature_c": campus_current.get("temperature_c"),
                "rain_mm": campus_current.get("rain_mm"),
                "rain_validity": campus_current.get("precipitation_validity"),
                "valid_at": campus_current.get("valid_at"),
                "provider": campus_open.get("source"),
                "retrieved_at": campus_open.get("retrieved_at"),
                "freshness": campus_open.get("freshness", "unavailable"),
                "error": campus_result.get("error"),
            }
            payload = {
                "ok": bool(route.get("ok")),
                "source": " + ".join(source_names) if source_names else "unavailable",
                "stale": any(value in {"stale", "stale_fallback"} for value in provider_freshness),
                "corridor": "Pekayon ↔ Cikarang Utara",
                "overall_risk": overall_risk,
                "advisory": advisory,
                "traffic_status": "unavailable",
                "risk_source": "Open-Meteo hourly forecast only",
                "risk_basis": "Maximum Open-Meteo hourly precipitation probability and rain amount across route points; unknown when data is missing",
                "providers": source_names,
                "weather_window": route.get("window"),
                "provider_retrieved_at": provider_retrieved_at,
                "campus_weather": campus_weather,
                "errors": [stop["error"] for stop in stops if stop.get("error")],
                "stops": stops,
                "checked_at": _now_wib_str(),
                "trust_level": "untrusted_external_web",
            }
            self._commute_mem_cache = payload
            self._commute_mem_ts = now_ts
            return payload
        except Exception as exc:
            return unavailable(f"{type(exc).__name__}: {str(exc)[:140]}")

    # ── 5. Telegram Two-Way Sync (Zero-Conflict with OpenClaw) ────────────────

    def _telegram_creds(self) -> tuple[str, str, str]:
        env_tok = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
        env_chat = os.getenv("TELEGRAM_CHAT_ID", "").strip()
        inbound_tok = os.getenv("AOI_TELEGRAM_INBOUND_TOKEN", "").strip()
        if not env_tok or not env_chat:
            oc_tok, oc_chat = _read_openclaw_telegram_defaults(self.workspace_dir)
            env_tok = env_tok or oc_tok
            env_chat = env_chat or oc_chat
        return env_tok, env_chat, inbound_tok

    def _log_telegram_event(
        self,
        direction: str,
        kind: str,
        summary: str,
        ok: bool = True,
        error: str | None = None,
        *,
        delivery_method: str | None = None,
        artifact_id: str | None = None,
    ) -> None:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "INSERT INTO telegram_events (direction, kind, summary, ok, error, delivery_method, artifact_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        direction,
                        kind,
                        summary[:300],
                        1 if ok else 0,
                        (error or "")[:240] or None,
                        delivery_method,
                        artifact_id,
                        _now_wib_str(),
                    ),
                )
                conn.commit()
            finally:
                conn.close()

    def get_telegram_status(self) -> dict[str, Any]:
        self.ensure_schema()
        out_tok, chat_id, inbound_tok = self._telegram_creds()
        with self._lock:
            conn = self._connect()
            try:
                events = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT id, direction, kind, summary, ok, error, delivery_method, artifact_id, created_at FROM telegram_events ORDER BY id DESC LIMIT 15"
                    ).fetchall()
                ]
                seen_count = int(conn.execute("SELECT COUNT(*) FROM telegram_inbound_seen").fetchone()[0])
            finally:
                conn.close()

        openclaw_inbound_dirs = [
            p
            for p in (
                self.workspace_dir / "media" / "inbound",
                self.workspace_dir.parent / "media" / "inbound",
            )
            if p.is_dir()
        ]
        inbound_mode = (
            "direct_poll+openclaw_mirror"
            if inbound_tok
            else ("openclaw_mirror" if openclaw_inbound_dirs else "standby")
        )
        return {
            "ok": True,
            "outbound_ready": bool(out_tok and chat_id),
            "chat_id_masked": f"***{chat_id[-4:]}" if len(chat_id) >= 4 else ("configured" if chat_id else ""),
            "inbound_mode": inbound_mode,
            "openclaw_conflict_safe": True,
            "synced_inbound_count": seen_count,
            "events": [
                {
                    "id": e["id"],
                    "direction": e["direction"],
                    "kind": e["kind"],
                    "summary": e["summary"],
                    "ok": bool(e["ok"]),
                    "error": e["error"],
                    "delivery_method": e["delivery_method"],
                    "created_at": e["created_at"],
                }
                for e in events
            ],
        }

    async def send_telegram_message(
        self,
        text: str,
        *,
        kind: str = "custom",
        intel_engine: Any | None = None,
        delivery_method: str | None = None,
        artifact_id: str | None = None,
        urgency: str = "normal",
        respect_quiet_hours: bool = False,
        reply_markup: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        clean = text.strip()
        if not clean:
            raise ValueError("Telegram message text is required")

        if respect_quiet_hours and urgency != "critical":
            now_h = _now_wib().hour
            if now_h >= 23 or now_h < 6:
                self._log_telegram_event(
                    "outbound", kind, clean[:120], ok=True,
                    delivery_method="quiet_hours_deferred", artifact_id=artifact_id,
                )
                return {"ok": True, "delivered": False, "deferred": True, "reason": "quiet_hours", "kind": kind}

        token, chat_id, _ = self._telegram_creds()
        event_summary = (
            f"Artifact {artifact_id} temporary link"
            if delivery_method == "temporary_link" and artifact_id
            else clean[:140]
        )
        if not token or not chat_id:
            msg = "Telegram credentials not configured — saved to AOI Alerts fallback instead."
            self._log_telegram_event(
                "outbound", kind, event_summary[:120], ok=False, error="missing_credentials",
                delivery_method=delivery_method, artifact_id=artifact_id,
            )
            if intel_engine is not None and hasattr(intel_engine, "add_alert"):
                try:
                    fallback_text = (
                        f"Telegram temporary link delivery unavailable for artifact {artifact_id}."
                        if delivery_method == "temporary_link" and artifact_id
                        else clean[:220]
                    )
                    intel_engine.add_alert(f"Telegram Fallback ({kind})", fallback_text, severity="info")
                except Exception:
                    pass
            return {"ok": False, "delivered": False, "fallback_used": True, "detail": msg}

        if os.getenv("PYTEST_CURRENT_TEST"):
            self._log_telegram_event(
                "outbound", kind, event_summary[:120], ok=True,
                delivery_method=delivery_method, artifact_id=artifact_id,
            )
            return {"ok": True, "delivered": True, "simulated": True, "kind": kind}

        payload: dict[str, Any] = {
            "chat_id": chat_id,
            "text": clean[:4000],
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        if reply_markup:
            payload["reply_markup"] = reply_markup
        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                resp = await client.post(f"https://api.telegram.org/bot{token}/sendMessage", json=payload)
            payload = resp.json()
            if resp.status_code == 200 and payload.get("ok") is True:
                self._log_telegram_event(
                    "outbound", kind, event_summary,
                    delivery_method=delivery_method, artifact_id=artifact_id,
                )
                result = payload.get("result") if isinstance(payload.get("result"), dict) else {}
                return {
                    "ok": True,
                    "delivered": True,
                    "kind": kind,
                    "message_id": result.get("message_id"),
                    "sent_at": _now_wib_str(),
                }
            err = f"HTTP {resp.status_code}: {resp.text[:140]}"
            err = _redact_secrets(err)
            self._log_telegram_event(
                "outbound", kind, event_summary, ok=False, error=err,
                delivery_method=delivery_method, artifact_id=artifact_id,
            )
            return {"ok": False, "delivered": False, "fallback_used": True, "detail": err}
        except Exception as exc:
            err = _redact_secrets(str(exc))[:140]
            self._log_telegram_event(
                "outbound", kind, event_summary, ok=False, error=err,
                delivery_method=delivery_method, artifact_id=artifact_id,
            )
            return {"ok": False, "delivered": False, "fallback_used": True, "detail": err}

    def _artifact_share_url(self, artifact_id: str) -> str | None:
        from artifacts.service import share_link_configured

        if not share_link_configured():
            return None
        key = os.environ["AOI_ARTIFACT_SHARE_KEY"]
        base = urlsplit(os.environ["AOI_PUBLIC_BASE_URL"])
        expires = int(time.time()) + 900
        signature = hmac.new(
            key.encode("utf-8"),
            f"{artifact_id}\n{expires}".encode("utf-8"),
            "sha256",
        ).hexdigest()
        prefix = base.path.rstrip("/")
        return f"{base.scheme}://{base.netloc}{prefix}/api/artifacts/{artifact_id}/shared-download?expires={expires}&sig={signature}"

    async def send_telegram_document(
        self,
        artifact_path: Path,
        *,
        filename: str,
        artifact_id: str,
        kind: str = "artifact",
        caption: str | None = None,
        intel_engine: Any | None = None,
    ) -> dict[str, Any]:
        """Deliver one catalogue-resolved artifact as a Telegram document or signed link."""
        token, chat_id, _ = self._telegram_creds()
        summary = "Artifact delivery"
        if not token or not chat_id:
            self._log_telegram_event(
                "outbound", kind, summary, ok=False, error="missing_credentials",
                delivery_method="unavailable", artifact_id=artifact_id,
            )
            return {
                "ok": False,
                "delivered": False,
                "delivery_method": "unavailable",
                "error": "missing_credentials",
                "detail": "Telegram document delivery is not configured.",
            }

        path = Path(artifact_path)
        if path.is_symlink() or not path.is_file():
            self._log_telegram_event(
                "outbound", kind, summary, ok=False, error="artifact_unavailable",
                delivery_method="unavailable", artifact_id=artifact_id,
            )
            return {
                "ok": False,
                "delivered": False,
                "delivery_method": "unavailable",
                "error": "artifact_unavailable",
                "detail": "The artifact file is unavailable.",
            }
        try:
            file_size = path.stat().st_size
        except OSError:
            file_size = -1
        if file_size < 0:
            self._log_telegram_event(
                "outbound", kind, summary, ok=False, error="artifact_unavailable",
                delivery_method="unavailable", artifact_id=artifact_id,
            )
            return {
                "ok": False,
                "delivered": False,
                "delivery_method": "unavailable",
                "error": "artifact_unavailable",
                "detail": "The artifact file is unavailable.",
            }

        clean_caption = (caption or "").strip()[:1000]
        if file_size > TELEGRAM_DOCUMENT_MAX_BYTES:
            share_url = self._artifact_share_url(artifact_id)
            if share_url is None:
                self._log_telegram_event(
                    "outbound", kind, summary, ok=False, error="artifact_exceeds_telegram_limit",
                    delivery_method="unavailable", artifact_id=artifact_id,
                )
                return {
                    "ok": False,
                    "delivered": False,
                    "delivery_method": "unavailable",
                    "error": "artifact_exceeds_telegram_limit",
                    "detail": "Telegram accepts files up to 50 MB. Temporary link delivery is not configured.",
                }
            heading = html_lib.escape(clean_caption or filename, quote=False)
            message = (
                f"{heading}\nThis temporary artifact link expires in 15 minutes:\n"
                f"{html_lib.escape(share_url, quote=False)}"
            )
            sent = await self.send_telegram_message(
                message,
                kind=kind,
                intel_engine=intel_engine,
                delivery_method="temporary_link",
                artifact_id=artifact_id,
            )
            return {
                "ok": sent.get("ok") is True and sent.get("delivered") is True,
                "delivered": sent.get("ok") is True and sent.get("delivered") is True,
                "delivery_method": "temporary_link",
                "artifact_id": artifact_id,
                "filename": filename,
                "message_id": sent.get("message_id"),
                "detail": sent.get("detail"),
            }

        data = {"chat_id": chat_id}
        if clean_caption:
            data["caption"] = clean_caption
        mime_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                with path.open("rb") as document:
                    response = await client.post(
                        f"https://api.telegram.org/bot{token}/sendDocument",
                        data=data,
                        files={"document": (filename, document, mime_type)},
                    )
            payload = response.json()
            result = payload.get("result") if isinstance(payload.get("result"), dict) else {}
            document_receipt = result.get("document") if isinstance(result.get("document"), dict) else {}
            file_id = document_receipt.get("file_id")
            message_id = result.get("message_id")
            if (
                response.status_code == 200
                and payload.get("ok") is True
                and isinstance(message_id, int)
                and not isinstance(message_id, bool)
                and isinstance(file_id, str)
                and file_id.strip()
            ):
                self._log_telegram_event(
                    "outbound", kind, summary, ok=True,
                    delivery_method="telegram_document", artifact_id=artifact_id,
                )
                return {
                    "ok": True,
                    "delivered": True,
                    "delivery_method": "telegram_document",
                    "artifact_id": artifact_id,
                    "filename": filename,
                    "message_id": message_id,
                    "document_received": True,
                    "document_file_unique_id": document_receipt.get("file_unique_id"),
                    "sent_at": _now_wib_str(),
                }
            description = str(payload.get("description") or "Telegram returned no document receipt")
            error = _redact_secrets(f"HTTP {response.status_code}: {description}")[:180]
        except Exception as exc:
            error = _redact_secrets(str(exc))[:180]
        self._log_telegram_event(
            "outbound", kind, summary, ok=False, error=error,
            delivery_method="telegram_document", artifact_id=artifact_id,
        )
        return {
            "ok": False,
            "delivered": False,
            "delivery_method": "telegram_document",
            "error": "telegram_send_failed",
            "detail": error,
        }

    async def sync_telegram_inbound(
        self,
        *,
        second_brain: Any,
        intel_engine: Any | None = None,
    ) -> dict[str, Any]:
        """Conflict-free Telegram inbound sync: mirrors OpenClaw inbound media/brain-dump + optional dedicated bot poll."""
        self.ensure_schema()
        ingested: list[dict[str, Any]] = []
        resource_denials: list[dict[str, Any]] = []
        skipped = 0

        def _is_seen(key: str) -> bool:
            with self._lock:
                conn = self._connect()
                try:
                    row = conn.execute(
                        "SELECT 1 FROM telegram_inbound_seen WHERE item_key = ?", (key,)
                    ).fetchone()
                    return row is not None
                finally:
                    conn.close()

        def _mark_seen(key: str, source: str) -> None:
            with self._lock:
                conn = self._connect()
                try:
                    conn.execute(
                        "INSERT OR IGNORE INTO telegram_inbound_seen (item_key, source, ingested_at) VALUES (?, ?, ?)",
                        (key, source, _now_wib_str()),
                    )
                    conn.commit()
                finally:
                    conn.close()

        # 1. Mirror brain-dump.md if non-empty and changed
        brain_dump = self.workspace_dir / "brain-dump.md"
        if brain_dump.is_file():
            try:
                bd_text = brain_dump.read_text(encoding="utf-8", errors="replace").strip()
                if bd_text:
                    bd_hash = hashlib.sha256(bd_text.encode("utf-8")).hexdigest()[:16]
                    key = f"brain-dump:{bd_hash}"
                    if not _is_seen(key):
                        second_brain.upsert_note(
                            note_key="telegram:brain-dump",
                            source_type="telegram",
                            title="Telegram Brain Dump",
                            folder_label="Telegram Inbound",
                            file_path=str(brain_dump),
                            content=bd_text,
                            extra_tags=["telegram", "brain-dump"],
                        )
                        try:
                            from learning_engine import SelfLearningEngine

                            learner = SelfLearningEngine(self.workspace_dir, auto_init=False)
                            learner.record_episode(
                                user_message=bd_text,
                                source_platform="telegram",
                                conversation_id="telegram:brain-dump",
                                message_id=bd_hash,
                                source_timestamp=None,
                            )
                            learner.extract_personal_facts_from_turn(
                                user_message=bd_text,
                                source="telegram",
                                source_platform="telegram",
                                conversation_id="telegram:brain-dump",
                                message_id=bd_hash,
                                source_timestamp=None,
                            )
                        except Exception:
                            pass
                        _mark_seen(key, "openclaw_mirror")
                        ingested.append({"source": "brain-dump.md", "title": "Telegram Brain Dump"})
                    else:
                        skipped += 1
            except OSError:
                pass

        # 2. Mirror OpenClaw inbound media files (PDFs, text/markdown notes, images)
        media_dirs = [
            self.workspace_dir / "media" / "inbound",
            self.workspace_dir.parent / "media" / "inbound",
        ]
        for mdir in media_dirs:
            if not mdir.is_dir():
                continue
            try:
                candidates = sorted(
                    (p for p in mdir.rglob("*") if p.is_file()),
                    key=lambda p: p.stat().st_mtime,
                    reverse=True,
                )[:25]
            except OSError:
                continue
            for path in candidates:
                ext = path.suffix.lower()
                if ext not in {".md", ".txt", ".pdf", ".jpg", ".jpeg", ".png", ".webp"}:
                    continue
                stat = path.stat()
                key = f"media:{path.name}:{int(stat.st_mtime)}:{stat.st_size}"
                if _is_seen(key):
                    skipped += 1
                    continue
                try:
                    if ext in {".md", ".txt"}:
                        body = path.read_text(encoding="utf-8", errors="replace").strip()
                    elif ext == ".pdf":
                        from brain_notes import extract_pdf_text

                        body = extract_pdf_text(
                            path.read_bytes(),
                            resource_coordinator=self.resource_coordinator,
                        ) or f"PDF forwarded via Telegram: {path.name}"
                    else:
                        mtime_s = datetime.fromtimestamp(stat.st_mtime, tz=WIB).strftime("%Y-%m-%d %H:%M WIB")
                        ocr_block = ""
                        try:
                            from ocr_engine import ocr_image_bytes

                            ocr_res = ocr_image_bytes(
                                path.read_bytes(),
                                resource_coordinator=self.resource_coordinator,
                            )
                            if ocr_res.get("ok") and ocr_res.get("text"):
                                ocr_block = f"\n\n## Extracted OCR Text ({ocr_res.get('engine', 'rapidocr')})\n{ocr_res['text']}"
                        except ResourceAdmissionDenied:
                            raise
                        except Exception:
                            pass
                        body = (
                            f"Photo forwarded via Telegram (`{path.name}`, {round(stat.st_size / 1024, 1)} KB, "
                            f"received {mtime_s}). Stored at `{path}`.{ocr_block}"
                        )
                    if body:
                        extra = ["telegram", ext.lstrip(".")]
                        if ext in {".jpg", ".jpeg", ".png", ".webp"}:
                            extra.append("ocr")
                        second_brain.upsert_note(
                            note_key=f"telegram:media:{path.name}",
                            source_type="telegram",
                            title=f"Telegram: {path.stem[:70]}",
                            folder_label="Telegram Inbound",
                            file_path=str(path),
                            content=body,
                            extra_tags=extra,
                        )
                        _mark_seen(key, "openclaw_media")
                        ingested.append({"source": "openclaw_media", "title": path.name})
                except ResourceAdmissionDenied as exc:
                    resource_denials.append({"source": path.name, **exc.as_dict()})
                    continue
                except Exception:
                    continue

        # 3. Optional dedicated AOI_TELEGRAM_INBOUND_TOKEN direct poll (never polls OpenClaw's token!)
        out_tok, owner_chat, inbound_tok = self._telegram_creds()
        if inbound_tok and inbound_tok != out_tok and owner_chat and not os.getenv("PYTEST_CURRENT_TEST"):
            try:
                with self._lock:
                    conn = self._connect()
                    try:
                        row = conn.execute(
                            "SELECT value FROM ops_kv WHERE key = 'tg_inbound_offset'"
                        ).fetchone()
                        offset = int(row["value"]) if row else 0
                    finally:
                        conn.close()
                async with httpx.AsyncClient(timeout=6.0) as client:
                    resp = await client.get(
                        f"https://api.telegram.org/bot{inbound_tok}/getUpdates",
                        params={"offset": offset, "limit": 20, "timeout": 0},
                    )
                if resp.status_code == 200:
                    updates = resp.json().get("result") or []
                    max_uid = offset
                    poll_batch_complete = True
                    for upd in updates:
                        uid = int(upd.get("update_id") or 0)
                        max_uid = max(max_uid, uid + 1)
                        msg = upd.get("message") or {}
                        chat = msg.get("chat") if isinstance(msg.get("chat"), dict) else {}
                        sender = msg.get("from") if isinstance(msg.get("from"), dict) else {}
                        from_chat = str(chat.get("id") or "")
                        sender_id = str(sender.get("id") or "")
                        if (
                            not owner_chat
                            or from_chat != owner_chat
                            or chat.get("type") != "private"
                            or sender_id != owner_chat
                            or sender.get("is_bot") is True
                        ):
                            continue
                        text = str(msg.get("text") or msg.get("caption") or "").strip()
                        if not text:
                            continue
                        key = f"tg_update:{uid}"
                        if _is_seen(key):
                            continue
                        title = text.splitlines()[0][:72]
                        second_brain.upsert_note(
                            note_key=f"telegram:msg:{uid}",
                            source_type="telegram",
                            title=f"Telegram Note: {title}",
                            folder_label="Telegram Inbound",
                            file_path=f"telegram://update/{uid}",
                            content=text,
                            extra_tags=["telegram", "inbox"],
                        )
                        try:
                            from learning_engine import SelfLearningEngine

                            learner = SelfLearningEngine(self.workspace_dir, auto_init=False)
                            message_id = str(msg.get("message_id") or uid)
                            conversation_id = f"telegram:{from_chat or owner_chat or 'owner'}"
                            learner.record_conversation_activity(
                                conversation_id=conversation_id,
                                source_platform="telegram",
                                user_message_id=message_id,
                                user_message_timestamp=msg.get("date"),
                                record_friday=False,
                            )
                            learner.record_episode(
                                user_message=text,
                                source_platform="telegram",
                                conversation_id=conversation_id,
                                message_id=message_id,
                                source_timestamp=msg.get("date"),
                            )
                            learner.extract_personal_facts_from_turn(
                                user_message=text,
                                source="telegram",
                                source_platform="telegram",
                                conversation_id=conversation_id,
                                message_id=message_id,
                                source_timestamp=msg.get("date"),
                            )
                        except Exception:
                            # The inbound note remains durable in Second Brain. Do not
                            # advance the update cursor until the learning write can retry.
                            poll_batch_complete = False
                            continue
                        _mark_seen(key, "direct_poll")
                        ingested.append({"source": "direct_poll", "title": title})
                    if max_uid > offset and poll_batch_complete:
                        with self._lock:
                            conn = self._connect()
                            try:
                                conn.execute(
                                    "INSERT OR REPLACE INTO ops_kv (key, value) VALUES ('tg_inbound_offset', ?)",
                                    (str(max_uid),),
                                )
                                conn.commit()
                            finally:
                                conn.close()
            except Exception as exc:
                self._log_telegram_event("inbound", "direct_poll", "Inbound poll failed", ok=False, error=str(exc))

        if ingested:
            self._log_telegram_event(
                "inbound",
                "sync",
                f"Synced {len(ingested)} Telegram item(s) into Second Brain: "
                + ", ".join(x["title"] for x in ingested[:3]),
                ok=True,
            )
            if intel_engine is not None and hasattr(intel_engine, "add_alert"):
                try:
                    intel_engine.add_alert(
                        "Telegram → Second Brain",
                        f"Indexed {len(ingested)} new note/media item(s) from Telegram.",
                        severity="info",
                    )
                except Exception:
                    pass

        return {
            "ok": True,
            "ingested_count": len(ingested),
            "skipped_count": skipped,
            "ingested": ingested,
            "resource_denied": bool(resource_denials),
            "denied": resource_denials,
            "checked_at": _now_wib_str(),
        }

    # ── 6. Automations Studio, Live Service Logs & Online SQLite Backup ───────

    def start_automation_run(self, job_id: str, source: str = "manual") -> dict[str, Any] | None:
        self.ensure_schema()
        clean_job_id = str(job_id or "").strip()[:80]
        if not clean_job_id:
            raise ValueError("Automation job id is required")
        clean_source = str(source or "manual").strip().lower()[:24]
        if clean_source not in {"manual", "scheduled", "friday"}:
            raise ValueError("Automation source must be manual, scheduled, or friday")
        start_time = _now_wib().astimezone(WIB)
        started_at = start_time.isoformat(timespec="seconds")
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                active = conn.execute(
                    "SELECT id FROM automation_runs WHERE job_id = ? AND status = 'running' LIMIT 1",
                    (clean_job_id,),
                ).fetchone()
                if active:
                    conn.rollback()
                    return None
                cur = conn.execute(
                    "INSERT INTO automation_runs (job_id, status, summary, duration_ms, ran_at, source, started_at) VALUES (?, 'running', 'Running', 0, ?, ?, ?)",
                    (clean_job_id, _now_wib_str(), clean_source, started_at),
                )
                self._increment_activity_day(conn, start_time.date().isoformat(), "automations")
                conn.execute(
                    "DELETE FROM automation_runs WHERE status != 'running' AND id NOT IN (SELECT id FROM automation_runs ORDER BY id DESC LIMIT 5000)"
                )
                conn.commit()
                run_id = int(cur.lastrowid)
            except sqlite3.IntegrityError:
                conn.rollback()
                return None
            finally:
                conn.close()
        return {
            "id": run_id,
            "job_id": clean_job_id,
            "status": "running",
            "source": clean_source,
            "started_at": started_at,
            "duration_ms": 0,
        }

    def finish_automation_run(self, run_id: int, status: str, summary: str) -> None:
        self.ensure_schema()
        terminal_status = str(status or "").strip().lower()
        if terminal_status not in {"ok", "error", "deferred", "cancelled", "interrupted"}:
            raise ValueError("Invalid terminal automation status")
        finished_at = _now_wib()
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT started_at, status FROM automation_runs WHERE id = ?",
                    (int(run_id),),
                ).fetchone()
                if row is None:
                    raise KeyError(f"Automation run {run_id} was not found")
                if str(row["status"]) != "running":
                    return
                started_at = _parse_wib_datetime(str(row["started_at"] or ""))
                duration_ms = int(max(0.0, (finished_at - started_at).total_seconds() * 1000)) if started_at else 0
                conn.execute(
                    "UPDATE automation_runs SET status = ?, summary = ?, duration_ms = ?, finished_at = ?, ran_at = ? WHERE id = ? AND status = 'running'",
                    (
                        terminal_status,
                        str(summary or "")[:280],
                        duration_ms,
                        finished_at.isoformat(timespec="seconds"),
                        finished_at.strftime("%Y-%m-%d %H:%M:%S WIB"),
                        int(run_id),
                    ),
                )
                conn.commit()
            finally:
                conn.close()

    def record_automation_run(self, job_id: str, status: str, summary: str, duration_ms: int) -> None:
        self.ensure_schema()
        now = _now_wib().astimezone(WIB)
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "INSERT INTO automation_runs (job_id, status, summary, duration_ms, ran_at, source, started_at, finished_at) VALUES (?, ?, ?, ?, ?, 'manual', ?, ?)",
                    (
                        job_id,
                        status,
                        summary[:280],
                        max(0, int(duration_ms)),
                        now.strftime("%Y-%m-%d %H:%M:%S WIB"),
                        now.isoformat(timespec="seconds"),
                        now.isoformat(timespec="seconds"),
                    ),
                )
                self._increment_activity_day(conn, now.date().isoformat(), "automations")
                conn.execute(
                    "DELETE FROM automation_runs WHERE id NOT IN (SELECT id FROM automation_runs ORDER BY id DESC LIMIT 5000)"
                )
                conn.commit()
            finally:
                conn.close()

    def _probe_services(self) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        is_test = bool(os.getenv("PYTEST_CURRENT_TEST"))
        for sid, meta in ALLOWLISTED_SERVICES.items():
            state = "unknown"
            if is_test:
                state = "active" if sid in {"aoi", "openclaw"} else "standby"
            elif meta["kind"] == "systemd":
                try:
                    proc = subprocess.run(
                        ["systemctl", "is-active", meta["unit"]],
                        capture_output=True,
                        text=True,
                        timeout=2.0,
                    )
                    state = (proc.stdout or proc.stderr or "unknown").strip().splitlines()[0]
                except (OSError, subprocess.SubprocessError):
                    state = "unavailable"
            else:
                try:
                    proc = subprocess.run(
                        ["pgrep", "-f", "openclaw.*gateway"],
                        capture_output=True,
                        text=True,
                        timeout=2.0,
                    )
                    state = "active" if proc.returncode == 0 else "inactive"
                except (OSError, subprocess.SubprocessError):
                    state = "unavailable"
            results.append(
                {
                    "id": sid,
                    "label": meta["label"],
                    "unit": meta["unit"],
                    "state": state,
                }
            )
        return results

    @staticmethod
    def _automation_job_catalog(intel_auto_enabled: bool = False) -> list[dict[str, Any]]:
        return [
            {
                "id": "intel_crawl",
                "label": "Autonomous Intel Crawl",
                "schedule": "Every 30m (guarded)" if intel_auto_enabled else "Manual / Standby",
                "enabled": intel_auto_enabled,
                "run_available": True,
            },
            {
                "id": "morning_brief",
                "label": "Morning Brief + Telegram Push",
                "schedule": "Daily 06:30 WIB + on-demand",
                "enabled": True,
                "run_available": True,
            },
            {
                "id": "commute_refresh",
                "label": "Pekayon–Cikarang Utara Commute Radar",
                "schedule": "On-demand · 15m Open-Meteo / 3h BMKG cache",
                "enabled": True,
                "run_available": True,
            },
            {
                "id": "telegram_inbound",
                "label": "Telegram → Second Brain Mirror",
                "schedule": "On-demand + OpenClaw media mirror",
                "enabled": True,
                "run_available": True,
            },
            {
                "id": "dream_consolidation",
                "label": "Memory Consolidation & Gap Scan",
                "schedule": "Every 6h in AOI · system timer may also run",
                "enabled": True,
                "run_available": True,
            },
            {
                "id": "knowledge_curation",
                "label": "Knowledge Curation",
                "schedule": "Daily 03:30 · Sunday 04:00 WIB (resource guarded)",
                "enabled": True,
                "run_available": True,
            },
            {
                "id": "personal_os_cycle",
                "label": "Personal OS Refresh & Proactive Checks",
                "schedule": "Every 15m while AOI is running",
                "enabled": True,
                "run_available": False,
            },
            {
                "id": "sqlite_backup",
                "label": "Online SQLite Snapshot Backup",
                "schedule": "Daily 03:30 WIB (aoi-backup.timer · keeps 7)",
                "enabled": True,
                "run_available": True,
            },
        ]

    def get_calendar_schedules(self, *, intel_auto_enabled: bool = False) -> list[dict[str, Any]]:
        """Return only recurring system windows with an explicit runtime schedule."""
        today = _now_wib().date()
        next_sunday = today + timedelta(days=(6 - today.weekday()) % 7)

        def schedule(
            job_id: str,
            title: str,
            start_date: Any,
            start_time: str,
            duration_minutes: int,
            recurrence_rule: str,
            detail: str,
        ) -> dict[str, Any]:
            start = datetime.fromisoformat(f"{start_date.isoformat()}T{start_time}:00").replace(tzinfo=WIB)
            end = start + timedelta(minutes=duration_minutes)
            return {
                "id": f"system:{job_id}:{start_time}:{recurrence_rule}",
                "title": title,
                "start_iso": start.isoformat(timespec="seconds"),
                "end_iso": end.isoformat(timespec="seconds"),
                "all_day": False,
                "timezone": "Asia/Jakarta",
                "recurrence_rule": recurrence_rule,
                "source": "system",
                "read_only": True,
                "schedule_detail": detail,
            }

        jobs = {item["id"] for item in self._automation_job_catalog(intel_auto_enabled) if item.get("enabled")}
        events: list[dict[str, Any]] = []
        if "morning_brief" in jobs:
            events.append(schedule("morning_brief", "Morning brief · scheduled window", today, "06:30", 15, "FREQ=DAILY", "Daily at 06:30 WIB"))
        if "dream_consolidation" in jobs:
            events.append(schedule("dream_consolidation", "Memory consolidation · scheduled window", today, "00:00", 35, "FREQ=HOURLY;INTERVAL=6", "Every six hours, guarded by available resources"))
        if "knowledge_curation" in jobs:
            events.append(schedule("knowledge_curation", "Knowledge curation · daily window", today, "03:25", 33, "FREQ=DAILY", "Daily 03:25–03:58 WIB, resource guarded"))
            events.append(schedule("knowledge_curation", "Knowledge curation · weekly review", next_sunday, "04:00", 35, "FREQ=WEEKLY;BYDAY=SU", "Sundays 04:00–04:35 WIB, resource guarded"))
        if "sqlite_backup" in jobs:
            events.append(schedule("sqlite_backup", "AOI database backup · scheduled window", today, "03:30", 15, "FREQ=DAILY", "Daily at 03:30 WIB"))
        return events

    def get_automations_overview(self, intel_auto_enabled: bool = False) -> dict[str, Any]:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                runs = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT id, job_id, status, summary, duration_ms, ran_at, source, started_at, finished_at FROM automation_runs ORDER BY id DESC LIMIT 20"
                    ).fetchall()
                ]
            finally:
                conn.close()

        last_by_job: dict[str, dict[str, Any]] = {}
        for r in runs:
            if r["job_id"] not in last_by_job:
                last_by_job[r["job_id"]] = r

        jobs = self._automation_job_catalog(intel_auto_enabled)
        for job in jobs:
            job["last_run"] = last_by_job.get(job["id"])

        return {
            "ok": True,
            "jobs": jobs,
            "services": self._probe_services(),
            "recent_runs": runs,
            "checked_at": _now_wib_str(),
        }

    def get_worker_activity(
        self,
        *,
        intel_engine: Any | None = None,
        web_intel: Any | None = None,
    ) -> dict[str, Any]:
        self.ensure_schema()
        now = _now_wib().astimezone(WIB)
        with self._lock:
            conn = self._connect()
            try:
                runs = [
                    dict(row)
                    for row in conn.execute(
                        "SELECT id, job_id, status, summary, duration_ms, ran_at, source, started_at, finished_at FROM automation_runs ORDER BY id DESC LIMIT 200"
                    ).fetchall()
                ]
                daily_rows = [
                    dict(row)
                    for row in conn.execute(
                        "SELECT day, category, count FROM worker_activity_days WHERE day >= ?",
                        ((now.date() - timedelta(days=83)).isoformat(),),
                    ).fetchall()
                ]
            finally:
                conn.close()

        intel_snapshot: dict[str, Any] = {}
        if intel_engine is not None:
            try:
                intel_snapshot = intel_engine.get_execution_snapshot()
            except (AttributeError, OSError, sqlite3.Error):
                intel_snapshot = {"progress": dict(getattr(intel_engine, "live_progress", {}) or {}), "batches": []}
        progress = intel_snapshot.get("progress") if isinstance(intel_snapshot.get("progress"), dict) else {}
        intel_auto = bool(progress.get("auto_scheduler"))
        catalog = {str(job["id"]): job for job in self._automation_job_catalog(intel_auto)}
        resource_stats = self.resource_coordinator.get_stats() if self.resource_coordinator is not None else {}
        resource_decision = resource_stats.get("last_decision") if isinstance(resource_stats.get("last_decision"), dict) else {}
        by_job: dict[str, list[dict[str, Any]]] = {}
        for run in runs:
            by_job.setdefault(str(run["job_id"]), []).append(run)

        workers: list[dict[str, Any]] = []
        for job_id in [*catalog, *(key for key in by_job if key not in catalog)]:
            job_runs = by_job.get(job_id, [])
            latest = job_runs[0] if job_runs else {}
            job = catalog.get(job_id) or {
                "id": job_id,
                "label": job_id.replace("_", " ").title(),
                "schedule": "On demand",
                "enabled": True,
                "run_available": False,
            }
            started = _parse_wib_datetime(str(latest.get("started_at") or latest.get("ran_at") or ""))
            last_success = next((row for row in job_runs if row.get("status") == "ok"), None)
            errors = [
                {"summary": str(row.get("summary") or "")[:180], "at": row.get("finished_at") or row.get("ran_at")}
                for row in job_runs
                if row.get("status") == "error"
            ][:3]
            latest_status = str(latest.get("status") or "unknown")
            status = {
                "running": "running",
                "error": "failed",
                "interrupted": "stale",
                "deferred": "waiting_resources",
                "cancelled": "cancelled",
            }.get(latest_status)
            if status is None:
                scheduled = bool(job.get("enabled")) and str(job.get("schedule")) != "Manual / Standby"
                status = "scheduled" if scheduled else "idle"
            worker = {
                    "id": job_id,
                    "name": job["label"],
                    "purpose": job["label"],
                    "status": status,
                    "activity": str(latest.get("summary") or "") if status == "running" and latest else None,
                    "progress": None,
                    "completed_units": None,
                    "remaining_units": None,
                    "stage": None,
                    "elapsed_ms": int(max(0.0, (now - started).total_seconds() * 1000)) if started and status == "running" else None,
                    "last_success": (last_success or {}).get("finished_at") or (last_success or {}).get("ran_at"),
                    "schedule": job.get("schedule"),
                    "run_available": bool(job.get("run_available")),
                    "recent_errors": errors,
                    "source": latest.get("source") if latest else None,
                }
            resource_job_aliases = {
                "knowledge_curation": {"intel_curation_daily", "intel_curation_weekly"},
            }
            if (
                resource_decision.get("workload") == job_id
                or resource_decision.get("workload") in resource_job_aliases.get(job_id, set())
            ) and resource_decision.get("allowed") is False:
                worker["status"] = "waiting_resources"
                worker["resource_deferral"] = str(resource_decision.get("reason") or "resource_admission_denied")
            workers.append(worker)

        batches = intel_snapshot.get("batches") if isinstance(intel_snapshot.get("batches"), list) else []
        active_batch = next((batch for batch in batches if str(batch.get("status")) == "running"), None)
        intel_state = str(progress.get("state") or "idle")
        intel_running = intel_state in {"preflight", "crawling", "synthesizing", "consolidating"}
        if active_batch and not intel_running:
            intel_status = "stale"
            intel_activity = "Persisted batch has no live process state"
        elif intel_state == "paused_resource":
            intel_status = "waiting_resources"
            intel_activity = str(progress.get("stage") or progress.get("last_error") or "Waiting for resources")
        elif intel_running:
            intel_status = "running"
            intel_activity = str(progress.get("stage") or "Working")
        elif intel_state == "error":
            intel_status = "failed"
            intel_activity = str(progress.get("last_error") or "The last crawl failed")
        else:
            intel_status = "scheduled" if intel_auto else "idle"
            intel_activity = str(progress.get("last_summary") or "Waiting for the next crawl")
        intel_run = next((run for run in runs if run.get("job_id") == "intel_crawl"), None)
        workers = [worker for worker in workers if worker["id"] != "intel_crawl"]
        workers.append(
            {
                "id": "intel_feed",
                "name": "Intel Feed Worker",
                "purpose": "Fetch and process configured intelligence feeds",
                "status": intel_status,
                "activity": intel_activity,
                "progress": None,
                "completed_units": {"processed": int(progress.get("processed") or 0), "scanned": int(progress.get("scanned") or 0)},
                "remaining_units": None,
                "stage": str(progress.get("state") or "idle"),
                "elapsed_ms": None,
                "last_success": (intel_run or {}).get("finished_at") if (intel_run or {}).get("status") == "ok" else progress.get("finished_at"),
                "schedule": "Every 30m (guarded)" if intel_auto else "Manual / Standby",
                "recent_errors": ([{"summary": str(progress.get("last_error"))[:180], "at": progress.get("finished_at")} ] if progress.get("last_error") else []),
                "source": "intel_engine",
                "batch_id": (active_batch or {}).get("batch_id"),
            }
        )
        if resource_decision.get("workload") in {"intel_crawl", "intel_feed"} and resource_decision.get("allowed") is False:
            workers[-1]["status"] = "waiting_resources"
            workers[-1]["resource_deferral"] = str(resource_decision.get("reason") or "resource_admission_denied")

        research_sessions: list[dict[str, Any]] = []
        if web_intel is not None:
            try:
                research_sessions = web_intel.list_research_sessions(limit=40)
            except (AttributeError, OSError, sqlite3.Error):
                research_sessions = []

        research_days: dict[str, int] = {}
        if web_intel is not None:
            try:
                research_days = web_intel.get_research_activity_counts(
                    since_day=(now.date() - timedelta(days=83)).isoformat()
                )
            except (AttributeError, OSError, sqlite3.Error):
                research_days = {}
        for session in research_sessions:
            if str(session.get("status") or "") not in {"running", "searching", "reading_sources", "synthesizing"}:
                continue
            workers.append(
                {
                    "id": f"research:{session.get('id')}",
                    "name": "Browser Research Worker",
                    "purpose": str(session.get("topic") or "Research session"),
                    "status": "running",
                    "activity": str(session.get("stage") or "Research in progress"),
                    "progress": None,
                    "completed_units": None,
                    "remaining_units": None,
                    "stage": str(session.get("stage") or "unknown"),
                    "elapsed_ms": None,
                    "last_success": None,
                    "schedule": "On demand",
                    "recent_errors": [],
                    "source": "research_sessions",
                }
            )

        if resource_stats.get("active_workload"):
            resource_state = {"status": "running", "workload": resource_stats["active_workload"], "reason": None}
        elif resource_decision and resource_decision.get("allowed") is False:
            resource_state = {"status": "waiting_resources", "workload": resource_decision.get("workload"), "reason": resource_decision.get("reason")}
        else:
            resource_state = {"status": "idle", "workload": None, "reason": None}

        activity_days: dict[str, dict[str, Any]] = {}
        for offset in range(84):
            day = (now.date() - timedelta(days=offset)).isoformat()
            activity_days[day] = {"date": day, "automations": 0, "intel_ingestion": 0, "research": 0}
        for row in daily_rows:
            day = str(row.get("day") or "")
            category = str(row.get("category") or "")
            if day in activity_days and category == "automations":
                activity_days[day]["automations"] = int(row.get("count") or 0)
        for item in intel_snapshot.get("activity_days") or []:
            day = str(item.get("date") or "")
            if day in activity_days:
                activity_days[day]["intel_ingestion"] = int(item.get("count") or 0)
        for day, count in research_days.items():
            if day in activity_days:
                activity_days[day]["research"] = int(count)

        return {
            "ok": True,
            "workers": workers[:80],
            "recent_runs": runs[:50],
            "activity_days": [activity_days[key] for key in sorted(activity_days, reverse=True)],
            "resource": resource_state,
            "checked_at": now.isoformat(timespec="seconds"),
        }

    def read_service_logs(self, service: str, lines: int = 80) -> dict[str, Any]:
        sid = service.strip().lower()
        if sid not in ALLOWLISTED_SERVICES:
            raise ValueError(f"Unsupported service '{service}'. Allowed: {', '.join(sorted(ALLOWLISTED_SERVICES))}")
        safe_lines = max(10, min(int(lines), 250))
        meta = ALLOWLISTED_SERVICES[sid]

        if os.getenv("PYTEST_CURRENT_TEST"):
            return {
                "ok": True,
                "service": sid,
                "label": meta["label"],
                "source": "test_fallback",
                "lines": [f"[{_now_wib_str()}] {meta['label']} healthy (test mode)"],
            }

        if meta["kind"] == "systemd":
            try:
                proc = subprocess.run(
                    ["journalctl", "-u", meta["unit"], "-n", str(safe_lines), "--no-pager", "-o", "short-iso"],
                    capture_output=True,
                    text=True,
                    timeout=4.0,
                )
                raw = proc.stdout.strip() or proc.stderr.strip()
                if proc.returncode == 0 and raw:
                    out_lines = [_redact_secrets(ln) for ln in raw.splitlines()[-safe_lines:]]
                    return {
                        "ok": True,
                        "service": sid,
                        "label": meta["label"],
                        "source": "journalctl",
                        "lines": out_lines,
                    }
            except (OSError, subprocess.SubprocessError):
                pass
            return {
                "ok": True,
                "service": sid,
                "label": meta["label"],
                "source": "fallback",
                "lines": [
                    f"journalctl logs for {meta['unit']} are not readable in this environment.",
                    "On VPS, ensure the 'openclaw' user belongs to the 'systemd-journal' group.",
                ],
            }

        # OpenClaw logs: check workspace parent logs directory or user journal
        log_candidates = [
            self.workspace_dir.parent / "logs" / "gateway-restart.log",
            self.workspace_dir.parent / "logs" / "gateway-restart.log.1",
        ]
        collected: list[str] = []
        for lp in log_candidates:
            if lp.is_file():
                try:
                    collected.extend(lp.read_text(encoding="utf-8", errors="replace").splitlines())
                except OSError:
                    continue
        if not collected:
            try:
                proc = subprocess.run(
                    ["journalctl", "--user", "-u", "openclaw-gateway.service", "-n", str(safe_lines), "--no-pager"],
                    capture_output=True,
                    text=True,
                    timeout=3.0,
                )
                if proc.returncode == 0 and proc.stdout.strip():
                    collected = proc.stdout.strip().splitlines()
            except (OSError, subprocess.SubprocessError):
                pass
        if not collected:
            collected = ["OpenClaw gateway process is active; no recent file log entries found."]
        return {
            "ok": True,
            "service": sid,
            "label": meta["label"],
            "source": "openclaw_logs",
            "lines": [_redact_secrets(ln) for ln in collected[-safe_lines:]],
        }

    def run_sqlite_backup(self, keep: int = 7) -> dict[str, Any]:
        """Online SQLite backup (WAL-safe) for all AOI & Hermes databases."""
        self.ensure_schema()
        backup_root = self.workspace_dir.parent / "backups" / "aoi"
        if not backup_root.parent.exists():
            backup_root = self.workspace_dir / "memory" / "backups"
        stamp = _now_wib().strftime("%Y%m%d-%H%M%S")
        snap_dir = backup_root / stamp
        snap_dir.mkdir(parents=True, exist_ok=True)

        memory_db_names = [
            "hermes_memory.db",
            "second_brain.db",
            "intel_brain.db",
            "aoi_ops.db",
            "aoi_learning.db",
            "vector_sync.db",
            "google_workspace.db",
            "control_center.db",
            "automation_hub.db",
            "compute_mesh.db",
            "vault.db",
        ]
        db_sources: list[tuple[str, Path]] = [
            ("ops_state.db", self.workspace_dir / "ops_state.db"),
            *((name, self.workspace_dir / "memory" / name) for name in memory_db_names),
        ]
        backed_up: list[dict[str, Any]] = []
        for name, src in db_sources:
            if not src.is_file():
                continue
            dst = snap_dir / name
            src_conn = sqlite3.connect(f"{src.resolve().as_uri()}?mode=ro", uri=True, timeout=5.0)
            dst_conn = sqlite3.connect(dst)
            try:
                src_conn.backup(dst_conn)
            finally:
                dst_conn.close()
                src_conn.close()
            backed_up.append({"name": name, "size_kb": round(dst.stat().st_size / 1024, 1)})

        # Prune older snapshot folders beyond `keep`
        pruned = 0
        try:
            dirs = sorted((d for d in backup_root.iterdir() if d.is_dir()), reverse=True)
            for old in dirs[max(1, keep) :]:
                for child in old.iterdir():
                    child.unlink(missing_ok=True)
                old.rmdir()
                pruned += 1
        except OSError:
            pass

        return {
            "ok": True,
            "snapshot_dir": str(snap_dir),
            "databases": backed_up,
            "pruned_old_snapshots": pruned,
            "created_at": _now_wib_str(),
        }

    @staticmethod
    def format_telegram_brief(
        *,
        morning_brief: dict[str, Any] | None = None,
        bom_summary: dict[str, Any] | None = None,
        kulon: dict[str, Any] | None = None,
        commute: dict[str, Any] | None = None,
    ) -> str:
        lines = [f"<b>AOI // FRIDAY Brief — {_now_wib().strftime('%d %b %Y %H:%M WIB')}</b>"]
        if morning_brief:
            lines.append("")
            lines.append(f"<b>Weather:</b> {html_lib.escape(str(morning_brief.get('weather_summary') or ''))}")
            lines.append(f"<b>Campus:</b> {html_lib.escape(str(morning_brief.get('campus_summary') or ''))}")
            overnight = morning_brief.get("overnight_learning")
            if isinstance(overnight, dict) and overnight.get("summary"):
                lines.append(f"<b>Learned Overnight:</b> {html_lib.escape(str(overnight['summary']))}")
            feeling = morning_brief.get("friday_feeling")
            if isinstance(feeling, dict) and feeling.get("note"):
                lines.append(f"<b>Friday Feeling:</b> {html_lib.escape(str(feeling['note']))}")
            if morning_brief.get("bom_signals"):
                sigs = morning_brief.get("bom_signals")
                sig_txt = ", ".join(str(s) for s in sigs) if isinstance(sigs, list) else str(sigs)
                if sig_txt:
                    lines.append(f"<b>PC Build BOM Signals:</b> {html_lib.escape(sig_txt)}")
        if commute and commute.get("advisory"):
            lines.append(
                f"<b>Commute ({html_lib.escape(str(commute.get('overall_risk') or 'unknown').upper())}):</b> "
                f"{html_lib.escape(str(commute.get('advisory')))}"
            )
            sources = commute.get("providers") or []
            if sources:
                lines.append(f"<b>Weather sources:</b> {html_lib.escape(' + '.join(str(source) for source in sources))}")
            if commute.get("stale"):
                lines.append("<b>Weather freshness:</b> using bounded stale provider data")
            if commute.get("provider_retrieved_at"):
                lines.append(
                    f"<b>Weather data retrieved:</b> {html_lib.escape(str(commute['provider_retrieved_at']))}"
                )
        if kulon:
            classes = kulon.get("upcoming_classes") or []
            if classes:
                nxt = classes[0]
                lines.append(
                    f"<b>Next Class:</b> {html_lib.escape(str(nxt.get('course')))} "
                    f"({html_lib.escape(str(nxt.get('day')))} {html_lib.escape(str(nxt.get('time_window')))})"
                )
        if bom_summary:
            total_best = int(bom_summary.get("total_best_idr") or 0)
            total_target = int(bom_summary.get("target_budget_idr") or 0)
            items = bom_summary.get("items") or []
            if total_best > 0:
                lines.append(
                    f"<b>BOM Total:</b> Rp {total_best:,} / Target Rp {total_target:,}"
                )
            elif total_target > 0:
                lines.append(
                    f"<b>PC Build BOM:</b> {len(items)} tracked part(s) · Target Rp {total_target:,}"
                )
            for item in items[:6]:
                slot = html_lib.escape(str(item.get("slot") or item.get("target_model") or "Part"))
                price = int(item.get("last_price_idr") or item.get("lowest_price_idr") or 0)
                target = int(item.get("target_price_idr") or 0)
                verdict = html_lib.escape(str(item.get("verdict") or "Tracking"))
                price_str = f"Rp {price:,}" if price > 0 else "No live price yet"
                lines.append(f"• {slot}: {price_str} (Target Rp {target:,}) — {verdict}")
        return "\n".join(lines)

    # ── AOI <-> Friday / OpenClaw Shared Preferences & Active State Sync ──────

    _DEFAULT_PREFS: dict[str, Any] = {
        "voice_preset": "gemini:Aoede",
        "voice_lang": "en-GB",
        "voice_rate": 1.0,
        "auto_speak": True,
        "ai_model": "",
        "updated_at": "",
    }

    def get_aoi_preferences(self) -> dict[str, Any]:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT value FROM ops_kv WHERE key = 'aoi_preferences'"
                ).fetchone()
            finally:
                conn.close()
        prefs = dict(self._DEFAULT_PREFS)
        if row and row["value"]:
            try:
                parsed = json.loads(row["value"])
                if isinstance(parsed, dict):
                    for k in prefs:
                        if k in parsed and parsed[k] is not None:
                            prefs[k] = parsed[k]
            except json.JSONDecodeError:
                pass
        # Always reflect Friday's active canonical voice identity (Deepgram Jess/Sienna or Gemini Aoede on rollback)
        try:
            from voice_engine import get_canonical_voice_config

            prefs["voice_preset"] = str(get_canonical_voice_config().get("voice_id") or "deepgram:jess")
        except Exception:
            prefs["voice_preset"] = "deepgram:jess"
        return prefs

    def update_aoi_preferences(self, patch: dict[str, Any]) -> dict[str, Any]:
        self.ensure_schema()
        current = self.get_aoi_preferences()
        if "voice_preset" in patch and isinstance(patch["voice_preset"], str) and patch["voice_preset"].strip():
            try:
                from voice_engine import normalize_voice_preset

                current["voice_preset"] = normalize_voice_preset(patch["voice_preset"])
            except Exception:
                current["voice_preset"] = current.get("voice_preset") or "deepgram:jess"
        if "voice_lang" in patch and patch["voice_lang"] in {"en-GB", "auto", "en-US", "id-ID"}:
            current["voice_lang"] = patch["voice_lang"]
        if "voice_rate" in patch and patch["voice_rate"] is not None:
            try:
                rate = float(patch["voice_rate"])
                current["voice_rate"] = round(max(0.75, min(1.5, rate)), 2)
            except (TypeError, ValueError):
                pass
        if "auto_speak" in patch and isinstance(patch["auto_speak"], bool):
            current["auto_speak"] = patch["auto_speak"]
        if "ai_model" in patch and isinstance(patch["ai_model"], str):
            current["ai_model"] = patch["ai_model"].strip()[:120]
        current["updated_at"] = _now_wib_str()

        payload_str = json.dumps(current, ensure_ascii=False)
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "INSERT OR REPLACE INTO ops_kv (key, value) VALUES ('aoi_preferences', ?)",
                    (payload_str,),
                )
                conn.commit()
            finally:
                conn.close()

        # Mirror active AOI state into OpenClaw/Friday workspace so CLI agents stay in sync
        if not os.getenv("PYTEST_CURRENT_TEST") and self.workspace_dir.is_dir():
            try:
                state_path = self.workspace_dir / "aoi_active_state.json"
                state_path.write_text(payload_str, encoding="utf-8")
            except OSError:
                pass

        return current
