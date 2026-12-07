"""Multi-Account Google OAuth 2.0, Google Drive Explorer, Selective Knowledge Indexing,
and College Workspace Intelligence for AOI / Friday.

Domain module in ``bridge/`` (must NEVER import ``friday_api`` or ``api.*``).

Security & Architecture Guarantees:
- Audited ``@openclaw/google-plugin`` first: it is a Gemini/Vertex LLM provider only
  and supplies zero Drive/Gmail/Calendar/Classroom operations.
- Supports independent accounts (``college_workspace`` and ``personal_drive``) keyed
  by stable Google ``sub`` + account slot, with zero silent cross-account transfers.
- Official Google OAuth 2.0 Authorization Code + PKCE (S256) + CSRF ``state``.
- Minimum read-only scopes first; write scope (``drive.file``) via explicit incremental
  authorization only. Never requests broad ``drive`` write scope for browsing.
- Refresh/access tokens stored strictly server-side (0600 permissions, optional HMAC/Fernet
  encryption); never exposed to frontend JS, logs, LLM prompts, or external plugins.
- Selective, incremental knowledge indexing only (never crawls an entire 5 TB Drive),
  strictly namespaced per account (``personal_drive`` vs ``college_workspace``),
  separated from public web intel, sanitized against prompt injection, and purged
  completely on revocation or disconnection.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import os
import re
import secrets
import sqlite3
import threading
import time
import urllib.parse
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_REVOKE_URL = "https://oauth2.googleapis.com/revoke"
GOOGLE_USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
GOOGLE_DRIVE_API = "https://www.googleapis.com/drive/v3"
GOOGLE_DRIVE_UPLOAD_API = "https://www.googleapis.com/upload/drive/v3"
GOOGLE_DOCS_API = "https://docs.googleapis.com/v1/documents"
GOOGLE_GMAIL_API = "https://gmail.googleapis.com/gmail/v1"
GOOGLE_CALENDAR_API = "https://www.googleapis.com/calendar/v3"
GOOGLE_CLASSROOM_API = "https://classroom.googleapis.com/v1"

SCOPE_BASE = ("openid", "email", "profile")
SCOPE_DRIVE_READONLY = "https://www.googleapis.com/auth/drive.readonly"
SCOPE_DRIVE_FILE = "https://www.googleapis.com/auth/drive.file"
SCOPE_DOCS_READONLY = "https://www.googleapis.com/auth/documents.readonly"
SCOPE_GMAIL_READONLY = "https://www.googleapis.com/auth/gmail.readonly"
SCOPE_CALENDAR_READONLY = "https://www.googleapis.com/auth/calendar.readonly"
SCOPE_CALENDAR_EVENTS = "https://www.googleapis.com/auth/calendar.events"
SCOPE_CLASSROOM_COURSES = "https://www.googleapis.com/auth/classroom.courses.readonly"
SCOPE_CLASSROOM_WORK = "https://www.googleapis.com/auth/classroom.coursework.me.readonly"
SCOPE_CLASSROOM_ANNOUNCE = "https://www.googleapis.com/auth/classroom.announcements.readonly"

ACCOUNT_PRESETS: dict[str, dict[str, Any]] = {
    "college_workspace": {
        "account_key": "college_workspace",
        "label": "College Workspace",
        "namespace": "college_workspace",
        "description": "University Google Workspace (Gmail, Calendar, Meet links, Drive, Google Docs).",
        "default_scopes": [
            *SCOPE_BASE,
            SCOPE_DRIVE_READONLY,
            SCOPE_GMAIL_READONLY,
            SCOPE_CALENDAR_READONLY,
            SCOPE_DOCS_READONLY,
        ],
        "incremental_write_scopes": [SCOPE_DRIVE_FILE],
        "optional_scopes": {
            "drive_write": [SCOPE_DRIVE_FILE],
            "calendar_write": [SCOPE_CALENDAR_EVENTS],
            "classroom": [
                SCOPE_CLASSROOM_COURSES,
                SCOPE_CLASSROOM_WORK,
                SCOPE_CLASSROOM_ANNOUNCE,
            ],
        },
    },
    "personal_drive": {
        "account_key": "personal_drive",
        "label": "Personal Drive",
        "namespace": "personal_drive",
        "description": "Personal 5 TB Google Drive for browsing, previews, selective folder indexing, and authorized file management (no Gmail/Calendar unless explicitly enabled).",
        "default_scopes": [
            *SCOPE_BASE,
            SCOPE_DRIVE_READONLY,
        ],
        "incremental_write_scopes": [SCOPE_DRIVE_FILE],
        "optional_scopes": {
            "drive_write": [SCOPE_DRIVE_FILE],
            "calendar_read": [SCOPE_CALENDAR_READONLY],
            "gmail_read": [SCOPE_GMAIL_READONLY],
            "calendar_write": [SCOPE_CALENDAR_EVENTS],
        },
    },
}

GOOGLE_DOC_MIME = "application/vnd.google-apps.document"
GOOGLE_SHEET_MIME = "application/vnd.google-apps.spreadsheet"
GOOGLE_SLIDE_MIME = "application/vnd.google-apps.presentation"
GOOGLE_FOLDER_MIME = "application/vnd.google-apps.folder"

SUPPORTED_INDEX_MIMES: dict[str, str] = {
    GOOGLE_DOC_MIME: "text/plain",
    GOOGLE_SHEET_MIME: "text/csv",
    GOOGLE_SLIDE_MIME: "text/plain",
    "application/pdf": "binary_pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "binary_docx",
    "text/plain": "text",
    "text/markdown": "text",
    "text/csv": "text",
    "application/json": "text",
}

MAX_INDEX_FILE_BYTES = 10 * 1024 * 1024  # 10 MB cap to protect 4 GB VPS RAM & 60 GB SSD
MAX_CHUNKS_PER_DOC = 40
CHUNK_SIZE_CHARS = 1200

_INJECTION_RE = re.compile(
    r"(?:ignore\s+(?:all\s+)?previous\s+instructions?|disregard\s+(?:all\s+)?prior\s+instructions?|<\|(?:system|im_start|im_end)\|?>)",
    re.I,
)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sanitize_doc_text(text: str) -> str:
    cleaned = _INJECTION_RE.sub("[untrusted-instruction-filtered]", text or "")
    cleaned = re.sub(r"\r\n?", "\n", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def _chunk_text(text: str, *, chunk_size: int = CHUNK_SIZE_CHARS, max_chunks: int = MAX_CHUNKS_PER_DOC) -> list[tuple[str, str]]:
    """Split extracted text into bounded sections with section reference labels."""
    clean = _sanitize_doc_text(text)
    if not clean:
        return []
    chunks: list[tuple[str, str]] = []
    pos = 0
    idx = 1
    while pos < len(clean) and len(chunks) < max_chunks:
        end = min(len(clean), pos + chunk_size)
        if end < len(clean):
            nl = clean.rfind("\n", pos + int(chunk_size * 0.6), end)
            if nl > pos:
                end = nl
        piece = clean[pos:end].strip()
        if piece:
            chunks.append((f"section-{idx}", piece))
            idx += 1
        pos = max(end, pos + 1)
    return chunks


def _extract_bytes_text(mime_type: str, raw_bytes: bytes) -> str:
    if len(raw_bytes) > MAX_INDEX_FILE_BYTES:
        raise ValueError("File exceeds 10 MB extraction safety limit")
    if mime_type == "application/pdf":
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(raw_bytes))
        pages: list[str] = []
        for idx, page in enumerate(reader.pages[:60], start=1):
            t = (page.extract_text() or "").strip()
            if t:
                pages.append(f"[Page {idx}]\n{t}")
        return "\n\n".join(pages)
    if mime_type == "application/vnd.openxmlformats-officedocument.wordprocessingml.document":
        import docx

        doc = docx.Document(io.BytesIO(raw_bytes))
        return "\n".join(p.text.strip() for p in doc.paragraphs if p.text.strip())
    return raw_bytes.decode("utf-8", errors="replace")


def _build_pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


class GoogleWorkspaceEngine:
    """Multi-account Google OAuth 2.0, Drive Explorer, selective FTS5 knowledge indexing,
    and College Workspace (Gmail/Calendar/Classroom/Meet) intelligence.
    """

    def __init__(
        self,
        workspace_dir: Path | str,
        *,
        auto_init: bool = True,
        resource_coordinator: Any | None = None,
        http_transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.workspace_dir = Path(workspace_dir)
        self.db_path = self.workspace_dir / "memory" / "google_workspace.db"
        self.resource_coordinator = resource_coordinator
        self.http_transport = http_transport
        self._lock = threading.RLock()
        self._schema_ready = False
        self._pending_oauth_states: dict[str, dict[str, Any]] = {}
        self._active_syncs: set[str] = set()
        self._folder_stats_cache: dict[str, tuple[float, dict[str, Any]]] = {}
        if auto_init:
            self.ensure_schema()

    def _http_client(self, timeout: float = 15.0) -> httpx.AsyncClient:
        if self.http_transport is not None:
            return httpx.AsyncClient(timeout=timeout, transport=self.http_transport)
        return httpx.AsyncClient(timeout=timeout)

    def attach_resource_coordinator(self, coordinator: Any) -> None:
        self.resource_coordinator = coordinator

    def _calendar_client(self, timeout: float = 15.0) -> httpx.AsyncClient:
        kwargs: dict[str, Any] = {"timeout": timeout}
        if self.http_transport is not None:
            kwargs["transport"] = self.http_transport
        return httpx.AsyncClient(**kwargs)

    def _account_has_calendar_scope(self, account_key: str) -> bool:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT status, scopes_json FROM google_accounts WHERE account_key = ?",
                    (account_key,),
                ).fetchone()
            finally:
                conn.close()
        if row is None or str(row["status"]) != "connected":
            return False
        try:
            scopes = json.loads(str(row["scopes_json"] or "[]"))
        except json.JSONDecodeError:
            scopes = []
        return SCOPE_CALENDAR_READONLY in scopes

    @staticmethod
    def _calendar_time_payload(event: dict[str, Any], field: str) -> tuple[str, bool, str]:
        payload = event.get(field) if isinstance(event.get(field), dict) else {}
        timezone_name = str(payload.get("timeZone") or "Asia/Jakarta")
        if payload.get("date"):
            return str(payload["date"]), True, timezone_name
        return str(payload.get("dateTime") or ""), False, timezone_name

    async def list_calendars(self, account_key: str) -> dict[str, Any]:
        self.ensure_schema()
        if account_key not in ACCOUNT_PRESETS:
            return {"ok": False, "error": "unknown_account_key", "calendars": []}
        if not self._account_has_calendar_scope(account_key):
            account = next(
                (item for item in self.list_accounts()["accounts"] if item["account_key"] == account_key),
                {},
            )
            return {
                "ok": False,
                "error": "calendar_scope_required" if account.get("connected") else "account_not_connected",
                "account_key": account_key,
                "calendars": [],
            }
        token, error = await self._get_valid_access_token(account_key)
        if error or not token:
            return {"ok": False, "error": error or "account_not_connected", "calendars": []}

        calendars: list[dict[str, Any]] = []
        page_token: str | None = None
        headers = {"Authorization": f"Bearer {token}"}
        async with self._calendar_client() as client:
            while True:
                params: dict[str, Any] = {
                    "maxResults": 250,
                    "fields": "items(id,summary,timeZone,colorId,primary,accessRole,selected),nextPageToken",
                }
                if page_token:
                    params["pageToken"] = page_token
                response = await client.get(
                    f"{GOOGLE_CALENDAR_API}/users/me/calendarList",
                    params=params,
                    headers=headers,
                )
                if response.status_code != 200:
                    return {
                        "ok": False,
                        "error": "calendar_list_failed",
                        "detail": f"Google returned HTTP {response.status_code}",
                        "calendars": [],
                    }
                payload = response.json()
                calendars.extend(item for item in payload.get("items", []) if isinstance(item, dict))
                page_token = payload.get("nextPageToken")
                if not page_token:
                    break

        now = _utc_now_iso()
        with self._lock:
            conn = self._connect()
            try:
                for item in calendars:
                    calendar_id = str(item.get("id") or "")
                    if not calendar_id:
                        continue
                    conn.execute(
                        """
                        INSERT INTO google_calendar_selections
                            (account_key, calendar_id, name, timezone, color_id, primary_calendar, access_role)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(account_key, calendar_id) DO UPDATE SET
                            name = excluded.name, timezone = excluded.timezone, color_id = excluded.color_id,
                            primary_calendar = excluded.primary_calendar, access_role = excluded.access_role
                        """,
                        (
                            account_key,
                            calendar_id,
                            str(item.get("summary") or calendar_id)[:240],
                            str(item.get("timeZone") or "Asia/Jakarta")[:80],
                            str(item.get("colorId") or "")[:20] or None,
                            int(bool(item.get("primary"))),
                            str(item.get("accessRole") or "reader")[:32],
                        ),
                    )
                selected_count = int(
                    conn.execute(
                        "SELECT COUNT(*) FROM google_calendar_selections WHERE account_key = ? AND selected = 1",
                        (account_key,),
                    ).fetchone()[0]
                )
                if selected_count == 0:
                    conn.execute(
                        "UPDATE google_calendar_selections SET selected = 1 WHERE account_key = ? AND primary_calendar = 1",
                        (account_key,),
                    )
                conn.commit()
                rows = conn.execute(
                    "SELECT * FROM google_calendar_selections WHERE account_key = ? ORDER BY primary_calendar DESC, name COLLATE NOCASE",
                    (account_key,),
                ).fetchall()
            finally:
                conn.close()
        return {"ok": True, "account_key": account_key, "calendars": [{**dict(row), "selected": bool(row["selected"])} for row in rows], "checked_at": now}

    def set_calendar_selections(self, account_key: str, calendar_ids: list[str]) -> dict[str, Any]:
        self.ensure_schema()
        if account_key not in ACCOUNT_PRESETS:
            return {"ok": False, "error": "unknown_account_key"}
        if not self._account_has_calendar_scope(account_key):
            return {"ok": False, "error": "calendar_scope_required"}
        clean_ids = list(dict.fromkeys(str(item).strip() for item in calendar_ids if str(item).strip()))
        if len(clean_ids) > 100:
            return {"ok": False, "error": "too_many_calendars"}
        with self._lock:
            conn = self._connect()
            try:
                known = {
                    str(row["calendar_id"])
                    for row in conn.execute(
                        "SELECT calendar_id FROM google_calendar_selections WHERE account_key = ?",
                        (account_key,),
                    ).fetchall()
                }
                if set(clean_ids) - known:
                    return {"ok": False, "error": "unknown_calendar_selection"}
                conn.execute("UPDATE google_calendar_selections SET selected = 0 WHERE account_key = ?", (account_key,))
                for calendar_id in clean_ids:
                    conn.execute(
                        "UPDATE google_calendar_selections SET selected = 1, last_error = NULL WHERE account_key = ? AND calendar_id = ?",
                        (account_key, calendar_id),
                    )
                conn.commit()
            finally:
                conn.close()
        return {"ok": True, "account_key": account_key, "selected_calendar_ids": clean_ids}

    @staticmethod
    def _calendar_event_record(account_key: str, calendar_id: str, event: dict[str, Any]) -> dict[str, Any]:
        start_iso, all_day, start_tz = GoogleWorkspaceEngine._calendar_time_payload(event, "start")
        end_iso, end_all_day, end_tz = GoogleWorkspaceEngine._calendar_time_payload(event, "end")
        return {
            "account_key": account_key,
            "calendar_id": calendar_id,
            "event_id": str(event.get("id") or ""),
            "recurring_event_id": str(event.get("recurringEventId") or "") or None,
            "original_start": (event.get("originalStartTime") or {}).get("dateTime") or (event.get("originalStartTime") or {}).get("date"),
            "status": str(event.get("status") or "confirmed"),
            "summary": str(event.get("summary") or "(Untitled event)")[:240],
            "start_iso": start_iso,
            "end_iso": end_iso,
            "all_day": int(bool(all_day or end_all_day)),
            "timezone": start_tz or end_tz or "Asia/Jakarta",
            "etag": str(event.get("etag") or "") or None,
            "updated_at": str(event.get("updated") or "") or None,
            "html_link": str(event.get("htmlLink") or "") or None,
            "recurrence_json": json.dumps(event.get("recurrence") or [], ensure_ascii=False),
            "raw_json": json.dumps(event, ensure_ascii=False),
        }

    @staticmethod
    def _google_exdate_values(recurrence: list[Any], timezone_name: str, *, all_day: bool) -> list[str]:
        values: list[str] = []
        try:
            zone = ZoneInfo(timezone_name or "Asia/Jakarta")
        except Exception:
            zone = ZoneInfo("Asia/Jakarta")
        for line in recurrence:
            raw_line = str(line or "")
            if not raw_line.upper().startswith("EXDATE") or ":" not in raw_line:
                continue
            properties, raw_values = raw_line.split(":", 1)
            tz_match = re.search(r"TZID=([^;:]+)", properties, re.I)
            try:
                source_zone = ZoneInfo(tz_match.group(1).strip('"')) if tz_match else zone
            except Exception:
                source_zone = zone
            for raw in raw_values.split(","):
                clean = raw.strip()
                try:
                    if all_day or re.fullmatch(r"\d{8}", clean):
                        value = datetime.strptime(clean[:8], "%Y%m%d").date().isoformat()
                    elif clean.endswith("Z"):
                        value = datetime.strptime(clean, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc).astimezone(zone).isoformat(timespec="seconds")
                    else:
                        parsed = datetime.strptime(clean[:15], "%Y%m%dT%H%M%S").replace(tzinfo=source_zone)
                        value = parsed.astimezone(zone).isoformat(timespec="seconds")
                    values.append(value)
                except ValueError:
                    continue
        return list(dict.fromkeys(values))

    async def sync_selected_calendars(self, account_key: str) -> dict[str, Any]:
        self.ensure_schema()
        if account_key not in ACCOUNT_PRESETS:
            return {"ok": False, "error": "unknown_account_key", "synced": 0}
        if not self._account_has_calendar_scope(account_key):
            return {"ok": False, "error": "calendar_scope_required", "synced": 0}
        token, error = await self._get_valid_access_token(account_key)
        if error or not token:
            return {"ok": False, "error": error or "account_not_connected", "synced": 0}

        with self._lock:
            conn = self._connect()
            try:
                selected = [
                    dict(row)
                    for row in conn.execute(
                        "SELECT * FROM google_calendar_selections WHERE account_key = ? AND selected = 1 ORDER BY calendar_id",
                        (account_key,),
                    ).fetchall()
                ]
            finally:
                conn.close()
        if not selected:
            return {"ok": False, "error": "no_calendars_selected", "synced": 0}

        headers = {"Authorization": f"Bearer {token}"}
        synced = 0
        errors: list[dict[str, str]] = []
        full_resync_count = 0
        async with self._calendar_client(timeout=25.0) as client:
            for calendar in selected:
                calendar_id = str(calendar["calendar_id"])
                sync_token = str(calendar.get("sync_token") or "") or None
                was_full_sync = sync_token is None
                retried_full = False
                page_token: str | None = None
                next_sync_token: str | None = None
                event_count = 0
                calendar_error: str | None = None

                # A prior request may have stopped after one page. Never allow that
                # partial response to leak into a later successful sync.
                with self._lock:
                    conn = self._connect()
                    try:
                        conn.execute(
                            "DELETE FROM google_calendar_sync_stage WHERE account_key = ? AND calendar_id = ?",
                            (account_key, calendar_id),
                        )
                        conn.commit()
                    finally:
                        conn.close()

                while True:
                    params: dict[str, Any] = {
                        "maxResults": 2500,
                        "showDeleted": "true",
                        "singleEvents": "false",
                        "fields": "items(id,etag,status,summary,start,end,updated,htmlLink,recurrence,recurringEventId,originalStartTime),nextPageToken,nextSyncToken",
                    }
                    if sync_token:
                        params["syncToken"] = sync_token
                    if page_token:
                        params["pageToken"] = page_token
                    calendar_path = urllib.parse.quote(calendar_id, safe="@")
                    response = await client.get(
                        f"{GOOGLE_CALENDAR_API}/calendars/{calendar_path}/events",
                        params=params,
                        headers=headers,
                    )
                    if response.status_code == 410 and sync_token and not retried_full:
                        sync_token = None
                        page_token = None
                        next_sync_token = None
                        retried_full = True
                        was_full_sync = True
                        full_resync_count += 1
                        with self._lock:
                            conn = self._connect()
                            try:
                                conn.execute(
                                    "DELETE FROM google_calendar_sync_stage WHERE account_key = ? AND calendar_id = ?",
                                    (account_key, calendar_id),
                                )
                                conn.commit()
                            finally:
                                conn.close()
                        continue
                    if response.status_code != 200:
                        calendar_error = f"Google returned HTTP {response.status_code}"
                        break

                    payload = response.json()
                    page_events = [
                        self._calendar_event_record(account_key, calendar_id, event)
                        for event in payload.get("items", [])
                        if isinstance(event, dict) and event.get("id")
                    ]
                    with self._lock:
                        conn = self._connect()
                        try:
                            for event_record in page_events:
                                conn.execute(
                                    "INSERT INTO google_calendar_sync_stage (account_key, calendar_id, event_id, payload_json) VALUES (?, ?, ?, ?) ON CONFLICT(account_key, calendar_id, event_id) DO UPDATE SET payload_json = excluded.payload_json",
                                    (
                                        account_key,
                                        calendar_id,
                                        event_record["event_id"],
                                        json.dumps(event_record, ensure_ascii=False),
                                    ),
                                )
                            conn.commit()
                        finally:
                            conn.close()
                    event_count += len(page_events)
                    page_token = payload.get("nextPageToken")
                    if not page_token:
                        next_sync_token = str(payload.get("nextSyncToken") or "") or None
                        break

                if calendar_error or not next_sync_token:
                    calendar_error = calendar_error or "Google omitted nextSyncToken"
                    errors.append({"calendar_id": calendar_id, "error": calendar_error})
                    with self._lock:
                        conn = self._connect()
                        try:
                            conn.execute(
                                "UPDATE google_calendar_selections SET last_error = ? WHERE account_key = ? AND calendar_id = ?",
                                (calendar_error[:200], account_key, calendar_id),
                            )
                            conn.commit()
                        finally:
                            conn.close()
                    continue

                synced_at = _utc_now_iso()
                with self._lock:
                    conn = self._connect()
                    try:
                        conn.execute("BEGIN IMMEDIATE")
                        if was_full_sync:
                            conn.execute(
                                "DELETE FROM google_calendar_events WHERE account_key = ? AND calendar_id = ?",
                                (account_key, calendar_id),
                            )
                        staged = conn.execute(
                            "SELECT payload_json FROM google_calendar_sync_stage WHERE account_key = ? AND calendar_id = ?",
                            (account_key, calendar_id),
                        ).fetchall()
                        for staged_row in staged:
                            record = json.loads(str(staged_row["payload_json"]))
                            conn.execute(
                                """
                                INSERT INTO google_calendar_events
                                    (account_key, calendar_id, event_id, recurring_event_id, original_start, status,
                                     summary, start_iso, end_iso, all_day, timezone, etag, updated_at, html_link,
                                     recurrence_json, raw_json)
                                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                                ON CONFLICT(account_key, calendar_id, event_id) DO UPDATE SET
                                    recurring_event_id = excluded.recurring_event_id,
                                    original_start = excluded.original_start, status = excluded.status,
                                    summary = excluded.summary, start_iso = excluded.start_iso, end_iso = excluded.end_iso,
                                    all_day = excluded.all_day, timezone = excluded.timezone, etag = excluded.etag,
                                    updated_at = excluded.updated_at, html_link = excluded.html_link,
                                    recurrence_json = excluded.recurrence_json, raw_json = excluded.raw_json
                                """,
                                tuple(record[field] for field in (
                                    "account_key", "calendar_id", "event_id", "recurring_event_id", "original_start",
                                    "status", "summary", "start_iso", "end_iso", "all_day", "timezone", "etag",
                                    "updated_at", "html_link", "recurrence_json", "raw_json",
                                )),
                            )
                        conn.execute(
                            "DELETE FROM google_calendar_sync_stage WHERE account_key = ? AND calendar_id = ?",
                            (account_key, calendar_id),
                        )
                        conn.execute(
                            "UPDATE google_calendar_selections SET sync_token = ?, last_sync_at = ?, last_error = NULL WHERE account_key = ? AND calendar_id = ?",
                            (next_sync_token, synced_at, account_key, calendar_id),
                        )
                        conn.commit()
                    finally:
                        conn.close()
                synced += event_count

        return {
            "ok": not errors,
            "account_key": account_key,
            "synced": synced,
            "calendar_count": len(selected),
            "full_resync_count": full_resync_count,
            "errors": errors,
            "checked_at": _utc_now_iso(),
        }

    def list_selected_calendar_events(self) -> dict[str, Any]:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT e.*, c.name AS calendar_name, c.timezone AS calendar_timezone, c.last_sync_at AS calendar_last_sync_at
                    FROM google_calendar_events e
                    JOIN google_calendar_selections c
                      ON c.account_key = e.account_key AND c.calendar_id = e.calendar_id
                    JOIN google_accounts a ON a.account_key = e.account_key
                    WHERE c.selected = 1 AND a.status = 'connected'
                    ORDER BY e.start_iso ASC
                    """
                ).fetchall()
                status_rows = conn.execute(
                    """
                    SELECT a.account_key, a.label, a.status, a.scopes_json,
                           c.calendar_id, c.name, c.selected, c.last_sync_at, c.last_error
                    FROM google_accounts a
                    LEFT JOIN google_calendar_selections c ON c.account_key = a.account_key
                    ORDER BY a.account_key, c.name
                    """
                ).fetchall()
            finally:
                conn.close()

        masters: dict[tuple[str, str, str], dict[str, Any]] = {}
        exceptions: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
        standalone: list[dict[str, Any]] = []
        for row in rows:
            event = dict(row)
            key = (str(event["account_key"]), str(event["calendar_id"]), str(event["event_id"]))
            parent_id = str(event.get("recurring_event_id") or "")
            if parent_id:
                master_key = (key[0], key[1], parent_id)
                try:
                    original_start = json.loads(str(event.get("raw_json") or "{}"))
                except json.JSONDecodeError:
                    original_start = {}
                original = original_start.get("originalStartTime") if isinstance(original_start, dict) else {}
                occurrence_start = (original or {}).get("dateTime") or (original or {}).get("date") or event.get("original_start")
                exception: dict[str, Any] = {
                    "occurrence_start": occurrence_start,
                    "cancelled": str(event.get("status")) == "cancelled",
                    "overrides": {},
                }
                if not exception["cancelled"]:
                    exception["overrides"] = {
                        "title": event.get("summary"),
                        "start_iso": event.get("start_iso"),
                        "end_iso": event.get("end_iso"),
                        "all_day": bool(event.get("all_day")),
                        "timezone": event.get("timezone"),
                        "html_link": event.get("html_link"),
                    }
                exceptions.setdefault(master_key, []).append(exception)
                continue
            if str(event.get("status")) == "cancelled":
                continue
            try:
                recurrence = json.loads(str(event.get("recurrence_json") or "[]"))
            except json.JSONDecodeError:
                recurrence = []
            rule = next((str(item).removeprefix("RRULE:") for item in recurrence if str(item).startswith("RRULE:")), "")
            normalized = {
                "id": f"google:{event['account_key']}:{event['calendar_id']}:{event['event_id']}",
                "title": event.get("summary") or "(Untitled event)",
                "start_iso": event.get("start_iso"),
                "end_iso": event.get("end_iso"),
                "all_day": bool(event.get("all_day")),
                "timezone": event.get("timezone") or event.get("calendar_timezone") or "Asia/Jakarta",
                "source": "google",
                "account_key": event.get("account_key"),
                "account_label": ACCOUNT_PRESETS.get(str(event.get("account_key")), {}).get("label", "Google"),
                "calendar_id": event.get("calendar_id"),
                "calendar_name": event.get("calendar_name"),
                "external_id": event.get("event_id"),
                "revision": event.get("etag"),
                "updated_at": event.get("updated_at"),
                "last_sync_at": event.get("calendar_last_sync_at"),
                "stale": True,
                "url": event.get("html_link"),
                "recurrence_rule": rule,
                "exceptions": [],
                "read_only": True,
            }
            try:
                sync_at = datetime.fromisoformat(str(event.get("calendar_last_sync_at") or "").replace("Z", "+00:00"))
                if sync_at.tzinfo is None:
                    sync_at = sync_at.replace(tzinfo=timezone.utc)
                normalized["stale"] = (datetime.now(timezone.utc) - sync_at.astimezone(timezone.utc)).total_seconds() > 1800
            except ValueError:
                normalized["stale"] = True
            if rule:
                masters[key] = normalized
                for occurrence_start in self._google_exdate_values(recurrence, normalized["timezone"], all_day=bool(event.get("all_day"))):
                    exceptions.setdefault(key, []).append({
                        "occurrence_start": occurrence_start,
                        "cancelled": True,
                        "overrides": {},
                    })
            else:
                standalone.append(normalized)

        for key, event in masters.items():
            unique: dict[str, dict[str, Any]] = {}
            for exception in exceptions.get(key, []):
                unique[str(exception.get("occurrence_start") or "")] = exception
            event["exceptions"] = list(unique.values())
        account_status: dict[str, dict[str, Any]] = {}
        for row in status_rows:
            account_key = str(row["account_key"])
            if account_key not in account_status:
                try:
                    scopes = json.loads(str(row["scopes_json"] or "[]"))
                except json.JSONDecodeError:
                    scopes = []
                account_status[account_key] = {
                    "account_key": account_key,
                    "label": str(row["label"]),
                    "connected": str(row["status"]) == "connected",
                    "calendar_access": SCOPE_CALENDAR_READONLY in scopes,
                    "calendars": [],
                }
            if row["calendar_id"]:
                account_status[account_key]["calendars"].append(
                    {
                        "id": row["calendar_id"],
                        "name": row["name"],
                        "selected": bool(row["selected"]),
                        "last_sync_at": row["last_sync_at"],
                        "last_error": row["last_error"],
                    }
                )
        events = [*standalone, *masters.values()]
        events.sort(key=lambda event: str(event.get("start_iso") or ""))
        has_selected_access = any(
            account["connected"]
            and account["calendar_access"]
            and any(calendar["selected"] for calendar in account["calendars"])
            for account in account_status.values()
        )
        return {"events": events, "status": {"available": has_selected_access, "accounts": list(account_status.values())}}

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
                    CREATE TABLE IF NOT EXISTS google_accounts (
                        account_key TEXT PRIMARY KEY,
                        label TEXT NOT NULL,
                        namespace TEXT NOT NULL,
                        google_sub TEXT,
                        email TEXT,
                        display_name TEXT,
                        status TEXT NOT NULL DEFAULT 'disconnected',
                        scopes_json TEXT NOT NULL DEFAULT '[]',
                        has_write_scope INTEGER NOT NULL DEFAULT 0,
                        indexing_enabled INTEGER NOT NULL DEFAULT 1,
                        auto_sync_enabled INTEGER NOT NULL DEFAULT 0,
                        indexing_paused INTEGER NOT NULL DEFAULT 0,
                        drive_change_token TEXT,
                        storage_used_bytes INTEGER,
                        storage_limit_bytes INTEGER,
                        tokens_json TEXT,
                        connected_at TEXT,
                        last_sync_at TEXT,
                        last_error TEXT
                    );

                    CREATE TABLE IF NOT EXISTS google_index_selections (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        account_key TEXT NOT NULL,
                        target_id TEXT NOT NULL,
                        target_kind TEXT NOT NULL,
                        name TEXT NOT NULL,
                        include_subfolders INTEGER NOT NULL DEFAULT 1,
                        enabled INTEGER NOT NULL DEFAULT 1,
                        added_at TEXT NOT NULL,
                        UNIQUE(account_key, target_id)
                    );

                    CREATE TABLE IF NOT EXISTS google_calendar_selections (
                        account_key TEXT NOT NULL,
                        calendar_id TEXT NOT NULL,
                        name TEXT NOT NULL,
                        timezone TEXT NOT NULL DEFAULT 'Asia/Jakarta',
                        color_id TEXT,
                        primary_calendar INTEGER NOT NULL DEFAULT 0,
                        access_role TEXT NOT NULL DEFAULT 'reader',
                        selected INTEGER NOT NULL DEFAULT 0,
                        sync_token TEXT,
                        last_sync_at TEXT,
                        last_error TEXT,
                        PRIMARY KEY (account_key, calendar_id)
                    );

                    CREATE TABLE IF NOT EXISTS google_calendar_events (
                        account_key TEXT NOT NULL,
                        calendar_id TEXT NOT NULL,
                        event_id TEXT NOT NULL,
                        recurring_event_id TEXT,
                        original_start TEXT,
                        status TEXT NOT NULL DEFAULT 'confirmed',
                        summary TEXT NOT NULL DEFAULT '',
                        start_iso TEXT NOT NULL DEFAULT '',
                        end_iso TEXT NOT NULL DEFAULT '',
                        all_day INTEGER NOT NULL DEFAULT 0,
                        timezone TEXT NOT NULL DEFAULT 'Asia/Jakarta',
                        etag TEXT,
                        updated_at TEXT,
                        html_link TEXT,
                        recurrence_json TEXT NOT NULL DEFAULT '[]',
                        raw_json TEXT NOT NULL DEFAULT '{}',
                        PRIMARY KEY (account_key, calendar_id, event_id)
                    );
                    CREATE INDEX IF NOT EXISTS idx_google_calendar_events_time
                        ON google_calendar_events(account_key, calendar_id, start_iso);

                    CREATE TABLE IF NOT EXISTS google_calendar_sync_stage (
                        account_key TEXT NOT NULL,
                        calendar_id TEXT NOT NULL,
                        event_id TEXT NOT NULL,
                        payload_json TEXT NOT NULL,
                        PRIMARY KEY (account_key, calendar_id, event_id)
                    );

                    CREATE TABLE IF NOT EXISTS google_indexed_docs (
                        doc_key TEXT PRIMARY KEY,
                        account_key TEXT NOT NULL,
                        google_sub TEXT,
                        namespace TEXT NOT NULL,
                        file_id TEXT NOT NULL,
                        file_name TEXT NOT NULL,
                        doc_path TEXT NOT NULL DEFAULT '/',
                        mime_type TEXT NOT NULL,
                        source_url TEXT NOT NULL,
                        modified_time TEXT,
                        revision_id TEXT,
                        content_hash TEXT,
                        char_count INTEGER NOT NULL DEFAULT 0,
                        chunk_count INTEGER NOT NULL DEFAULT 0,
                        indexed_at TEXT NOT NULL,
                        status TEXT NOT NULL DEFAULT 'indexed'
                    );
                    CREATE INDEX IF NOT EXISTS idx_gdocs_acct ON google_indexed_docs(account_key, file_id);

                    CREATE TABLE IF NOT EXISTS google_doc_chunks (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        doc_key TEXT NOT NULL,
                        account_key TEXT NOT NULL,
                        namespace TEXT NOT NULL,
                        file_id TEXT NOT NULL,
                        file_name TEXT NOT NULL,
                        source_url TEXT NOT NULL,
                        section_ref TEXT NOT NULL,
                        content TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_gchunks_doc ON google_doc_chunks(doc_key);
                    CREATE INDEX IF NOT EXISTS idx_gchunks_acct ON google_doc_chunks(account_key);

                    CREATE VIRTUAL TABLE IF NOT EXISTS google_doc_chunks_fts USING fts5(
                        doc_key UNINDEXED,
                        account_key UNINDEXED,
                        namespace UNINDEXED,
                        file_name,
                        section_ref UNINDEXED,
                        content
                    );

                    CREATE TABLE IF NOT EXISTS google_monitor_state (
                        account_key TEXT NOT NULL, service TEXT NOT NULL, checkpoint TEXT NOT NULL,
                        next_poll INTEGER NOT NULL, last_success INTEGER, error TEXT,
                        PRIMARY KEY(account_key, service)
                    );
                    CREATE TABLE IF NOT EXISTS google_monitor_items (
                        account_key TEXT NOT NULL, service TEXT NOT NULL, source_id TEXT NOT NULL,
                        category TEXT NOT NULL, title TEXT NOT NULL, source_time TEXT NOT NULL,
                        observed_at INTEGER NOT NULL, thread_id TEXT NOT NULL DEFAULT '',
                        PRIMARY KEY(account_key, service, source_id)
                    );
                    CREATE TABLE IF NOT EXISTS google_sync_runs (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        account_key TEXT NOT NULL,
                        kind TEXT NOT NULL DEFAULT 'drive_index',
                        status TEXT NOT NULL DEFAULT 'running',
                        started_at TEXT NOT NULL,
                        finished_at TEXT,
                        discovered_count INTEGER NOT NULL DEFAULT 0,
                        processed_count INTEGER NOT NULL DEFAULT 0,
                        indexed_count INTEGER NOT NULL DEFAULT 0,
                        skipped_count INTEGER NOT NULL DEFAULT 0,
                        error_count INTEGER NOT NULL DEFAULT 0,
                        detail TEXT NOT NULL DEFAULT ''
                    );
                    CREATE INDEX IF NOT EXISTS idx_google_sync_runs_acct
                        ON google_sync_runs(account_key, id DESC);
                    """
                )
                monitor_cols = {row[1] for row in conn.execute("PRAGMA table_info(google_monitor_items)")}
                if "thread_id" not in monitor_cols:
                    conn.execute("ALTER TABLE google_monitor_items ADD COLUMN thread_id TEXT NOT NULL DEFAULT ''")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_google_monitor_thread ON google_monitor_items(account_key,service,thread_id)")
                cols = {
                    str(r[1])
                    for r in conn.execute("PRAGMA table_info(google_index_selections)").fetchall()
                }
                if "excluded" not in cols:
                    conn.execute("ALTER TABLE google_index_selections ADD COLUMN excluded INTEGER NOT NULL DEFAULT 0")
                for key, preset in ACCOUNT_PRESETS.items():
                    conn.execute(
                        """
                        INSERT OR IGNORE INTO google_accounts (account_key, label, namespace, status)
                        VALUES (?, ?, ?, 'disconnected')
                        """,
                        (key, preset["label"], preset["namespace"]),
                    )
                conn.commit()
                try:
                    os.chmod(self.db_path, 0o600)
                except OSError:
                    pass
                self._schema_ready = True
            finally:
                conn.close()

    # ── Server-Side OAuth Configuration & Token Sealing ──────────────────────

    def oauth_config(self, request_origin: str | None = None) -> dict[str, Any]:
        client_id = os.getenv("GOOGLE_OAUTH_CLIENT_ID", "").strip()
        client_secret = os.getenv("GOOGLE_OAUTH_CLIENT_SECRET", "").strip()
        redirect_uri = os.getenv("GOOGLE_OAUTH_REDIRECT_URI", "").strip()
        if not redirect_uri and request_origin:
            redirect_uri = f"{request_origin.rstrip('/')}/api/google/oauth/callback"
        configured = bool(client_id and client_secret)
        return {
            "configured": configured,
            "has_client_id": bool(client_id),
            "has_client_secret": bool(client_secret),
            "redirect_uri": redirect_uri or "https://<your-aoi-host>/api/google/oauth/callback",
            "setup_steps": (
                []
                if configured
                else [
                    "Create an OAuth 2.0 Web Application client in Google Cloud Console (APIs & Services -> Credentials).",
                    "Enable Drive API (and Gmail, Calendar, Classroom APIs for College Workspace).",
                    f"Add Authorized Redirect URI: {redirect_uri or 'https://<your-aoi-host>/api/google/oauth/callback'}",
                    "Set GOOGLE_OAUTH_CLIENT_ID, GOOGLE_OAUTH_CLIENT_SECRET, and GOOGLE_OAUTH_REDIRECT_URI in /opt/aoi/bridge/.env and restart aoi.service.",
                    "If College Workspace blocks external unverified apps, add your account as a Test User in OAuth Consent Screen or request institutional allowlisting.",
                ]
            ),
        }

    def _seal_tokens(self, tokens: dict[str, Any]) -> str:
        raw = json.dumps(tokens, ensure_ascii=False).encode("utf-8")
        key_seed = os.getenv("AOI_SESSION_SIGNING_KEY", "").strip() or os.getenv("FRIDAY_API_TOKEN", "").strip()
        if key_seed:
            try:
                from cryptography.fernet import Fernet

                fkey = base64.urlsafe_b64encode(hashlib.sha256(key_seed.encode("utf-8")).digest())
                return "enc:v1:" + Fernet(fkey).encrypt(raw).decode("ascii")
            except Exception:
                pass
        return raw.decode("utf-8")

    def _unseal_tokens(self, stored: str | None) -> dict[str, Any] | None:
        if not stored:
            return None
        if stored.startswith("enc:v1:"):
            key_seed = os.getenv("AOI_SESSION_SIGNING_KEY", "").strip() or os.getenv("FRIDAY_API_TOKEN", "").strip()
            if not key_seed:
                return None
            try:
                from cryptography.fernet import Fernet

                fkey = base64.urlsafe_b64encode(hashlib.sha256(key_seed.encode("utf-8")).digest())
                raw = Fernet(fkey).decrypt(stored[len("enc:v1:") :].encode("ascii"))
                return json.loads(raw.decode("utf-8"))
            except Exception:
                return None
        try:
            return json.loads(stored)
        except json.JSONDecodeError:
            return None

    # ── Account Listing & Settings (NEVER returns tokens!) ───────────────────

    def list_accounts(self, *, request_origin: str | None = None) -> dict[str, Any]:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT account_key, label, namespace, google_sub, email, display_name,
                           status, scopes_json, has_write_scope, indexing_enabled,
                           auto_sync_enabled, indexing_paused, storage_used_bytes,
                           storage_limit_bytes, connected_at, last_sync_at, last_error
                    FROM google_accounts
                    ORDER BY account_key
                    """
                ).fetchall()
                accounts: list[dict[str, Any]] = []
                for r in rows:
                    akey = r["account_key"]
                    sel_count = conn.execute(
                        "SELECT COUNT(*) FROM google_index_selections WHERE account_key = ? AND enabled = 1",
                        (akey,),
                    ).fetchone()[0]
                    doc_count = conn.execute(
                        "SELECT COUNT(*) FROM google_indexed_docs WHERE account_key = ? AND status = 'indexed'",
                        (akey,),
                    ).fetchone()[0]
                    preset = ACCOUNT_PRESETS.get(akey) or {}
                    try:
                        scopes = json.loads(r["scopes_json"] or "[]")
                    except json.JSONDecodeError:
                        scopes = []
                    scope_set = set(scopes)
                    last_run_row = conn.execute(
                        """
                        SELECT id, kind, status, started_at, finished_at, discovered_count,
                               processed_count, indexed_count, skipped_count, error_count, detail
                        FROM google_sync_runs
                        WHERE account_key = ?
                        ORDER BY id DESC
                        LIMIT 1
                        """,
                        (akey,),
                    ).fetchone()
                    status_val = str(r["status"] or "disconnected")
                    token_health = "disconnected"
                    if status_val == "connected":
                        token_health = "healthy"
                        connected_at_raw = r["connected_at"]
                        if connected_at_raw:
                            try:
                                conn_dt = datetime.fromisoformat(str(connected_at_raw).replace("Z", "+00:00"))
                                age_days = (datetime.now(timezone.utc) - conn_dt).total_seconds() / 86400.0
                                if age_days >= 5.5:
                                    token_health = "testing_expiring_soon"
                            except ValueError:
                                pass
                    elif status_val in {"expired", "revoked"}:
                        token_health = "reauthorization_required"

                    opt_map = preset.get("optional_scopes") or {}
                    missing_optional = [
                        opt_name
                        for opt_name, opt_scopes in opt_map.items()
                        if not all(s in scope_set for s in opt_scopes)
                    ]
                    accounts.append(
                        {
                            "account_key": akey,
                            "label": r["label"],
                            "namespace": r["namespace"],
                            "description": preset.get("description", ""),
                            "google_sub": r["google_sub"],
                            "email": r["email"],
                            "display_name": r["display_name"],
                            "status": status_val,
                            "token_health": token_health,
                            "connected": status_val == "connected",
                            "scopes": scopes,
                            "calendar_access": (SCOPE_CALENDAR_READONLY in scope_set) or (SCOPE_CALENDAR_EVENTS in scope_set),
                            "calendar_write_access": SCOPE_CALENDAR_EVENTS in scope_set,
                            "gmail_access": SCOPE_GMAIL_READONLY in scope_set,
                            "drive_access": SCOPE_DRIVE_READONLY in scope_set,
                            "docs_access": (SCOPE_DOCS_READONLY in scope_set) or (SCOPE_DRIVE_READONLY in scope_set),
                            "has_write_scope": bool(r["has_write_scope"]) or (SCOPE_DRIVE_FILE in scope_set),
                            "missing_optional_scopes": missing_optional,
                            "indexing_enabled": bool(r["indexing_enabled"]),
                            "auto_sync_enabled": bool(r["auto_sync_enabled"]),
                            "indexing_paused": bool(r["indexing_paused"]),
                            "storage_used_bytes": r["storage_used_bytes"],
                            "storage_limit_bytes": r["storage_limit_bytes"],
                            "selected_targets_count": int(sel_count),
                            "indexed_docs_count": int(doc_count),
                            "connected_at": r["connected_at"],
                            "last_sync_at": r["last_sync_at"],
                            "last_error": r["last_error"],
                            "last_sync_run": dict(last_run_row) if last_run_row else None,
                        }
                    )
            finally:
                conn.close()
        return {
            "ok": True,
            "oauth": self.oauth_config(request_origin),
            "accounts": accounts,
        }

    def update_account_settings(
        self,
        account_key: str,
        *,
        label: str | None = None,
        indexing_enabled: bool | None = None,
        auto_sync_enabled: bool | None = None,
        indexing_paused: bool | None = None,
    ) -> dict[str, Any]:
        self.ensure_schema()
        if account_key not in ACCOUNT_PRESETS:
            return {"ok": False, "error": "unknown_account_key"}
        updates: list[str] = []
        params: list[Any] = []
        if label is not None and label.strip():
            updates.append("label = ?")
            params.append(label.strip()[:64])
        if indexing_enabled is not None:
            updates.append("indexing_enabled = ?")
            params.append(1 if indexing_enabled else 0)
        if auto_sync_enabled is not None:
            updates.append("auto_sync_enabled = ?")
            params.append(1 if auto_sync_enabled else 0)
        if indexing_paused is not None:
            updates.append("indexing_paused = ?")
            params.append(1 if indexing_paused else 0)
        if not updates:
            return {"ok": True, "account_key": account_key}
        params.append(account_key)
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(f"UPDATE google_accounts SET {', '.join(updates)} WHERE account_key = ?", params)
                conn.commit()
            finally:
                conn.close()
        return {"ok": True, "account_key": account_key}

    # ── OAuth 2.0 Authorization Code + PKCE Flow ─────────────────────────────

    def start_oauth_flow(
        self,
        account_key: str,
        *,
        include_write_scope: bool = False,
        include_gmail_scope: bool = False,
        include_calendar_scope: bool = False,
        include_calendar_write_scope: bool = False,
        include_classroom_scope: bool = False,
        request_origin: str | None = None,
    ) -> dict[str, Any]:
        self.ensure_schema()
        preset = ACCOUNT_PRESETS.get(account_key)
        if preset is None:
            return {"ok": False, "error": "unknown_account_key"}
        cfg = self.oauth_config(request_origin)
        if not cfg["configured"]:
            return {
                "ok": False,
                "error": "oauth_not_configured",
                "detail": "Google OAuth client credentials are not configured on the server.",
                "setup_steps": cfg["setup_steps"],
            }

        scopes = list(preset["default_scopes"])
        opt_map = preset.get("optional_scopes") or {}
        if include_write_scope:
            for s in preset["incremental_write_scopes"]:
                if s not in scopes:
                    scopes.append(s)
        if include_gmail_scope and SCOPE_GMAIL_READONLY not in scopes:
            scopes.append(SCOPE_GMAIL_READONLY)
        if include_calendar_scope:
            for s in opt_map.get("calendar_read", [SCOPE_CALENDAR_READONLY]):
                if s not in scopes:
                    scopes.append(s)
        if include_calendar_write_scope:
            for s in opt_map.get("calendar_write", [SCOPE_CALENDAR_EVENTS]):
                if s not in scopes:
                    scopes.append(s)
        if include_classroom_scope and "classroom" in opt_map:
            for s in opt_map["classroom"]:
                if s not in scopes:
                    scopes.append(s)

        state = secrets.token_urlsafe(32)
        verifier, challenge = _build_pkce_pair()
        with self._lock:
            # Prune expired states (>10 min)
            cutoff = time.time() - 600
            self._pending_oauth_states = {
                k: v for k, v in self._pending_oauth_states.items() if v["created_at"] >= cutoff
            }
            self._pending_oauth_states[state] = {
                "account_key": account_key,
                "verifier": verifier,
                "redirect_uri": cfg["redirect_uri"],
                "requested_scopes": scopes,
                "include_write_scope": include_write_scope,
                "created_at": time.time(),
            }

        params = {
            "client_id": os.getenv("GOOGLE_OAUTH_CLIENT_ID", "").strip(),
            "redirect_uri": cfg["redirect_uri"],
            "response_type": "code",
            "scope": " ".join(scopes),
            "access_type": "offline",
            "include_granted_scopes": "true",
            "prompt": "consent select_account",
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
        }
        return {
            "ok": True,
            "account_key": account_key,
            "authorization_url": f"{GOOGLE_AUTH_URL}?{urllib.parse.urlencode(params)}",
            "requested_scopes": scopes,
            "incremental_write": include_write_scope,
        }

    async def complete_oauth_callback(self, *, code: str, state: str) -> dict[str, Any]:
        self.ensure_schema()
        with self._lock:
            pending = self._pending_oauth_states.pop(state, None)
        if not pending or (time.time() - pending["created_at"]) > 600:
            return {"ok": False, "error": "invalid_or_expired_oauth_state"}

        client_id = os.getenv("GOOGLE_OAUTH_CLIENT_ID", "").strip()
        client_secret = os.getenv("GOOGLE_OAUTH_CLIENT_SECRET", "").strip()
        if not client_id or not client_secret:
            return {"ok": False, "error": "oauth_not_configured"}

        async with self._http_client(timeout=15.0) as client:
            tok_resp = await client.post(
                GOOGLE_TOKEN_URL,
                data={
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "code": code,
                    "code_verifier": pending["verifier"],
                    "grant_type": "authorization_code",
                    "redirect_uri": pending["redirect_uri"],
                },
            )
            if tok_resp.status_code != 200:
                return {
                    "ok": False,
                    "error": "oauth_token_exchange_failed",
                    "detail": f"Google returned HTTP {tok_resp.status_code}",
                }
            tok_data = tok_resp.json()
            access_token = str(tok_data.get("access_token") or "")
            if not access_token:
                return {"ok": False, "error": "missing_access_token"}

            # Fetch stable Google subject ID (`sub`) and email
            ui_resp = await client.get(
                GOOGLE_USERINFO_URL,
                headers={"Authorization": f"Bearer {access_token}"},
            )
            if ui_resp.status_code != 200:
                return {"ok": False, "error": "userinfo_fetch_failed"}
            ui = ui_resp.json()
            google_sub = str(ui.get("sub") or "").strip()
            email = str(ui.get("email") or "").strip()
            display_name = str(ui.get("name") or email or "").strip()
            if not google_sub:
                return {"ok": False, "error": "missing_google_subject_id"}

            account_key = pending["account_key"]
            # Enforce account isolation: never bind the same Google account to both slots
            with self._lock:
                conn = self._connect()
                try:
                    other = conn.execute(
                        "SELECT account_key, email FROM google_accounts WHERE google_sub = ? AND account_key != ? AND status != 'disconnected'",
                        (google_sub, account_key),
                    ).fetchone()
                finally:
                    conn.close()
            if other is not None:
                return {
                    "ok": False,
                    "error": "account_already_connected_in_other_slot",
                    "detail": f"{email or google_sub} is already connected as {other['account_key']}. Select a different Google account.",
                }

            # Query storage quota (best effort)
            used_b, limit_b = None, None
            try:
                ab = await client.get(
                    f"{GOOGLE_DRIVE_API}/about",
                    params={"fields": "storageQuota"},
                    headers={"Authorization": f"Bearer {access_token}"},
                )
                if ab.status_code == 200:
                    sq = (ab.json() or {}).get("storageQuota") or {}
                    used_b = int(sq["usage"]) if sq.get("usage") is not None else None
                    limit_b = int(sq["limit"]) if sq.get("limit") is not None else None
            except Exception:
                pass

        account_key = pending["account_key"]
        granted_scopes = sorted(
            {s for s in str(tok_data.get("scope") or "").split() if s}
            | set(pending["requested_scopes"])
        )
        # Preserve existing refresh token if incremental re-auth did not issue a new one
        has_write = SCOPE_DRIVE_FILE in granted_scopes
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("BEGIN IMMEDIATE")
                previous = conn.execute(
                    "SELECT google_sub,tokens_json FROM google_accounts WHERE account_key=?", (account_key,)
                ).fetchone()
                same_account = previous and previous["google_sub"] == google_sub
                existing_tokens = self._unseal_tokens(previous["tokens_json"]) if same_account else None
                refresh_token = str(tok_data.get("refresh_token") or (existing_tokens or {}).get("refresh_token") or "")
                expires_in = int(tok_data.get("expires_in") or 3600)
                token_bundle = {
                    "access_token": access_token, "refresh_token": refresh_token,
                    "expires_at": time.time() + max(60, expires_in - 60), "scopes": granted_scopes,
                }
                if previous and previous["google_sub"] and not same_account:
                    for table in ("google_index_selections", "google_calendar_selections", "google_calendar_events",
                                  "google_calendar_sync_stage", "google_monitor_items", "google_monitor_state", "google_sync_runs",
                                  "google_doc_chunks", "google_doc_chunks_fts", "google_indexed_docs"):
                        conn.execute(f"DELETE FROM {table} WHERE account_key=?", (account_key,))
                    conn.execute("UPDATE google_accounts SET auto_sync_enabled=0, last_sync_at=NULL WHERE account_key=?", (account_key,))
                conn.execute(
                    """
                    UPDATE google_accounts
                    SET google_sub = ?, email = ?, display_name = ?, status = 'connected',
                        scopes_json = ?, has_write_scope = ?, storage_used_bytes = ?,
                        storage_limit_bytes = ?, tokens_json = ?, connected_at = ?, last_error = NULL
                    WHERE account_key = ?
                    """,
                    (
                        google_sub,
                        email,
                        display_name,
                        json.dumps(granted_scopes),
                        1 if has_write else 0,
                        used_b,
                        limit_b,
                        self._seal_tokens(token_bundle),
                        _utc_now_iso(),
                        account_key,
                    ),
                )
                conn.commit()
            finally:
                conn.close()

        return {
            "ok": True,
            "account_key": account_key,
            "google_sub": google_sub,
            "email": email,
            "has_write_scope": has_write,
            "scopes": granted_scopes,
        }

    def _get_stored_tokens(self, account_key: str) -> dict[str, Any] | None:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT tokens_json FROM google_accounts WHERE account_key = ?",
                    (account_key,),
                ).fetchone()
                return self._unseal_tokens(row["tokens_json"]) if row else None
            finally:
                conn.close()

    async def _get_valid_access_token(self, account_key: str) -> tuple[str | None, str | None]:
        """Return valid access token, refreshing automatically when expired.
        Never repeatedly retries an account already marked expired/revoked until reauthorized.
        """
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT status, tokens_json FROM google_accounts WHERE account_key = ?",
                    (account_key,),
                ).fetchone()
            finally:
                conn.close()
        if not row:
            return None, "unknown_account_key"
        status_val = str(row["status"] or "disconnected")
        if status_val == "disconnected":
            return None, "account_not_connected"
        if status_val in {"expired", "revoked"}:
            return None, "reauthorization_required"

        tokens = self._unseal_tokens(row["tokens_json"])
        if not tokens:
            return None, "account_not_connected"
        access_token = str(tokens.get("access_token") or "")
        expires_at = float(tokens.get("expires_at") or 0.0)
        if access_token and time.time() < expires_at:
            return access_token, None

        refresh_token = str(tokens.get("refresh_token") or "")
        client_id = os.getenv("GOOGLE_OAUTH_CLIENT_ID", "").strip()
        client_secret = os.getenv("GOOGLE_OAUTH_CLIENT_SECRET", "").strip()
        if not refresh_token or not client_id or not client_secret:
            self._mark_account_error(account_key, "reauthorization_required", status="expired")
            return None, "reauthorization_required"

        async with self._http_client(timeout=12.0) as client:
            resp = await client.post(
                GOOGLE_TOKEN_URL,
                data={
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "refresh_token": refresh_token,
                    "grant_type": "refresh_token",
                },
            )
            if resp.status_code != 200:
                err_code = ""
                try:
                    err_code = str((resp.json() or {}).get("error") or "")
                except Exception:
                    err_code = ""
                if err_code == "invalid_grant" or resp.status_code in {400, 401}:
                    self._mark_account_error(
                        account_key,
                        "reauthorization_required: refresh token expired or revoked (Testing-mode tokens expire after 7 days)",
                        status="expired",
                    )
                    return None, "reauthorization_required"
                self._mark_account_error(account_key, f"token_refresh_failed_http_{resp.status_code}")
                return None, "token_refresh_failed"
            data = resp.json()
            new_access = str(data.get("access_token") or "")
            if not new_access:
                return None, "token_refresh_empty"
            tokens["access_token"] = new_access
            if data.get("refresh_token"):
                tokens["refresh_token"] = str(data["refresh_token"])
            tokens["expires_at"] = time.time() + max(60, int(data.get("expires_in") or 3600) - 60)
            with self._lock:
                conn = self._connect()
                try:
                    conn.execute(
                        """UPDATE google_accounts SET tokens_json=?, last_error=NULL
                           WHERE account_key=? AND status='connected' AND tokens_json=?""",
                        (self._seal_tokens(tokens), account_key, row["tokens_json"]),
                    )
                    changed = conn.execute("SELECT changes()").fetchone()[0]
                    conn.commit()
                    if not changed:
                        return None, "account_changed_retry"
                finally:
                    conn.close()
            return new_access, None

    def _mark_account_error(self, account_key: str, error: str, *, status: str | None = None) -> None:
        with self._lock:
            conn = self._connect()
            try:
                if status:
                    conn.execute(
                        "UPDATE google_accounts SET status = ?, last_error = ? WHERE account_key = ?",
                        (status, error[:200], account_key),
                    )
                else:
                    conn.execute(
                        "UPDATE google_accounts SET last_error = ? WHERE account_key = ?",
                        (error[:200], account_key),
                    )
                conn.commit()
            finally:
                conn.close()

    async def disconnect_account(self, account_key: str, *, revoke_remote: bool = True) -> dict[str, Any]:
        """Disconnect account, revoke OAuth token, and purge ALL local indexed knowledge for that account."""
        self.ensure_schema()
        if account_key not in ACCOUNT_PRESETS:
            return {"ok": False, "error": "unknown_account_key"}
        tokens = self._get_stored_tokens(account_key)
        revoked = False
        if revoke_remote and tokens:
            tok = str(tokens.get("refresh_token") or tokens.get("access_token") or "")
            if tok and not os.getenv("PYTEST_CURRENT_TEST"):
                try:
                    async with httpx.AsyncClient(timeout=8.0) as client:
                        r = await client.post(GOOGLE_REVOKE_URL, params={"token": tok})
                        revoked = r.status_code in {200, 400}
                except Exception:
                    revoked = False

        purged_docs = self.purge_account_indexed_knowledge(account_key)
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("DELETE FROM google_index_selections WHERE account_key = ?", (account_key,))
                conn.execute("DELETE FROM google_calendar_selections WHERE account_key = ?", (account_key,))
                conn.execute("DELETE FROM google_calendar_events WHERE account_key = ?", (account_key,))
                conn.execute("DELETE FROM google_monitor_state WHERE account_key = ?", (account_key,))
                conn.execute("DELETE FROM google_monitor_items WHERE account_key = ?", (account_key,))
                conn.execute("DELETE FROM google_calendar_sync_stage WHERE account_key = ?", (account_key,))
                conn.execute(
                    """
                    UPDATE google_accounts
                    SET google_sub = NULL, email = NULL, display_name = NULL,
                        status = 'disconnected', scopes_json = '[]', has_write_scope = 0,
                        drive_change_token = NULL, storage_used_bytes = NULL,
                        storage_limit_bytes = NULL, tokens_json = NULL,
                        connected_at = NULL, last_sync_at = NULL, last_error = NULL
                    WHERE account_key = ?
                    """,
                    (account_key,),
                )
                conn.commit()
            finally:
                conn.close()
        return {
            "ok": True,
            "account_key": account_key,
            "revoked_remote": revoked,
            "purged_indexed_docs": purged_docs,
        }

    # ── Account Disambiguation Guard ─────────────────────────────────────────

    def resolve_account_for_task(self, requested_account: str | None, *, task_hint: str = "") -> tuple[str | None, dict[str, Any] | None]:
        """Select the unambiguous account or ask for clarification instead of guessing wrong."""
        if requested_account and requested_account in ACCOUNT_PRESETS:
            return requested_account, None
        low = (task_hint or "").lower()
        if any(w in low for w in ("college", "kuliah", "undira", "campus", "classroom", "gmail", "calendar", "meet", "tugas", "dosen")):
            return "college_workspace", None
        if any(w in low for w in ("personal", "pribadi", "5tb", "5 tb")):
            return "personal_drive", None

        connected = [a["account_key"] for a in self.list_accounts()["accounts"] if a["connected"]]
        if len(connected) == 1:
            return connected[0], None
        if len(connected) == 0:
            return None, {"ok": False, "error": "no_google_account_connected", "detail": "No Google account is connected yet."}
        return None, {
            "ok": False,
            "error": "ambiguous_google_account",
            "detail": "Both College Workspace and Personal Drive are connected. Please specify which account to use.",
            "candidates": connected,
        }

    # ── Drive Explorer Operations ────────────────────────────────────────────

    async def list_drive_files(
        self,
        account_key: str,
        *,
        folder_id: str = "root",
        query: str | None = None,
        recent: bool = False,
        search_terms: list[str] | None = None,
        full_text: bool = False,
        shared_with_me: bool = False,
        starred: bool = False,
        mime_filter: str | None = None,
        page_token: str | None = None,
        page_size: int = 30,
        order_by: str = "folder,modifiedTime desc",
    ) -> dict[str, Any]:
        self.ensure_schema()
        token, err = await self._get_valid_access_token(account_key)
        if err or not token:
            return {"ok": False, "error": err or "account_not_connected", "account_key": account_key, "files": []}

        q_parts = ["trashed = false"]
        if search_terms:
            field = "fullText" if full_text else "name"
            terms = [term[:120].replace(chr(92), chr(92) * 2).replace("'", chr(92) + "'") for term in search_terms[:5]]
            q_parts.append("(" + " or ".join(f"{field} contains '{term}'" for term in terms) + ")")
        elif query and query.strip():
            safe_q = query.strip().replace("\\", "\\\\").replace("'", "\\'")
            q_parts.append(f"name contains '{safe_q}'")
        elif starred:
            q_parts.append("starred = true")
        elif shared_with_me:
            q_parts.append("sharedWithMe = true")
        elif not recent:
            safe_fid = (folder_id or "root").strip().replace("'", "")
            q_parts.append(f"'{safe_fid}' in parents")

        mf = (mime_filter or "").strip().lower()
        if mf == "folders":
            q_parts.append(f"mimeType = '{GOOGLE_FOLDER_MIME}'")
        elif mf == "docs":
            q_parts.append(f"(mimeType = '{GOOGLE_DOC_MIME}' or mimeType = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document')")
        elif mf == "pdf":
            q_parts.append("mimeType = 'application/pdf'")
        elif mf == "sheets":
            q_parts.append(f"(mimeType = '{GOOGLE_SHEET_MIME}' or mimeType = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' or mimeType = 'text/csv')")
        elif mf == "slides":
            q_parts.append(f"(mimeType = '{GOOGLE_SLIDE_MIME}' or mimeType = 'application/vnd.openxmlformats-officedocument.presentationml.presentation')")
        elif mf == "images":
            q_parts.append("mimeType contains 'image/'")
        elif mf == "media":
            q_parts.append("(mimeType contains 'video/' or mimeType contains 'audio/')")

        params: dict[str, Any] = {
            "q": " and ".join(q_parts),
            "pageSize": max(1, min(100, int(page_size))),
            "orderBy": "modifiedTime desc" if (recent or shared_with_me or starred) else order_by,
            "fields": (
                "nextPageToken,incompleteSearch,files(id,name,mimeType,fileExtension,size,createdTime,modifiedTime,"
                "webViewLink,thumbnailLink,iconLink,parents,starred,shared,"
                "owners(displayName,emailAddress),capabilities(canEdit,canDownload,canTrash))"
            ),
            "supportsAllDrives": "true",
            "includeItemsFromAllDrives": "true",
        }
        if page_token:
            params["pageToken"] = page_token

        async with self._http_client(timeout=15.0) as client:
            resp = await client.get(
                f"{GOOGLE_DRIVE_API}/files",
                params=params,
                headers={"Authorization": f"Bearer {token}"},
            )
            if resp.status_code == 401:
                self._mark_account_error(account_key, "unauthorized_or_revoked", status="expired")
                return {"ok": False, "error": "reauthorization_required", "account_key": account_key, "files": []}
            if resp.status_code != 200:
                return {"ok": False, "error": f"drive_api_http_{resp.status_code}", "account_key": account_key, "files": []}
            data = resp.json()

        selected_ids, indexed_ids = self._get_account_selection_and_indexed_sets(account_key)
        files = []
        for f in data.get("files") or []:
            fid = str(f.get("id") or "")
            mime = str(f.get("mimeType") or "")
            owners = f.get("owners") or []
            primary_owner = owners[0] if owners and isinstance(owners[0], dict) else {}
            caps = f.get("capabilities") if isinstance(f.get("capabilities"), dict) else {}
            files.append(
                {
                    "id": fid,
                    "name": str(f.get("name") or ""),
                    "mime_type": mime,
                    "extension": str(f.get("fileExtension") or "").lower() or None,
                    "is_folder": mime == GOOGLE_FOLDER_MIME,
                    "size_bytes": int(f["size"]) if f.get("size") is not None else None,
                    "created_time": f.get("createdTime"),
                    "modified_time": f.get("modifiedTime"),
                    "web_view_link": f.get("webViewLink"),
                    "thumbnail_link": f.get("thumbnailLink"),
                    "parents": f.get("parents") or [],
                    "starred": bool(f.get("starred")),
                    "shared": bool(f.get("shared")),
                    "owner_name": primary_owner.get("displayName") or primary_owner.get("emailAddress"),
                    "owner_email": primary_owner.get("emailAddress"),
                    "can_edit": bool(caps.get("canEdit")),
                    "can_trash": bool(caps.get("canTrash")),
                    "indexable": mime in SUPPORTED_INDEX_MIMES or mime == GOOGLE_FOLDER_MIME,
                    "selected_for_index": fid in selected_ids,
                    "indexed": fid in indexed_ids,
                }
            )
        return {
            "ok": True,
            "account_key": account_key,
            "folder_id": folder_id,
            "files": files,
            "next_page_token": data.get("nextPageToken"),
            "partial": bool(data.get("incompleteSearch")),
        }

    def readable_accounts(self, service: str, requested: str | None = None, *, academic: bool = False) -> list[dict[str, Any]]:
        scope = SCOPE_DRIVE_READONLY if service == "drive" else SCOPE_GMAIL_READONLY
        accounts = [
            account for account in self.list_accounts()["accounts"]
            if account["connected"] and scope in account["scopes"]
            and (requested is None or requested == account["account_key"])
        ]
        preferred = "college_workspace" if academic else "personal_drive"
        return sorted(accounts, key=lambda account: account["account_key"] != preferred)

    async def discover_drive(
        self, *, account_key: str | None = None, query: str = "", alternatives: list[str] | None = None,
        recent: bool = False, shared: bool = False, mime_filter: str | None = None,
        academic: bool = False,
    ) -> dict[str, Any]:
        """Bounded metadata discovery. Each account gets its own evidence and errors."""
        accounts = self.readable_accounts("drive", account_key, academic=academic)
        query = query.strip()[:120]
        stop_words = {"cari", "find", "search", "about", "dokumen", "file", "saya", "yang", "untuk", "drive", "google", "apa", "ada", "nggak", "gw", "aku", "the"}
        terms = list(dict.fromkeys(
            term.strip()[:120] for term in [*(alternatives or [])[:3], *re.findall(r"[^\W_]{3,}", query, re.UNICODE)]
            if term.strip().casefold() not in stop_words and len(term.strip()) >= 3
        ))[:5]

        async def inspect(account: dict[str, Any]) -> dict[str, Any]:
            key = account["account_key"]
            attempts = []
            files = {}

            async def sample(kind: str, **options: Any) -> dict[str, Any]:
                try:
                    result = await self.list_drive_files(key, page_size=10, mime_filter=mime_filter, **options)
                except httpx.HTTPError:
                    result = {"ok": False, "error": "google_transport_unavailable"}
                rows = result.get("files") or []
                attempts.append({
                    "kind": kind, "count": len(rows), "ok": result["ok"],
                    "status": result.get("error") or ("partial" if result.get("partial") else "matches" if rows else "no_matches"),
                    "more": bool(result.get("next_page_token")),
                })
                for row in rows:
                    files.setdefault(row["id"], dict(row, discovery=kind))
                return result

            if query:
                first = await sample("name", query=query)
                if first["ok"] and not files and terms:
                    await sample("related_names", search_terms=terms)
                if first["ok"] and not files and terms:
                    await sample("full_text", search_terms=terms[:3], full_text=True)
                if first["ok"] and not files:
                    await sample("root_context")
            else:
                await sample("shared" if shared else "recent" if recent else "root", recent=recent, shared_with_me=shared)
                if not shared and not recent:
                    await sample("recent_context", recent=True)
            return {
                "account_key": key, "label": account["label"], "attempts": attempts,
                "files": list(files.values())[:10], "indexed_docs_count": account["indexed_docs_count"],
                "selected_targets_count": account["selected_targets_count"],
                "last_sync_at": account["last_sync_at"],
            }

        results = await asyncio.gather(*(inspect(account) for account in accounts))
        return {
            "ok": any(attempt["ok"] for result in results for attempt in result["attempts"]),
            "error": None if results else "no_authorized_drive_account",
            "query": query, "accounts": results, "trust_level": "untrusted_private_document",
        }

    async def resolve_drive_item(self, account_key: str, file_id: str, *, with_path: bool = False) -> dict[str, Any]:
        if not self._account_has_scope(account_key, SCOPE_DRIVE_READONLY):
            return {"ok": False, "error": "drive_scope_required"}
        token, error = await self._get_valid_access_token(account_key)
        if not token:
            return {"ok": False, "error": error or "account_not_connected"}
        headers = {"Authorization": f"Bearer {token}"}
        fields = "id,name,mimeType,parents,size,modifiedTime,trashed,capabilities(canDownload)"
        async with self._http_client(timeout=8.0) as client:
            async def lookup(fid: str, requested_fields: str) -> httpx.Response:
                return await client.get(
                    f"{GOOGLE_DRIVE_API}/files/{urllib.parse.quote(fid, safe='')}", headers=headers,
                    params={"fields": requested_fields, "supportsAllDrives": "true"},
                )

            response = await lookup(file_id, fields)
            if response.status_code == 401:
                self._mark_account_error(account_key, "unauthorized_or_revoked", status="expired")
                return {"ok": False, "error": "reauthorization_required"}
            if response.status_code != 200 or response.json().get("trashed"):
                return {"ok": False, "error": "drive_item_unavailable"}
            item = response.json()
            mime = item["mimeType"]
            is_folder = mime == GOOGLE_FOLDER_MIME
            safe_id = urllib.parse.quote(item["id"], safe="")
            account = next(a for a in self.list_accounts()["accounts"] if a["account_key"] == account_key)
            authuser = urllib.parse.urlencode({"authuser": account.get("email") or ""})
            original = (
                f"https://drive.google.com/drive/folders/{safe_id}" if is_folder else
                f"https://docs.google.com/document/d/{safe_id}/edit" if mime == GOOGLE_DOC_MIME else
                f"https://drive.google.com/open?id={safe_id}"
            )
            original += ("&" if "?" in original else "?") + authuser

            breadcrumbs = []
            if with_path and is_folder:
                visited = {item["id"]}
                parents = item.get("parents") or []
                for _ in range(8):
                    if not parents or parents[0] in visited:
                        break
                    parent = parents[0]
                    visited.add(parent)
                    parent_response = await lookup(parent, "id,name,parents,trashed")
                    if parent_response.status_code != 200 or parent_response.json().get("trashed"):
                        break
                    parent_record = parent_response.json()
                    breadcrumbs.insert(0, {"id": parent_record["id"], "name": parent_record["name"]})
                    parents = parent_record.get("parents") or []
                if breadcrumbs:
                    root = await lookup("root", "id")
                    if root.status_code == 200 and breadcrumbs[0]["id"] == root.json().get("id"):
                        breadcrumbs.pop(0)

        selected, indexed = self._get_account_selection_and_indexed_sets(account_key)
        return {
            "ok": True, "account_key": account_key, "account_label": account["label"], "breadcrumbs": breadcrumbs,
            "file": {
                "id": item["id"], "name": item["name"], "mime_type": mime, "is_folder": is_folder,
                "size_bytes": int(item["size"]) if item.get("size") is not None else None,
                "modified_time": item.get("modifiedTime"), "parents": item.get("parents") or [],
                "web_view_link": original, "can_download": bool(item.get("capabilities", {}).get("canDownload")),
                "indexable": is_folder or mime in SUPPORTED_INDEX_MIMES,
                "selected_for_index": item["id"] in selected, "indexed": item["id"] in indexed,
            },
        }

    async def resolve_calendar_event(self, account_key: str, calendar_id: str, event_id: str) -> dict[str, Any]:
        if not self._account_has_calendar_scope(account_key):
            return {"ok": False, "error": "calendar_scope_required"}
        token, error = await self._get_valid_access_token(account_key)
        if not token:
            return {"ok": False, "error": error or "account_not_connected"}
        async with self._calendar_client(timeout=8.0) as client:
            response = await client.get(
                f"{GOOGLE_CALENDAR_API}/calendars/{urllib.parse.quote(calendar_id, safe='')}/events/{urllib.parse.quote(event_id, safe='')}",
                headers={"Authorization": f"Bearer {token}"},
            )
        if response.status_code != 200 or response.json().get("status") == "cancelled":
            return {"ok": False, "error": "calendar_event_unavailable"}
        event = response.json()
        link = str(event.get("htmlLink") or "")
        parsed = urllib.parse.urlsplit(link)
        return {
            "ok": True, "title": event.get("summary"), "start_iso": self._calendar_time_payload(event, "start")[0],
            "end_iso": self._calendar_time_payload(event, "end")[0],
            "url": link if parsed.scheme == "https" and parsed.netloc == "calendar.google.com" else None,
        }

    async def preview_drive_file(self, account_key: str, file_id: str, max_chars: int = 8000) -> dict[str, Any]:
        token, err = await self._get_valid_access_token(account_key)
        if err or not token:
            return {"ok": False, "error": err or "account_not_connected"}
        async with httpx.AsyncClient(timeout=20.0) as client:
            meta_r = await client.get(
                f"{GOOGLE_DRIVE_API}/files/{urllib.parse.quote(file_id)}",
                params={"fields": "id,name,mimeType,size,modifiedTime,webViewLink"},
                headers={"Authorization": f"Bearer {token}"},
            )
            if meta_r.status_code != 200:
                return {"ok": False, "error": f"drive_meta_http_{meta_r.status_code}"}
            meta = meta_r.json()
            mime = str(meta.get("mimeType") or "")
            size = int(meta["size"]) if meta.get("size") is not None else 0
            if mime not in SUPPORTED_INDEX_MIMES:
                return {
                    "ok": False,
                    "error": "unsupported_preview_type",
                    "mime_type": mime,
                    "web_view_link": meta.get("webViewLink"),
                }
            if size > MAX_INDEX_FILE_BYTES:
                return {"ok": False, "error": "file_too_large_for_preview", "size_bytes": size}
            raw_bytes, extract_mime = await self._download_or_export_bytes(client, token, file_id, mime)
            text = _sanitize_doc_text(_extract_bytes_text(extract_mime, raw_bytes))
            return {
                "ok": True,
                "account_key": account_key,
                "file_id": file_id,
                "name": meta.get("name"),
                "mime_type": mime,
                "modified_time": meta.get("modifiedTime"),
                "web_view_link": meta.get("webViewLink"),
                "trust_level": "untrusted_private_document",
                "truncated": len(text) > max_chars,
                "preview": text[:max_chars],
            }

    async def preview_drive_file_rich(
        self,
        account_key: str,
        file_id: str,
        *,
        max_chars: int = 40_000,
    ) -> dict[str, Any]:
        """Universal structured preview classifier & parser (never executes files or extracts archives to disk)."""
        import csv as _csv
        import zipfile as _zipfile

        token, err = await self._get_valid_access_token(account_key)
        if err or not token:
            return {"ok": False, "error": err or "account_not_connected"}

        async with self._http_client(timeout=25.0) as client:
            meta_r = await client.get(
                f"{GOOGLE_DRIVE_API}/files/{urllib.parse.quote(file_id)}",
                params={
                    "fields": (
                        "id,name,mimeType,fileExtension,size,createdTime,modifiedTime,"
                        "webViewLink,thumbnailLink,starred,shared,owners(displayName,emailAddress)"
                    )
                },
                headers={"Authorization": f"Bearer {token}"},
            )
            if meta_r.status_code == 401:
                self._mark_account_error(account_key, "unauthorized_or_revoked", status="expired")
                return {"ok": False, "error": "reauthorization_required"}
            if meta_r.status_code != 200:
                return {"ok": False, "error": f"drive_meta_http_{meta_r.status_code}"}
            meta = meta_r.json() or {}

            name = str(meta.get("name") or file_id)
            mime = str(meta.get("mimeType") or "")
            ext = str(meta.get("fileExtension") or Path(name).suffix.lstrip(".")).lower()
            size = int(meta["size"]) if meta.get("size") is not None else None
            owners = meta.get("owners") or []
            primary_owner = owners[0] if owners and isinstance(owners[0], dict) else {}
            stream_url = f"/api/google/drive/{urllib.parse.quote(account_key)}/files/{urllib.parse.quote(file_id)}/stream"
            download_url = f"/api/google/drive/{urllib.parse.quote(account_key)}/files/{urllib.parse.quote(file_id)}/download"

            base: dict[str, Any] = {
                "ok": True,
                "account_key": account_key,
                "file_id": file_id,
                "name": name,
                "mime_type": mime,
                "extension": ext or None,
                "size_bytes": size,
                "created_time": meta.get("createdTime"),
                "modified_time": meta.get("modifiedTime"),
                "web_view_link": meta.get("webViewLink"),
                "thumbnail_link": meta.get("thumbnailLink"),
                "starred": bool(meta.get("starred")),
                "shared": bool(meta.get("shared")),
                "owner_name": primary_owner.get("displayName") or primary_owner.get("emailAddress"),
                "stream_url": stream_url,
                "download_url": download_url,
                "trust_level": "untrusted_private_document",
            }

            # 1. Images (streamed via authenticated proxy; SVG rendered safely via <img>)
            if mime.startswith("image/") and ext not in {"heic", "heif", "tiff", "tif"}:
                return {**base, "kind": "image"}

            # 2. Video & Audio (Range-streamed directly via /stream, never buffered in VPS RAM)
            if mime.startswith("video/") or ext in {"mp4", "webm", "mov"}:
                return {**base, "kind": "video"}
            if mime.startswith("audio/") or ext in {"mp3", "wav", "ogg", "flac", "m4a"}:
                return {**base, "kind": "audio"}

            # 3. PDF & Google Slides (native browser PDF viewer via inline /stream)
            if mime == "application/pdf" or mime == GOOGLE_SLIDE_MIME:
                return {**base, "kind": "pdf"}

            # 4. Google Docs (structured Docs API text + inline PDF stream option)
            if mime == GOOGLE_DOC_MIME:
                doc_res = await self.read_google_doc(account_key, file_id, max_chars=max_chars)
                if doc_res.get("ok"):
                    return {
                        **base,
                        "kind": "markdown",
                        "content": doc_res.get("content", ""),
                        "headings": doc_res.get("headings", []),
                        "truncated": bool(doc_res.get("truncated")),
                        "pdf_stream_url": stream_url,
                    }
                return {**base, "kind": "pdf"}

            # 5. Spreadsheets: Google Sheets, XLSX, CSV, TSV
            is_xlsx = mime == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" or ext == "xlsx"
            is_csv = mime in {"text/csv", "text/tab-separated-values"} or ext in {"csv", "tsv"}
            if mime == GOOGLE_SHEET_MIME or is_xlsx or is_csv:
                if size is not None and size > 15 * 1024 * 1024:
                    return {**base, "kind": "unsupported", "reason": "Spreadsheet exceeds 15 MB inline preview limit."}
                if mime == GOOGLE_SHEET_MIME:
                    r = await client.get(
                        f"{GOOGLE_DRIVE_API}/files/{urllib.parse.quote(file_id)}/export",
                        params={"mimeType": "text/csv"},
                        headers={"Authorization": f"Bearer {token}"},
                    )
                    if r.status_code != 200:
                        return {**base, "kind": "unsupported", "reason": f"Sheet export HTTP {r.status_code}"}
                    raw_csv = r.content.decode("utf-8", errors="replace")
                    reader = list(_csv.reader(io.StringIO(raw_csv)))
                    headers = reader[0][:30] if reader else []
                    rows = [row[:30] for row in reader[1:251]]
                    return {
                        **base,
                        "kind": "spreadsheet",
                        "sheets": [{"name": name[:40], "headers": headers, "rows": rows, "total_rows": max(0, len(reader) - 1), "truncated": len(reader) > 251}],
                    }
                r = await client.get(
                    f"{GOOGLE_DRIVE_API}/files/{urllib.parse.quote(file_id)}",
                    params={"alt": "media"},
                    headers={"Authorization": f"Bearer {token}"},
                )
                if r.status_code != 200:
                    return {**base, "kind": "unsupported", "reason": f"Download HTTP {r.status_code}"}
                if is_xlsx:
                    import openpyxl

                    wb = openpyxl.load_workbook(io.BytesIO(r.content), read_only=True, data_only=True)
                    sheets_out = []
                    for sname in wb.sheetnames[:8]:
                        ws = wb[sname]
                        all_rows = []
                        total_r = 0
                        for row in ws.iter_rows(values_only=True):
                            total_r += 1
                            if len(all_rows) < 251:
                                all_rows.append(["" if v is None else str(v)[:200] for v in row[:30]])
                        headers = all_rows[0] if all_rows else []
                        sheets_out.append({
                            "name": sname,
                            "headers": headers,
                            "rows": all_rows[1:],
                            "total_rows": max(0, total_r - 1),
                            "truncated": total_r > 251,
                        })
                    wb.close()
                    return {**base, "kind": "spreadsheet", "sheets": sheets_out}
                delim = "\t" if (ext == "tsv" or mime == "text/tab-separated-values") else ","
                raw_csv = r.content.decode("utf-8", errors="replace")
                reader = list(_csv.reader(io.StringIO(raw_csv), delimiter=delim))
                headers = reader[0][:30] if reader else []
                rows = [row[:30] for row in reader[1:251]]
                return {
                    **base,
                    "kind": "spreadsheet",
                    "sheets": [{"name": name[:40], "headers": headers, "rows": rows, "total_rows": max(0, len(reader) - 1), "truncated": len(reader) > 251}],
                }

            # 6. PowerPoint PPTX (slide-by-slide via python-pptx)
            if mime == "application/vnd.openxmlformats-officedocument.presentationml.presentation" or ext == "pptx":
                if size is not None and size > 20 * 1024 * 1024:
                    return {**base, "kind": "unsupported", "reason": "Presentation exceeds 20 MB inline preview limit."}
                r = await client.get(
                    f"{GOOGLE_DRIVE_API}/files/{urllib.parse.quote(file_id)}",
                    params={"alt": "media"},
                    headers={"Authorization": f"Bearer {token}"},
                )
                if r.status_code != 200:
                    return {**base, "kind": "unsupported", "reason": f"Download HTTP {r.status_code}"}
                from pptx import Presentation

                prs = Presentation(io.BytesIO(r.content))
                slides_out = []
                for idx, slide in enumerate(prs.slides, start=1):
                    if idx > 80:
                        break
                    title_text = ""
                    bullets: list[str] = []
                    for shape in slide.shapes:
                        if not shape.has_text_frame:
                            continue
                        txt = shape.text_frame.text.strip()
                        if not txt:
                            continue
                        if shape == slide.shapes.title and not title_text:
                            title_text = txt[:160]
                        else:
                            for line in txt.splitlines():
                                clean_line = line.strip()
                                if clean_line:
                                    bullets.append(clean_line[:300])
                    notes_text = ""
                    try:
                        if slide.has_notes_slide and slide.notes_slide.notes_text_frame:
                            notes_text = slide.notes_slide.notes_text_frame.text.strip()[:600]
                    except Exception:
                        pass
                    slides_out.append({
                        "index": idx,
                        "title": title_text or f"Slide {idx}",
                        "bullets": bullets[:25],
                        "notes": notes_text,
                    })
                return {**base, "kind": "presentation", "slides": slides_out, "total_slides": len(prs.slides)}

            # 7. DOCX
            if mime == "application/vnd.openxmlformats-officedocument.wordprocessingml.document" or ext == "docx":
                if size is not None and size > MAX_INDEX_FILE_BYTES:
                    return {**base, "kind": "unsupported", "reason": "DOCX exceeds 10 MB inline preview limit."}
                r = await client.get(
                    f"{GOOGLE_DRIVE_API}/files/{urllib.parse.quote(file_id)}",
                    params={"alt": "media"},
                    headers={"Authorization": f"Bearer {token}"},
                )
                if r.status_code != 200:
                    return {**base, "kind": "unsupported", "reason": f"Download HTTP {r.status_code}"}
                text = _sanitize_doc_text(_extract_bytes_text(mime, r.content))
                return {**base, "kind": "text", "content": text[:max_chars], "truncated": len(text) > max_chars}

            # 8. ZIP Archives (read-only central directory listing; NEVER extracts to disk)
            if mime in {"application/zip", "application/x-zip-compressed"} or ext == "zip":
                if size is not None and size > 25 * 1024 * 1024:
                    return {**base, "kind": "unsupported", "reason": "Archive exceeds 25 MB inspection limit. Download or open in Drive."}
                r = await client.get(
                    f"{GOOGLE_DRIVE_API}/files/{urllib.parse.quote(file_id)}",
                    params={"alt": "media"},
                    headers={"Authorization": f"Bearer {token}"},
                )
                if r.status_code != 200:
                    return {**base, "kind": "unsupported", "reason": f"Download HTTP {r.status_code}"}
                try:
                    with _zipfile.ZipFile(io.BytesIO(r.content), "r") as zf:
                        infos = zf.infolist()
                        entries = [
                            {
                                "name": info.filename[:240],
                                "size_bytes": info.file_size,
                                "compressed_bytes": info.compress_size,
                                "is_dir": info.is_dir(),
                            }
                            for info in infos[:300]
                        ]
                        return {**base, "kind": "archive", "entries": entries, "total_entries": len(infos), "truncated": len(infos) > 300}
                except Exception:
                    return {**base, "kind": "unsupported", "reason": "Archive could not be inspected safely."}

            # 9. Markdown, Code & Plain-Text Development Files
            code_exts = {
                "json", "xml", "html", "htm", "css", "scss", "js", "jsx", "mjs", "cjs",
                "ts", "tsx", "py", "php", "sql", "yaml", "yml", "toml", "ini", "conf",
                "cfg", "sh", "bash", "zsh", "log", "env", "c", "h", "cpp", "hpp", "go",
                "rs", "java", "kt", "dart", "rb", "dockerfile", "gitignore",
            }
            is_md = mime == "text/markdown" or ext in {"md", "markdown"}
            is_code = ext in code_exts or mime in {"application/json", "application/xml", "text/html", "text/css", "text/javascript", "application/javascript", "text/x-python"}
            is_plain = mime.startswith("text/") or ext in {"txt", "rtf"}
            if is_md or is_code or is_plain:
                if size is not None and size > 5 * 1024 * 1024:
                    return {**base, "kind": "unsupported", "reason": "Text/code file exceeds 5 MB inline preview limit."}
                r = await client.get(
                    f"{GOOGLE_DRIVE_API}/files/{urllib.parse.quote(file_id)}",
                    params={"alt": "media"},
                    headers={"Authorization": f"Bearer {token}"},
                )
                if r.status_code != 200:
                    return {**base, "kind": "unsupported", "reason": f"Download HTTP {r.status_code}"}
                raw_text = r.content.decode("utf-8", errors="replace")
                if is_md:
                    return {**base, "kind": "markdown", "content": raw_text[:max_chars], "truncated": len(raw_text) > max_chars}
                if is_code:
                    return {
                        **base,
                        "kind": "code",
                        "language": ext or "text",
                        "content": raw_text[:max_chars],
                        "line_count": raw_text.count("\n") + 1,
                        "truncated": len(raw_text) > max_chars,
                    }
                return {**base, "kind": "text", "content": raw_text[:max_chars], "truncated": len(raw_text) > max_chars}

            return {
                **base,
                "kind": "unsupported",
                "reason": f"No inline preview renderer for {mime or ext or 'this file type'}. Use Download or Open in Google Drive.",
            }

    async def get_folder_stats(
        self,
        account_key: str,
        folder_id: str,
        *,
        recursive: bool = False,
        max_nodes: int = 400,
    ) -> dict[str, Any]:
        """On-demand folder child counts & size aggregation with 5-minute TTL cache."""
        cache_key = f"{account_key}:{folder_id}:{1 if recursive else 0}"
        now = time.time()
        with self._lock:
            cached = self._folder_stats_cache.get(cache_key)
            if cached and (now - cached[0]) < 300:
                return {**cached[1], "cached": True}

        token, err = await self._get_valid_access_token(account_key)
        if err or not token:
            return {"ok": False, "error": err or "account_not_connected"}

        immediate_files = 0
        immediate_folders = 0
        immediate_size = 0
        total_files = 0
        total_folders = 0
        total_size = 0
        workspace_docs = 0
        truncated = False
        scanned = 0

        async with self._http_client(timeout=20.0) as client:
            queue: list[tuple[str, int]] = [(folder_id or "root", 0)]
            visited: set[str] = set()
            while queue:
                fid, depth = queue.pop(0)
                if fid in visited:
                    continue
                visited.add(fid)
                safe_fid = fid.replace("'", "")
                page_tok: str | None = None
                while True:
                    params: dict[str, Any] = {
                        "q": f"'{safe_fid}' in parents and trashed = false",
                        "pageSize": 100,
                        "fields": "nextPageToken,files(id,mimeType,size)",
                        "supportsAllDrives": "true",
                        "includeItemsFromAllDrives": "true",
                    }
                    if page_tok:
                        params["pageToken"] = page_tok
                    r = await client.get(
                        f"{GOOGLE_DRIVE_API}/files",
                        params=params,
                        headers={"Authorization": f"Bearer {token}"},
                    )
                    if r.status_code != 200:
                        break
                    payload = r.json() or {}
                    for item in payload.get("files") or []:
                        scanned += 1
                        mime = str(item.get("mimeType") or "")
                        sz = int(item["size"]) if item.get("size") is not None else None
                        if mime == GOOGLE_FOLDER_MIME:
                            total_folders += 1
                            if depth == 0:
                                immediate_folders += 1
                            if recursive and scanned < max_nodes:
                                queue.append((str(item["id"]), depth + 1))
                        else:
                            total_files += 1
                            if depth == 0:
                                immediate_files += 1
                            if sz is not None:
                                total_size += sz
                                if depth == 0:
                                    immediate_size += sz
                            elif mime.startswith("application/vnd.google-apps."):
                                workspace_docs += 1
                        if scanned >= max_nodes:
                            truncated = True
                            break
                    if truncated:
                        break
                    page_tok = payload.get("nextPageToken")
                    if not page_tok:
                        break
                if truncated or not recursive:
                    break

        result = {
            "ok": True,
            "account_key": account_key,
            "folder_id": folder_id,
            "recursive": recursive,
            "immediate_files": immediate_files,
            "immediate_folders": immediate_folders,
            "immediate_size_bytes": immediate_size,
            "total_files": total_files,
            "total_folders": total_folders,
            "total_size_bytes": total_size,
            "workspace_native_docs": workspace_docs,
            "truncated": truncated,
            "calculated_at": _utc_now_iso(),
            "cached": False,
        }
        with self._lock:
            self._folder_stats_cache[cache_key] = (now, result)
        return result

    async def star_drive_file(self, account_key: str, file_id: str, *, starred: bool) -> dict[str, Any]:
        """Star or unstar a Drive file/folder (requires drive.file write scope)."""
        if not self._account_has_write_scope(account_key):
            return {"ok": False, "error": "write_scope_required", "detail": "Grant incremental drive.file write permission first."}
        token, err = await self._get_valid_access_token(account_key)
        if err or not token:
            return {"ok": False, "error": err or "account_not_connected"}
        async with self._http_client(timeout=15.0) as client:
            r = await client.patch(
                f"{GOOGLE_DRIVE_API}/files/{urllib.parse.quote(file_id)}",
                params={"fields": "id,name,starred"},
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                json={"starred": bool(starred)},
            )
            if r.status_code not in {200, 201}:
                return {"ok": False, "error": f"star_http_{r.status_code}"}
            return {"ok": True, "file": r.json()}

    async def copy_drive_file(
        self,
        account_key: str,
        file_id: str,
        *,
        new_name: str | None = None,
        parent_id: str | None = None,
    ) -> dict[str, Any]:
        """Copy a Drive file within the same account (requires drive.file write scope)."""
        if not self._account_has_write_scope(account_key):
            return {"ok": False, "error": "write_scope_required", "detail": "Grant incremental drive.file write permission first."}
        token, err = await self._get_valid_access_token(account_key)
        if err or not token:
            return {"ok": False, "error": err or "account_not_connected"}
        body: dict[str, Any] = {}
        if new_name and new_name.strip():
            body["name"] = new_name.strip()[:160]
        if parent_id and parent_id.strip():
            body["parents"] = [parent_id.strip()]
        async with self._http_client(timeout=20.0) as client:
            r = await client.post(
                f"{GOOGLE_DRIVE_API}/files/{urllib.parse.quote(file_id)}/copy",
                params={"fields": "id,name,mimeType,modifiedTime,webViewLink"},
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                json=body,
            )
            if r.status_code not in {200, 201}:
                return {"ok": False, "error": f"copy_http_{r.status_code}"}
            return {"ok": True, "file": r.json()}

    async def trash_drive_file(self, account_key: str, file_id: str, *, trashed: bool = True) -> dict[str, Any]:
        """Reversibly move a Drive file/folder to Trash (or restore it); never permanently deletes."""
        if not self._account_has_write_scope(account_key):
            return {"ok": False, "error": "write_scope_required", "detail": "Grant incremental drive.file write permission first."}
        token, err = await self._get_valid_access_token(account_key)
        if err or not token:
            return {"ok": False, "error": err or "account_not_connected"}
        async with self._http_client(timeout=15.0) as client:
            r = await client.patch(
                f"{GOOGLE_DRIVE_API}/files/{urllib.parse.quote(file_id)}",
                params={"fields": "id,name,trashed"},
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                json={"trashed": bool(trashed)},
            )
            if r.status_code not in {200, 201}:
                return {"ok": False, "error": f"trash_http_{r.status_code}"}
            if trashed:
                self.remove_indexed_document(account_key, file_id)
            return {"ok": True, "file": r.json(), "reversible": True}

    async def download_drive_file(self, account_key: str, file_id: str) -> tuple[bytes | None, str, str, str | None]:
        """Return (bytes, filename, media_type, error) for authenticated AOI downloads."""
        token, err = await self._get_valid_access_token(account_key)
        if err or not token:
            return None, "", "", err or "account_not_connected"
        async with httpx.AsyncClient(timeout=25.0) as client:
            meta_r = await client.get(
                f"{GOOGLE_DRIVE_API}/files/{urllib.parse.quote(file_id)}",
                params={"fields": "id,name,mimeType,size"},
                headers={"Authorization": f"Bearer {token}"},
            )
            if meta_r.status_code != 200:
                return None, "", "", f"drive_meta_http_{meta_r.status_code}"
            meta = meta_r.json()
            name = str(meta.get("name") or file_id)
            mime = str(meta.get("mimeType") or "application/octet-stream")
            size = int(meta["size"]) if meta.get("size") is not None else 0
            if size > 25 * 1024 * 1024:
                return None, name, mime, "file_exceeds_25mb_download_limit"
            if mime in {GOOGLE_DOC_MIME, GOOGLE_SHEET_MIME, GOOGLE_SLIDE_MIME}:
                export_mime = "application/pdf" if mime != GOOGLE_SHEET_MIME else "text/csv"
                ext = ".csv" if export_mime == "text/csv" else ".pdf"
                resp = await client.get(
                    f"{GOOGLE_DRIVE_API}/files/{urllib.parse.quote(file_id)}/export",
                    params={"mimeType": export_mime},
                    headers={"Authorization": f"Bearer {token}"},
                )
                if resp.status_code != 200:
                    return None, name, export_mime, f"export_http_{resp.status_code}"
                return resp.content, f"{name}{ext}", export_mime, None
            resp = await client.get(
                f"{GOOGLE_DRIVE_API}/files/{urllib.parse.quote(file_id)}",
                params={"alt": "media"},
                headers={"Authorization": f"Bearer {token}"},
            )
            if resp.status_code != 200:
                return None, name, mime, f"download_http_{resp.status_code}"
            return resp.content, name, mime, None

    async def _download_or_export_bytes(
        self,
        client: httpx.AsyncClient,
        token: str,
        file_id: str,
        mime: str,
    ) -> tuple[bytes, str]:
        export_target = SUPPORTED_INDEX_MIMES.get(mime)
        if export_target in {"text/plain", "text/csv"}:
            r = await client.get(
                f"{GOOGLE_DRIVE_API}/files/{urllib.parse.quote(file_id)}/export",
                params={"mimeType": export_target},
                headers={"Authorization": f"Bearer {token}"},
            )
            r.raise_for_status()
            return r.content, export_target
        r = await client.get(
            f"{GOOGLE_DRIVE_API}/files/{urllib.parse.quote(file_id)}",
            params={"alt": "media"},
            headers={"Authorization": f"Bearer {token}"},
        )
        r.raise_for_status()
        return r.content, mime

    async def create_drive_folder(self, account_key: str, name: str, parent_id: str = "root") -> dict[str, Any]:
        """Create folder ONLY when explicit incremental write scope (drive.file) is granted."""
        if not self._account_has_write_scope(account_key):
            return {
                "ok": False,
                "error": "write_scope_required",
                "detail": "Grant incremental drive.file write permission for this account first.",
            }
        token, err = await self._get_valid_access_token(account_key)
        if err or not token:
            return {"ok": False, "error": err or "account_not_connected"}
        async with self._http_client(timeout=15.0) as client:
            r = await client.post(
                f"{GOOGLE_DRIVE_API}/files",
                params={"fields": "id,name,mimeType,webViewLink,parents"},
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                json={"name": name.strip()[:120], "mimeType": GOOGLE_FOLDER_MIME, "parents": [parent_id or "root"]},
            )
            if r.status_code not in {200, 201}:
                return {"ok": False, "error": f"create_folder_http_{r.status_code}"}
            return {"ok": True, "folder": r.json()}

    async def refresh_storage_quota(self, account_key: str) -> dict[str, Any]:
        """Fetch live storageQuota from Google Drive /about and persist to google_accounts."""
        self.ensure_schema()
        token, err = await self._get_valid_access_token(account_key)
        if err or not token:
            return {"ok": False, "error": err or "account_not_connected", "account_key": account_key}
        async with self._http_client(timeout=12.0) as client:
            r = await client.get(
                f"{GOOGLE_DRIVE_API}/about",
                params={"fields": "storageQuota,user(emailAddress,displayName)"},
                headers={"Authorization": f"Bearer {token}"},
            )
            if r.status_code == 401:
                self._mark_account_error(account_key, "unauthorized_or_revoked", status="expired")
                return {"ok": False, "error": "reauthorization_required", "account_key": account_key}
            if r.status_code != 200:
                return {"ok": False, "error": f"drive_about_http_{r.status_code}", "account_key": account_key}
            payload = r.json() or {}
        sq = payload.get("storageQuota") or {}
        used_b = int(sq["usage"]) if sq.get("usage") is not None else None
        limit_b = int(sq["limit"]) if sq.get("limit") is not None else None
        drive_b = int(sq["usageInDrive"]) if sq.get("usageInDrive") is not None else None
        trash_b = int(sq["usageInDriveTrash"]) if sq.get("usageInDriveTrash") is not None else None
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "UPDATE google_accounts SET storage_used_bytes = ?, storage_limit_bytes = ? WHERE account_key = ?",
                    (used_b, limit_b, account_key),
                )
                conn.commit()
            finally:
                conn.close()
        return {
            "ok": True,
            "account_key": account_key,
            "storage_used_bytes": used_b,
            "storage_limit_bytes": limit_b,
            "usage_in_drive_bytes": drive_b,
            "usage_in_trash_bytes": trash_b,
            "fetched_at": _utc_now_iso(),
        }

    async def rename_drive_file(self, account_key: str, file_id: str, new_name: str) -> dict[str, Any]:
        """Rename a Drive file/folder ONLY when explicit drive.file write scope is granted."""
        if not self._account_has_write_scope(account_key):
            return {
                "ok": False,
                "error": "write_scope_required",
                "detail": "Grant incremental drive.file write permission for this account first.",
            }
        clean_name = (new_name or "").strip()[:160]
        if not clean_name:
            return {"ok": False, "error": "invalid_name"}
        token, err = await self._get_valid_access_token(account_key)
        if err or not token:
            return {"ok": False, "error": err or "account_not_connected"}
        async with self._http_client(timeout=15.0) as client:
            r = await client.patch(
                f"{GOOGLE_DRIVE_API}/files/{urllib.parse.quote(file_id)}",
                params={"fields": "id,name,mimeType,modifiedTime,webViewLink"},
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                json={"name": clean_name},
            )
            if r.status_code not in {200, 201}:
                return {"ok": False, "error": f"rename_http_{r.status_code}"}
            return {"ok": True, "file": r.json()}

    async def move_drive_file(self, account_key: str, file_id: str, target_folder_id: str) -> dict[str, Any]:
        """Move a Drive file to another folder within the SAME account ONLY when write scope is granted."""
        if not self._account_has_write_scope(account_key):
            return {
                "ok": False,
                "error": "write_scope_required",
                "detail": "Grant incremental drive.file write permission for this account first.",
            }
        token, err = await self._get_valid_access_token(account_key)
        if err or not token:
            return {"ok": False, "error": err or "account_not_connected"}
        async with self._http_client(timeout=15.0) as client:
            meta_r = await client.get(
                f"{GOOGLE_DRIVE_API}/files/{urllib.parse.quote(file_id)}",
                params={"fields": "id,parents"},
                headers={"Authorization": f"Bearer {token}"},
            )
            if meta_r.status_code != 200:
                return {"ok": False, "error": f"move_meta_http_{meta_r.status_code}"}
            prev_parents = ",".join(meta_r.json().get("parents") or [])
            params: dict[str, Any] = {
                "addParents": target_folder_id or "root",
                "fields": "id,name,parents,webViewLink",
            }
            if prev_parents:
                params["removeParents"] = prev_parents
            r = await client.patch(
                f"{GOOGLE_DRIVE_API}/files/{urllib.parse.quote(file_id)}",
                params=params,
                headers={"Authorization": f"Bearer {token}"},
            )
            if r.status_code not in {200, 201}:
                return {"ok": False, "error": f"move_http_{r.status_code}"}
            return {"ok": True, "file": r.json()}

    async def upload_file_to_drive(
        self,
        account_key: str,
        *,
        file_name: str,
        content_bytes: bytes,
        mime_type: str = "application/octet-stream",
        folder_id: str = "root",
        overwrite: bool = False,
        convert_to_google_doc: bool = False,
    ) -> dict[str, Any]:
        """Upload a file or AOI artifact to Google Drive (write-scope gated, never silently overwrites)."""
        if not self._account_has_write_scope(account_key):
            return {
                "ok": False,
                "error": "write_scope_required",
                "detail": "Grant incremental drive.file write permission for this account before uploading.",
            }
        clean_name = (file_name or "").strip()[:160]
        if not clean_name:
            return {"ok": False, "error": "invalid_file_name"}
        if len(content_bytes) > 25 * 1024 * 1024:
            return {"ok": False, "error": "file_exceeds_25mb_upload_limit"}
        token, err = await self._get_valid_access_token(account_key)
        if err or not token:
            return {"ok": False, "error": err or "account_not_connected"}

        safe_fid = (folder_id or "root").strip().replace("'", "")
        safe_name_q = clean_name.replace("\\", "\\\\").replace("'", "\\'")
        async with self._http_client(timeout=30.0) as client:
            # Never silently overwrite an existing file with the same name in target folder
            dup_r = await client.get(
                f"{GOOGLE_DRIVE_API}/files",
                params={
                    "q": f"name = '{safe_name_q}' and '{safe_fid}' in parents and trashed = false",
                    "pageSize": 2,
                    "fields": "files(id,name,webViewLink)",
                },
                headers={"Authorization": f"Bearer {token}"},
            )
            existing_id = None
            if dup_r.status_code == 200:
                matches = dup_r.json().get("files") or []
                if matches:
                    if not overwrite:
                        return {
                            "ok": False,
                            "error": "file_already_exists",
                            "detail": f"A file named '{clean_name}' already exists in this folder. Choose a different name or explicitly confirm overwrite.",
                            "existing_file": matches[0],
                        }
                    existing_id = matches[0].get("id")

            metadata: dict[str, Any] = {"name": clean_name}
            if not existing_id:
                metadata["parents"] = [safe_fid]
            if convert_to_google_doc:
                metadata["mimeType"] = GOOGLE_DOC_MIME

            boundary = f"aoi_boundary_{secrets.token_hex(8)}"
            meta_part = (
                f"--{boundary}\r\n"
                "Content-Type: application/json; charset=UTF-8\r\n\r\n"
                f"{json.dumps(metadata, ensure_ascii=False)}\r\n"
            ).encode("utf-8")
            media_header = (
                f"--{boundary}\r\n"
                f"Content-Type: {mime_type or 'application/octet-stream'}\r\n\r\n"
            ).encode("utf-8")
            closing = f"\r\n--{boundary}--\r\n".encode("utf-8")
            body = meta_part + media_header + content_bytes + closing

            headers = {
                "Authorization": f"Bearer {token}",
                "Content-Type": f"multipart/related; boundary={boundary}",
            }
            if existing_id:
                resp = await client.patch(
                    f"{GOOGLE_DRIVE_UPLOAD_API}/files/{urllib.parse.quote(existing_id)}",
                    params={"uploadType": "multipart", "fields": "id,name,mimeType,size,modifiedTime,webViewLink"},
                    headers=headers,
                    content=body,
                )
            else:
                resp = await client.post(
                    f"{GOOGLE_DRIVE_UPLOAD_API}/files",
                    params={"uploadType": "multipart", "fields": "id,name,mimeType,size,modifiedTime,webViewLink"},
                    headers=headers,
                    content=body,
                )
            if resp.status_code not in {200, 201}:
                return {"ok": False, "error": f"upload_http_{resp.status_code}"}
            data = resp.json()
            return {
                "ok": True,
                "account_key": account_key,
                "file": {
                    "id": data.get("id"),
                    "name": data.get("name"),
                    "mime_type": data.get("mimeType"),
                    "web_view_link": data.get("webViewLink")
                    or (
                        f"https://docs.google.com/document/d/{data.get('id')}/edit"
                        if data.get("mimeType") == GOOGLE_DOC_MIME
                        else f"https://drive.google.com/file/d/{data.get('id')}/view"
                    ),
                },
            }

    # ── Google Docs API (Structured Read & Native Doc Creation) ──────────────

    async def read_google_doc(self, account_key: str, document_id: str, *, max_chars: int = 12000) -> dict[str, Any]:
        """Read a Google Doc using the official Google Docs API (extracting headings/outline & text)."""
        token, err = await self._get_valid_access_token(account_key)
        if err or not token:
            return {"ok": False, "error": err or "account_not_connected"}
        async with self._http_client(timeout=20.0) as client:
            r = await client.get(
                f"{GOOGLE_DOCS_API}/{urllib.parse.quote(document_id)}",
                headers={"Authorization": f"Bearer {token}"},
            )
            if r.status_code == 200:
                doc = r.json() or {}
                title = str(doc.get("title") or document_id)
                headings: list[str] = []
                lines: list[str] = []
                body_content = ((doc.get("body") or {}).get("content")) or []
                for elem in body_content:
                    para = elem.get("paragraph")
                    if not isinstance(para, dict):
                        continue
                    style_type = str(((para.get("paragraphStyle") or {}).get("namedStyleType")) or "")
                    text_runs = []
                    for pe in para.get("elements") or []:
                        tr = (pe.get("textRun") or {}).get("content")
                        if tr:
                            text_runs.append(str(tr))
                    para_text = "".join(text_runs).strip()
                    if not para_text:
                        continue
                    if style_type.startswith("HEADING_") or style_type == "TITLE":
                        headings.append(para_text[:160])
                        lines.append(f"## {para_text}")
                    else:
                        lines.append(para_text)
                clean = _sanitize_doc_text("\n\n".join(lines))
                return {
                    "ok": True,
                    "account_key": account_key,
                    "document_id": document_id,
                    "title": title,
                    "revision_id": doc.get("revisionId"),
                    "headings": headings[:30],
                    "web_view_link": f"https://docs.google.com/document/d/{document_id}/edit",
                    "trust_level": "untrusted_private_document",
                    "source_api": "docs.googleapis.com",
                    "truncated": len(clean) > max_chars,
                    "content": clean[:max_chars],
                }
            # Fallback to Drive plain-text export if Docs API returns 403/404
            fallback = await self.preview_drive_file(account_key, document_id, max_chars=max_chars)
            if fallback.get("ok"):
                return {
                    "ok": True,
                    "account_key": account_key,
                    "document_id": document_id,
                    "title": fallback.get("name") or document_id,
                    "headings": [],
                    "web_view_link": fallback.get("web_view_link") or f"https://docs.google.com/document/d/{document_id}/edit",
                    "trust_level": "untrusted_private_document",
                    "source_api": "drive.export_fallback",
                    "truncated": fallback.get("truncated", False),
                    "content": fallback.get("preview", ""),
                }
            return {"ok": False, "error": f"docs_api_http_{r.status_code}"}

    async def create_google_doc(
        self,
        account_key: str,
        *,
        title: str,
        content: str,
        folder_id: str = "root",
        overwrite: bool = False,
    ) -> dict[str, Any]:
        """Create an editable native Google Doc in the target account & folder (write-scope gated)."""
        clean_title = (title or "").strip()[:160]
        if not clean_title:
            return {"ok": False, "error": "invalid_title"}
        return await self.upload_file_to_drive(
            account_key,
            file_name=clean_title,
            content_bytes=(content or "").encode("utf-8"),
            mime_type="text/plain; charset=UTF-8",
            folder_id=folder_id,
            overwrite=overwrite,
            convert_to_google_doc=True,
        )

    def _account_has_scope(self, account_key: str, scope: str) -> bool:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT scopes_json FROM google_accounts WHERE account_key = ?",
                    (account_key,),
                ).fetchone()
                if not row:
                    return False
                try:
                    scopes = json.loads(row["scopes_json"] or "[]")
                except json.JSONDecodeError:
                    scopes = []
                return scope in scopes
            finally:
                conn.close()

    def _account_has_write_scope(self, account_key: str) -> bool:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT has_write_scope, scopes_json FROM google_accounts WHERE account_key = ?",
                    (account_key,),
                ).fetchone()
                if not row:
                    return False
                if row["has_write_scope"]:
                    return True
                try:
                    return SCOPE_DRIVE_FILE in json.loads(row["scopes_json"] or "[]")
                except json.JSONDecodeError:
                    return False
            finally:
                conn.close()

    # ── Gmail Read-Only Academic Intelligence ────────────────────────────────

    async def search_gmail_messages(
        self,
        account_key: str = "college_workspace",
        *,
        query: str = "newer_than:14d",
        limit: int = 10,
    ) -> dict[str, Any]:
        """Selective read-only Gmail search (strictly requires gmail.readonly scope)."""
        self.ensure_schema()
        if not self._account_has_scope(account_key, SCOPE_GMAIL_READONLY):
            return {
                "ok": False,
                "error": "gmail_scope_required",
                "detail": f"Gmail read-only permission is not granted for {account_key}.",
                "messages": [],
            }
        token, err = await self._get_valid_access_token(account_key)
        if err or not token:
            return {"ok": False, "error": err or "account_not_connected", "messages": []}
        headers = {"Authorization": f"Bearer {token}"}
        messages: list[dict[str, Any]] = []
        async with self._http_client(timeout=15.0) as client:
            r = await client.get(
                f"{GOOGLE_GMAIL_API}/users/me/messages",
                params={"q": query or "newer_than:14d", "maxResults": max(1, min(20, int(limit)))},
                headers=headers,
            )
            if r.status_code == 401:
                self._mark_account_error(account_key, "unauthorized_or_revoked", status="expired")
                return {"ok": False, "error": "reauthorization_required", "messages": []}
            if r.status_code != 200:
                return {"ok": False, "error": f"gmail_http_{r.status_code}", "messages": []}
            for m in (r.json().get("messages") or [])[: max(1, min(20, int(limit)))]:
                mr = await client.get(
                    f"{GOOGLE_GMAIL_API}/users/me/messages/{m['id']}",
                    params={"format": "metadata", "metadataHeaders": ["Subject", "From", "Date", "To"]},
                    headers=headers,
                )
                if mr.status_code != 200:
                    continue
                md = mr.json() or {}
                hdrs = {h["name"].lower(): h["value"] for h in ((md.get("payload") or {}).get("headers") or [])}
                messages.append(
                    {
                        "id": m["id"],
                        "thread_id": md.get("threadId"),
                        "subject": hdrs.get("subject", "(No subject)"),
                        "from": hdrs.get("from", ""),
                        "date": hdrs.get("date", ""),
                        "snippet": _sanitize_doc_text(md.get("snippet", ""))[:280],
                        "labels": md.get("labelIds") or [],
                        "url": f"https://mail.google.com/mail/u/0/#inbox/{m['id']}",
                    }
                )
        return {
            "ok": True,
            "account_key": account_key,
            "query": query,
            "fetched_at": _utc_now_iso(),
            "trust_level": "untrusted_private_document",
            "messages": messages,
        }

    @staticmethod
    def _extract_gmail_body(payload: dict[str, Any]) -> tuple[str, list[str]]:
        """Extract sanitized text body and attachment filenames from a Gmail message payload."""
        text_parts: list[str] = []
        html_parts: list[str] = []
        attachments: list[str] = []

        def _walk(part: dict[str, Any]) -> None:
            filename = str(part.get("filename") or "").strip()
            if filename:
                attachments.append(filename[:120])
            mime = str(part.get("mimeType") or "").lower()
            body_data = (part.get("body") or {}).get("data")
            if body_data and mime in {"text/plain", "text/html"}:
                try:
                    padded = str(body_data) + "=" * (-len(str(body_data)) % 4)
                    decoded = base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8", errors="replace")
                    if mime == "text/plain":
                        text_parts.append(decoded)
                    else:
                        html_parts.append(re.sub(r"<[^>]+>", " ", decoded))
                except Exception:
                    pass
            for child in part.get("parts") or []:
                if isinstance(child, dict):
                    _walk(child)

        _walk(payload or {})
        raw = "\n\n".join(text_parts) if text_parts else "\n\n".join(html_parts)
        return _sanitize_doc_text(raw), attachments[:15]

    @staticmethod
    def _gmail_attachment_details(payload: dict[str, Any]) -> list[dict[str, Any]]:
        details = []
        pending = [payload]
        while pending and len(details) < 15:
            part = pending.pop()
            pending.extend(reversed(part.get("parts") or []))
            body = part.get("body") or {}
            if part.get("filename") and body.get("attachmentId"):
                details.append({
                    "id": str(body["attachmentId"]), "name": str(part["filename"])[:160],
                    "mime_type": str(part.get("mimeType") or "application/octet-stream"),
                    "size_bytes": int(body.get("size") or 0),
                })
        return details

    async def download_gmail_attachment(self, account_key: str, message_id: str, attachment_id: str) -> dict[str, Any]:
        message = await self.read_gmail_message(account_key, message_id=message_id, max_chars=0)
        attachment = next((part for part in message.get("attachment_details", []) if part["id"] == attachment_id), None)
        if not attachment:
            return {"ok": False, "error": "attachment_unavailable"}
        cap = 12 * 1024 * 1024
        if attachment["size_bytes"] > cap:
            return {"ok": False, "error": "attachment_exceeds_12mb_limit"}
        token, error = await self._get_valid_access_token(account_key)
        if not token:
            return {"ok": False, "error": error or "account_not_connected"}
        message_path = urllib.parse.quote(message_id, safe="")
        attachment_path = urllib.parse.quote(attachment_id, safe="")
        async with self._http_client(timeout=20.0) as client:
            async with client.stream(
                "GET", f"{GOOGLE_GMAIL_API}/users/me/messages/{message_path}/attachments/{attachment_path}",
                headers={"Authorization": f"Bearer {token}"},
            ) as response:
                if response.status_code != 200:
                    return {"ok": False, "error": "attachment_unavailable"}
                encoded = bytearray()
                async for chunk in response.aiter_bytes():
                    encoded.extend(chunk)
                    if len(encoded) > cap * 4 // 3 + 4096:
                        return {"ok": False, "error": "attachment_exceeds_12mb_limit"}
        data = str(json.loads(encoded)["data"])
        decoded = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))
        if len(decoded) > cap:
            return {"ok": False, "error": "attachment_exceeds_12mb_limit"}
        return {"ok": True, **attachment, "content": decoded}

    async def read_gmail_message(
        self,
        account_key: str = "college_workspace",
        *,
        message_id: str,
        max_chars: int = 8000,
    ) -> dict[str, Any]:
        """Read a single authorized Gmail message (read-only) with Meet link & inferred deadline hints."""
        if not self._account_has_scope(account_key, SCOPE_GMAIL_READONLY):
            return {"ok": False, "error": "gmail_scope_required"}
        token, err = await self._get_valid_access_token(account_key)
        if err or not token:
            return {"ok": False, "error": err or "account_not_connected"}
        async with self._http_client(timeout=15.0) as client:
            r = await client.get(
                f"{GOOGLE_GMAIL_API}/users/me/messages/{urllib.parse.quote(message_id, safe='')}",
                params={"format": "full"},
                headers={"Authorization": f"Bearer {token}"},
            )
            if r.status_code == 401:
                self._mark_account_error(account_key, "unauthorized_or_revoked", status="expired")
                return {"ok": False, "error": "reauthorization_required"}
            if r.status_code != 200:
                return {"ok": False, "error": f"gmail_message_http_{r.status_code}"}
            md = r.json() or {}
        payload = md.get("payload") or {}
        hdrs = {h["name"].lower(): h["value"] for h in (payload.get("headers") or [])}
        body_text, attachments = self._extract_gmail_body(payload)
        meet_links = sorted(set(re.findall(r"https://meet\.google\.com/[a-z0-9-]+", body_text, re.I)))
        acct_email = next(
            (str(a.get("email") or "") for a in self.list_accounts()["accounts"] if a["account_key"] == account_key),
            "",
        )
        mail_url = (
            f"https://mail.google.com/mail/u/{urllib.parse.quote(acct_email, safe='')}/#all/{urllib.parse.quote(message_id, safe='')}"
            if acct_email
            else f"https://mail.google.com/mail/u/0/#inbox/{urllib.parse.quote(message_id, safe='')}"
        )
        return {
            "ok": True,
            "account_key": account_key,
            "id": message_id,
            "thread_id": md.get("threadId"),
            "subject": hdrs.get("subject", "(No subject)"),
            "from": hdrs.get("from", ""),
            "date": hdrs.get("date", ""),
            "labels": md.get("labelIds") or [],
            "attachments": attachments,
            "attachment_details": self._gmail_attachment_details(payload),
            "meet_links": meet_links,
            "url": mail_url,
            "trust_level": "untrusted_private_document",
            "truncated": len(body_text) > max_chars,
            "body": body_text[:max_chars],
        }

    # ── Google Calendar Write Operations (Opt-In calendar.events scope) ──────

    async def create_google_calendar_event(
        self,
        account_key: str,
        *,
        summary: str,
        start_iso: str,
        end_iso: str,
        calendar_id: str = "primary",
        description: str = "",
        timezone_name: str = "Asia/Jakarta",
        all_day: bool = False,
    ) -> dict[str, Any]:
        """Create a Google Calendar event ONLY when explicit calendar.events write scope is granted."""
        if not self._account_has_scope(account_key, SCOPE_CALENDAR_EVENTS):
            return {
                "ok": False,
                "error": "calendar_write_scope_required",
                "detail": "Grant incremental calendar.events write permission for this account first.",
            }
        token, err = await self._get_valid_access_token(account_key)
        if err or not token:
            return {"ok": False, "error": err or "account_not_connected"}
        tz = timezone_name or "Asia/Jakarta"
        body: dict[str, Any] = {
            "summary": summary.strip()[:160],
            "description": description.strip()[:500],
            "start": {"date": start_iso[:10]} if all_day else {"dateTime": start_iso, "timeZone": tz},
            "end": {"date": end_iso[:10]} if all_day else {"dateTime": end_iso, "timeZone": tz},
        }
        async with self._http_client(timeout=15.0) as client:
            r = await client.post(
                f"{GOOGLE_CALENDAR_API}/calendars/{urllib.parse.quote(calendar_id, safe='')}/events",
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                json=body,
            )
            if r.status_code not in {200, 201}:
                return {"ok": False, "error": f"calendar_create_http_{r.status_code}"}
            ev = r.json()
            return {"ok": True, "account_key": account_key, "calendar_id": calendar_id, "event": ev}

    async def update_google_calendar_event(
        self,
        account_key: str,
        calendar_id: str,
        event_id: str,
        *,
        summary: str | None = None,
        start_iso: str | None = None,
        end_iso: str | None = None,
        description: str | None = None,
        timezone_name: str = "Asia/Jakarta",
        all_day: bool = False,
    ) -> dict[str, Any]:
        """Patch an existing Google Calendar event ONLY when explicit calendar.events write scope is granted."""
        if not self._account_has_scope(account_key, SCOPE_CALENDAR_EVENTS):
            return {"ok": False, "error": "calendar_write_scope_required"}
        token, err = await self._get_valid_access_token(account_key)
        if err or not token:
            return {"ok": False, "error": err or "account_not_connected"}
        patch: dict[str, Any] = {}
        tz = timezone_name or "Asia/Jakarta"
        if summary is not None:
            patch["summary"] = summary.strip()[:160]
        if description is not None:
            patch["description"] = description.strip()[:500]
        if start_iso is not None:
            patch["start"] = {"date": start_iso[:10]} if all_day else {"dateTime": start_iso, "timeZone": tz}
        if end_iso is not None:
            patch["end"] = {"date": end_iso[:10]} if all_day else {"dateTime": end_iso, "timeZone": tz}
        async with self._http_client(timeout=15.0) as client:
            r = await client.patch(
                f"{GOOGLE_CALENDAR_API}/calendars/{urllib.parse.quote(calendar_id, safe='')}/events/{urllib.parse.quote(event_id, safe='')}",
                headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
                json=patch,
            )
            if r.status_code not in {200, 201}:
                return {"ok": False, "error": f"calendar_update_http_{r.status_code}"}
            return {"ok": True, "account_key": account_key, "calendar_id": calendar_id, "event": r.json()}

    async def delete_google_calendar_event(
        self,
        account_key: str,
        calendar_id: str,
        event_id: str,
    ) -> dict[str, Any]:
        """Delete a Google Calendar event ONLY when explicit calendar.events write scope is granted."""
        if not self._account_has_scope(account_key, SCOPE_CALENDAR_EVENTS):
            return {"ok": False, "error": "calendar_write_scope_required"}
        token, err = await self._get_valid_access_token(account_key)
        if err or not token:
            return {"ok": False, "error": err or "account_not_connected"}
        async with self._http_client(timeout=15.0) as client:
            r = await client.delete(
                f"{GOOGLE_CALENDAR_API}/calendars/{urllib.parse.quote(calendar_id, safe='')}/events/{urllib.parse.quote(event_id, safe='')}",
                headers={"Authorization": f"Bearer {token}"},
            )
            if r.status_code not in {200, 204}:
                return {"ok": False, "error": f"calendar_delete_http_{r.status_code}"}
            return {"ok": True, "account_key": account_key, "calendar_id": calendar_id, "event_id": event_id, "deleted": True}

    # ── Selective Knowledge Indexing & Isolated FTS5 Retrieval ───────────────

    def _get_account_selection_and_indexed_sets(self, account_key: str) -> tuple[set[str], set[str]]:
        with self._lock:
            conn = self._connect()
            try:
                sels = {
                    str(r[0])
                    for r in conn.execute(
                        "SELECT target_id FROM google_index_selections WHERE account_key = ? AND enabled = 1",
                        (account_key,),
                    ).fetchall()
                }
                docs = {
                    str(r[0])
                    for r in conn.execute(
                        "SELECT file_id FROM google_indexed_docs WHERE account_key = ? AND status = 'indexed'",
                        (account_key,),
                    ).fetchall()
                }
                return sels, docs
            finally:
                conn.close()

    def set_index_selection(
        self,
        account_key: str,
        *,
        target_id: str,
        target_kind: str,
        name: str,
        include_subfolders: bool = True,
        enabled: bool = True,
        excluded: bool = False,
    ) -> dict[str, Any]:
        self.ensure_schema()
        if account_key not in ACCOUNT_PRESETS:
            return {"ok": False, "error": "unknown_account_key"}
        with self._lock:
            conn = self._connect()
            try:
                if not enabled and not excluded:
                    conn.execute(
                        "DELETE FROM google_index_selections WHERE account_key = ? AND target_id = ?",
                        (account_key, target_id),
                    )
                else:
                    conn.execute(
                        """
                        INSERT INTO google_index_selections (
                            account_key, target_id, target_kind, name, include_subfolders, enabled, excluded, added_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(account_key, target_id) DO UPDATE SET
                            name = excluded.name,
                            include_subfolders = excluded.include_subfolders,
                            enabled = excluded.enabled,
                            excluded = excluded.excluded
                        """,
                        (
                            account_key,
                            target_id,
                            "folder" if target_kind == "folder" else "file",
                            name[:180],
                            1 if include_subfolders else 0,
                            0 if excluded else 1,
                            1 if excluded else 0,
                            _utc_now_iso(),
                        ),
                    )
                conn.commit()
            finally:
                conn.close()
        if excluded:
            self.remove_indexed_document(account_key, target_id)
        return {
            "ok": True,
            "account_key": account_key,
            "target_id": target_id,
            "enabled": False if excluded else enabled,
            "excluded": excluded,
        }

    def list_index_selections(self, account_key: str | None = None) -> dict[str, Any]:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                if account_key:
                    sels = conn.execute(
                        "SELECT * FROM google_index_selections WHERE account_key = ? ORDER BY added_at DESC",
                        (account_key,),
                    ).fetchall()
                    docs = conn.execute(
                        "SELECT * FROM google_indexed_docs WHERE account_key = ? ORDER BY indexed_at DESC LIMIT 80",
                        (account_key,),
                    ).fetchall()
                else:
                    sels = conn.execute("SELECT * FROM google_index_selections ORDER BY added_at DESC").fetchall()
                    docs = conn.execute("SELECT * FROM google_indexed_docs ORDER BY indexed_at DESC LIMIT 80").fetchall()
            finally:
                conn.close()
        return {
            "ok": True,
            "selections": [dict(r) for r in sels],
            "indexed_docs": [dict(r) for r in docs],
        }

    def index_document_content(
        self,
        *,
        account_key: str,
        file_id: str,
        file_name: str,
        mime_type: str,
        source_url: str,
        raw_text: str,
        doc_path: str = "/",
        modified_time: str | None = None,
        revision_id: str | None = None,
        google_sub: str | None = None,
    ) -> dict[str, Any]:
        """Incrementally index one document into isolated per-account FTS5 tables."""
        self.ensure_schema()
        preset = ACCOUNT_PRESETS.get(account_key)
        if not preset:
            return {"ok": False, "error": "unknown_account_key"}
        namespace = preset["namespace"]
        doc_key = f"gdrive:{account_key}:{file_id}"
        clean_text = _sanitize_doc_text(raw_text)
        content_hash = hashlib.sha256(clean_text.encode("utf-8")).hexdigest()[:24]

        with self._lock:
            conn = self._connect()
            try:
                if google_sub is not None:
                    account = conn.execute(
                        "SELECT google_sub,status,scopes_json FROM google_accounts WHERE account_key=?", (account_key,)
                    ).fetchone()
                    if not account or account["google_sub"] != google_sub or account["status"] != "connected":
                        return {"ok": False, "error": "account_changed_during_index"}
                existing = conn.execute(
                    "SELECT content_hash, modified_time FROM google_indexed_docs WHERE doc_key = ?",
                    (doc_key,),
                ).fetchone()
                if existing and existing["content_hash"] == content_hash:
                    return {"ok": True, "doc_key": doc_key, "skipped_unchanged": True}

                chunks = _chunk_text(clean_text)
                conn.execute("DELETE FROM google_doc_chunks WHERE doc_key = ?", (doc_key,))
                conn.execute("DELETE FROM google_doc_chunks_fts WHERE doc_key = ?", (doc_key,))
                for sec_ref, piece in chunks:
                    conn.execute(
                        """
                        INSERT INTO google_doc_chunks (doc_key, account_key, namespace, file_id, file_name, source_url, section_ref, content)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (doc_key, account_key, namespace, file_id, file_name, source_url, sec_ref, piece),
                    )
                    conn.execute(
                        """
                        INSERT INTO google_doc_chunks_fts (doc_key, account_key, namespace, file_name, section_ref, content)
                        VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (doc_key, account_key, namespace, file_name, sec_ref, piece),
                    )
                conn.execute(
                    """
                    INSERT OR REPLACE INTO google_indexed_docs (
                        doc_key, account_key, google_sub, namespace, file_id, file_name,
                        doc_path, mime_type, source_url, modified_time, revision_id,
                        content_hash, char_count, chunk_count, indexed_at, status
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'indexed')
                    """,
                    (
                        doc_key,
                        account_key,
                        google_sub,
                        namespace,
                        file_id,
                        file_name,
                        doc_path,
                        mime_type,
                        source_url,
                        modified_time,
                        revision_id,
                        content_hash,
                        len(clean_text),
                        len(chunks),
                        _utc_now_iso(),
                    ),
                )
                conn.commit()
            finally:
                conn.close()
        return {"ok": True, "doc_key": doc_key, "skipped_unchanged": False, "chunks": len(chunks)}

    def remove_indexed_document(self, account_key: str, file_id: str) -> dict[str, Any]:
        """Remove local indexed knowledge ONLY — never deletes the cloud Drive file."""
        self.ensure_schema()
        doc_key = f"gdrive:{account_key}:{file_id}"
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("DELETE FROM google_doc_chunks WHERE doc_key = ?", (doc_key,))
                conn.execute("DELETE FROM google_doc_chunks_fts WHERE doc_key = ?", (doc_key,))
                cur = conn.execute("DELETE FROM google_indexed_docs WHERE doc_key = ?", (doc_key,))
                conn.commit()
                removed = cur.rowcount
            finally:
                conn.close()
        return {"ok": True, "doc_key": doc_key, "removed": removed > 0, "cloud_file_deleted": False}

    def purge_account_indexed_knowledge(self, account_key: str) -> int:
        """Purge all locally indexed chunks and metadata for an account on revocation/disconnect."""
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("DELETE FROM google_doc_chunks WHERE account_key = ?", (account_key,))
                conn.execute("DELETE FROM google_doc_chunks_fts WHERE account_key = ?", (account_key,))
                cur = conn.execute("DELETE FROM google_indexed_docs WHERE account_key = ?", (account_key,))
                conn.commit()
                return int(cur.rowcount or 0)
            finally:
                conn.close()

    def _start_sync_run(self, account_key: str, kind: str = "drive_index") -> int:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    """
                    INSERT INTO google_sync_runs (account_key, kind, status, started_at)
                    VALUES (?, ?, 'running', ?)
                    """,
                    (account_key, kind, _utc_now_iso()),
                )
                conn.commit()
                return int(cur.lastrowid or 0)
            finally:
                conn.close()

    def _update_sync_run(
        self,
        run_id: int,
        *,
        status: str | None = None,
        discovered: int | None = None,
        processed: int | None = None,
        indexed: int | None = None,
        skipped: int | None = None,
        errors: int | None = None,
        detail: str | None = None,
        finished: bool = False,
    ) -> None:
        if not run_id:
            return
        fields: list[str] = []
        params: list[Any] = []
        if status is not None:
            fields.append("status = ?")
            params.append(status)
        if discovered is not None:
            fields.append("discovered_count = ?")
            params.append(int(discovered))
        if processed is not None:
            fields.append("processed_count = ?")
            params.append(int(processed))
        if indexed is not None:
            fields.append("indexed_count = ?")
            params.append(int(indexed))
        if skipped is not None:
            fields.append("skipped_count = ?")
            params.append(int(skipped))
        if errors is not None:
            fields.append("error_count = ?")
            params.append(int(errors))
        if detail is not None:
            fields.append("detail = ?")
            params.append(detail[:240])
        if finished:
            fields.append("finished_at = ?")
            params.append(_utc_now_iso())
        if not fields:
            return
        params.append(run_id)
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(f"UPDATE google_sync_runs SET {', '.join(fields)} WHERE id = ?", params)
                conn.commit()
            finally:
                conn.close()

    async def sync_selected_knowledge(
        self, account_key: str, *, max_files: int = 15, changed_file_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        """Incrementally index ONLY user-selected files/folders for one account (single-flight & ResourceCoordinator gated)."""
        self.ensure_schema()
        with self._lock:
            if account_key in self._active_syncs:
                return {"ok": False, "error": "sync_already_running", "detail": f"Knowledge sync already running for {account_key}."}
            conn = self._connect()
            try:
                acct = conn.execute(
                    "SELECT status, indexing_enabled, indexing_paused, google_sub FROM google_accounts WHERE account_key = ?",
                    (account_key,),
                ).fetchone()
                sels = conn.execute(
                    "SELECT * FROM google_index_selections WHERE account_key = ? AND enabled = 1 AND excluded = 0",
                    (account_key,),
                ).fetchall()
                excluded_ids = {
                    str(r[0])
                    for r in conn.execute(
                        "SELECT target_id FROM google_index_selections WHERE account_key = ? AND excluded = 1",
                        (account_key,),
                    ).fetchall()
                }
                existing_meta = {
                    str(r["file_id"]): (r["modified_time"], str(r["revision_id"] or ""))
                    for r in conn.execute(
                        "SELECT file_id, modified_time, revision_id FROM google_indexed_docs WHERE account_key = ?",
                        (account_key,),
                    ).fetchall()
                }
            finally:
                conn.close()

        if not acct or acct["status"] != "connected":
            return {"ok": False, "error": "account_not_connected"}
        if not acct["indexing_enabled"] or acct["indexing_paused"]:
            return {"ok": False, "error": "indexing_disabled_or_paused"}
        if not sels:
            return {"ok": True, "indexed": 0, "skipped": 0, "detail": "No files or folders selected for indexing."}

        lease = None
        if self.resource_coordinator is not None:
            lease = self.resource_coordinator.try_acquire(f"google_drive_index:{account_key}")
            if lease is None:
                return {"ok": False, "error": "resource_admission_denied", "detail": "Deferred due to host memory pressure."}

        token, err = await self._get_valid_access_token(account_key)
        if err or not token:
            if lease is not None:
                lease.close()
            return {"ok": False, "error": err or "account_not_connected"}

        with self._lock:
            self._active_syncs.add(account_key)
        run_id = self._start_sync_run(account_key, "drive_index")
        indexed, skipped, processed, errors = 0, 0, 0, []
        try:
            async with self._http_client(timeout=20.0) as client:
                candidates: list[dict[str, Any]] = []
                fields = "id,name,mimeType,size,modifiedTime,webViewLink,version,trashed,parents"
                if changed_file_ids is not None:
                    selected = {row["target_id"] for row in sels}
                    selected_folders = {
                        row["target_id"]: bool(row["include_subfolders"]) for row in sels if row["target_kind"] == "folder"
                    }
                    auth_headers = {"Authorization": f"Bearer {token}"}
                    for file_id in changed_file_ids[:max_files]:
                        if file_id in excluded_ids:
                            continue
                        url = f"{GOOGLE_DRIVE_API}/files/{urllib.parse.quote(file_id, safe='')}"
                        response = await client.get(url, params={"fields": fields, "supportsAllDrives": "true"}, headers=auth_headers)
                        if response.status_code in {403, 404, 410}:
                            self.remove_indexed_document(account_key, file_id)
                            continue
                        response.raise_for_status()
                        item = response.json()
                        if item.get("trashed"):
                            self.remove_indexed_document(account_key, file_id)
                            continue
                        parents = item.get("parents") or []
                        eligible = file_id in selected
                        for depth in range(8):
                            if eligible or not parents or any(parent in excluded_ids for parent in parents):
                                break
                            parent = parents[0]
                            eligible = parent in selected_folders and (depth == 0 or selected_folders[parent])
                            if eligible or not any(selected_folders.values()):
                                break
                            parent_url = f"{GOOGLE_DRIVE_API}/files/{urllib.parse.quote(parent, safe='')}"
                            parent_response = await client.get(
                                parent_url, params={"fields": "parents,trashed", "supportsAllDrives": "true"}, headers=auth_headers,
                            )
                            if parent_response.status_code in {403, 404, 410}:
                                break
                            parent_response.raise_for_status()
                            parent_item = parent_response.json()
                            parents = [] if parent_item.get("trashed") else parent_item.get("parents") or []
                        if eligible:
                            candidates.append(item)
                for sel in sels if changed_file_ids is None else ():
                    if len(candidates) >= max_files:
                        break
                    if sel["target_id"] in excluded_ids:
                        continue
                    if sel["target_kind"] == "file":
                        r = await client.get(
                            f"{GOOGLE_DRIVE_API}/files/{urllib.parse.quote(sel['target_id'])}",
                            params={"fields": "id,name,mimeType,size,modifiedTime,webViewLink,version,trashed"},
                            headers={"Authorization": f"Bearer {token}"},
                        )
                        if r.status_code == 200:
                            payload = r.json()
                            if payload.get("trashed"):
                                self.remove_indexed_document(account_key, sel["target_id"])
                            else:
                                candidates.append({**payload, "_doc_path": f"/{sel['name']}"})
                        elif r.status_code in {403, 404, 410}:
                            self.remove_indexed_document(account_key, sel["target_id"])
                    else:
                        # Folder BFS bounded to max_files
                        queue = [(sel["target_id"], f"/{sel['name']}")]
                        visited: set[str] = set()
                        while queue and len(candidates) < max_files and len(visited) < 12:
                            fid, path_prefix = queue.pop(0)
                            if fid in visited or fid in excluded_ids:
                                continue
                            visited.add(fid)
                            r = await client.get(
                                f"{GOOGLE_DRIVE_API}/files",
                                params={
                                    "q": f"'{fid}' in parents and trashed = false",
                                    "pageSize": 30,
                                    "fields": "files(id,name,mimeType,size,modifiedTime,webViewLink,version)",
                                },
                                headers={"Authorization": f"Bearer {token}"},
                            )
                            if r.status_code != 200:
                                continue
                            for f in (r.json().get("files") or []):
                                if f.get("id") in excluded_ids:
                                    continue
                                mime = str(f.get("mimeType") or "")
                                if mime == GOOGLE_FOLDER_MIME and sel["include_subfolders"]:
                                    queue.append((f["id"], f"{path_prefix}/{f['name']}"))
                                elif mime in SUPPORTED_INDEX_MIMES:
                                    candidates.append({**f, "_doc_path": f"{path_prefix}/{f['name']}"})
                                    if len(candidates) >= max_files:
                                        break

                total_discovered = len(candidates[:max_files])
                self._update_sync_run(run_id, discovered=total_discovered, detail=f"Discovered {total_discovered} files")

                for item in candidates[:max_files]:
                    processed += 1
                    mime = str(item.get("mimeType") or "")
                    size = int(item["size"]) if item.get("size") is not None else 0
                    if mime not in SUPPORTED_INDEX_MIMES or size > MAX_INDEX_FILE_BYTES:
                        skipped += 1
                        self._update_sync_run(run_id, processed=processed, indexed=indexed, skipped=skipped, errors=len(errors))
                        continue
                    # Incremental pre-download check: skip unchanged files before fetching bytes
                    prev_mod, prev_ver = existing_meta.get(str(item["id"]), (None, ""))
                    cur_mod = item.get("modifiedTime")
                    cur_ver = str(item.get("version") or "")
                    if prev_mod and cur_mod and prev_mod == cur_mod and (not cur_ver or prev_ver == cur_ver):
                        skipped += 1
                        self._update_sync_run(run_id, processed=processed, indexed=indexed, skipped=skipped, errors=len(errors))
                        continue
                    try:
                        raw_bytes, extract_mime = await self._download_or_export_bytes(client, token, item["id"], mime)
                        text = _extract_bytes_text(extract_mime, raw_bytes)
                        res = self.index_document_content(
                            account_key=account_key,
                            file_id=item["id"],
                            file_name=str(item.get("name") or item["id"]),
                            mime_type=mime,
                            source_url=str(item.get("webViewLink") or f"https://drive.google.com/file/d/{item['id']}/view"),
                            raw_text=text,
                            doc_path=item.get("_doc_path") or "/",
                            modified_time=cur_mod,
                            revision_id=cur_ver,
                            google_sub=acct["google_sub"],
                        )
                        if not res.get("ok"):
                            errors.append(str(res.get("error") or "index_failed"))
                        elif res.get("skipped_unchanged"):
                            skipped += 1
                        else:
                            indexed += 1
                    except Exception as exc:
                        errors.append(f"{item.get('name')}: {str(exc)[:100]}")
                    self._update_sync_run(run_id, processed=processed, indexed=indexed, skipped=skipped, errors=len(errors))

            with self._lock:
                conn = self._connect()
                try:
                    conn.execute(
                        "UPDATE google_accounts SET last_sync_at = ? WHERE account_key = ?",
                        (_utc_now_iso(), account_key),
                    )
                    conn.commit()
                finally:
                    conn.close()
            self._update_sync_run(
                run_id,
                status="ok" if not errors else "partial",
                processed=processed,
                indexed=indexed,
                skipped=skipped,
                errors=len(errors),
                detail=f"Indexed {indexed}, skipped {skipped}, errors {len(errors)}",
                finished=True,
            )
        except Exception as exc:
            self._update_sync_run(run_id, status="error", detail=str(exc)[:200], finished=True)
            raise
        finally:
            with self._lock:
                self._active_syncs.discard(account_key)
            if lease is not None:
                lease.close()

        return {
            "ok": True,
            "account_key": account_key,
            "run_id": run_id,
            "discovered": total_discovered,
            "processed": processed,
            "indexed": indexed,
            "skipped": skipped,
            "errors": errors[:10],
        }

    def get_worker_activity_snapshot(self) -> dict[str, Any]:
        """Return real Google sync/indexing worker status and recent runs for Living Worker Activity."""
        self.ensure_schema()
        with self._lock:
            active = set(self._active_syncs)
            conn = self._connect()
            try:
                accounts = conn.execute(
                    "SELECT account_key, label, status, last_sync_at, last_error FROM google_accounts ORDER BY account_key"
                ).fetchall()
                recent_runs = conn.execute(
                    """
                    SELECT id, account_key, kind, status, started_at, finished_at,
                           discovered_count, processed_count, indexed_count, skipped_count, error_count, detail
                    FROM google_sync_runs
                    ORDER BY id DESC
                    LIMIT 10
                    """
                ).fetchall()
            finally:
                conn.close()

        connected_accts = [a for a in accounts if a["status"] == "connected"]
        expired_accts = [a for a in accounts if a["status"] in {"expired", "revoked"}]
        latest = dict(recent_runs[0]) if recent_runs else None

        worker_status = "idle"
        stage = "ready"
        activity = "No Google accounts connected yet."
        progress_pct: float | None = None
        completed_units: dict[str, int] = {}
        recent_errors: list[dict[str, Any]] = []

        if active:
            worker_status = "running"
            stage = "indexing"
            active_run = next((dict(r) for r in recent_runs if r["status"] == "running"), latest)
            if active_run and active_run.get("discovered_count"):
                total = max(1, int(active_run.get("discovered_count") or 0))
                proc = int(active_run.get("processed_count") or 0)
                progress_pct = round(min(99.0, (proc / total) * 100.0), 1)
                completed_units = {"files_processed": proc, "files_discovered": total}
            activity = f"Syncing {', '.join(sorted(active))}..."
        elif expired_accts:
            worker_status = "failed"
            stage = "reauthorization_required"
            activity = f"Reauthorization required for {', '.join(a['label'] for a in expired_accts)}."
            recent_errors = [
                {"at": a["last_sync_at"], "summary": a["last_error"] or "Reauthorization required"}
                for a in expired_accts
            ]
        elif connected_accts:
            if latest:
                activity = latest.get("detail") or f"Last sync: {latest.get('status')}"
                if latest.get("indexed_count") or latest.get("skipped_count"):
                    completed_units = {
                        "indexed": int(latest.get("indexed_count") or 0),
                        "skipped": int(latest.get("skipped_count") or 0),
                    }
            else:
                activity = f"{len(connected_accts)} Google account(s) connected; ready for selective sync."

        return {
            "worker": {
                "id": "google_workspace_sync",
                "name": "Google Workspace & Drive Sync",
                "purpose": "Selective incremental Drive indexing and read-only Workspace synchronization.",
                "status": worker_status,
                "activity": activity,
                "progress": progress_pct,
                "completed_units": completed_units,
                "stage": stage,
                "elapsed_ms": None,
                "last_success": latest.get("finished_at") if (latest and latest.get("status") == "ok") else None,
                "schedule": "On-demand & selective sync",
                "recent_errors": recent_errors,
                "resource_deferral": None,
                "batch_id": str(latest.get("id")) if latest else None,
            },
            "recent_runs": [dict(r) for r in recent_runs],
        }

    def search_indexed_knowledge(
        self,
        query: str,
        *,
        account_key: str | None = None,
        limit: int = 6,
    ) -> dict[str, Any]:
        """Search isolated private Google Drive FTS5 index with strict account-namespace provenance."""
        self.ensure_schema()
        tokens = re.findall(r"[A-Za-z0-9_]{2,}", query or "")
        if not tokens:
            return {"ok": True, "query": query, "results": []}
        fts_query = " OR ".join(f'"{t}"' for t in tokens[:8])
        with self._lock:
            conn = self._connect()
            try:
                # Enforce access revocation immediately: only return docs from connected accounts with indexing_enabled = 1
                if account_key:
                    rows = conn.execute(
                        """
                        SELECT f.doc_key, f.account_key, f.namespace, f.file_name, f.section_ref,
                               snippet(google_doc_chunks_fts, 5, '', '', '...', 32) AS excerpt,
                               d.file_id, d.doc_path, d.source_url, d.modified_time, d.indexed_at
                        FROM google_doc_chunks_fts f
                        JOIN google_indexed_docs d ON d.doc_key = f.doc_key
                        JOIN google_accounts a ON a.account_key = f.account_key
                        WHERE google_doc_chunks_fts MATCH ?
                          AND f.account_key = ?
                          AND a.status = 'connected'
                          AND a.indexing_enabled = 1
                        ORDER BY bm25(google_doc_chunks_fts)
                        LIMIT ?
                        """,
                        (fts_query, account_key, max(1, min(20, int(limit)))),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        """
                        SELECT f.doc_key, f.account_key, f.namespace, f.file_name, f.section_ref,
                               snippet(google_doc_chunks_fts, 5, '', '', '...', 32) AS excerpt,
                               d.file_id, d.doc_path, d.source_url, d.modified_time, d.indexed_at
                        FROM google_doc_chunks_fts f
                        JOIN google_indexed_docs d ON d.doc_key = f.doc_key
                        JOIN google_accounts a ON a.account_key = f.account_key
                        WHERE google_doc_chunks_fts MATCH ?
                          AND a.status = 'connected'
                          AND a.indexing_enabled = 1
                        ORDER BY bm25(google_doc_chunks_fts)
                        LIMIT ?
                        """,
                        (fts_query, max(1, min(20, int(limit)))),
                    ).fetchall()
            finally:
                conn.close()
        return {
            "ok": True,
            "query": query,
            "account_filter": account_key,
            "trust_level": "untrusted_private_document",
            "results": [dict(r) for r in rows],
        }

    async def validate_indexed_hits(self, rows: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
        """Verify a bounded set of Drive sources before returning indexed excerpts to Friday."""
        sources = list(dict.fromkeys(
            (str(row.get("account_key") or ""), str(row.get("file_id") or "")) for row in rows
        ))[:6]
        gate = asyncio.Semaphore(2)

        async def verify(source: tuple[str, str]) -> tuple[tuple[str, str], dict[str, Any]]:
            if not all(source):
                return source, {"ok": False}
            async with gate:
                try:
                    detail = await self.resolve_drive_item(*source)
                except httpx.HTTPError:
                    detail = {"ok": False}
                return source, detail

        verified = dict(await asyncio.gather(*(verify(source) for source in sources)))
        valid = []
        for row in rows:
            source = (row.get("account_key", ""), row.get("file_id", ""))
            detail = verified.get(source) or {}
            file = detail.get("file") or {}
            if detail.get("ok") and file.get("modified_time") == row.get("modified_time"):
                valid.append(row)
        return valid, len(rows) - len(valid)


    # ── College Workspace Intelligence (Gmail, Calendar/Meet, Classroom) ─────

    async def get_college_overview(
        self,
        *,
        gmail_query: str = "newer_than:14d",
        days_ahead: int = 14,
    ) -> dict[str, Any]:
        """Read-only College Workspace intelligence (Gmail, Calendar + Meet links, Classroom)."""
        account_key = "college_workspace"
        token, err = await self._get_valid_access_token(account_key)
        if err or not token:
            return {
                "ok": False,
                "error": err or "account_not_connected",
                "account_key": account_key,
                "emails": [],
                "events": [],
                "courses": [],
                "assignments": [],
            }

        headers = {"Authorization": f"Bearer {token}"}
        emails: list[dict[str, Any]] = []
        events: list[dict[str, Any]] = []
        courses: list[dict[str, Any]] = []
        assignments: list[dict[str, Any]] = []
        warnings: list[str] = []

        async with httpx.AsyncClient(timeout=15.0) as client:
            # 1. Gmail read-only search
            try:
                gr = await client.get(
                    f"{GOOGLE_GMAIL_API}/users/me/messages",
                    params={"q": gmail_query, "maxResults": 8},
                    headers=headers,
                )
                if gr.status_code == 200:
                    for m in (gr.json().get("messages") or [])[:6]:
                        mr = await client.get(
                            f"{GOOGLE_GMAIL_API}/users/me/messages/{m['id']}",
                            params={"format": "metadata", "metadataHeaders": ["Subject", "From", "Date"]},
                            headers=headers,
                        )
                        if mr.status_code == 200:
                            md = mr.json()
                            hdrs = {h["name"].lower(): h["value"] for h in ((md.get("payload") or {}).get("headers") or [])}
                            emails.append(
                                {
                                    "id": m["id"],
                                    "subject": hdrs.get("subject", "(No subject)"),
                                    "from": hdrs.get("from", ""),
                                    "date": hdrs.get("date", ""),
                                    "snippet": _sanitize_doc_text(md.get("snippet", ""))[:240],
                                    "url": f"https://mail.google.com/mail/u/0/#inbox/{m['id']}",
                                }
                            )
                else:
                    warnings.append(f"Gmail unavailable (HTTP {gr.status_code})")
            except Exception as exc:
                warnings.append(f"Gmail error: {str(exc)[:80]}")

            # 2. Calendar events & Google Meet links
            try:
                now_utc = datetime.now(timezone.utc)
                time_min = now_utc.isoformat()
                time_max = (now_utc + timedelta(days=max(1, min(30, days_ahead)))).isoformat()
                cr = await client.get(
                    f"{GOOGLE_CALENDAR_API}/calendars/primary/events",
                    params={"timeMin": time_min, "timeMax": time_max, "singleEvents": "true", "orderBy": "startTime", "maxResults": 15},
                    headers=headers,
                )
                if cr.status_code == 200:
                    for ev in (cr.json().get("items") or []):
                        meet = ev.get("hangoutLink")
                        if not meet:
                            for ep in ((ev.get("conferenceData") or {}).get("entryPoints") or []):
                                if ep.get("entryPointType") == "video" and ep.get("uri"):
                                    meet = ep["uri"]
                                    break
                        start = (ev.get("start") or {}).get("dateTime") or (ev.get("start") or {}).get("date")
                        events.append(
                            {
                                "id": ev.get("id"),
                                "summary": ev.get("summary") or "(Untitled event)",
                                "start": start,
                                "end": (ev.get("end") or {}).get("dateTime") or (ev.get("end") or {}).get("date"),
                                "meet_link": meet,
                                "html_link": ev.get("htmlLink"),
                            }
                        )
                else:
                    warnings.append(f"Calendar unavailable (HTTP {cr.status_code})")
            except Exception as exc:
                warnings.append(f"Calendar error: {str(exc)[:80]}")

            # 3. Classroom courses & coursework deadlines
            try:
                clr = await client.get(
                    f"{GOOGLE_CLASSROOM_API}/courses",
                    params={"courseStates": "ACTIVE", "pageSize": 12},
                    headers=headers,
                )
                if clr.status_code == 200:
                    for c in (clr.json().get("courses") or []):
                        cid = c.get("id")
                        cname = c.get("name") or cid
                        courses.append({"id": cid, "name": cname, "section": c.get("section"), "link": c.get("alternateLink")})
                        cw = await client.get(
                            f"{GOOGLE_CLASSROOM_API}/courses/{cid}/courseWork",
                            params={"pageSize": 10},
                            headers=headers,
                        )
                        if cw.status_code == 200:
                            for work in (cw.json().get("courseWork") or []):
                                dd = work.get("dueDate")
                                due_str = (
                                    f"{dd.get('year')}-{int(dd.get('month', 1)):02d}-{int(dd.get('day', 1)):02d}"
                                    if isinstance(dd, dict) and dd.get("year")
                                    else None
                                )
                                assignments.append(
                                    {
                                        "id": work.get("id"),
                                        "course": cname,
                                        "title": work.get("title") or "",
                                        "due_date": due_str,
                                        "link": work.get("alternateLink"),
                                    }
                                )
                else:
                    warnings.append(f"Classroom unavailable (HTTP {clr.status_code} — may require institutional policy approval)")
            except Exception as exc:
                warnings.append(f"Classroom error: {str(exc)[:80]}")

        return {
            "ok": True,
            "account_key": account_key,
            "fetched_at": _utc_now_iso(),
            "trust_level": "untrusted_private_document",
            "emails": emails,
            "events": events,
            "courses": courses,
            "assignments": assignments,
            "warnings": warnings,
        }
