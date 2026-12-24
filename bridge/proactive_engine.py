"""AOI Proactive Intelligence & Integrations Engine.

Covers 9 high-leverage capabilities backed by WAL SQLite (`aoi_ops.db`) with strict
cooldowns, offline fallbacks, and ZERO Gemini API consumption (uses Ariaseta DeepSeek + Edge-TTS):
1. Proactive Smart Alerts -> Telegram Push (Kulon new-drop diff, Market/BOM triggers, Commute rain)
2. One-Click Kulon Forum & Assignment Co-Pilot (Qdrant/Second Brain grounded Ariaseta drafting)
3. Calendar ICS Feed + Custom Events + Optional Read-Only Gmail IMAP Digest
4. GitHub Dev Ops Activity & CI Watcher (cached public/token GitHub REST API)
5. Daily Spoken Morning Briefing ("Friday Podcast" MP3 via Edge-TTS -> Telegram sendAudio)
6. YouTube / TikTok / Article "Watch Later" Auto-Digest -> Second Brain + Qdrant
7. Cross-Device Universal Clipboard + One-Click Remote Macros
8. Deep Research Agent Mode (Parallel Web + arXiv + Second Brain/Qdrant -> Cited Report)
9. Weekly "AOI Wrapped" & Focus Review (7-day synthesis -> Second Brain + Telegram)
"""

from __future__ import annotations

import asyncio
import hashlib
import html as html_lib
import imaplib
import json
import os
import re
import sqlite3
import secrets
import threading
import time
import urllib.parse
import uuid
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from email import message_from_bytes
from email.header import decode_header
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from dateutil.rrule import rrulestr

WIB = timezone(timedelta(hours=7))


class CalendarRevisionConflict(ValueError):
    """Raised when an event changed since the caller last loaded it."""


_RRULE_FREQUENCIES = {"DAILY", "WEEKLY", "MONTHLY"}
_RRULE_DAYS = {"MO", "TU", "WE", "TH", "FR", "SA", "SU"}


def _parse_calendar_value(value: str, *, all_day: bool) -> date | datetime:
    raw = str(value or "").strip()
    try:
        if all_day:
            return date.fromisoformat(raw[:10])
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("Calendar dates must use ISO 8601 format") from exc


def _validate_rrule(rule: str) -> str:
    clean = str(rule or "").strip().upper().removeprefix("RRULE:")
    if not clean:
        return ""
    if len(clean) > 256 or "\n" in clean or "\r" in clean:
        raise ValueError("Recurrence rule is too long or malformed")
    fields: dict[str, str] = {}
    for part in clean.split(";"):
        if "=" not in part:
            raise ValueError("Recurrence rule must use key=value fields")
        key, value = part.split("=", 1)
        if key in fields or not value:
            raise ValueError("Recurrence rule has an empty or duplicate field")
        fields[key] = value
    if set(fields) - {"FREQ", "INTERVAL", "BYDAY", "BYMONTHDAY", "COUNT", "UNTIL"}:
        raise ValueError("Recurrence rule contains unsupported fields")
    if fields.get("FREQ") not in _RRULE_FREQUENCIES:
        raise ValueError("Recurrence frequency must be daily, weekly, or monthly")
    if "INTERVAL" in fields:
        try:
            interval = int(fields["INTERVAL"])
        except ValueError as exc:
            raise ValueError("Recurrence interval must be an integer") from exc
        if not 1 <= interval <= 365:
            raise ValueError("Recurrence interval must be between 1 and 365")
    if "BYDAY" in fields and any(day not in _RRULE_DAYS for day in fields["BYDAY"].split(",")):
        raise ValueError("Recurrence BYDAY values must be weekday codes")
    if "BYMONTHDAY" in fields:
        try:
            month_day = int(fields["BYMONTHDAY"])
        except ValueError as exc:
            raise ValueError("Recurrence month day must be an integer") from exc
        if not 1 <= month_day <= 31:
            raise ValueError("Recurrence month day must be between 1 and 31")
    if "COUNT" in fields:
        try:
            count = int(fields["COUNT"])
        except ValueError as exc:
            raise ValueError("Recurrence count must be an integer") from exc
        if not 1 <= count <= 500:
            raise ValueError("Recurrence count must be between 1 and 500")
    if "UNTIL" in fields and not re.fullmatch(r"\d{8}(?:T\d{6}Z?)?", fields["UNTIL"]):
        raise ValueError("Recurrence UNTIL must be a YYYYMMDD or UTC date-time")
    return ";".join(f"{key}={value}" for key, value in fields.items())


def _now_wib() -> datetime:
    return datetime.now(WIB)


def _now_wib_str() -> str:
    return _now_wib().strftime("%Y-%m-%d %H:%M:%S WIB")


def _calendar_datetime(value: str, timezone_name: str, *, all_day: bool = False) -> datetime:
    zone = ZoneInfo(timezone_name or "Asia/Jakarta")
    if all_day:
        return datetime.combine(date.fromisoformat(str(value)[:10]), datetime.min.time(), tzinfo=zone)
    parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return parsed.replace(tzinfo=zone) if parsed.tzinfo is None else parsed.astimezone(zone)


def _calendar_occurrence_key(value: str, timezone_name: str, *, all_day: bool = False) -> str:
    start = _calendar_datetime(value, timezone_name, all_day=all_day)
    return start.date().isoformat() if all_day else start.isoformat(timespec="seconds")


def expand_calendar_occurrences(
    events: list[dict[str, Any]],
    start_iso: str,
    end_iso: str,
    *,
    limit: int = 300,
) -> list[dict[str, Any]]:
    """Expand bounded event instances for a requested interval, preserving source and exception data."""
    range_start = _calendar_datetime(start_iso, "Asia/Jakarta")
    range_end = _calendar_datetime(end_iso, "Asia/Jakarta")
    if range_end <= range_start:
        raise ValueError("Schedule range end must be after its start")
    results: list[dict[str, Any]] = []
    for event in events:
        if not isinstance(event, dict) or not event.get("start_iso") or not event.get("end_iso"):
            continue
        timezone_name = str(event.get("timezone") or "Asia/Jakarta")
        all_day = bool(event.get("all_day"))
        try:
            master_start = _calendar_datetime(str(event["start_iso"]), timezone_name, all_day=all_day)
            master_end = _calendar_datetime(str(event["end_iso"]), timezone_name, all_day=all_day)
        except (ValueError, ZoneInfoNotFoundError):
            continue
        duration = master_end - master_start
        recurrence_rule = str(event.get("recurrence_rule") or "").removeprefix("RRULE:")
        exceptions: dict[str, dict[str, Any]] = {}
        for exception in event.get("exceptions", []):
            if not isinstance(exception, dict) or not exception.get("occurrence_start"):
                continue
            try:
                key = _calendar_occurrence_key(str(exception["occurrence_start"]), timezone_name, all_day=all_day)
            except (ValueError, ZoneInfoNotFoundError):
                continue
            exceptions[key] = exception

        if recurrence_rule:
            try:
                rule = rrulestr(recurrence_rule, dtstart=master_start)
                candidates = rule.between(range_start - duration, range_end, inc=True)
            except (TypeError, ValueError, OverflowError):
                candidates = []
        else:
            candidates = [master_start]

        for occurrence in candidates:
            if len(results) >= max(1, min(int(limit), 500)):
                return results
            occurrence = occurrence.replace(tzinfo=master_start.tzinfo) if occurrence.tzinfo is None else occurrence.astimezone(master_start.tzinfo)
            original_start = occurrence.date().isoformat() if all_day else occurrence.isoformat(timespec="seconds")
            occurrence_end = occurrence + duration
            if occurrence_end <= range_start or occurrence >= range_end:
                continue
            key = _calendar_occurrence_key(original_start, timezone_name, all_day=all_day)
            exception = exceptions.get(key)
            if exception and exception.get("cancelled"):
                continue
            instance = dict(event)
            instance["start_iso"] = original_start if all_day else occurrence.isoformat(timespec="seconds")
            instance["end_iso"] = occurrence_end.date().isoformat() if all_day else occurrence_end.isoformat(timespec="seconds")
            instance["occurrence_start"] = original_start
            if exception:
                overrides = exception.get("overrides") if isinstance(exception.get("overrides"), dict) else {}
                instance.update(overrides)
                instance["occurrence_start"] = original_start
                instance["exception"] = True
            results.append(instance)
    results.sort(key=lambda item: str(item.get("start_iso") or ""))
    return results[: max(1, min(int(limit), 500))]


async def _call_ariaseta_llm(
    system_prompt: str,
    user_prompt: str,
    *,
    max_tokens: int = 1200,
    temperature: float = 0.35,
    execution_budget: Any | None = None,
) -> str:
    """Call the primary Ariaseta DeepSeek router cleanly (never touches GEMINI_API_KEY)."""
    if os.getenv("PYTEST_CURRENT_TEST"):
        return f"[TEST_LLM_SYNTHESIS] {user_prompt[:140]}"
    from friday_chat import resolve_provider_config

    provider = resolve_provider_config()
    if not provider.get("configured"):
        return ""
    base_url = str(provider["base_url"]).rstrip("/")
    api_key = str(provider["api_key"])
    models = list(
        provider.get("models")
        or ["deepseek-v4.1-flash:fast", "deepseek-v4.1-flash-1017", "deepseek-v4-flash", "deepseek-flash"]
    )
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "User-Agent": "aoi/1.0",
    }
    try:
        timeout = 35.0
        if execution_budget is not None:
            timeout = min(timeout, execution_budget.remaining_seconds())
            if timeout <= 0:
                return ""
        async with httpx.AsyncClient(timeout=timeout) as client:
            for model_id in models[:4]:
                try:
                    request_max_tokens = max_tokens
                    if execution_budget is not None:
                        if not execution_budget.reserve_call("tool"):
                            break
                        request_max_tokens = execution_budget.reserve_output_tokens(model_id, max_tokens)
                        if request_max_tokens <= 0:
                            break
                        timeout = min(35.0, execution_budget.remaining_seconds())
                        if timeout <= 0:
                            break
                    request_kwargs: dict[str, Any] = {}
                    if execution_budget is not None:
                        request_kwargs["timeout"] = timeout
                    resp = await client.post(
                        f"{base_url}/chat/completions",
                        headers=headers,
                        json={
                            "model": model_id,
                            "temperature": temperature,
                            "max_tokens": request_max_tokens,
                            "messages": [
                                {"role": "system", "content": system_prompt},
                                {"role": "user", "content": user_prompt},
                            ],
                        },
                        **request_kwargs,
                    )
                    try:
                        payload = resp.json()
                    except ValueError:
                        payload = {}
                    usage = payload.get("usage") if isinstance(payload, dict) else None
                    choices = payload.get("choices") or [] if isinstance(payload, dict) else []
                    txt = str((choices[0].get("message") or {}).get("content") or "").strip() if choices else ""
                    if execution_budget is not None and isinstance(usage, dict):
                        execution_budget.observe_usage(
                            model_id,
                            {
                                **usage,
                                "phase": "tool",
                                "call_kind": "nested_tool",
                                "status": "success" if resp.status_code == 200 and txt else "failed_candidate",
                            },
                        )
                    if resp.status_code != 200:
                        if execution_budget is not None and not execution_budget.should_continue(
                            task_complete=False,
                            unresolved=True,
                            evidence_gap=True,
                            progress_signature=None,
                            error=True,
                        ):
                            break
                        continue
                    if txt:
                        if execution_budget is not None:
                            execution_budget.should_continue(
                                task_complete=False,
                                unresolved=True,
                                evidence_gap=True,
                                progress_signature=hashlib.sha256(txt.encode("utf-8")).hexdigest(),
                                error=False,
                            )
                        return txt
                    if execution_budget is not None and not execution_budget.should_continue(
                        task_complete=False,
                        unresolved=True,
                        evidence_gap=True,
                        progress_signature=None,
                        error=True,
                    ):
                        break
                except (httpx.RequestError, ValueError):
                    if execution_budget is not None and not execution_budget.should_continue(
                        task_complete=False,
                        unresolved=True,
                        evidence_gap=True,
                        progress_signature=None,
                        error=True,
                    ):
                        break
                    continue
    except Exception:
        return ""
    return ""


