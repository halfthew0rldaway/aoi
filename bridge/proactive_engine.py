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
import threading
import time
import urllib.parse
import uuid
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email import message_from_bytes
from email.header import decode_header
from pathlib import Path
from typing import Any

import httpx

WIB = timezone(timedelta(hours=7))


def _now_wib() -> datetime:
    return datetime.now(WIB)


def _now_wib_str() -> str:
    return _now_wib().strftime("%Y-%m-%d %H:%M:%S WIB")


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
                        created_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS ops_kv (
                        key TEXT PRIMARY KEY,
                        value TEXT NOT NULL
                    );
                    """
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

        # Dispatch triggered alerts to Telegram & log history
        for ev in triggered:
            delivered = 0
            if notify_telegram and not os.getenv("PYTEST_CURRENT_TEST"):
                try:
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

    def add_calendar_event(
        self,
        *,
        title: str,
        start_iso: str,
        end_iso: str = "",
        notes: str = "",
    ) -> dict[str, Any]:
        self.ensure_schema()
        clean_title = title.strip()[:160]
        if len(clean_title) < 2:
            raise ValueError("Event title is required")
        eid = f"evt-{uuid.uuid4().hex[:12]}"
        resolved_end = end_iso.strip() or start_iso.strip()
        now_s = _now_wib_str()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "INSERT INTO custom_calendar_events (id, title, start_iso, end_iso, notes, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                    (eid, clean_title, start_iso.strip()[:40], resolved_end[:40], notes.strip()[:500], now_s),
                )
                conn.commit()
            finally:
                conn.close()
        return {"id": eid, "title": clean_title, "start_iso": start_iso.strip(), "end_iso": resolved_end, "notes": notes.strip()}

    def list_calendar_events(self) -> list[dict[str, Any]]:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                return [dict(r) for r in conn.execute("SELECT * FROM custom_calendar_events ORDER BY start_iso ASC LIMIT 100").fetchall()]
            finally:
                conn.close()

    def build_combined_ics_feed(self, *, tasks: list[dict[str, Any]] | None = None) -> str:
        """Merge UNDIRA undira_schedule.ics + AOI custom events + dated PocketDock tasks into 1 subscribable ICS."""
        vevents: list[str] = []
        undira_ics = self.workspace_dir / "undira_schedule.ics"
        if undira_ics.is_file():
            try:
                raw = undira_ics.read_text(encoding="utf-8", errors="replace")
                vevents.extend(re.findall(r"BEGIN:VEVENT[\s\S]*?END:VEVENT", raw))
            except OSError:
                pass

        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        for ev in self.list_calendar_events():
            s_clean = re.sub(r"[^0-9T]", "", ev["start_iso"])[:15]
            if len(s_clean) == 8:
                s_clean += "T090000"
            elif len(s_clean) == 13:
                s_clean += "00"
            if len(s_clean) < 15:
                continue
            vevents.append(
                "\n".join(
                    [
                        "BEGIN:VEVENT",
                        f"UID:{ev['id']}@aoi.local",
                        f"DTSTAMP:{stamp}",
                        f"DTSTART;TZID=Asia/Jakarta:{s_clean}",
                        f"SUMMARY:{ev['title']}",
                        f"DESCRIPTION:{ev.get('notes', '')}",
                        "END:VEVENT",
                    ]
                )
            )

        for t in tasks or []:
            if not isinstance(t, dict) or not t.get("dueAt") or t.get("statusName") == "DONE":
                continue
            try:
                dt = datetime.fromtimestamp(int(t["dueAt"]) / 1000.0, tz=WIB)
                s_fmt = dt.strftime("%Y%m%dT%H%M%S")
                vevents.append(
                    "\n".join(
                        [
                            "BEGIN:VEVENT",
                            f"UID:task-{t.get('id')}@aoi.local",
                            f"DTSTAMP:{stamp}",
                            f"DTSTART;TZID=Asia/Jakarta:{s_fmt}",
                            f"SUMMARY:[Task] {t.get('title', 'Task')}",
                            "END:VEVENT",
                        ]
                    )
                )
            except Exception:
                continue

        header = [
            "BEGIN:VCALENDAR",
            "VERSION:2.0",
            "PRODID:-//AOI Friday//Unified Calendar Feed//ID",
            "X-WR-CALNAME:AOI — UNDIRA & Personal",
            "X-WR-TIMEZONE:Asia/Jakarta",
        ]
        return "\n".join(header + vevents + ["END:VCALENDAR", ""])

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
                    analyze_media(clean_url, "Extract key takeaways and main points."),
                    timeout=remaining,
                )
            else:
                meta = await analyze_media(clean_url, "Extract key takeaways and main points.")
            title = str(meta.get("title") or clean_url)
            raw_text = (
                f"Title: {title}\nCreator: {meta.get('creator')}\nUploaded: {meta.get('upload_date')}\n"
                f"Description:\n{meta.get('description')}\n\nTranscript:\n{meta.get('transcript_excerpt') or meta.get('analysis')}"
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
