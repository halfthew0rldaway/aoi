"""Bounded, read-only Workspace polling in the existing Personal OS cycle."""

from __future__ import annotations

import json
import os
import re
import time
from contextlib import closing
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from typing import Any
from urllib.parse import quote, urlsplit

import httpx

from google_workspace import GOOGLE_DRIVE_API, GOOGLE_GMAIL_API, GoogleWorkspaceEngine


def _interval() -> int:
    try:
        return max(15, min(1440, int(os.getenv("AOI_GOOGLE_MONITOR_MINUTES", "30")))) * 60
    except ValueError:
        return 1800


def _mail_category(subject: str, labels: list[str]) -> str | None:
    if {"SPAM", "TRASH", "DRAFT", "SENT"}.intersection(labels):
        return None
    patterns = (
        ("schedule_change", r"reschedul|jadwal.*(?:ubah|ganti)|kelas.*(?:batal|pindah)|取消"),
        ("deadline_candidate", r"deadline|due date|pengumpulan|batas waktu|tenggat"),
        ("project_update", r"capstone|skripsi"),
        ("academic_announcement", r"pengumuman|perkuliahan|materi kuliah|tugas|classroom"),
    )
    for category, pattern in patterns:
        if re.search(pattern, subject, re.I):
            return category
    return "important_mail" if {"IMPORTANT", "STARRED"}.intersection(labels) else None


async def _get(client: httpx.AsyncClient, url: str, **params: Any) -> dict[str, Any]:
    response = await client.get(url, params=params)
    response.raise_for_status()
    return response.json()


async def _gmail(client: httpx.AsyncClient, state: dict[str, Any]) -> tuple[dict, list, set, bool]:
    api = GOOGLE_GMAIL_API + "/users/me"
    changes = []
    deleted: set[str] = set()
    reset = False
    cursor = state.get("cursor")
    pending = state.get("pending", [])
    if not cursor:
        cursor = (await _get(client, api + "/profile"))["historyId"]
        recent = await _get(client, api + "/messages", q="newer_than:3d", maxResults=12)
        pending = [row["id"] for row in recent.get("messages", [])]
        state = {"cursor": cursor}
        reset = True
    elif not pending:
        params = {"startHistoryId": cursor, "maxResults": 8}
        if state.get("page"):
            params["pageToken"] = state["page"]
        try:
            history = await _get(client, api + "/history", **params)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                return await _gmail(client, {})
            raise
        added = {}
        for batch in history.get("history", []):
            for key in ("messagesAdded", "labelsAdded", "labelsRemoved"):
                for item in batch.get(key, []):
                    added[item["message"]["id"]] = None
            for item in batch.get("messagesDeleted", []):
                deleted.add(item["message"]["id"])
        pending = [mid for mid in added if mid not in deleted]
        if history.get("nextPageToken"):
            state = {"cursor": cursor, "page": history["nextPageToken"]}
        else:
            state = {"cursor": history["historyId"]}

    for mid in pending[:12]:
        try:
            data = await _get(client, api + "/messages/" + quote(mid, safe=""), format="metadata",
                              metadataHeaders=["Subject"])
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code == 404:
                deleted.add(mid)
                continue
            raise
        subject = next((header["value"] for header in data.get("payload", {}).get("headers", [])
                        if header["name"].casefold() == "subject"), "(No subject)")[:240]
        category = _mail_category(subject, data.get("labelIds", []))
        if category:
            changes.append((mid, category, subject, str(data.get("internalDate") or ""), str(data.get("threadId") or "")))
        else:
            deleted.add(mid)
    state["pending"] = pending[12:]
    return state, changes, deleted, reset


async def _drive(
    engine: GoogleWorkspaceEngine, client: httpx.AsyncClient, key: str, state: dict[str, Any],
) -> tuple[dict, list, set, bool]:
    cursor = state.get("cursor")
    if not cursor:
        start = await _get(client, GOOGLE_DRIVE_API + "/changes/startPageToken", supportsAllDrives="true")
        return {"cursor": start["startPageToken"], "bootstrap_index": True}, [], set(), False
    try:
        data = await _get(
            client, GOOGLE_DRIVE_API + "/changes", pageToken=cursor, pageSize=50, spaces="drive",
            includeRemoved="true", supportsAllDrives="true", includeItemsFromAllDrives="true",
            fields=("nextPageToken,newStartPageToken,changes(fileId,removed,"
                    "file(id,name,parents,trashed,modifiedTime))"),
        )
    except httpx.HTTPStatusError as exc:
        if exc.response.status_code not in {404, 410}:
            raise
        result, changes, deleted, _ = await _drive(engine, client, key, {})
        # After a gap, cached content cannot establish that access still holds.
        return result, changes, deleted, True
    with closing(engine._connect()) as conn:
        selections = conn.execute(
            "SELECT target_id, target_kind, excluded FROM google_index_selections WHERE account_key=? AND enabled=1",
            (key,),
        ).fetchall()
        indexed = dict(conn.execute("SELECT file_id,modified_time FROM google_indexed_docs WHERE account_key=?", (key,)))
    selected = {row[0] for row in selections if not row[2]}
    folders = {row[0] for row in selections if not row[2] and row[1] == "folder"}
    excluded = {row[0] for row in selections if row[2]}
    changes = {}
    deleted = set()
    invalidated = set()
    for item in data.get("changes", []):
        file = item.get("file") or {}
        fid = item.get("fileId")
        if not fid:
            continue
        if item.get("removed") or file.get("trashed") or fid in excluded:
            deleted.add(fid)
            invalidated.add(fid)
            changes.pop(fid, None)
        elif fid in indexed or fid in selected or folders.intersection(file.get("parents") or []):
            modified = str(file.get("modifiedTime") or "")
            if fid in indexed and indexed[fid] != modified:
                invalidated.add(fid)
            deleted.discard(fid)
            changes[fid] = (fid, "document_update", str(file.get("name") or "Drive item")[:240], modified, "")
    return {
        "cursor": data.get("nextPageToken") or data.get("newStartPageToken") or cursor,
        "bootstrap_index": bool(state.get("bootstrap_index")),
        "changed_file_ids": list(dict.fromkeys([*state.get("changed_file_ids", []), *changes]))[-96:],
        "page_pending": bool(data.get("nextPageToken")),
        "invalidate": sorted(invalidated),
    }, list(changes.values()), deleted, False


