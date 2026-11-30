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
from typing import Any
from urllib.parse import urlsplit

import httpx
from runtime_resources import ResourceAdmissionDenied, ResourceCoordinator

WIB = timezone(timedelta(hours=7))
TELEGRAM_DOCUMENT_MAX_BYTES = 50 * 1024 * 1024

CORRIDOR_STOPS: tuple[dict[str, Any], ...] = (
    {"id": "pekayon", "label": "Pekayon (Bekasi)", "lat": -6.265, "lon": 106.979},
    {"id": "cikarang", "label": "Cikarang (Work)", "lat": -6.292, "lon": 107.147},
    {"id": "undira", "label": "UNDIRA (Tanjung Duren)", "lat": -6.174, "lon": 106.789},
)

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
        self.commute_cache_path = self.workspace_dir / "memory" / "commute_cache.json"
        self._lock = threading.Lock()
        self._schema_ready = False
        self._commute_mem_cache: dict[str, Any] | None = None
        self._commute_mem_ts: float = 0.0
        if auto_init:
            self.ensure_schema()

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
                        ran_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS ops_kv (
                        key TEXT PRIMARY KEY,
                        value TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS pocketdock_tasks (
                        id TEXT PRIMARY KEY,
                        payload_json TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );
                    """
                )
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
        # Strip massive inline base64 previews over 120KB to keep SQLite nimble
        sanitized_msgs: list[dict[str, Any]] = []
        for msg in messages:
            if not isinstance(msg, dict):
                continue
            item = dict(msg)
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
        return {
            "id": tid,
            "title": title,
            "updatedAt": updated_at,
            "messages": sanitized_msgs,
            "syncedAt": synced_at,
        }

    def sync_chat_threads(self, client_threads: list[dict[str, Any]]) -> list[dict[str, Any]]:
        self.ensure_schema()
        for t in client_threads:
            if isinstance(t, dict) and t.get("id"):
                try:
                    self.upsert_chat_thread(t)
                except ValueError:
                    continue
        return self.list_chat_threads(limit=None)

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

    # ── 4. Live Commute Radar (Pekayon ↔ Cikarang ↔ UNDIRA) ───────────────────

    def _read_commute_disk_cache(self) -> dict[str, Any] | None:
        if not self.commute_cache_path.is_file():
            return None
        try:
            data = json.loads(self.commute_cache_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else None
        except (OSError, json.JSONDecodeError):
            return None

    def _write_commute_disk_cache(self, payload: dict[str, Any]) -> None:
        try:
            self.commute_cache_path.parent.mkdir(parents=True, exist_ok=True)
            self.commute_cache_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        except OSError:
            pass

    @staticmethod
    def _classify_rain_risk(max_prob: float, max_rain_mm: float) -> tuple[str, str]:
        if max_rain_mm >= 2.0 or max_prob >= 70:
            return "high", "Heavy rain likely — bring raincoat & add 20–30 min buffer"
        if max_rain_mm >= 0.3 or max_prob >= 40:
            return "moderate", "Scattered showers possible — pack raincoat before departing"
        return "clear", "Corridor mostly dry for the next 6 hours — clear to ride"

    async def get_commute_radar(self, force: bool = False) -> dict[str, Any]:
        now_ts = time.monotonic()
        if not force and self._commute_mem_cache and (now_ts - self._commute_mem_ts) < 900:
            return dict(self._commute_mem_cache)

        if os.getenv("PYTEST_CURRENT_TEST") or os.getenv("FRIDAY_DISABLE_LIVE_PROBES") == "1":
            cached = self._read_commute_disk_cache()
            if cached:
                return {**cached, "source": "cache"}
            return {
                "ok": True,
                "source": "fallback",
                "stale": True,
                "corridor": "Pekayon ↔ Cikarang ↔ UNDIRA",
                "overall_risk": "clear",
                "advisory": "Live weather probe paused in test/offline mode — fallback standby active.",
                "stops": [
                    {
                        "id": s["id"],
                        "label": s["label"],
                        "current_temp_c": 29.0,
                        "current_rain_mm": 0.0,
                        "wind_kmh": 8.0,
                        "max_rain_prob_6h": 15,
                        "risk": "clear",
                        "hourly": [],
                    }
                    for s in CORRIDOR_STOPS
                ],
                "checked_at": _now_wib_str(),
            }

        async def _probe_stop(client: httpx.AsyncClient, stop: dict[str, Any]) -> dict[str, Any]:
            url = (
                "https://api.open-meteo.com/v1/forecast"
                f"?latitude={stop['lat']}&longitude={stop['lon']}"
                "&current=temperature_2m,rain,wind_speed_10m"
                "&hourly=temperature_2m,precipitation_probability,rain"
                "&timezone=Asia%2FJakarta&forecast_days=1"
            )
            resp = await client.get(url)
            resp.raise_for_status()
            data = resp.json()
            cur = data.get("current") or {}
            hourly = data.get("hourly") or {}
            times = hourly.get("time") or []
            probs = hourly.get("precipitation_probability") or []
            rains = hourly.get("rain") or []
            temps = hourly.get("temperature_2m") or []

            cur_hour_prefix = _now_wib().strftime("%Y-%m-%dT%H")
            start_idx = 0
            for i, t in enumerate(times):
                if str(t).startswith(cur_hour_prefix):
                    start_idx = i
                    break

            slots: list[dict[str, Any]] = []
            for i in range(start_idx, min(start_idx + 6, len(times))):
                slots.append(
                    {
                        "hour": str(times[i])[11:16],
                        "temp_c": float(temps[i]) if i < len(temps) and temps[i] is not None else 0.0,
                        "rain_prob": int(probs[i]) if i < len(probs) and probs[i] is not None else 0,
                        "rain_mm": float(rains[i]) if i < len(rains) and rains[i] is not None else 0.0,
                    }
                )

            max_prob = max((s["rain_prob"] for s in slots), default=0)
            max_mm = max((s["rain_mm"] for s in slots), default=float(cur.get("rain") or 0.0))
            risk, _ = self._classify_rain_risk(max_prob, max_mm)
            return {
                "id": stop["id"],
                "label": stop["label"],
                "current_temp_c": float(cur.get("temperature_2m") or 0.0),
                "current_rain_mm": float(cur.get("rain") or 0.0),
                "wind_kmh": float(cur.get("wind_speed_10m") or 0.0),
                "max_rain_prob_6h": max_prob,
                "risk": risk,
                "hourly": slots,
            }

        try:
            async with httpx.AsyncClient(timeout=6.0, headers={"User-Agent": "aoi/1.0"}) as client:
                stops_res = await asyncio.gather(*(_probe_stop(client, s) for s in CORRIDOR_STOPS))
            max_prob_all = max((s["max_rain_prob_6h"] for s in stops_res), default=0)
            max_mm_all = max(
                (max((h["rain_mm"] for h in s["hourly"]), default=s["current_rain_mm"]) for s in stops_res),
                default=0.0,
            )
            overall_risk, advisory = self._classify_rain_risk(max_prob_all, max_mm_all)
            payload = {
                "ok": True,
                "source": "open-meteo",
                "stale": False,
                "corridor": "Pekayon ↔ Cikarang ↔ UNDIRA",
                "overall_risk": overall_risk,
                "advisory": advisory,
                "stops": stops_res,
                "checked_at": _now_wib_str(),
            }
            self._commute_mem_cache = payload
            self._commute_mem_ts = now_ts
            self._write_commute_disk_cache(payload)
            return payload
        except Exception as exc:
            cached = self._read_commute_disk_cache()
            if cached:
                return {**cached, "source": "disk_cache_fallback", "stale": True, "error": str(exc)[:140]}
            return {
                "ok": False,
                "source": "offline_fallback",
                "stale": True,
                "corridor": "Pekayon ↔ Cikarang ↔ UNDIRA",
                "overall_risk": "clear",
                "advisory": "Weather API unreachable right now — check BMKG before leaving.",
                "error": str(exc)[:140],
                "stops": [],
                "checked_at": _now_wib_str(),
            }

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
    ) -> dict[str, Any]:
        clean = text.strip()
        if not clean:
            raise ValueError("Telegram message text is required")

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

        payload = {
            "chat_id": chat_id,
            "text": clean[:4000],
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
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

                            SelfLearningEngine(self.workspace_dir, auto_init=False).extract_personal_facts_from_turn(
                                user_message=bd_text,
                                source="telegram",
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
        if inbound_tok and inbound_tok != out_tok and not os.getenv("PYTEST_CURRENT_TEST"):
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
                    for upd in updates:
                        uid = int(upd.get("update_id") or 0)
                        max_uid = max(max_uid, uid + 1)
                        msg = upd.get("message") or {}
                        from_chat = str((msg.get("chat") or {}).get("id") or "")
                        if owner_chat and from_chat != owner_chat:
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
                        _mark_seen(key, "direct_poll")
                        ingested.append({"source": "direct_poll", "title": title})
                    if max_uid > offset:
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

    def record_automation_run(self, job_id: str, status: str, summary: str, duration_ms: int) -> None:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "INSERT INTO automation_runs (job_id, status, summary, duration_ms, ran_at) VALUES (?, ?, ?, ?, ?)",
                    (job_id, status, summary[:280], max(0, int(duration_ms)), _now_wib_str()),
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

    def get_automations_overview(self, intel_auto_enabled: bool = False) -> dict[str, Any]:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                runs = [
                    dict(r)
                    for r in conn.execute(
                        "SELECT id, job_id, status, summary, duration_ms, ran_at FROM automation_runs ORDER BY id DESC LIMIT 20"
                    ).fetchall()
                ]
            finally:
                conn.close()

        last_by_job: dict[str, dict[str, Any]] = {}
        for r in runs:
            if r["job_id"] not in last_by_job:
                last_by_job[r["job_id"]] = r

        jobs = [
            {
                "id": "intel_crawl",
                "label": "Autonomous Intel Crawl",
                "schedule": "Every 30m (guarded)" if intel_auto_enabled else "Manual / Standby",
                "enabled": intel_auto_enabled,
                "last_run": last_by_job.get("intel_crawl"),
            },
            {
                "id": "morning_brief",
                "label": "Morning Brief + Telegram Push",
                "schedule": "Daily 06:30 WIB + on-demand",
                "enabled": True,
                "last_run": last_by_job.get("morning_brief"),
            },
            {
                "id": "commute_refresh",
                "label": "Pekayon–Cikarang–UNDIRA Commute Radar",
                "schedule": "On-demand · 15m cache (Open-Meteo)",
                "enabled": True,
                "last_run": last_by_job.get("commute_refresh"),
            },
            {
                "id": "telegram_inbound",
                "label": "Telegram → Second Brain Mirror",
                "schedule": "On-demand + OpenClaw media mirror",
                "enabled": True,
                "last_run": last_by_job.get("telegram_inbound"),
            },
            {
                "id": "dream_consolidation",
                "label": "Nightly Dream Consolidation & Gap Scan",
                "schedule": "Daily 02:30 WIB (aoi-dream.timer)",
                "enabled": True,
                "last_run": last_by_job.get("dream_consolidation"),
            },
            {
                "id": "sqlite_backup",
                "label": "Online SQLite Snapshot Backup",
                "schedule": "Daily 03:30 WIB (aoi-backup.timer · keeps 7)",
                "enabled": True,
                "last_run": last_by_job.get("sqlite_backup"),
            },
        ]

        return {
            "ok": True,
            "jobs": jobs,
            "services": self._probe_services(),
            "recent_runs": runs,
            "checked_at": _now_wib_str(),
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

        db_names = ["hermes_memory.db", "second_brain.db", "intel_engine.db", "aoi_ops.db", "aoi_learning.db", "vector_sync.db"]
        backed_up: list[dict[str, Any]] = []
        for name in db_names:
            src = self.workspace_dir / "memory" / name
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
                f"<b>Commute ({html_lib.escape(str(commute.get('overall_risk', 'clear')).upper())}):</b> "
                f"{html_lib.escape(str(commute.get('advisory')))}"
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
        "voice_preset": "gemini:Kore",
        "voice_lang": "auto",
        "voice_rate": 1.06,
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
        return prefs

    def update_aoi_preferences(self, patch: dict[str, Any]) -> dict[str, Any]:
        self.ensure_schema()
        current = self.get_aoi_preferences()
        if "voice_preset" in patch and isinstance(patch["voice_preset"], str) and patch["voice_preset"].strip():
            current["voice_preset"] = patch["voice_preset"].strip()[:80]
        if "voice_lang" in patch and patch["voice_lang"] in {"auto", "en-US", "id-ID"}:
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