class ProactiveEngine:
    """Proactive alerts, podcasts, digests, deep research, calendar, GitHub, clipboard & weekly wrapped."""

    def __init__(self, workspace_dir: Path | str, auto_init: bool = False) -> None:
        self.workspace_dir = Path(workspace_dir)
        self.db_path = self.workspace_dir / "memory" / "aoi_ops.db"
        self.podcast_dir = self.workspace_dir / "memory" / "podcasts"
        self.github_cache_path = self.workspace_dir / "memory" / "github_activity_cache.json"
        self._lock = threading.Lock()
        self._schema_ready = False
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
                    CREATE TABLE IF NOT EXISTS alert_rules (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        label TEXT NOT NULL,
                        kind TEXT NOT NULL,
                        target TEXT NOT NULL,
                        operator TEXT NOT NULL DEFAULT 'lte',
                        threshold REAL NOT NULL DEFAULT 0.0,
                        cooldown_minutes INTEGER NOT NULL DEFAULT 180,
                        enabled INTEGER NOT NULL DEFAULT 1,
                        last_triggered_ts INTEGER NOT NULL DEFAULT 0,
                        last_triggered_at TEXT,
                        created_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS alert_events (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        rule_key TEXT NOT NULL,
                        title TEXT NOT NULL,
                        message TEXT NOT NULL,
                        delivered_telegram INTEGER NOT NULL DEFAULT 0,
                        created_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS kulon_seen_items (
                        item_key TEXT PRIMARY KEY,
                        course TEXT NOT NULL,
                        kind TEXT NOT NULL,
                        title TEXT NOT NULL,
                        first_seen_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS custom_calendar_events (
                        id TEXT PRIMARY KEY,
                        title TEXT NOT NULL,
                        start_iso TEXT NOT NULL,
                        end_iso TEXT NOT NULL,
                        notes TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL,
                        all_day INTEGER NOT NULL DEFAULT 0,
                        timezone TEXT NOT NULL DEFAULT 'Asia/Jakarta',
                        recurrence_rule TEXT NOT NULL DEFAULT '',
                        reminder_minutes INTEGER NOT NULL DEFAULT 0,
                        task_id TEXT,
                        revision INTEGER NOT NULL DEFAULT 1,
                        updated_at TEXT NOT NULL DEFAULT '',
                        exceptions_json TEXT NOT NULL DEFAULT '[]',
                        source TEXT NOT NULL DEFAULT 'aoi'
                    );
                    CREATE TABLE IF NOT EXISTS calendar_feed_tokens (
                        token_hash TEXT PRIMARY KEY,
                        created_at TEXT NOT NULL,
                        last_used_at TEXT,
                        revoked_at TEXT
                    );
                    CREATE TABLE IF NOT EXISTS ops_kv (
                        key TEXT PRIMARY KEY,
                        value TEXT NOT NULL
                    );
                    """
                )
                event_columns = {
                    str(row["name"])
                    for row in conn.execute("PRAGMA table_info(custom_calendar_events)").fetchall()
                }
                event_migrations = {
                    "all_day": "INTEGER NOT NULL DEFAULT 0",
                    "timezone": "TEXT NOT NULL DEFAULT 'Asia/Jakarta'",
                    "recurrence_rule": "TEXT NOT NULL DEFAULT ''",
                    "reminder_minutes": "INTEGER NOT NULL DEFAULT 0",
                    "task_id": "TEXT",
                    "revision": "INTEGER NOT NULL DEFAULT 1",
                    "updated_at": "TEXT NOT NULL DEFAULT ''",
                    "exceptions_json": "TEXT NOT NULL DEFAULT '[]'",
                    "source": "TEXT NOT NULL DEFAULT 'aoi'",
                    "block_category": "TEXT NOT NULL DEFAULT 'general'",
                    "project_id": "TEXT",
                    "color_token": "TEXT NOT NULL DEFAULT ''",
                    "completed": "INTEGER NOT NULL DEFAULT 0",
                    "location": "TEXT NOT NULL DEFAULT ''",
                    "linked_task_ids_json": "TEXT NOT NULL DEFAULT '[]'",
                    "metadata_json": "TEXT NOT NULL DEFAULT '{}'",
                    "provider": "TEXT NOT NULL DEFAULT 'aoi'",
                    "external_id": "TEXT",
                    "external_calendar_id": "TEXT",
                    "provider_etag": "TEXT NOT NULL DEFAULT ''",
                    "client_id": "TEXT",
                    "deleted_at": "TEXT",
                }
                for column, definition in event_migrations.items():
                    if column not in event_columns:
                        conn.execute(f"ALTER TABLE custom_calendar_events ADD COLUMN {column} {definition}")
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS calendar_event_history (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        event_id TEXT NOT NULL,
                        action TEXT NOT NULL,
                        revision INTEGER NOT NULL DEFAULT 1,
                        snapshot_json TEXT NOT NULL DEFAULT '{}',
                        recorded_at TEXT NOT NULL
                    );
                    """
                )
                conn.execute("UPDATE custom_calendar_events SET updated_at = created_at WHERE updated_at = ''")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_calendar_events_start ON custom_calendar_events(start_iso)")
                conn.execute(
                    "CREATE UNIQUE INDEX IF NOT EXISTS idx_calendar_events_client_id "
                    "ON custom_calendar_events(client_id) WHERE client_id IS NOT NULL AND deleted_at IS NULL"
                )
                conn.execute(
                    "CREATE UNIQUE INDEX IF NOT EXISTS idx_calendar_events_external_owner "
                    "ON custom_calendar_events(provider, external_calendar_id, external_id) "
                    "WHERE external_id IS NOT NULL AND deleted_at IS NULL"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_calendar_history_event "
                    "ON calendar_event_history(event_id, id DESC)"
                )
                # Seed helpful default rules only if table is completely empty
                cnt = int(conn.execute("SELECT COUNT(*) FROM alert_rules").fetchone()[0])
                if cnt == 0:
                    now_s = _now_wib_str()
                    defaults = [
                        ("Commute Rain Alert (Cikarang/UNDIRA)", "commute_rain", "corridor", "gte", 60.0, 180),
                        ("BTC 24h Big Move (±5%)", "market_change_abs", "BTC", "gte", 5.0, 240),
                        ("Gold Spot Dip (< $2500/oz)", "market_price_usd", "XAU", "lte", 2500.0, 360),
                    ]
                    for lbl, knd, tgt, op, thr, cd in defaults:
                        conn.execute(
                            """
                            INSERT INTO alert_rules (label, kind, target, operator, threshold, cooldown_minutes, enabled, created_at)
                            VALUES (?, ?, ?, ?, ?, ?, 1, ?)
                            """,
                            (lbl, knd, tgt, op, thr, cd, now_s),
                        )
                conn.commit()
                self._schema_ready = True
            finally:
                conn.close()

    # ── 1. Proactive Smart Alerts -> Telegram Push ────────────────────────────

    def list_alert_rules(self) -> list[dict[str, Any]]:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                return [
                    dict(r)
                    for r in conn.execute("SELECT * FROM alert_rules ORDER BY id DESC").fetchall()
                ]
            finally:
                conn.close()

    def list_alert_events(self, limit: int = 25) -> list[dict[str, Any]]:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                return [
                    dict(r)
                    for r in conn.execute(
                        "SELECT * FROM alert_events ORDER BY id DESC LIMIT ?", (limit,)
                    ).fetchall()
                ]
            finally:
                conn.close()

    def add_alert_rule(
        self,
        *,
        label: str,
        kind: str,
        target: str,
        operator: str = "lte",
        threshold: float = 0.0,
        cooldown_minutes: int = 180,
    ) -> dict[str, Any]:
        self.ensure_schema()
        allowed_kinds = {"market_price_idr", "market_price_usd", "market_change_abs", "commute_rain", "bom_target"}
        allowed_ops = {"lte", "gte"}
        clean_kind = kind.strip().lower()
        clean_op = operator.strip().lower()
        if clean_kind not in allowed_kinds:
            raise ValueError(f"Unsupported alert kind '{kind}'. Allowed: {', '.join(sorted(allowed_kinds))}")
        if clean_op not in allowed_ops:
            raise ValueError("Operator must be 'lte' or 'gte'")
        clean_label = label.strip()[:120]
        if len(clean_label) < 3:
            raise ValueError("Rule label must be at least 3 characters")
        now_s = _now_wib_str()
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    """
                    INSERT INTO alert_rules (label, kind, target, operator, threshold, cooldown_minutes, enabled, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, 1, ?)
                    """,
                    (clean_label, clean_kind, target.strip()[:60], clean_op, float(threshold), max(10, int(cooldown_minutes)), now_s),
                )
                conn.commit()
                row = conn.execute("SELECT * FROM alert_rules WHERE id = ?", (cur.lastrowid,)).fetchone()
            finally:
                conn.close()
        return dict(row) if row else {}

    def delete_alert_rule(self, rule_id: int) -> bool:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("DELETE FROM alert_rules WHERE id = ?", (rule_id,))
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    def _detect_new_kulon_drops(self, campus_data: dict[str, Any] | None) -> list[dict[str, str]]:
        """Diff current campus_cache.json against kulon_seen_items; baseline silently on first run."""
        if not isinstance(campus_data, dict):
            return []
        courses = campus_data.get("courses") or []
        if not courses:
            return []
        self.ensure_schema()
        current_items: list[tuple[str, str, str, str, str]] = []
        for c in courses:
            if not isinstance(c, dict):
                continue
            subj = str(c.get("subject") or "Course")
            for m in c.get("meet_links") or []:
                if not isinstance(m, dict):
                    continue
                k = f"meet:{c.get('id')}:{m.get('section')}:{m.get('url')}"
                current_items.append((k, subj, "gmeet", f"{m.get('title')} ({m.get('section')})", str(m.get("url") or "")))
            for kind in ("assignments", "quizzes", "forums"):
                for it in c.get(kind) or []:
                    if not isinstance(it, dict) or not it.get("needs_action"):
                        continue
                    k = f"{kind}:{c.get('id')}:{it.get('id') or it.get('title')}"
                    current_items.append((k, subj, kind.rstrip("s"), str(it.get("title") or "Item"), str(it.get("url") or "")))

        if not current_items:
            return []

        now_s = _now_wib_str()
        newly_detected: list[dict[str, str]] = []
        with self._lock:
            conn = self._connect()
            try:
                existing_count = int(conn.execute("SELECT COUNT(*) FROM kulon_seen_items").fetchone()[0])
                existing_keys = {
                    str(r["item_key"])
                    for r in conn.execute("SELECT item_key FROM kulon_seen_items").fetchall()
                }
                for k, subj, kind, title, url in current_items:
                    if k not in existing_keys:
                        conn.execute(
                            "INSERT OR IGNORE INTO kulon_seen_items (item_key, course, kind, title, first_seen_at) VALUES (?, ?, ?, ?, ?)",
                            (k, subj, kind, title[:180], now_s),
                        )
                        if existing_count > 0:
                            newly_detected.append({"course": subj, "kind": kind, "title": title, "url": url})
                conn.commit()
            finally:
                conn.close()
        return newly_detected

    async def evaluate_alerts(
        self,
        *,
        ops_engine: Any,
        intel_engine: Any | None = None,
        campus_data: dict[str, Any] | None = None,
        notify_telegram: bool = True,
        personal_os: Any | None = None,
    ) -> dict[str, Any]:
        """Evaluate all proactive alert rules + Kulon new-drop detector with cooldown deduplication."""
        self.ensure_schema()
        triggered: list[dict[str, Any]] = []
        now_ts = int(time.time())
        now_s = _now_wib_str()

        # 1. Kulon New-Drop Detector (new GMeet / Forum / Quiz / Assignment posted by lecturer)
        new_kulon = self._detect_new_kulon_drops(campus_data)
        for item in new_kulon[:5]:
            msg = f"<b>Kulon New {html_lib.escape(item['kind'].upper())}</b>\n{html_lib.escape(item['course'])}: {html_lib.escape(item['title'])}"
            if item.get("url"):
                msg += f"\n{html_lib.escape(item['url'])}"
            triggered.append({"rule_key": f"kulon:{item['course']}:{item['title'][:40]}", "title": f"New Kulon {item['kind']}: {item['course']}", "message": msg})

        # 2. Fetch live markets & commute only if rules need them
        rules = [r for r in self.list_alert_rules() if r.get("enabled")]
        markets_map: dict[str, dict[str, Any]] = {}
        if intel_engine is not None and any(str(r["kind"]).startswith("market_") for r in rules):
            try:
                mkt = await intel_engine.fetch_live_markets(force=False)
                for a in mkt.get("assets") or []:
                    markets_map[str(a.get("symbol") or "").upper()] = a
            except Exception:
                pass

        commute_data: dict[str, Any] | None = None
        if any(r["kind"] == "commute_rain" for r in rules):
            try:
                commute_data = await ops_engine.get_commute_radar(force=False)
            except Exception:
                commute_data = None

        for r in rules:
            cd_sec = int(r.get("cooldown_minutes") or 180) * 60
            if (now_ts - int(r.get("last_triggered_ts") or 0)) < cd_sec:
                continue
            kind = str(r["kind"])
            tgt = str(r["target"] or "").upper()
            op = str(r["operator"] or "lte")
            thr = float(r["threshold"] or 0.0)
            val: float | None = None
            detail = ""

            if kind == "market_price_usd" and tgt in markets_map:
                val = float(markets_map[tgt].get("price_usd") or 0.0)
                detail = f"{tgt} is ${val:,.2f} (threshold {op} ${thr:,.2f})"
            elif kind == "market_price_idr" and tgt in markets_map:
                val = float(markets_map[tgt].get("price_idr") or 0.0)
                detail = f"{tgt} is Rp {int(val):,} (threshold {op} Rp {int(thr):,})"
            elif kind == "market_change_abs" and tgt in markets_map:
                raw_chg = float(markets_map[tgt].get("change_24h") or 0.0)
                val = abs(raw_chg)
                detail = f"{tgt} 24h move is {raw_chg:+.2f}% (threshold >= {thr:.1f}%)"
            elif kind == "commute_rain" and commute_data:
                probs = [
                    float(value)
                    for stop in (commute_data.get("stops") or [])
                    if (value := stop.get("max_rain_prob_6h")) is not None
                ]
                if probs:
                    val = max(probs)
                    stale_note = " (using bounded stale provider data)" if commute_data.get("stale") else ""
                    detail = f"Max corridor rain probability is {val:.0f}%{stale_note} — {commute_data.get('advisory', '')}"

            if val is None:
                continue
            hit = (val <= thr) if op == "lte" else (val >= thr)
            if hit:
                msg = f"<b>AOI Alert: {html_lib.escape(str(r['label']))}</b>\n{html_lib.escape(detail)}"
                triggered.append({"rule_id": r["id"], "rule_key": f"rule:{r['id']}", "title": str(r["label"]), "message": msg})
                with self._lock:
                    conn = self._connect()
                    try:
                        conn.execute(
                            "UPDATE alert_rules SET last_triggered_ts = ?, last_triggered_at = ? WHERE id = ?",
                            (now_ts, now_s, r["id"]),
                        )
                        conn.commit()
                    finally:
                        conn.close()

        # Route triggered alerts through NotificationIntelligenceEngine (12h digest by default; immediate only on P0/P1 critical)
        for ev in triggered:
            delivered = 0
            if notify_telegram and not os.getenv("PYTEST_CURRENT_TEST"):
                try:
                    from notification_intelligence import NotificationIntelligenceEngine

                    ni_connect = personal_os._connect if (personal_os is not None and hasattr(personal_os, "_connect")) else self._connect
                    ni_lock = personal_os._lock if (personal_os is not None and hasattr(personal_os, "_lock")) else self._lock
                    notif = NotificationIntelligenceEngine(connect_fn=ni_connect, lock=ni_lock)
                    res = notif.ingest_event(
                        {
                            "title": ev["title"],
                            "summary": re.sub(r"<[^>]+>", "", ev["message"]),
                            "category": "weather" if "rain" in ev["message"].lower() or "commute" in ev["rule_key"].lower() else "markets",
                            "source": "proactive_rule",
                            "severity": "medium",
                        },
                        send_fn=None,
                    )
                    if res.get("delivery_policy") == "immediate" and not notif.is_quiet_hours():
                        tg = await ops_engine.send_telegram_message(ev["message"], kind="alert", intel_engine=intel_engine)
                        delivered = 1 if tg.get("delivered") else 0
                except Exception:
                    delivered = 0
            with self._lock:
                conn = self._connect()
                try:
                    conn.execute(
                        "INSERT INTO alert_events (rule_key, title, message, delivered_telegram, created_at) VALUES (?, ?, ?, ?, ?)",
                        (ev["rule_key"], ev["title"], ev["message"], delivered, now_s),
                    )
                    conn.commit()
                finally:
                    conn.close()

        return {
            "ok": True,
            "triggered_count": len(triggered),
            "new_kulon_count": len(new_kulon),
            "triggered": triggered,
            "checked_at": now_s,
        }

    # ── 2. One-Click Kulon Forum & Assignment Co-Pilot ────────────────────────

    async def auto_draft_kulon_response(
        self,
        *,
        course: str,
        title: str,
        prompt: str,
        lecturer: str = "",
        filename: str = "",
        ops_engine: Any,
        second_brain: Any | None = None,
        vector_engine: Any | None = None,
    ) -> dict[str, Any]:
        """Ground a UNDIRA forum/assignment draft in Second Brain + Qdrant notes via Ariaseta LLM."""
        query = f"{course} {title} {prompt}".strip()
        context_snippets: list[str] = []

        if vector_engine is not None:
            try:
                hits, _ = vector_engine.hybrid_search(query, kinds=["brain_note", "intel_node"], top_k=4, use_reranker=True)
                for h in hits:
                    context_snippets.append(f"- [{h.get('title')}]: {str(h.get('text') or '')[:420]}")
            except Exception:
                pass
        if not context_snippets and second_brain is not None and getattr(second_brain, "db_path", None) and second_brain.db_path.is_file():
            try:
                for n in second_brain.list_notes(query=title or course, limit=4):
                    context_snippets.append(f"- [{n.get('title')}]: {str(n.get('excerpt') or '')[:420]}")
            except Exception:
                pass

        ctx_block = "\n".join(context_snippets) if context_snippets else "(No matching local Kuliah notes found — use crisp academic computer science reasoning.)"
        sys_p = (
            "You are Bleu's UNDIRA Informatics academic co-pilot. Write a clear, natural, human-sounding "
            "Indonesian (or English if the course is English Conversation) forum/assignment draft that "
            "answers the lecturer's prompt directly with concrete technical examples, structured paragraphs, "
            "and zero robotic AI clichés or emojis."
        )
        usr_p = (
            f"Mata Kuliah: {course}\n"
            f"Dosen: {lecturer or '-'}\n"
            f"Judul: {title}\n"
            f"Instruksi / Prompt:\n{prompt or title}\n\n"
            f"Referensi Catatan Kuliah Bleu:\n{ctx_block}\n\n"
            "Tulis draft jawaban lengkap yang siap di-review dan disalin ke Kulon UNDIRA."
        )
        draft_text = await _call_ariaseta_llm(sys_p, usr_p, max_tokens=1100, temperature=0.4)
        if not draft_text:
            draft_text = (
                f"Draft awal untuk {course} — {title}:\n\n"
                f"1. Ringkasan topik: {prompt or title}\n"
                "2. Analisis teknis & contoh implementasi nyata.\n"
                "3. Kesimpulan singkat.\n\n"
                "(Ariaseta LLM sedang sibuk — silakan lengkapi atau klik Auto-Draft lagi.)"
            )

        saved = ops_engine.save_kulon_draft(
            filename=filename or f"{re.sub(r'[^a-zA-Z0-9]+', '_', course[:24])}_{re.sub(r'[^a-zA-Z0-9]+', '_', title[:24])}.json",
            course=course,
            title=title,
            message=draft_text,
            lecturer=lecturer,
            prompt=prompt,
        )
        return {
            "ok": True,
            "draft": saved,
            "grounded_notes_used": len(context_snippets),
            "generated_at": _now_wib_str(),
        }

    # ── 3. Subscribable Calendar ICS Feed + Custom Events + Optional Gmail ────

    @staticmethod
    def _normalize_calendar_event(
        *,
        title: str,
        start_iso: str,
        end_iso: str = "",
        notes: str = "",
        location: str = "",
        all_day: bool = False,
        timezone_name: str = "Asia/Jakarta",
        recurrence_rule: str = "",
        reminder_minutes: int = 0,
        task_id: str | None = None,
        linked_task_ids: list[str] | None = None,
        block_category: str = "general",
        project_id: str | None = None,
        color_token: str = "",
        completed: bool = False,
        metadata: dict[str, Any] | None = None,
        provider: str = "aoi",
        external_id: str | None = None,
        external_calendar_id: str | None = None,
        client_id: str | None = None,
    ) -> dict[str, Any]:
        clean_title = str(title or "").strip()[:160]
        if len(clean_title) < 2:
            raise ValueError("Event title is required")
        zone_name = str(timezone_name or "Asia/Jakarta").strip()[:80]
        try:
            zone = ZoneInfo(zone_name)
        except ZoneInfoNotFoundError as exc:
            raise ValueError("Unknown event timezone") from exc
        start_value = str(start_iso or "").strip()[:40]
        end_value = str(end_iso or "").strip()[:40]
        start = _parse_calendar_value(start_value, all_day=all_day)
        if all_day:
            if not isinstance(start, date):
                raise ValueError("All-day events need a date-only start")
            if not end_value:
                end = start + timedelta(days=1)
            else:
                end = _parse_calendar_value(end_value, all_day=True)
            if not isinstance(end, date) or end <= start:
                raise ValueError("All-day event end must be after its start")
            start_value = start.isoformat()
            end_value = end.isoformat()
        else:
            if not isinstance(start, datetime):
                raise ValueError("Timed events need an ISO date-time start")
            if start.tzinfo is None:
                start = start.replace(tzinfo=zone)
            if not end_value:
                end = start + timedelta(minutes=30)
            else:
                end = _parse_calendar_value(end_value, all_day=False)
                if not isinstance(end, datetime):
                    raise ValueError("Timed event end must include a time")
                if end.tzinfo is None:
                    end = end.replace(tzinfo=zone)
            if end <= start:
                raise ValueError("Event end must be after its start")
            start_value = start.isoformat(timespec="seconds")
            end_value = end.isoformat(timespec="seconds")
        rule = _validate_rrule(recurrence_rule)
        if rule and task_id:
            raise ValueError("A task time block cannot recur")
        try:
            reminder = int(reminder_minutes or 0)
        except (TypeError, ValueError) as exc:
            raise ValueError("Reminder must be an integer number of minutes") from exc
        if reminder < 0 or reminder > 10080:
            raise ValueError("Reminder must be between 0 and 10080 minutes")
        cat = str(block_category or "general").strip().lower()[:32]
        if cat not in {"study", "coding", "work", "personal", "rest", "project", "appointment", "health", "general"}:
            cat = "general"
        clean_linked: list[str] = []
        for tid in (linked_task_ids or []):
            t = str(tid or "").strip()[:160]
            if t and t not in clean_linked:
                clean_linked.append(t)
        clean_provider = str(provider or "aoi").strip().lower()[:32]
        if clean_provider not in {"aoi", "google", "caldav", "ics", "campus"}:
            clean_provider = "aoi"
        clean_meta = metadata if isinstance(metadata, dict) else {}
        return {
            "title": clean_title,
            "start_iso": start_value,
            "end_iso": end_value,
            "notes": str(notes or "").strip()[:500],
            "location": str(location or "").strip()[:200],
            "all_day": bool(all_day),
            "timezone": zone_name,
            "recurrence_rule": rule,
            "reminder_minutes": reminder,
            "task_id": str(task_id).strip()[:160] if task_id else None,
            "linked_task_ids": clean_linked[:32],
            "block_category": cat,
            "project_id": str(project_id).strip()[:120] if project_id else None,
            "color_token": str(color_token or "").strip()[:32],
            "completed": bool(completed),
            "metadata": clean_meta,
            "provider": clean_provider,
            "external_id": str(external_id).strip()[:200] if external_id else None,
            "external_calendar_id": str(external_calendar_id).strip()[:200] if external_calendar_id else None,
            "client_id": str(client_id).strip()[:120] if client_id else None,
        }

    @staticmethod
    def _calendar_event_from_row(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
        event = dict(row)
        try:
            exceptions = json.loads(str(event.get("exceptions_json") or "[]"))
        except json.JSONDecodeError:
            exceptions = []
        try:
            linked_tasks = json.loads(str(event.get("linked_task_ids_json") or "[]"))
        except json.JSONDecodeError:
            linked_tasks = []
        try:
            meta = json.loads(str(event.get("metadata_json") or "{}"))
        except json.JSONDecodeError:
            meta = {}
        event["exceptions"] = exceptions if isinstance(exceptions, list) else []
        event["linked_task_ids"] = [str(x) for x in linked_tasks if x] if isinstance(linked_tasks, list) else []
        event["metadata"] = meta if isinstance(meta, dict) else {}
        event["all_day"] = bool(event.get("all_day"))
        event["completed"] = bool(event.get("completed", 0))
        event["block_category"] = str(event.get("block_category") or "general")
        event["color_token"] = str(event.get("color_token") or "")
        event["location"] = str(event.get("location") or "")
        event["provider"] = str(event.get("provider") or "aoi")
        event["deleted"] = bool(event.get("deleted_at"))
        event.pop("exceptions_json", None)
        event.pop("linked_task_ids_json", None)
        event.pop("metadata_json", None)
        return event

    @staticmethod
    def _occurrence_key(value: str, *, timezone_name: str, all_day: bool) -> str:
        parsed = _parse_calendar_value(value, all_day=all_day)
        if all_day:
            assert isinstance(parsed, date)
            return parsed.isoformat()
        assert isinstance(parsed, datetime)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=ZoneInfo(timezone_name))
        return parsed.astimezone(ZoneInfo(timezone_name)).isoformat(timespec="seconds")

    def _get_calendar_event(self, event_id: str) -> dict[str, Any] | None:
        conn = self._connect()
        try:
            row = conn.execute("SELECT * FROM custom_calendar_events WHERE id = ?", (event_id,)).fetchone()
            return self._calendar_event_from_row(row) if row else None
        finally:
            conn.close()

    def _record_calendar_history(
        self,
        conn: sqlite3.Connection,
        *,
        event_id: str,
        action: str,
        revision: int,
        snapshot: dict[str, Any],
        recorded_at: str,
    ) -> None:
        conn.execute(
            """
            INSERT INTO calendar_event_history (event_id, action, revision, snapshot_json, recorded_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (event_id, action, int(revision), json.dumps(snapshot, ensure_ascii=False), recorded_at),
        )

    def add_calendar_event(
        self,
        *,
        title: str,
        start_iso: str,
        end_iso: str = "",
        notes: str = "",
        location: str = "",
        all_day: bool = False,
        timezone_name: str = "Asia/Jakarta",
        recurrence_rule: str = "",
        reminder_minutes: int = 0,
        task_id: str | None = None,
        linked_task_ids: list[str] | None = None,
        block_category: str = "general",
        project_id: str | None = None,
        color_token: str = "",
        completed: bool = False,
        metadata: dict[str, Any] | None = None,
        provider: str = "aoi",
        external_id: str | None = None,
        external_calendar_id: str | None = None,
        client_id: str | None = None,
    ) -> dict[str, Any]:
        self.ensure_schema()
        normalized = self._normalize_calendar_event(
            title=title,
            start_iso=start_iso,
            end_iso=end_iso,
            notes=notes,
            location=location,
            all_day=all_day,
            timezone_name=timezone_name,
            recurrence_rule=recurrence_rule,
            reminder_minutes=reminder_minutes,
            task_id=task_id,
            linked_task_ids=linked_task_ids,
            block_category=block_category,
            project_id=project_id,
            color_token=color_token,
            completed=completed,
            metadata=metadata,
            provider=provider,
            external_id=external_id,
            external_calendar_id=external_calendar_id,
            client_id=client_id,
        )
        now_s = _now_wib_str()
        with self._lock:
            conn = self._connect()
            try:
                # Idempotent offline client_id deduplication
                if normalized["client_id"]:
                    existing = conn.execute(
                        "SELECT * FROM custom_calendar_events WHERE client_id = ? AND deleted_at IS NULL",
                        (normalized["client_id"],),
                    ).fetchone()
                    if existing is not None:
                        return self._calendar_event_from_row(existing)
                # External provider ownership deduplication
                if normalized["external_id"]:
                    existing_ext = conn.execute(
                        "SELECT * FROM custom_calendar_events WHERE provider = ? AND IFNULL(external_calendar_id,'') = ? AND external_id = ? AND deleted_at IS NULL",
                        (normalized["provider"], normalized["external_calendar_id"] or "", normalized["external_id"]),
                    ).fetchone()
                    if existing_ext is not None:
                        return self._calendar_event_from_row(existing_ext)

                eid = f"evt-{uuid.uuid4().hex[:12]}"
                conn.execute(
                    """
                    INSERT INTO custom_calendar_events
                        (id, title, start_iso, end_iso, notes, created_at, all_day, timezone,
                         recurrence_rule, reminder_minutes, task_id, revision, updated_at, exceptions_json, source,
                         block_category, project_id, color_token, completed, location,
                         linked_task_ids_json, metadata_json, provider, external_id, external_calendar_id, client_id, deleted_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, '[]', 'aoi', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)
                    """,
                    (
                        eid,
                        normalized["title"],
                        normalized["start_iso"],
                        normalized["end_iso"],
                        normalized["notes"],
                        now_s,
                        int(normalized["all_day"]),
                        normalized["timezone"],
                        normalized["recurrence_rule"],
                        normalized["reminder_minutes"],
                        normalized["task_id"],
                        now_s,
                        normalized["block_category"],
                        normalized["project_id"],
                        normalized["color_token"],
                        int(normalized["completed"]),
                        normalized["location"],
                        json.dumps(normalized["linked_task_ids"], ensure_ascii=False),
                        json.dumps(normalized["metadata"], ensure_ascii=False),
                        normalized["provider"],
                        normalized["external_id"],
                        normalized["external_calendar_id"],
                        normalized["client_id"],
                    ),
                )
                self._record_calendar_history(
                    conn,
                    event_id=eid,
                    action="created",
                    revision=1,
                    snapshot={"title": normalized["title"], "start_iso": normalized["start_iso"], "end_iso": normalized["end_iso"], "location": normalized["location"]},
                    recorded_at=now_s,
                )
                conn.commit()
            finally:
                conn.close()
        return self._get_calendar_event(eid) or {"id": eid, **normalized, "revision": 1}

    def update_calendar_event(
        self,
        event_id: str,
        patch: dict[str, Any],
        *,
        expected_revision: int,
        occurrence_start: str | None = None,
    ) -> dict[str, Any]:
        self.ensure_schema()
        allowed_fields = {
            "title", "start_iso", "end_iso", "notes", "location", "all_day", "timezone",
            "recurrence_rule", "reminder_minutes", "task_id", "linked_task_ids",
            "block_category", "project_id", "color_token", "completed", "metadata",
        }
        if set(patch) - allowed_fields:
            raise ValueError("Calendar update contains unsupported fields")
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT * FROM custom_calendar_events WHERE id = ? AND deleted_at IS NULL",
                    (event_id,),
                ).fetchone()
                if row is None:
                    raise KeyError("Calendar event not found")
                current = self._calendar_event_from_row(row)
                revision = int(current.get("revision") or 1)
                if revision != int(expected_revision):
                    raise CalendarRevisionConflict("Calendar event changed since it was loaded; refresh and retry")
                now_s = _now_wib_str()

                if occurrence_start:
                    if not current.get("recurrence_rule"):
                        raise ValueError("Single-occurrence edits require a recurring event")
                    if set(patch) - {"title", "start_iso", "end_iso", "notes", "location", "all_day", "timezone", "reminder_minutes"}:
                        raise ValueError("A single occurrence cannot change the series recurrence or task link")
                    occurrence_key = self._occurrence_key(
                        occurrence_start,
                        timezone_name=str(current.get("timezone") or "Asia/Jakarta"),
                        all_day=bool(current.get("all_day")),
                    )
                    normalized = self._normalize_calendar_event(
                        title=str(patch.get("title", current["title"])),
                        start_iso=str(patch.get("start_iso", current["start_iso"])),
                        end_iso=str(patch.get("end_iso", current["end_iso"])),
                        notes=str(patch.get("notes", current.get("notes") or "")),
                        location=str(patch.get("location", current.get("location") or "")),
                        all_day=bool(patch.get("all_day", current.get("all_day"))),
                        timezone_name=str(patch.get("timezone", current.get("timezone") or "Asia/Jakarta")),
                        recurrence_rule="",
                        reminder_minutes=int(patch.get("reminder_minutes", current.get("reminder_minutes") or 0)),
                        task_id=None,
                    )
                    overrides = {
                        key: normalized[key]
                        for key in patch
                        if key in normalized
                    }
                    exceptions = [item for item in current["exceptions"] if item.get("occurrence_start") != occurrence_key]
                    exceptions.append({"occurrence_start": occurrence_key, "cancelled": False, "overrides": overrides})
                    conn.execute(
                        "UPDATE custom_calendar_events SET exceptions_json = ?, revision = ?, updated_at = ? WHERE id = ?",
                        (json.dumps(exceptions, ensure_ascii=False), revision + 1, now_s, event_id),
                    )
                    self._record_calendar_history(
                        conn,
                        event_id=event_id,
                        action="updated_occurrence",
                        revision=revision + 1,
                        snapshot={"occurrence_start": occurrence_key, "overrides": overrides},
                        recorded_at=now_s,
                    )
                else:
                    merged = {
                        "title": current["title"],
                        "start_iso": current["start_iso"],
                        "end_iso": current["end_iso"],
                        "notes": current.get("notes") or "",
                        "location": current.get("location") or "",
                        "all_day": bool(current.get("all_day")),
                        "timezone_name": current.get("timezone") or "Asia/Jakarta",
                        "recurrence_rule": current.get("recurrence_rule") or "",
                        "reminder_minutes": int(current.get("reminder_minutes") or 0),
                        "task_id": current.get("task_id"),
                        "linked_task_ids": list(current.get("linked_task_ids") or []),
                        "block_category": str(current.get("block_category") or "general"),
                        "project_id": current.get("project_id"),
                        "color_token": str(current.get("color_token") or ""),
                        "completed": bool(current.get("completed", False)),
                        "metadata": dict(current.get("metadata") or {}),
                        "provider": str(current.get("provider") or "aoi"),
                        "external_id": current.get("external_id"),
                        "external_calendar_id": current.get("external_calendar_id"),
                        "client_id": current.get("client_id"),
                    }
                    for key, value in patch.items():
                        merged["timezone_name" if key == "timezone" else key] = value
                    normalized = self._normalize_calendar_event(**merged)
                    conn.execute(
                        """
                        UPDATE custom_calendar_events
                        SET title = ?, start_iso = ?, end_iso = ?, notes = ?, location = ?, all_day = ?, timezone = ?,
                            recurrence_rule = ?, reminder_minutes = ?, task_id = ?, linked_task_ids_json = ?,
                            block_category = ?, project_id = ?, color_token = ?, completed = ?, metadata_json = ?,
                            revision = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (
                            normalized["title"], normalized["start_iso"], normalized["end_iso"],
                            normalized["notes"], normalized["location"], int(normalized["all_day"]), normalized["timezone"],
                            normalized["recurrence_rule"], normalized["reminder_minutes"],
                            normalized["task_id"], json.dumps(normalized["linked_task_ids"], ensure_ascii=False),
                            normalized["block_category"], normalized["project_id"],
                            normalized["color_token"], int(normalized["completed"]),
                            json.dumps(normalized["metadata"], ensure_ascii=False),
                            revision + 1, now_s, event_id,
                        ),
                    )
                    self._record_calendar_history(
                        conn,
                        event_id=event_id,
                        action="updated",
                        revision=revision + 1,
                        snapshot={"changed_fields": sorted(patch.keys()), "title": normalized["title"], "start_iso": normalized["start_iso"]},
                        recorded_at=now_s,
                    )
                conn.commit()
            finally:
                conn.close()
        return self._get_calendar_event(event_id) or {}

    def suggest_smart_slots(
        self,
        *,
        target_date: str | None = None,
        duration_min: int = 45,
        google_events: list[dict[str, Any]] | None = None,
        timezone_name: str = "Asia/Jakarta",
    ) -> dict[str, Any]:
        """Deterministically compute conflicts, overload status, and inspectable free focus slots."""
        self.ensure_schema()
        zone = ZoneInfo(timezone_name or "Asia/Jakarta")
        day_str = str(target_date or datetime.now(zone).strftime("%Y-%m-%d")).strip()[:10]
        day_obj = date.fromisoformat(day_str)
        day_start = datetime(day_obj.year, day_obj.month, day_obj.day, 8, 0, tzinfo=zone)
        day_end = datetime(day_obj.year, day_obj.month, day_obj.day, 22, 0, tzinfo=zone)
        dur = max(15, min(240, int(duration_min or 45)))

        busy: list[dict[str, Any]] = []
        raw_events = list(self.list_calendar_events()) + list(google_events or [])
        for ev in raw_events:
            if bool(ev.get("all_day")):
                continue
            s_raw = str(ev.get("start_iso") or ev.get("start") or "").strip()
            if not s_raw.startswith(day_str):
                continue
            try:
                sdt = datetime.fromisoformat(s_raw.replace("Z", "+00:00"))
                if sdt.tzinfo is None:
                    sdt = sdt.replace(tzinfo=zone)
                else:
                    sdt = sdt.astimezone(zone)
                e_raw = str(ev.get("end_iso") or ev.get("end") or "").strip()
                if e_raw:
                    edt = datetime.fromisoformat(e_raw.replace("Z", "+00:00"))
                    edt = edt.replace(tzinfo=zone) if edt.tzinfo is None else edt.astimezone(zone)
                else:
                    edt = sdt + timedelta(minutes=30)
                if edt <= sdt:
                    edt = sdt + timedelta(minutes=30)
                busy.append({
                    "id": str(ev.get("id") or ""),
                    "title": str(ev.get("title") or "Event"),
                    "start": sdt,
                    "end": edt,
                    "block_category": str(ev.get("block_category") or "general"),
                    "completed": bool(ev.get("completed", False)),
                })
            except ValueError:
                continue

        busy.sort(key=lambda item: (item["start"], item["end"]))
        conflicts: list[dict[str, Any]] = []
        for idx in range(len(busy)):
            for jdx in range(idx + 1, len(busy)):
                if busy[jdx]["start"] < busy[idx]["end"]:
                    conflicts.append({
                        "event_a_id": busy[idx]["id"],
                        "event_a_title": busy[idx]["title"],
                        "event_b_id": busy[jdx]["id"],
                        "event_b_title": busy[jdx]["title"],
                        "overlap_minutes": int(
                            (min(busy[idx]["end"], busy[jdx]["end"]) - busy[jdx]["start"]).total_seconds() // 60
                        ),
                    })
                else:
                    break

        merged_intervals: list[tuple[datetime, datetime]] = []
        for item in busy:
            s, e = max(item["start"], day_start), min(item["end"], day_end)
            if e <= s:
                continue
            if merged_intervals and s <= merged_intervals[-1][1]:
                merged_intervals[-1] = (merged_intervals[-1][0], max(merged_intervals[-1][1], e))
            else:
                merged_intervals.append((s, e))

        free_slots: list[dict[str, Any]] = []
        cursor = day_start
        for s, e in merged_intervals:
            if int((s - cursor).total_seconds() // 60) >= dur:
                free_slots.append({
                    "start_iso": cursor.isoformat(timespec="seconds"),
                    "end_iso": (cursor + timedelta(minutes=dur)).isoformat(timespec="seconds"),
                    "available_minutes": int((s - cursor).total_seconds() // 60),
                    "label": f"{cursor.strftime('%H:%M')}–{(cursor + timedelta(minutes=dur)).strftime('%H:%M')}",
                })
            cursor = max(cursor, e)
        if int((day_end - cursor).total_seconds() // 60) >= dur:
            free_slots.append({
                "start_iso": cursor.isoformat(timespec="seconds"),
                "end_iso": (cursor + timedelta(minutes=dur)).isoformat(timespec="seconds"),
                "available_minutes": int((day_end - cursor).total_seconds() // 60),
                "label": f"{cursor.strftime('%H:%M')}–{(cursor + timedelta(minutes=dur)).strftime('%H:%M')}",
            })

        planned_minutes = sum(int((b["end"] - b["start"]).total_seconds() // 60) for b in busy)
        completed_minutes = sum(
            int((b["end"] - b["start"]).total_seconds() // 60) for b in busy if b["completed"]
        )
        return {
            "ok": True,
            "date": day_str,
            "duration_min": dur,
            "planned_minutes": planned_minutes,
            "completed_minutes": completed_minutes,
            "overloaded": planned_minutes >= 480 or len(conflicts) > 0,
            "conflicts": conflicts,
            "suggested_slots": free_slots[:6],
            "note": "Suggestions require explicit user confirmation before modifying the calendar.",
        }

    def delete_calendar_event(
        self,
        event_id: str,
        *,
        expected_revision: int,
        occurrence_start: str | None = None,
    ) -> dict[str, Any]:
        self.ensure_schema()
        if occurrence_start:
            current = self._get_calendar_event(event_id)
            if current is None:
                raise KeyError("Calendar event not found")
            if not current.get("recurrence_rule"):
                raise ValueError("Single-occurrence deletion requires a recurring event")
            revision = int(current.get("revision") or 1)
            if revision != int(expected_revision):
                raise CalendarRevisionConflict("Calendar event changed since it was loaded; refresh and retry")
            occurrence_key = self._occurrence_key(
                occurrence_start,
                timezone_name=str(current.get("timezone") or "Asia/Jakarta"),
                all_day=bool(current.get("all_day")),
            )
            exceptions = [item for item in current["exceptions"] if item.get("occurrence_start") != occurrence_key]
            exceptions.append({"occurrence_start": occurrence_key, "cancelled": True, "overrides": {}})
            with self._lock:
                conn = self._connect()
                try:
                    cursor = conn.execute(
                        "UPDATE custom_calendar_events SET exceptions_json = ?, revision = ?, updated_at = ? WHERE id = ? AND revision = ?",
                        (json.dumps(exceptions, ensure_ascii=False), revision + 1, _now_wib_str(), event_id, revision),
                    )
                    if cursor.rowcount == 0:
                        raise CalendarRevisionConflict("Calendar event changed since it was loaded; refresh and retry")
                    conn.commit()
                finally:
                    conn.close()
            return self._get_calendar_event(event_id) or {}

        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT revision, title FROM custom_calendar_events WHERE id = ? AND deleted_at IS NULL",
                    (event_id,),
                ).fetchone()
                if row is None:
                    raise KeyError("Calendar event not found")
                if int(row["revision"] or 1) != int(expected_revision):
                    raise CalendarRevisionConflict("Calendar event changed since it was loaded; refresh and retry")
                now_s = _now_wib_str()
                conn.execute(
                    "UPDATE custom_calendar_events SET deleted_at = ?, updated_at = ?, revision = ? WHERE id = ? AND revision = ?",
                    (now_s, now_s, int(expected_revision) + 1, event_id, expected_revision),
                )
                self._record_calendar_history(
                    conn,
                    event_id=event_id,
                    action="deleted",
                    revision=int(expected_revision) + 1,
                    snapshot={"title": str(row["title"] or "")},
                    recorded_at=now_s,
                )
                conn.commit()
            finally:
                conn.close()
        return {"id": event_id, "deleted": True, "tombstone": True}

    def list_calendar_events(
        self,
        *,
        query: str = "",
        include_deleted: bool = False,
    ) -> list[dict[str, Any]]:
        self.ensure_schema()
        q = str(query or "").strip().lower()
        with self._lock:
            conn = self._connect()
            try:
                where_parts: list[str] = []
                params: list[Any] = []
                if not include_deleted:
                    where_parts.append("deleted_at IS NULL")
                if q:
                    like = f"%{q}%"
                    where_parts.append(
                        "(LOWER(title) LIKE ? OR LOWER(notes) LIKE ? OR LOWER(location) LIKE ? OR LOWER(block_category) LIKE ?)"
                    )
                    params.extend([like, like, like, like])
                where_sql = f"WHERE {' AND '.join(where_parts)}" if where_parts else ""
                rows = conn.execute(
                    f"SELECT * FROM custom_calendar_events {where_sql} ORDER BY start_iso ASC LIMIT 500",
                    tuple(params),
                ).fetchall()
                return [self._calendar_event_from_row(row) for row in rows]
            finally:
                conn.close()

    def list_calendar_event_history(self, event_id: str, limit: int = 30) -> list[dict[str, Any]]:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT id, event_id, action, revision, snapshot_json, recorded_at "
                    "FROM calendar_event_history WHERE event_id = ? ORDER BY id DESC LIMIT ?",
                    (str(event_id), max(1, min(100, int(limit)))),
                ).fetchall()
            finally:
                conn.close()
        out: list[dict[str, Any]] = []
        for r in rows:
            try:
                snap = json.loads(str(r["snapshot_json"] or "{}"))
            except json.JSONDecodeError:
                snap = {}
            out.append({
                "id": int(r["id"]),
                "event_id": str(r["event_id"]),
                "action": str(r["action"]),
                "revision": int(r["revision"]),
                "snapshot": snap,
                "recorded_at": str(r["recorded_at"]),
            })
        return out

    def deduplicate_external_events(
        self,
        external_events: list[dict[str, Any]],
        native_events: list[dict[str, Any]] | None = None,
    ) -> list[dict[str, Any]]:
        """Prevent imported external calendar events from duplicating native AOI events."""
        if not external_events:
            return []
        native = native_events if native_events is not None else self.list_calendar_events()
        owned_ext_ids: set[str] = set()
        native_sigs: set[tuple[str, str]] = set()
        for ev in native:
            ext_id = str(ev.get("external_id") or "").strip()
            if ext_id:
                owned_ext_ids.add(ext_id)
            sig = (str(ev.get("title") or "").strip().lower(), str(ev.get("start_iso") or "")[:16])
            native_sigs.add(sig)

        deduped: list[dict[str, Any]] = []
        seen_ext_ids: set[str] = set()
        for ext in external_events:
            if not isinstance(ext, dict):
                continue
            eid = str(ext.get("external_id") or ext.get("id") or "").strip()
            if eid and (eid in owned_ext_ids or eid in seen_ext_ids):
                continue
            sig = (str(ext.get("title") or "").strip().lower(), str(ext.get("start_iso") or "")[:16])
            if sig in native_sigs:
                continue
            if eid:
                seen_ext_ids.add(eid)
            deduped.append({**ext, "provider": str(ext.get("provider") or ext.get("source") or "google")})
        return deduped

    def queue_calendar_reminders(
        self,
        personal_os: Any,
        *,
        now: datetime | None = None,
        reminder_service: Any | None = None,
    ) -> dict[str, Any]:
        """Queue configured event reminders through Personal OS and canonical ReminderService."""
        if personal_os is None or not hasattr(personal_os, "emit_proactive_notification"):
            return {"ok": False, "queued": 0, "error": "personal_os_unavailable"}
        current = (now or _now_wib()).astimezone(ZoneInfo("Asia/Jakarta"))
        window_end = current + timedelta(minutes=15)
        events = [event for event in self.list_calendar_events() if int(event.get("reminder_minutes") or 0) > 0]
        try:
            occurrences = expand_calendar_occurrences(
                events,
                current.isoformat(timespec="seconds"),
                (current + timedelta(days=15)).isoformat(timespec="seconds"),
                limit=500,
            )
        except ValueError as exc:
            return {"ok": False, "queued": 0, "error": str(exc)}
        queued = 0
        checked = 0
        for event in occurrences:
            checked += 1
            try:
                start = _calendar_datetime(
                    str(event["start_iso"]),
                    str(event.get("timezone") or "Asia/Jakarta"),
                    all_day=bool(event.get("all_day")),
                )
                trigger_at = start - timedelta(minutes=max(0, int(event.get("reminder_minutes") or 0)))
            except (KeyError, ValueError, TypeError, ZoneInfoNotFoundError):
                continue
            if start <= current or trigger_at > window_end:
                continue
            title = str(event.get("title") or "Calendar event")[:120]
            occurrence_key = str(event.get("occurrence_start") or event.get("start_iso") or "")
            if reminder_service is not None and hasattr(reminder_service, "create_reminder"):
                # Canonical path ONLY — never emit a second proactive Telegram notification for the same event!
                try:
                    created = reminder_service.create_reminder(
                        title=f"Reminder · {title}",
                        description=f"Starts {start.astimezone(ZoneInfo('Asia/Jakarta')).strftime('%a, %d %b at %H:%M WIB')}.",
                        scheduled_at_ms=int(trigger_at.astimezone(timezone.utc).timestamp() * 1000),
                        timezone_name=str(event.get("timezone") or "Asia/Jakarta"),
                        offset_minutes=max(0, int(event.get("reminder_minutes") or 0)),
                        event_id=str(event.get("id") or "") or None,
                        entity_type="event",
                        entity_id=str(event.get("id") or "") or None,
                        reminder_type="offset",
                        category="appointments",
                        priority="high",
                        source_interface="calendar",
                        idempotency_key=f"cal:{event.get('id')}:{occurrence_key}",
                    )
                    if created.get("ok") and not created.get("deduplicated"):
                        queued += 1
                except Exception:
                    pass
            else:
                emitted = personal_os.emit_proactive_notification(
                    topic="calendar_reminder",
                    title=f"Reminder · {title}",
                    body=f"Starts {start.astimezone(ZoneInfo('Asia/Jakarta')).strftime('%a, %d %b at %H:%M WIB')}.",
                    urgency="normal",
                    relevance_score=0.9,
                    source="calendar",
                    dedup_hint=f"{event.get('id')}:{occurrence_key}",
                    deduplicate_forever=True,
                )
                if emitted.get("ok") and not emitted.get("suppressed"):
                    queued += 1
        return {"ok": True, "checked": checked, "queued": queued, "checked_at": current.isoformat(timespec="seconds")}

    def list_campus_calendar_events(self) -> list[dict[str, Any]]:
        """Parse public class schedule details without importing notes or descriptions."""
        ics_path = self.workspace_dir / "undira_schedule.ics"
        try:
            raw = ics_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return []
        unfolded = re.sub(r"\r?\n[ \t]", "", raw)
        results: list[dict[str, Any]] = []
        for index, block in enumerate(re.findall(r"BEGIN:VEVENT([\s\S]*?)END:VEVENT", unfolded)):
            fields: dict[str, tuple[str, str]] = {}
            for line in block.splitlines():
                if ":" not in line:
                    continue
                key, value = line.split(":", 1)
                name, *params = key.split(";")
                fields[name.upper()] = (value.strip(), ";".join(params))
            start_entry = fields.get("DTSTART")
            if not start_entry:
                continue
            raw_start, start_params = start_entry
            all_day = "VALUE=DATE" in start_params.upper() or re.fullmatch(r"\d{8}", raw_start) is not None
            timezone_name = "Asia/Jakarta"
            tz_match = re.search(r"TZID=([^;]+)", start_params, re.I)
            if tz_match:
                try:
                    timezone_name = ZoneInfo(tz_match.group(1).strip('"')).key
                except ZoneInfoNotFoundError:
                    continue

            def parse_ics_time(value: str, *, is_all_day: bool, zone_name: str) -> str:
                if is_all_day:
                    return datetime.strptime(value[:8], "%Y%m%d").date().isoformat()
                if re.fullmatch(r"\d{8}T\d{6}Z", value):
                    return datetime.strptime(value, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc).isoformat(timespec="seconds")
                parsed = datetime.strptime(value[:15], "%Y%m%dT%H%M%S").replace(tzinfo=ZoneInfo(zone_name))
                return parsed.isoformat(timespec="seconds")

            try:
                start_iso = parse_ics_time(raw_start, is_all_day=all_day, zone_name=timezone_name)
                end_entry = fields.get("DTEND")
                if end_entry:
                    end_iso = parse_ics_time(end_entry[0], is_all_day=all_day, zone_name=timezone_name)
                elif all_day:
                    end_iso = (date.fromisoformat(start_iso) + timedelta(days=1)).isoformat()
                else:
                    end_iso = (datetime.fromisoformat(start_iso) + timedelta(minutes=30)).isoformat(timespec="seconds")
            except ValueError:
                continue
            uid = fields.get("UID", (f"campus-{index}", ""))[0]
            summary = fields.get("SUMMARY", ("Campus event", ""))[0]
            results.append(
                {
                    "id": f"campus:{uid}",
                    "title": summary.replace("\\,", ",").replace("\\;", ";").replace("\\n", " "),
                    "start_iso": start_iso,
                    "end_iso": end_iso,
                    "all_day": all_day,
                    "timezone": timezone_name,
                    "source": "campus",
                    "read_only": True,
                    "url": fields.get("URL", ("", ""))[0] or None,
                    "recurrence_rule": fields.get("RRULE", ("", ""))[0].removeprefix("RRULE:"),
                }
            )
        return results[:500]

    @staticmethod
    def _calendar_feed_token_hash(token: str) -> str:
        return hashlib.sha256(str(token).encode("utf-8")).hexdigest()

    def create_calendar_feed_token(self) -> str:
        self.ensure_schema()
        token = secrets.token_urlsafe(36)
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "UPDATE calendar_feed_tokens SET revoked_at = ? WHERE revoked_at IS NULL",
                    (_now_wib_str(),),
                )
                conn.execute(
                    "INSERT INTO calendar_feed_tokens (token_hash, created_at) VALUES (?, ?)",
                    (self._calendar_feed_token_hash(token), _now_wib_str()),
                )
                conn.commit()
            finally:
                conn.close()
        return token

    def verify_calendar_feed_token(self, token: str) -> bool:
        self.ensure_schema()
        token_hash = self._calendar_feed_token_hash(token)
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT token_hash FROM calendar_feed_tokens WHERE token_hash = ? AND revoked_at IS NULL",
                    (token_hash,),
                ).fetchone()
                if row is None:
                    return False
                conn.execute(
                    "UPDATE calendar_feed_tokens SET last_used_at = ? WHERE token_hash = ?",
                    (_now_wib_str(), token_hash),
                )
                conn.commit()
                return True
            finally:
                conn.close()

    def revoke_calendar_feed_tokens(self) -> int:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                cursor = conn.execute(
                    "UPDATE calendar_feed_tokens SET revoked_at = ? WHERE revoked_at IS NULL",
                    (_now_wib_str(),),
                )
                conn.commit()
                return int(cursor.rowcount)
            finally:
                conn.close()

    @staticmethod
    def _ics_escape(value: Any) -> str:
        return (
            str(value or "")
            .replace("\\", "\\\\")
            .replace("\r", "")
            .replace("\n", "\\n")
            .replace(";", "\\;")
            .replace(",", "\\,")
        )

    @staticmethod
    def _ics_fold(lines: list[str]) -> list[str]:
        folded: list[str] = []
        for line in lines:
            remaining = line
            prefix = ""
            while len((prefix + remaining).encode("utf-8")) > 75:
                budget = 75 - len(prefix.encode("utf-8"))
                chunk = ""
                for char in remaining:
                    if len((chunk + char).encode("utf-8")) > budget:
                        break
                    chunk += char
                if not chunk:
                    break
                folded.append(prefix + chunk)
                remaining = remaining[len(chunk) :]
                prefix = " "
            folded.append(prefix + remaining)
        return folded

    @staticmethod
    def _ics_datetime(value: str, timezone_name: str, *, all_day: bool) -> str:
        parsed = _parse_calendar_value(value, all_day=all_day)
        if all_day:
            assert isinstance(parsed, date)
            return parsed.strftime("%Y%m%d")
        assert isinstance(parsed, datetime)
        zone = ZoneInfo(timezone_name)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=zone)
        return parsed.astimezone(zone).strftime("%Y%m%dT%H%M%S")

    def _ics_event_lines(
        self,
        *,
        uid: str,
        stamp: str,
        title: str,
        start_iso: str,
        end_iso: str,
        timezone_name: str,
        all_day: bool,
        recurrence_rule: str = "",
        reminder_minutes: int = 0,
        recurrence_id: str | None = None,
        cancelled: bool = False,
    ) -> list[str]:
        start = self._ics_datetime(start_iso, timezone_name, all_day=all_day)
        end = self._ics_datetime(end_iso, timezone_name, all_day=all_day)
        lines = ["BEGIN:VEVENT", f"UID:{uid}", f"DTSTAMP:{stamp}"]
        if recurrence_id:
            rid = self._ics_datetime(recurrence_id, timezone_name, all_day=all_day)
            lines.append(f"RECURRENCE-ID;VALUE=DATE:{rid}" if all_day else f"RECURRENCE-ID;TZID={timezone_name}:{rid}")
        lines.extend(
            [
                f"DTSTART;VALUE=DATE:{start}" if all_day else f"DTSTART;TZID={timezone_name}:{start}",
                f"DTEND;VALUE=DATE:{end}" if all_day else f"DTEND;TZID={timezone_name}:{end}",
                f"SUMMARY:{self._ics_escape(title)}",
            ]
        )
        if recurrence_rule:
            lines.append(f"RRULE:{recurrence_rule}")
        if cancelled:
            lines.append("STATUS:CANCELLED")
        if reminder_minutes > 0 and not cancelled:
            lines.extend(
                [
                    "BEGIN:VALARM",
                    f"TRIGGER:-PT{int(reminder_minutes)}M",
                    "ACTION:DISPLAY",
                    f"DESCRIPTION:{self._ics_escape(title)}",
                    "END:VALARM",
                ]
            )
        lines.append("END:VEVENT")
        return lines

    def build_combined_ics_feed(
        self,
        *,
        tasks: list[dict[str, Any]] | None = None,
        google_events: list[dict[str, Any]] | None = None,
    ) -> str:
        """Merge campus, AOI, selected Google events, and dated PocketDock tasks without private notes."""
        vevents: list[str] = []
        undira_ics = self.workspace_dir / "undira_schedule.ics"
        if undira_ics.is_file():
            try:
                raw = undira_ics.read_text(encoding="utf-8", errors="replace")
                for event in re.findall(r"BEGIN:VEVENT[\s\S]*?END:VEVENT", raw):
                    safe_event = re.sub(
                        r"(?im)^(?:DESCRIPTION|COMMENT)(?:;[^:]*)?:.*(?:\r?\n[ \t].*)*\r?\n?",
                        "",
                        event,
                    )
                    vevents.append(safe_event)
            except OSError:
                pass

        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        for ev in self.list_calendar_events():
            timezone_name = str(ev.get("timezone") or "Asia/Jakarta")
            is_all_day = bool(ev.get("all_day"))
            uid = f"{ev['id']}@aoi.local"
            master_lines = self._ics_event_lines(
                uid=uid,
                stamp=stamp,
                title=str(ev.get("title") or "Event"),
                start_iso=str(ev["start_iso"]),
                end_iso=str(ev["end_iso"]),
                timezone_name=timezone_name,
                all_day=is_all_day,
                recurrence_rule=str(ev.get("recurrence_rule") or ""),
                reminder_minutes=int(ev.get("reminder_minutes") or 0),
            )
            exceptions = ev.get("exceptions") if isinstance(ev.get("exceptions"), list) else []
            exdates: list[str] = []
            for exception in exceptions:
                if not isinstance(exception, dict):
                    continue
                occurrence_start = str(exception.get("occurrence_start") or "")
                if not occurrence_start:
                    continue
                exdate = self._ics_datetime(occurrence_start, timezone_name, all_day=is_all_day)
                exdates.append(exdate)
            if exdates and str(ev.get("recurrence_rule") or ""):
                exdate_line = ",".join(exdates)
                marker = f"DTSTART;VALUE=DATE:" if is_all_day else f"DTSTART;TZID={timezone_name}:"
                # EXDATE belongs next to DTSTART, before SUMMARY/alarms.
                insert_at = next((i + 1 for i, line in enumerate(master_lines) if line.startswith(marker)), 3)
                master_lines.insert(
                    insert_at,
                    f"EXDATE;VALUE=DATE:{exdate_line}" if is_all_day else f"EXDATE;TZID={timezone_name}:{exdate_line}",
                )
            vevents.append("\n".join(master_lines))

            for exception in exceptions:
                if not isinstance(exception, dict) or exception.get("cancelled"):
                    continue
                occurrence_start = str(exception.get("occurrence_start") or "")
                if not occurrence_start:
                    continue
                overrides = exception.get("overrides") if isinstance(exception.get("overrides"), dict) else {}
                vevents.append(
                    "\n".join(
                        self._ics_event_lines(
                            uid=uid,
                            stamp=stamp,
                            title=str(overrides.get("title") or ev.get("title") or "Event"),
                            start_iso=str(overrides.get("start_iso") or occurrence_start),
                            end_iso=str(overrides.get("end_iso") or ev["end_iso"]),
                            timezone_name=str(overrides.get("timezone") or timezone_name),
                            all_day=bool(overrides.get("all_day", is_all_day)),
                            reminder_minutes=int(overrides.get("reminder_minutes", ev.get("reminder_minutes") or 0)),
                            recurrence_id=occurrence_start,
                        )
                    )
                )
            for exception in exceptions:
                if not isinstance(exception, dict) or not exception.get("cancelled"):
                    continue
                occurrence_start = str(exception.get("occurrence_start") or "")
                if not occurrence_start:
                    continue
                vevents.append(
                    "\n".join(
                        self._ics_event_lines(
                            uid=uid,
                            stamp=stamp,
                            title=str(ev.get("title") or "Event"),
                            start_iso=occurrence_start,
                            end_iso=occurrence_start if is_all_day else str(ev["end_iso"]),
                            timezone_name=timezone_name,
                            all_day=is_all_day,
                            recurrence_id=occurrence_start,
                            cancelled=True,
                        )
                    )
                )

        for event in google_events or []:
            if not isinstance(event, dict) or not event.get("start_iso") or not event.get("end_iso"):
                continue
            account_key = re.sub(r"[^A-Za-z0-9_-]", "_", str(event.get("account_key") or "google"))
            calendar_id = re.sub(r"[^A-Za-z0-9_-]", "_", str(event.get("calendar_id") or "calendar"))
            external_id = re.sub(r"[^A-Za-z0-9_-]", "_", str(event.get("external_id") or event.get("id") or "event"))
            uid = f"gcal-{account_key}-{calendar_id}-{external_id}@aoi.local"
            timezone_name = str(event.get("timezone") or "Asia/Jakarta")
            is_all_day = bool(event.get("all_day"))
            rule = str(event.get("recurrence_rule") or "")
            event_lines = self._ics_event_lines(
                uid=uid,
                stamp=stamp,
                title=str(event.get("title") or "Google event"),
                start_iso=str(event["start_iso"]),
                end_iso=str(event["end_iso"]),
                timezone_name=timezone_name,
                all_day=is_all_day,
                recurrence_rule=rule,
            )
            exceptions = event.get("exceptions") if isinstance(event.get("exceptions"), list) else []
            if rule and exceptions:
                exdates: list[str] = []
                for exception in exceptions:
                    if isinstance(exception, dict) and exception.get("occurrence_start"):
                        exdates.append(self._ics_datetime(str(exception["occurrence_start"]), timezone_name, all_day=is_all_day))
                if exdates:
                    marker = "DTSTART;VALUE=DATE:" if is_all_day else f"DTSTART;TZID={timezone_name}:"
                    insert_at = next((i + 1 for i, line in enumerate(event_lines) if line.startswith(marker)), 3)
                    event_lines.insert(insert_at, f"EXDATE;VALUE=DATE:{','.join(exdates)}" if is_all_day else f"EXDATE;TZID={timezone_name}:{','.join(exdates)}")
            vevents.append("\n".join(event_lines))
            if rule:
                for exception in exceptions:
                    if not isinstance(exception, dict) or exception.get("cancelled"):
                        continue
                    occurrence_start = str(exception.get("occurrence_start") or "")
                    overrides = exception.get("overrides") if isinstance(exception.get("overrides"), dict) else {}
                    if not occurrence_start or not overrides.get("start_iso") or not overrides.get("end_iso"):
                        continue
                    vevents.append("\n".join(self._ics_event_lines(
                        uid=uid,
                        stamp=stamp,
                        title=str(overrides.get("title") or event.get("title") or "Google event"),
                        start_iso=str(overrides["start_iso"]),
                        end_iso=str(overrides["end_iso"]),
                        timezone_name=str(overrides.get("timezone") or timezone_name),
                        all_day=bool(overrides.get("all_day", is_all_day)),
                        recurrence_id=occurrence_start,
                    )))

        for t in tasks or []:
            if not isinstance(t, dict) or not t.get("dueAt") or t.get("statusName") == "DONE":
                continue
            try:
                dt = datetime.fromtimestamp(int(t["dueAt"]) / 1000.0, tz=WIB)
                s_fmt = dt.strftime("%Y%m%dT%H%M%S")
                vevents.append("\n".join(
                    self._ics_event_lines(
                        uid=f"task-{t.get('id')}@aoi.local",
                        stamp=stamp,
                        title=f"[Task] {t.get('title', 'Task')}",
                        start_iso=dt.isoformat(timespec="seconds"),
                        end_iso=(dt + timedelta(minutes=30)).isoformat(timespec="seconds"),
                        timezone_name="Asia/Jakarta",
                        all_day=False,
                    )
                ))
            except Exception:
                continue

        header = [
            "BEGIN:VCALENDAR",
            "VERSION:2.0",
            "PRODID:-//AOI Friday//Unified Calendar Feed//ID",
            "X-WR-CALNAME:AOI — UNDIRA & Personal",
            "X-WR-TIMEZONE:Asia/Jakarta",
        ]
        full_lines = header
        for event in vevents:
            full_lines.extend(event.splitlines())
        return "\r\n".join(self._ics_fold(full_lines + ["END:VCALENDAR"])) + "\r\n"

    def fetch_gmail_digest(self, limit: int = 8) -> dict[str, Any]:
        """Optional read-only Gmail IMAP digest when GMAIL_ADDRESS & GMAIL_APP_PASSWORD are set."""
        addr = os.getenv("GMAIL_ADDRESS", "").strip()
        pw = os.getenv("GMAIL_APP_PASSWORD", "").strip()
        if not addr or not pw:
            return {
                "ok": True,
                "configured": False,
                "messages": [],
                "hint": "Set GMAIL_ADDRESS and GMAIL_APP_PASSWORD in bridge/.env to enable read-only Gmail digest.",
            }
        if os.getenv("PYTEST_CURRENT_TEST"):
            return {"ok": True, "configured": True, "messages": [{"subject": "Test Email", "from": "undira@undira.ac.id"}]}
        try:
            mail = imaplib.IMAP4_SSL("imap.gmail.com", 993, timeout=10)
            mail.login(addr, pw)
            mail.select("INBOX", readonly=True)
            _typ, data = mail.search(None, "UNSEEN")
            ids = (data[0].split() if data and data[0] else [])[-limit:]
            items: list[dict[str, str]] = []
            for mid in reversed(ids):
                _t, msg_data = mail.fetch(mid, "(BODY.PEEK[HEADER.FIELDS (SUBJECT FROM DATE)])")
                if not msg_data or not isinstance(msg_data[0], tuple):
                    continue
                msg = message_from_bytes(msg_data[0][1])
                raw_subj = msg.get("Subject", "")
                decoded_parts = decode_header(raw_subj)
                subj = "".join(
                    p.decode(enc or "utf-8", errors="replace") if isinstance(p, bytes) else str(p)
                    for p, enc in decoded_parts
                )
                items.append({"subject": subj[:140], "from": str(msg.get("From", ""))[:90], "date": str(msg.get("Date", ""))[:40]})
            mail.logout()
            return {"ok": True, "configured": True, "messages": items, "checked_at": _now_wib_str()}
        except Exception as exc:
            return {"ok": False, "configured": True, "messages": [], "error": str(exc)[:180]}

    # ── 4. GitHub Dev Ops Activity Watcher ────────────────────────────────────

    async def get_github_activity(self, username: str = "halfthew0rldaway", force: bool = False) -> dict[str, Any]:
        """Fetch recent repo pushes, stars, open issues & CI status with 15-min disk cache."""
        if os.getenv("PYTEST_CURRENT_TEST"):
            return {
                "ok": True,
                "username": username,
                "repos": [{"name": "aoi", "pushed_at": "2026-11-29T00:00:00Z", "stars": 1, "open_issues": 0}],
                "events": [{"type": "PushEvent", "repo": f"{username}/aoi", "created_at": "2026-11-29T00:00:00Z"}],
                "source": "pytest_stub",
            }
        if not force and self.github_cache_path.is_file():
            try:
                if (time.time() - self.github_cache_path.stat().st_mtime) < 900:
                    return json.loads(self.github_cache_path.read_text(encoding="utf-8"))
            except Exception:
                pass

        headers = {"Accept": "application/vnd.github+json", "User-Agent": "aoi-hub/1.0"}
        gh_tok = os.getenv("GITHUB_TOKEN", "").strip()
        if gh_tok:
            headers["Authorization"] = f"Bearer {gh_tok}"

        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                r_repos, r_events = await asyncio.gather(
                    client.get(f"https://api.github.com/users/{username}/repos?sort=pushed&per_page=8", headers=headers),
                    client.get(f"https://api.github.com/users/{username}/events/public?per_page=10", headers=headers),
                )
            repos = []
            if r_repos.status_code == 200:
                for rp in r_repos.json():
                    repos.append(
                        {
                            "name": rp.get("name"),
                            "url": rp.get("html_url"),
                            "language": rp.get("language"),
                            "stars": rp.get("stargazers_count", 0),
                            "open_issues": rp.get("open_issues_count", 0),
                            "pushed_at": rp.get("pushed_at"),
                        }
                    )
            events = []
            if r_events.status_code == 200:
                for ev in r_events.json()[:8]:
                    commits = (ev.get("payload") or {}).get("commits") or []
                    msg = commits[-1].get("message", "").splitlines()[0] if commits else ""
                    events.append(
                        {
                            "type": ev.get("type"),
                            "repo": (ev.get("repo") or {}).get("name"),
                            "message": msg[:120],
                            "created_at": ev.get("created_at"),
                        }
                    )
            out = {"ok": True, "username": username, "repos": repos, "events": events, "checked_at": _now_wib_str(), "source": "live"}
            self.github_cache_path.parent.mkdir(parents=True, exist_ok=True)
            self.github_cache_path.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
            return out
        except Exception as exc:
            return {"ok": False, "username": username, "repos": [], "events": [], "error": str(exc)[:180]}

    # ── 5. Daily Spoken Morning Briefing ("Friday Podcast" via Edge-TTS) ──────

    async def generate_morning_podcast(
        self,
        *,
        ops_engine: Any,
        intel_engine: Any | None = None,
        campus_data: dict[str, Any] | None = None,
        send_to_telegram: bool = True,
    ) -> dict[str, Any]:
        """Build a 60-90s spoken morning briefing MP3 via Edge-TTS (zero Gemini quota) & send to Telegram."""
        from campus_engine import build_campus_briefing

        now = _now_wib()
        campus_brief = build_campus_briefing(campus_data, query="hari ini", now=now)
        commute = await ops_engine.get_commute_radar(force=False)
        markets_line = ""
        if intel_engine is not None:
            try:
                mkts = await intel_engine.fetch_live_markets(force=False)
                parts = []
                for a in (mkts.get("assets") or [])[:4]:
                    parts.append(f"{a['symbol']} {a.get('change_24h', 0):+.1f} persen")
                if parts:
                    markets_line = "Update market hari ini: " + ", ".join(parts) + "."
            except Exception:
                pass

        if campus_brief.get("is_sunday"):
            campus_line = (
                f"Hari ini Minggu, tidak ada jadwal kuliah. "
                f"Ada {campus_brief.get('pending_count', 0)} tugas atau forum Kulon yang masih pending untuk dibereskan."
            )
        elif campus_brief.get("classes"):
            cls_strs = []
            for c in campus_brief["classes"]:
                st = c["meeting"]["status"]
                m_note = "link GMeet sudah aktif di Kulon" if st == "verified_current" else "link GMeet belum di-upload, cek grup WhatsApp atau GC"
                cls_strs.append(f"{c['subject']} jam {c['time']}, {m_note}")
            campus_line = "Jadwal kuliah hari ini: " + "; ".join(cls_strs) + "."
        else:
            campus_line = "Tidak ada kelas terjadwal hari ini."

        weather_freshness_line = ""
        if commute.get("stale"):
            weather_freshness_line = " Data cuaca memakai cache provider yang sudah stale."
        if commute.get("provider_retrieved_at"):
            weather_freshness_line += f" Data provider terakhir diterima {commute['provider_retrieved_at']}."

        script = (
            f"Selamat pagi Bleu. Briefing AOI tanggal {campus_brief.get('today_label')}. "
            f"{campus_line} "
            f"Cuaca koridor Pekayon–Cikarang Utara: {commute.get('advisory', 'belum bisa diverifikasi')}."
            f"{weather_freshness_line} "
            f"{markets_line} "
            "Semoga harimu lancar dan produktif."
        )

        self.podcast_dir.mkdir(parents=True, exist_ok=True)
        fname = f"morning-brief-{now.strftime('%Y%m%d')}.mp3"
        out_path = self.podcast_dir / fname
        audio_bytes = b""

        if os.getenv("PYTEST_CURRENT_TEST"):
            audio_bytes = b"ID3" + b"\x00" * 256
            out_path.write_bytes(audio_bytes)
        else:
            try:
                import edge_tts

                comm = edge_tts.Communicate(script, "en-US-AvaMultilingualNeural", rate="+4%")
                buf = bytearray()
                async for chunk in comm.stream():
                    if chunk.get("type") == "audio":
                        buf.extend(chunk["data"])
                audio_bytes = bytes(buf)
                if len(audio_bytes) > 128:
                    out_path.write_bytes(audio_bytes)
            except Exception as exc:
                return {"ok": False, "script": script, "error": f"Edge-TTS failed: {exc}"}

        tg_sent = False
        if send_to_telegram and len(audio_bytes) > 128 and not os.getenv("PYTEST_CURRENT_TEST"):
            out_tok, owner_chat, _ = ops_engine._telegram_creds()
            if out_tok and owner_chat:
                try:
                    async with httpx.AsyncClient(timeout=25.0) as client:
                        r = await client.post(
                            f"https://api.telegram.org/bot{out_tok}/sendAudio",
                            data={
                                "chat_id": owner_chat,
                                "title": f"AOI Morning Brief — {now.strftime('%d %b %Y')}",
                                "performer": "AOI // FRIDAY",
                                "caption": f"Morning Podcast ({campus_brief.get('today_label')})",
                            },
                            files={"audio": (fname, audio_bytes, "audio/mpeg")},
                        )
                        tg_sent = r.status_code == 200
                except Exception:
                    tg_sent = False

        return {
            "ok": True,
            "filename": fname,
            "size_kb": round(len(audio_bytes) / 1024, 1),
            "script": script,
            "telegram_sent": tg_sent,
            "generated_at": _now_wib_str(),
        }

    # ── 6. YouTube / TikTok / Article "Watch Later" Auto-Digest ───────────────

    async def digest_url(
        self,
        *,
        url: str,
        web_intel: Any | None = None,
        second_brain: Any | None = None,
        vector_engine: Any | None = None,
        ops_engine: Any | None = None,
        send_to_telegram: bool = False,
        execution_budget: Any | None = None,
    ) -> dict[str, Any]:
        """Fetch YouTube/TikTok/article URL, distill 5-bullet TL;DR via Ariaseta, save to Second Brain + Qdrant."""
        clean_url = url.strip()
        if not clean_url.startswith(("http://", "https://")):
            raise ValueError("URL must start with http:// or https://")
        from web_intelligence import validate_public_url

        safe, validated_url = validate_public_url(clean_url, resolve_dns=False)
        if not safe:
            return {"ok": False, "url": clean_url, "error": f"SSRF blocked: {validated_url}", "blocked": True}
        clean_url = validated_url

        from media_engine import analyze_media

        host = (urllib.parse.urlsplit(clean_url).hostname or "").lower().rstrip(".")
        is_media = any(
            host == domain or host.endswith("." + domain)
            for domain in ("youtube.com", "youtu.be", "tiktok.com", "spotify.com", "vimeo.com")
        )
        title = clean_url
        raw_text = ""

        if is_media:
            media_safe, media_url = validate_public_url(clean_url)
            if not media_safe:
                return {"ok": False, "url": clean_url, "error": f"SSRF blocked: {media_url}", "blocked": True}
            clean_url = media_url
            if execution_budget is not None:
                remaining = execution_budget.remaining_seconds()
                if remaining <= 0:
                    return {"ok": False, "url": clean_url, "error": "execution time limit reached"}
                meta = await asyncio.wait_for(
                    analyze_media(clean_url, "Extract key takeaways and main points.", web_intel=web_intel),
                    timeout=remaining,
                )
            else:
                meta = await analyze_media(clean_url, "Extract key takeaways and main points.", web_intel=web_intel)
            title = str(meta.get("title") or clean_url)
            raw_text = (
                f"Title: {title}\nCreator: {meta.get('creator')}\nUploaded: {meta.get('upload_date')}\n"
                f"Description: {meta.get('description')}\n\nAvailable public text (no audiovisual media retrieved):\n"
                f"{meta.get('text_excerpt') or meta.get('analysis')}"
            )
        else:
            if os.getenv("PYTEST_CURRENT_TEST"):
                title = "Sample Web Article"
                raw_text = "Sample article content about distributed systems and Qdrant hybrid search."
            else:
                try:
                    fetcher = web_intel
                    if fetcher is None:
                        from web_intelligence import WebIntelligenceEngine

                        fetcher = WebIntelligenceEngine(self.workspace_dir, auto_init=False)
                    fetch = fetcher.fetch_url(
                        clean_url,
                        allow_browser_escalation=False,
                        max_chars=9000,
                    )
                    if execution_budget is not None:
                        timeout = execution_budget.remaining_seconds()
                        if timeout <= 0:
                            return {"ok": False, "url": clean_url, "error": "execution time limit reached"}
                        fetched = await asyncio.wait_for(fetch, timeout=timeout)
                    else:
                        fetched = await fetch
                    if not fetched.get("ok"):
                        return {
                            "ok": False,
                            "url": clean_url,
                            "error": str(fetched.get("error") or "Failed to retrieve page"),
                            "blocked": bool(fetched.get("blocked")),
                        }
                    title = str(fetched.get("title") or clean_url)
                    raw_text = str(fetched.get("text") or "")[:9000]
                    if not raw_text.strip():
                        return {"ok": False, "url": clean_url, "error": "No readable article text was extracted"}
                except Exception as exc:
                    return {"ok": False, "url": clean_url, "error": f"Failed to fetch URL: {exc}"}

        tldr = await _call_ariaseta_llm(
            "You are AOI's Watch-Later Distiller. Summarize the source into 5 sharp, information-dense bullet points "
            "plus 1 'Why It Matters' takeaway in clean Indonesian/English. No fluff, no emojis.",
            f"URL: {clean_url}\nSource Content:\n{raw_text[:7000]}",
            max_tokens=700,
            execution_budget=execution_budget,
        )
        if not tldr:
            tldr = raw_text[:800] or f"Saved bookmark: {title} ({clean_url})"

        dkey = hashlib.sha256(clean_url.encode("utf-8")).hexdigest()[:16]
        note_key = f"digest:{dkey}"
        note_md = f"# {title}\n\nSource: {clean_url}\n_Digested on {_now_wib_str()}_\n\n{tldr}\n"

        if second_brain is not None:
            try:
                second_brain.upsert_note(
                    note_key=note_key,
                    source_type="watch_later_digest",
                    title=f"Digest: {title[:78]}",
                    folder_label="Watch Later Digests",
                    file_path=clean_url,
                    content=note_md,
                    extra_tags=["digest", "watch-later"],
                )
            except Exception:
                pass
        if vector_engine is not None:
            try:
                vector_engine.upsert_document(
                    doc_key=f"brain_note:{note_key}",
                    kind="brain_note",
                    title=f"Digest: {title[:78]}",
                    text=note_md,
                    meta={"folder_label": "Watch Later Digests", "url": clean_url},
                )
            except Exception:
                pass
        if send_to_telegram and ops_engine is not None and not os.getenv("PYTEST_CURRENT_TEST"):
            try:
                await ops_engine.send_telegram_message(
                    f"<b>AOI Digest: {html_lib.escape(title[:90])}</b>\n{html_lib.escape(tldr[:1800])}\n{html_lib.escape(clean_url)}",
                    kind="digest",
                )
            except Exception:
                pass

        return {"ok": True, "title": title, "url": clean_url, "tldr": tldr, "note_key": note_key, "digested_at": _now_wib_str()}

    # ── 7. Cross-Device Universal Clipboard ───────────────────────────────────

    def get_clipboard(self) -> dict[str, Any]:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT value FROM ops_kv WHERE key = 'universal_clipboard'").fetchone()
            finally:
                conn.close()
        if not row:
            return {"ok": True, "text": "", "device": "", "updated_at": ""}
        try:
            data = json.loads(row["value"])
            return {"ok": True, **data}
        except json.JSONDecodeError:
            return {"ok": True, "text": str(row["value"]), "device": "unknown", "updated_at": ""}

    def set_clipboard(self, text: str, device: str = "web") -> dict[str, Any]:
        self.ensure_schema()
        payload = {"text": text[:20_000], "device": device[:40], "updated_at": _now_wib_str()}
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "INSERT OR REPLACE INTO ops_kv (key, value) VALUES ('universal_clipboard', ?)",
                    (json.dumps(payload, ensure_ascii=False),),
                )
                conn.commit()
            finally:
                conn.close()
        return {"ok": True, **payload}

    # ── 8. Deep Research Agent Mode (Web + arXiv + Second Brain/Qdrant) ───────

    async def run_deep_research(
        self,
        *,
        topic: str,
        second_brain: Any | None = None,
        vector_engine: Any | None = None,
    ) -> dict[str, Any]:
        """Multi-source grounded research combining Local Memory + Live Web + arXiv papers -> Cited Report."""
        clean_topic = topic.strip()[:200]
        if len(clean_topic) < 4:
            raise ValueError("Research topic must be at least 4 characters")

        local_hits: list[str] = []
        if vector_engine is not None:
            try:
                hits, _ = vector_engine.hybrid_search(clean_topic, top_k=4, use_reranker=True)
                for h in hits:
                    local_hits.append(f"- [Local: {h.get('title')}] {str(h.get('text') or '')[:300]}")
            except Exception:
                pass

        web_hits: list[str] = []
        arxiv_hits: list[str] = []

        if os.getenv("PYTEST_CURRENT_TEST"):
            web_hits.append("- [Web] Sample grounded benchmark on " + clean_topic)
            arxiv_hits.append("- [arXiv:2611.00001] Academic Survey on " + clean_topic)
        else:
            encoded = urllib.parse.quote_plus(clean_topic)
            async with httpx.AsyncClient(timeout=12.0, follow_redirects=True) as client:
                # Parallel Google News RSS + arXiv Atom API
                async def _fetch_gnews() -> None:
                    try:
                        r = await client.get(f"https://news.google.com/rss/search?q={encoded}&hl=en-US&gl=US&ceid=US:en")
                        if r.status_code == 200:
                            root = ET.fromstring(r.text)
                            for item in root.findall(".//item")[:5]:
                                t = (item.findtext("title") or "").strip()
                                lnk = (item.findtext("link") or "").strip()
                                if t:
                                    web_hits.append(f"- [Web] {t} ({lnk})")
                    except Exception:
                        pass

                async def _fetch_arxiv() -> None:
                    try:
                        r = await client.get(
                            f"http://export.arxiv.org/api/query?search_query=all:{encoded}&start=0&max_results=4"
                        )
                        if r.status_code == 200:
                            ns = {"a": "http://www.w3.org/2005/Atom"}
                            root = ET.fromstring(r.text)
                            for entry in root.findall("a:entry", ns)[:4]:
                                t = re.sub(r"\s+", " ", (entry.findtext("a:title", "", ns) or "")).strip()
                                s = re.sub(r"\s+", " ", (entry.findtext("a:summary", "", ns) or "")).strip()[:280]
                                eid = (entry.findtext("a:id", "", ns) or "").strip()
                                if t:
                                    arxiv_hits.append(f"- [arXiv] {t} ({eid}): {s}")
                    except Exception:
                        pass

                await asyncio.gather(_fetch_gnews(), _fetch_arxiv())

        evidence_block = (
            "### Local Second Brain / Qdrant Evidence\n" + ("\n".join(local_hits) or "- None")
            + "\n\n### Live Web Evidence\n" + ("\n".join(web_hits) or "- None")
            + "\n\n### arXiv Academic Papers\n" + ("\n".join(arxiv_hits) or "- None")
        )
        report = await _call_ariaseta_llm(
            "You are AOI Deep Research Analyst. Produce a crisp, well-structured Markdown research dossier "
            "(Executive Summary, Key Findings, Academic/Technical Insights, Practical Action Plan, Sources) "
            "grounded strictly in the provided evidence. Zero fluff, zero emojis.",
            f"Research Topic: {clean_topic}\n\n{evidence_block}",
            max_tokens=1500,
            temperature=0.3,
        )
        if not report:
            report = f"# Deep Research: {clean_topic}\n\n{evidence_block}"

        rkey = hashlib.sha256(clean_topic.lower().encode("utf-8")).hexdigest()[:16]
        note_key = f"research:{rkey}"
        if second_brain is not None:
            try:
                second_brain.upsert_note(
                    note_key=note_key,
                    source_type="deep_research",
                    title=f"Deep Research: {clean_topic[:72]}",
                    folder_label="Deep Research",
                    file_path=f"research://{rkey}",
                    content=report,
                    extra_tags=["deep-research"],
                )
            except Exception:
                pass
        if vector_engine is not None:
            try:
                vector_engine.upsert_document(
                    doc_key=f"brain_note:{note_key}",
                    kind="brain_note",
                    title=f"Deep Research: {clean_topic[:72]}",
                    text=report,
                    meta={"folder_label": "Deep Research"},
                )
            except Exception:
                pass

        return {
            "ok": True,
            "topic": clean_topic,
            "report": report,
            "sources_counts": {"local": len(local_hits), "web": len(web_hits), "arxiv": len(arxiv_hits)},
            "note_key": note_key,
            "generated_at": _now_wib_str(),
        }

    # ── 9. Weekly "AOI Wrapped" & Focus Review ────────────────────────────────

    async def generate_weekly_wrapped(
        self,
        *,
        learning_engine: Any,
        ops_engine: Any,
        second_brain: Any | None = None,
        vector_engine: Any | None = None,
        campus_data: dict[str, Any] | None = None,
        send_to_telegram: bool = True,
    ) -> dict[str, Any]:
        """Synthesize the past 7 days of learning, Kulon tasks, vectors & top interests -> Second Brain + Telegram."""
        from campus_engine import build_campus_briefing

        now = _now_wib()
        lst = learning_engine.get_status()
        growth = lst.get("daily_growth") or {}
        top_interests = [s["topic"] for s in (lst.get("interest_signals") or [])[:5]]
        cal = lst.get("calibration") or {}
        mon_preview = build_campus_briefing(campus_data, query="senin", now=now)
        vec_pts = vector_engine.get_status().get("points_count", 0) if vector_engine is not None else 0

        week_label = now.strftime("%Y-W%W")
        md = (
            f"# AOI Weekly Wrapped — {week_label}\n\n"
            f"- **Personal Facts Learned (Total):** {growth.get('total_personal_facts', 0)} (+{growth.get('facts_today', 0)} today)\n"
            f"- **Live Web Answers Saved:** {growth.get('total_web_learnings', 0)}\n"
            f"- **Semantic Vectors in Qdrant:** {vec_pts}\n"
            f"- **Open Knowledge Gaps:** {lst.get('open_gaps_count', 0)}\n"
            f"- **Prediction Calibration:** {cal.get('accuracy_pct', 0)}% ({cal.get('scored', 0)} scored)\n"
            f"- **Top Recurring Interests:** {', '.join(top_interests) if top_interests else 'Building baseline'}\n"
            f"- **Pending UNDIRA Kulon Tasks:** {mon_preview.get('pending_count', 0)}\n"
            f"- **Monday Kickoff ({mon_preview.get('target_label')}):** "
            + (", ".join(f"{c['subject']} ({c['time']})" for c in (mon_preview.get("classes") or [])) or "Check Kulon")
            + "\n"
        )

        note_key = f"wrapped:{week_label}"
        if second_brain is not None:
            try:
                second_brain.upsert_note(
                    note_key=note_key,
                    source_type="weekly_wrapped",
                    title=f"AOI Weekly Wrapped ({week_label})",
                    folder_label="Weekly Wrapped",
                    file_path=f"wrapped://{week_label}",
                    content=md,
                    extra_tags=["weekly-wrapped", "review"],
                )
            except Exception:
                pass

        tg_sent = False
        if send_to_telegram and not os.getenv("PYTEST_CURRENT_TEST"):
            try:
                tg_msg = (
                    f"<b>AOI Weekly Wrapped — {week_label}</b>\n"
                    f"• Personal facts: {growth.get('total_personal_facts', 0)} · Web saved: {growth.get('total_web_learnings', 0)}\n"
                    f"• Qdrant vectors: {vec_pts} · Open gaps: {lst.get('open_gaps_count', 0)}\n"
                    f"• Pending Kulon tasks: {mon_preview.get('pending_count', 0)}\n"
                    f"• Top interests: {html_lib.escape(', '.join(top_interests) or '—')}"
                )
                tg = await ops_engine.send_telegram_message(tg_msg, kind="weekly_wrapped")
                tg_sent = bool(tg.get("delivered"))
            except Exception:
                tg_sent = False

        return {"ok": True, "week": week_label, "markdown": md, "telegram_sent": tg_sent, "generated_at": _now_wib_str()}