def _checkpoint(engine: GoogleWorkspaceEngine, key: str, service: str) -> tuple[dict[str, Any], int]:
    with closing(engine._connect()) as conn:
        row = conn.execute(
            "SELECT checkpoint, next_poll FROM google_monitor_state WHERE account_key=? AND service=?", (key, service)
        ).fetchone()
    return (json.loads(row[0]), int(row[1])) if row else ({}, 0)


def _commit(
    engine: GoogleWorkspaceEngine, account: dict, service: str, state: dict,
    changes: list, deleted: set, reset: bool, *, error: str | None = None,
) -> None:
    key = account["account_key"]
    invalidated = state.pop("invalidate", [])
    now = int(time.time())
    with engine._lock, closing(engine._connect()) as conn, conn:
        conn.execute("BEGIN IMMEDIATE")
        current = conn.execute(
            "SELECT google_sub, status, auto_sync_enabled, scopes_json FROM google_accounts WHERE account_key=?", (key,)
        ).fetchone()
        # Disconnects and reauthorizations can race an in-flight provider request.
        if not current or tuple(current[:3]) != (account["google_sub"], "connected", 1):
            return
        if set(json.loads(current[3])) != set(account["scopes"]):
            return
        if reset:
            conn.execute("DELETE FROM google_monitor_items WHERE account_key=? AND service=?", (key, service))
        conn.executemany("DELETE FROM google_monitor_items WHERE account_key=? AND service=? AND source_id=?",
                         [(key, service, fid) for fid in deleted])
        if service == "drive":
            for table in ("google_doc_chunks", "google_doc_chunks_fts", "google_indexed_docs"):
                if reset:
                    conn.execute(f"DELETE FROM {table} WHERE account_key=?", (key,))
                elif invalidated:
                    conn.executemany(f"DELETE FROM {table} WHERE account_key=? AND file_id=?" if table != "google_doc_chunks_fts"
                                     else "DELETE FROM google_doc_chunks_fts WHERE doc_key=?",
                                     [(key, fid) if table != "google_doc_chunks_fts" else (f"gdrive:{key}:{fid}",) for fid in invalidated])
        if service == "gmail":
            # Preserve source received time. A retry or older label update cannot
            # replace the newer relevant message already visible for a thread.
            latest_changes = []
            seen_threads = set()
            for fid, category, title, source_time, thread_id in sorted(changes, key=lambda item: (len(item[3]), item[3]), reverse=True):
                if thread_id and source_time:
                    if thread_id in seen_threads:
                        continue
                    seen_threads.add(thread_id)
                    newer = conn.execute(
                        """SELECT 1 FROM google_monitor_items WHERE account_key=? AND service='gmail'
                           AND thread_id=? AND source_id<>? AND CAST(source_time AS INTEGER)>=CAST(? AS INTEGER) LIMIT 1""",
                        (key, thread_id, fid, source_time),
                    ).fetchone()
                    if newer:
                        continue
                    conn.execute(
                        """DELETE FROM google_monitor_items WHERE account_key=? AND service='gmail'
                           AND thread_id=? AND source_id<>? AND CAST(source_time AS INTEGER)<CAST(? AS INTEGER)""",
                        (key, thread_id, fid, source_time),
                    )
                latest_changes.append((fid, category, title, source_time, thread_id))
            changes = latest_changes
        conn.executemany(
            """INSERT INTO google_monitor_items (account_key,service,source_id,category,title,source_time,observed_at,thread_id)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(account_key,service,source_id) DO UPDATE SET
                 category=excluded.category, title=excluded.title, source_time=excluded.source_time,
                 observed_at=excluded.observed_at
               WHERE category<>excluded.category OR title<>excluded.title OR source_time<>excluded.source_time""",
            [(key, service, fid, category, title, source_time, now, thread_id) for fid, category, title, source_time, thread_id in changes],
        )
        conn.execute("DELETE FROM google_monitor_items WHERE observed_at<?", (now - 14 * 86400,))
        failures = min(5, int(state.get("failures", 0)) + 1) if error else 0
        state["failures"] = failures
        delay = min(21600, _interval() * 2 ** failures) if error else 900 if state.get("pending") or state.get("page") or state.get("page_pending") or (state.get("changed_file_ids") and not account["indexing_paused"] and account["indexing_enabled"]) else _interval()
        conn.execute(
            """INSERT INTO google_monitor_state VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(account_key,service) DO UPDATE SET checkpoint=excluded.checkpoint,
                 next_poll=excluded.next_poll, last_success=COALESCE(excluded.last_success,last_success),
                 error=excluded.error""",
            (key, service, json.dumps(state), now + delay, None if error else now, error),
        )


async def poll_workspace(engine: GoogleWorkspaceEngine) -> None:
    for account in engine.list_accounts()["accounts"]:
        if not account["connected"] or not account["auto_sync_enabled"]:
            continue
        key = account["account_key"]
        for service in ("gmail", "drive", "calendar"):
            if not account.get(service + "_access"):
                continue
            state, due = _checkpoint(engine, key, service)
            if due > time.time():
                continue
            try:
                if service == "calendar":
                    report = await engine.sync_selected_calendars(key)
                    _commit(engine, account, service, state, [], set(), False,
                            error=None if report.get("ok") else "calendar_sync_incomplete")
                    continue
                token, error = await engine._get_valid_access_token(key)
                if not token:
                    _commit(engine, account, service, state, [], set(), False, error=error)
                    continue
                async with engine._http_client(timeout=8) as client:
                    client.headers["Authorization"] = "Bearer " + token
                    result = await (_gmail(client, dict(state)) if service == "gmail" else _drive(engine, client, key, state))
                _commit(engine, account, service, *result)
                if service == "drive" and account["selected_targets_count"] and account["indexing_enabled"] and not account["indexing_paused"]:
                    state = result[0]
                    dirty = state.get("changed_file_ids") or []
                    if dirty or state.get("bootstrap_index"):
                        indexed = await engine.sync_selected_knowledge(
                            key, max_files=4, changed_file_ids=dirty or None,
                        )
                        if indexed.get("ok") and not indexed.get("errors"):
                            state["changed_file_ids"] = dirty[4:]
                            if not dirty:
                                state["bootstrap_index"] = False
                            _commit(engine, account, service, state, [], set(), False)
            except httpx.HTTPStatusError as exc:
                status = exc.response.status_code
                if status == 401:
                    engine._mark_account_error(key, "unauthorized_or_revoked", status="expired")
                _commit(engine, account, service, state, [], set(), False, error=f"google_http_{status}")
            except (httpx.HTTPError, ValueError, KeyError):
                _commit(engine, account, service, state, [], set(), False, error="google_sync_unavailable")


def workspace_updates(engine: GoogleWorkspaceEngine) -> dict[str, Any]:
    accounts = {a["account_key"]: a for a in engine.list_accounts()["accounts"] if a["connected"] and a["auto_sync_enabled"]}
    with closing(engine._connect()) as conn:
        statuses = [dict(row) for row in conn.execute(
            "SELECT account_key,service,last_success,next_poll,error FROM google_monitor_state"
        ) if row["account_key"] in accounts and accounts[row["account_key"]].get(row["service"] + "_access")]
        items = [dict(row) for row in conn.execute(
            "SELECT * FROM google_monitor_items WHERE observed_at>=? ORDER BY observed_at DESC LIMIT 32",
            (int(time.time()) - 7 * 86400,),
        ) if row["account_key"] in accounts and accounts[row["account_key"]].get(row["service"] + "_access")][:6]
    for item in items:
        account = accounts[item["account_key"]]
        email = quote(str(account.get("email") or ""), safe="")
        source_id = quote(item["source_id"], safe="")
        item["url"] = (f"https://mail.google.com/mail/u/{email}/#all/{source_id}" if item["service"] == "gmail"
                       else f"https://drive.google.com/open?id={source_id}&authuser={email}")
    today = datetime.now(ZoneInfo("Asia/Jakarta")).date()
    until = (today + timedelta(days=7)).isoformat()
    upcoming = []
    for event in engine.list_selected_calendar_events().get("events", []):
        starts = str(event.get("start_iso") or "")
        if event.get("account_key") not in accounts or not today.isoformat() <= starts[:10] <= until:
            continue
        url = urlsplit(str(event.get("url") or ""))
        upcoming.append({
            "id": event["id"], "title": event["title"], "start_iso": starts,
            "url": url.geturl() if url.scheme == "https" and url.netloc == "calendar.google.com" else None,
        })
    return {"ok": True, "statuses": statuses, "items": items,
            "upcoming": sorted(upcoming, key=lambda item: item["start_iso"])[:4]}
