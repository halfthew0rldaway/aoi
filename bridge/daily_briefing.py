"""AOI / FRIDAY — Centralized Daily Intelligence Briefing, News Clustering & Telegram Curation Engine.

Reuses `intel_engine` (`intel_brain.db`), `ops_engine` (weather + Telegram), and `personal_os`
(commitments + deadlines) without introducing duplicate databases or competing schedulers.
"""

from __future__ import annotations

import hashlib
import html as html_lib
import json
import re
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

WIB = timezone(timedelta(hours=7))

DEFAULT_WINDOWS: dict[str, dict[str, Any]] = {
    "morning": {"enabled": True, "hour": 7, "minute": 0, "max_words": 220, "label": "MORNING INTELLIGENCE"},
    "midday": {"enabled": True, "hour": 12, "minute": 0, "max_words": 140, "label": "MIDDAY UPDATE"},
    "evening": {"enabled": True, "hour": 18, "minute": 0, "max_words": 180, "label": "EVENING BRIEFING"},
    "night": {"enabled": True, "hour": 23, "minute": 0, "max_words": 120, "label": "NIGHT SUMMARY"},
}

_STOPWORDS = frozenset({
    "the", "a", "an", "and", "or", "for", "with", "from", "into", "that", "this", "are", "was",
    "were", "will", "has", "have", "had", "dan", "yang", "untuk", "dari", "pada", "ini", "itu",
    "akan", "dengan", "di", "ke", "dalam", "new", "latest", "update", "report", "says",
})


def _tokenize(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9]{3,}", (text or "").lower())
    return {w for w in words if w not in _STOPWORDS}


def _story_hash(title: str) -> str:
    tokens = sorted(_tokenize(title))[:8]
    return hashlib.sha256(" ".join(tokens).encode("utf-8")).hexdigest()[:16]


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / max(1, len(a | b))


class DailyBriefingEngine:
    """Clusters news into canonical stories, enforces cross-briefing dedup, and formats 4 daily Telegram briefings."""

    def __init__(self, intel_engine: Any) -> None:
        self.intel = intel_engine
        self._lock = threading.RLock()
        self._ensure_schema()

    def _connect(self) -> sqlite3.Connection:
        return self.intel._connect()

    def _ensure_schema(self) -> None:
        if hasattr(self.intel, "ensure_schema"):
            self.intel.ensure_schema()
        with self._lock:
            with self._connect() as conn:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS briefing_story_history (
                        story_id TEXT PRIMARY KEY,
                        headline TEXT NOT NULL,
                        category TEXT NOT NULL,
                        importance TEXT NOT NULL,
                        content_hash TEXT NOT NULL,
                        source_count INTEGER NOT NULL DEFAULT 1,
                        first_seen_at TEXT NOT NULL,
                        last_updated_at TEXT NOT NULL,
                        delivered_windows_json TEXT NOT NULL DEFAULT '[]',
                        last_delivered_at TEXT NOT NULL DEFAULT ''
                    );
                    CREATE TABLE IF NOT EXISTS briefing_deliveries (
                        delivery_key TEXT PRIMARY KEY,
                        briefing_date TEXT NOT NULL,
                        window_name TEXT NOT NULL,
                        status TEXT NOT NULL,
                        story_ids_json TEXT NOT NULL DEFAULT '[]',
                        message_preview TEXT NOT NULL DEFAULT '',
                        word_count INTEGER NOT NULL DEFAULT 0,
                        delivered_telegram INTEGER NOT NULL DEFAULT 0,
                        error TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS briefing_preferences (
                        key TEXT PRIMARY KEY,
                        value_json TEXT NOT NULL
                    );
                    """
                )
                defaults = {
                    "timezone": json.dumps("Asia/Jakarta"),
                    "preferred_location": json.dumps("Bekasi, Indonesia"),
                    "windows": json.dumps(DEFAULT_WINDOWS),
                    "quiet_hours": json.dumps({"start": 23, "end": 6}),
                    "category_weights": json.dumps({
                        "indonesia": 1.15,
                        "tech_ai": 1.2,
                        "engineering": 1.15,
                        "cybersec": 1.1,
                        "science": 1.0,
                        "economy": 0.95,
                        "gaming": 0.85,
                        "general": 0.9,
                    }),
                    "critical_alerts_enabled": json.dumps(True),
                }
                for k, v in defaults.items():
                    conn.execute(
                        "INSERT OR IGNORE INTO briefing_preferences (key, value_json) VALUES (?, ?)",
                        (k, v),
                    )

    # -- Preferences ----------------------------------------------------------

    def get_preferences(self) -> dict[str, Any]:
        with self._lock:
            with self._connect() as conn:
                rows = conn.execute("SELECT key, value_json FROM briefing_preferences").fetchall()
        out: dict[str, Any] = {}
        for r in rows:
            try:
                out[r["key"]] = json.loads(r["value_json"])
            except Exception:
                out[r["key"]] = r["value_json"]
        return out

    def update_preferences(self, patch: dict[str, Any]) -> dict[str, Any]:
        allowed = {"timezone", "preferred_location", "windows", "quiet_hours", "category_weights", "critical_alerts_enabled"}
        with self._lock:
            with self._connect() as conn:
                for k, v in patch.items():
                    if k in allowed:
                        conn.execute(
                            "INSERT OR REPLACE INTO briefing_preferences (key, value_json) VALUES (?, ?)",
                            (k, json.dumps(v, ensure_ascii=False)),
                        )
        return self.get_preferences()

    # -- Clustering, Scoring & Ranking ----------------------------------------

    def cluster_and_rank_articles(
        self,
        articles: list[dict[str, Any]],
        *,
        category_weights: dict[str, float] | None = None,
    ) -> list[dict[str, Any]]:
        """Cluster duplicate/related articles about the same event into single canonical stories."""
        weights = category_weights or self.get_preferences().get("category_weights") or {}
        clusters: list[dict[str, Any]] = []

        for art in articles:
            title = str(art.get("title") or "").strip()
            if len(title) < 8:
                continue
            tokens = _tokenize(title)
            if not tokens:
                continue
            cat = str(art.get("category") or "general").strip().lower()
            src = {
                "title": title[:160],
                "url": str(art.get("url") or "").strip(),
                "source": str(art.get("source") or art.get("domain") or "web").strip(),
            }
            credibility = float(art.get("credibility") or art.get("authority_score") or 0.7)
            recency_score = float(art.get("recency_score") or 0.75)
            is_breaking = bool(art.get("is_breaking") or art.get("critical"))
            summary = str(art.get("summary") or art.get("snippet") or "").strip()

            matched = None
            for cl in clusters:
                if _jaccard(tokens, cl["_tokens"]) >= 0.42:
                    matched = cl
                    break

            if matched is not None:
                matched["_tokens"] |= tokens
                if src["url"] and all(s["url"] != src["url"] for s in matched["sources"]):
                    matched["sources"].append(src)
                matched["source_count"] = len(matched["sources"])
                matched["credibility"] = max(matched["credibility"], credibility)
                matched["recency_score"] = max(matched["recency_score"], recency_score)
                matched["is_breaking"] = matched["is_breaking"] or is_breaking
                if len(summary) > len(matched["summary"]):
                    matched["summary"] = summary[:280]
            else:
                sid = f"st_{_story_hash(title)}"
                clusters.append(
                    {
                        "story_id": sid,
                        "headline": title[:180],
                        "summary": summary[:280],
                        "category": cat,
                        "sources": [src] if src["url"] or src["source"] else [],
                        "source_count": 1,
                        "credibility": credibility,
                        "recency_score": recency_score,
                        "is_breaking": is_breaking,
                        "_tokens": set(tokens),
                    }
                )

        # Score & classify each canonical story
        ranked: list[dict[str, Any]] = []
        for cl in clusters:
            cl.pop("_tokens", None)
            cat_w = float(weights.get(cl["category"], 1.0))
            corroboration_boost = min(0.25, (cl["source_count"] - 1) * 0.08)
            score = round(
                (cl["credibility"] * 0.42 + cl["recency_score"] * 0.38 + corroboration_boost) * cat_w
                + (0.35 if cl["is_breaking"] else 0.0),
                3,
            )
            if cl["credibility"] < 0.35:
                importance = "discard"
            elif cl["is_breaking"] or score >= 0.98:
                importance = "critical"
            elif score >= 0.72:
                importance = "high"
            elif score >= 0.50:
                importance = "medium"
            else:
                importance = "low"

            chash = hashlib.sha256(
                f"{cl['headline']}|{cl['summary']}|{cl['source_count']}|{importance}".encode("utf-8")
            ).hexdigest()[:20]
            cl["score"] = score
            cl["importance"] = importance
            cl["content_hash"] = chash
            if importance != "discard":
                ranked.append(cl)

        ranked.sort(key=lambda s: (-s["score"], -s["source_count"]))
        return ranked

    # -- Cross-Briefing Deduplication -----------------------------------------

    def filter_for_briefing_window(
        self,
        stories: list[dict[str, Any]],
        *,
        window: str,
        max_stories: int = 5,
    ) -> list[dict[str, Any]]:
        """Filter out stories already delivered in earlier windows unless a material update occurred."""
        selected: list[dict[str, Any]] = []
        seen_cats: dict[str, int] = {}

        with self._lock:
            with self._connect() as conn:
                for st in stories:
                    if st["importance"] == "low" and len(selected) >= 2:
                        continue
                    row = conn.execute(
                        "SELECT content_hash, importance, delivered_windows_json FROM briefing_story_history WHERE story_id = ?",
                        (st["story_id"],),
                    ).fetchone()
                    is_update = False
                    if row is not None:
                        prev_windows = json.loads(row["delivered_windows_json"] or "[]")
                        if window in prev_windows:
                            continue
                        same_hash = row["content_hash"] == st["content_hash"]
                        escalated = st["importance"] == "critical" and row["importance"] != "critical"
                        if same_hash and not escalated:
                            continue
                        is_update = not same_hash or escalated

                    # Category balance (max 2 per category per briefing so one topic doesn't dominate)
                    cat = st["category"]
                    if seen_cats.get(cat, 0) >= 2:
                        continue
                    seen_cats[cat] = seen_cats.get(cat, 0) + 1
                    selected.append({**st, "is_material_update": is_update})
                    if len(selected) >= max_stories:
                        break
        return selected

    def record_story_deliveries(self, stories: list[dict[str, Any]], *, window: str, now_iso: str) -> None:
        with self._lock:
            with self._connect() as conn:
                for st in stories:
                    row = conn.execute(
                        "SELECT delivered_windows_json, first_seen_at FROM briefing_story_history WHERE story_id = ?",
                        (st["story_id"],),
                    ).fetchone()
                    if row is not None:
                        wins = json.loads(row["delivered_windows_json"] or "[]")
                        if window not in wins:
                            wins.append(window)
                        conn.execute(
                            """
                            UPDATE briefing_story_history
                            SET headline = ?, importance = ?, content_hash = ?, source_count = ?,
                                last_updated_at = ?, delivered_windows_json = ?, last_delivered_at = ?
                            WHERE story_id = ?
                            """,
                            (
                                st["headline"],
                                st["importance"],
                                st["content_hash"],
                                st["source_count"],
                                now_iso,
                                json.dumps(wins),
                                now_iso,
                                st["story_id"],
                            ),
                        )
                    else:
                        conn.execute(
                            """
                            INSERT INTO briefing_story_history
                                (story_id, headline, category, importance, content_hash, source_count, first_seen_at, last_updated_at, delivered_windows_json, last_delivered_at)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                st["story_id"],
                                st["headline"],
                                st["category"],
                                st["importance"],
                                st["content_hash"],
                                st["source_count"],
                                now_iso,
                                now_iso,
                                json.dumps([window]),
                                now_iso,
                            ),
                        )

    # -- Briefing Generation & Concise Telegram Formatting --------------------

    def build_briefing(
        self,
        *,
        window: str = "morning",
        articles: list[dict[str, Any]] | None = None,
        weather: dict[str, Any] | None = None,
        commitments: list[dict[str, Any]] | None = None,
        now_dt: datetime | None = None,
    ) -> dict[str, Any]:
        prefs = self.get_preferences()
        tz_name = str(prefs.get("timezone") or "Asia/Jakarta")
        try:
            tz = ZoneInfo(tz_name)
        except Exception:
            tz = WIB
        now = (now_dt or datetime.now(tz)).astimezone(tz)
        win_cfg = (prefs.get("windows") or {}).get(window) or DEFAULT_WINDOWS.get(window, DEFAULT_WINDOWS["morning"])
        label = str(win_cfg.get("label") or f"{window.upper()} BRIEFING")
        max_stories = 4 if window in {"morning", "evening"} else 3

        raw_articles = articles if articles is not None else []
        ranked = self.cluster_and_rank_articles(raw_articles, category_weights=prefs.get("category_weights"))
        stories = self.filter_for_briefing_window(ranked, window=window, max_stories=max_stories)

        lines: list[str] = [
            f"<b>FRIDAY — {html_lib.escape(label)}</b>",
            f"{now.strftime('%d %b %Y · %H:%M')} WIB",
            "",
        ]

        if stories:
            lines.append("<b>TOP STORIES</b>")
            for idx, st in enumerate(stories, 1):
                upd = " <i>(Update)</i>" if st.get("is_material_update") else ""
                hl = html_lib.escape(st["headline"])
                sm = html_lib.escape(st["summary"][:190]) if st.get("summary") else ""
                first_url = next((s["url"] for s in st.get("sources") or [] if s.get("url")), "")
                src_link = f' <a href="{html_lib.escape(first_url)}">[source]</a>' if first_url else ""
                lines.append(f"{idx}. <b>{hl}</b>{upd}")
                if sm:
                    lines.append(f"   {sm}{src_link}")
            lines.append("")

        # Weather (only when genuinely available & fresh — tailored per briefing window)
        if weather and weather.get("ok") and not weather.get("stale"):
            loc = html_lib.escape(str(weather.get("location") or prefs.get("preferred_location") or "Local"))
            window_map = weather.get("windows") if isinstance(weather.get("windows"), dict) else {}
            win_detail = str(window_map.get(window) or "").strip()
            cond = html_lib.escape(win_detail or str(weather.get("summary") or weather.get("condition") or ""))
            obs = html_lib.escape(str(weather.get("observed_at") or ""))
            alerts = [a for a in (weather.get("alerts") or []) if isinstance(a, dict) and a.get("title")]
            if cond or alerts:
                window_title = {
                    "morning": "Today",
                    "midday": "Afternoon Update",
                    "evening": "Evening & Tomorrow",
                    "night": "Tomorrow Morning",
                }.get(window, "")
                suffix = f" <i>({window_title})</i>" if window_title else ""
                lines.append(f"<b>WEATHER — {loc}</b>{suffix}")
                if cond:
                    lines.append(f"• {cond}" + (f" <i>({obs})</i>" if obs else ""))
                for al in alerts[:2]:
                    lines.append(f"• <b>Alert:</b> {html_lib.escape(str(al['title'])[:140])}")
                lines.append("")

        # Commitments / Deadlines (only actionable open items)
        open_items = [c for c in (commitments or []) if c.get("title")]
        if open_items:
            lines.append("<b>YOUR DAY</b>")
            for c in open_items[:3]:
                lines.append(f"• {html_lib.escape(str(c['title'])[:120])}")
            lines.append("")

        if not stories and not (weather and weather.get("ok")) and not open_items:
            lines.append("No critical developments or pending actions for this window.")

        message_html = "\n".join(lines).strip()
        word_count = len(re.findall(r"\S+", re.sub(r"<[^>]+>", " ", message_html)))
        return {
            "ok": True,
            "window": window,
            "briefing_date": now.strftime("%Y-%m-%d"),
            "generated_at": now.isoformat(timespec="seconds"),
            "stories": stories,
            "story_ids": [s["story_id"] for s in stories],
            "word_count": word_count,
            "message_html": message_html[:4000],
        }

    # -- Idempotent Delivery & Breaking News Exception ------------------------

    def evaluate_breaking_alert(self, article: dict[str, Any]) -> dict[str, Any]:
        """Allow immediate delivery ONLY for verified critical developments not already briefed."""
        ranked = self.cluster_and_rank_articles([article])
        if not ranked:
            return {"deliver": False, "reason": "filtered_or_discarded"}
        st = ranked[0]
        if st["importance"] != "critical" or st["credibility"] < 0.80:
            return {"deliver": False, "reason": "below_critical_threshold"}
        with self._lock:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT content_hash FROM briefing_story_history WHERE story_id = ?",
                    (st["story_id"],),
                ).fetchone()
                if row and row["content_hash"] == st["content_hash"]:
                    return {"deliver": False, "reason": "already_delivered"}
        return {"deliver": True, "story": st}

    async def deliver_briefing(
        self,
        *,
        window: str,
        ops_engine: Any | None = None,
        articles: list[dict[str, Any]] | None = None,
        weather: dict[str, Any] | None = None,
        commitments: list[dict[str, Any]] | None = None,
        now_dt: datetime | None = None,
        dry_run: bool = False,
    ) -> dict[str, Any]:
        """Idempotently generate and deliver one briefing per (date, window)."""
        brief = self.build_briefing(
            window=window,
            articles=articles,
            weather=weather,
            commitments=commitments,
            now_dt=now_dt,
        )
        dkey = f"{brief['briefing_date']}:{window}"
        with self._lock:
            with self._connect() as conn:
                existing = conn.execute(
                    "SELECT status, delivered_telegram FROM briefing_deliveries WHERE delivery_key = ?",
                    (dkey,),
                ).fetchone()
                if existing and existing["status"] == "delivered" and not dry_run:
                    return {"ok": True, "skipped": True, "reason": "already_delivered_window", "delivery_key": dkey}

        delivered_tg = 0
        err = ""
        if not dry_run and ops_engine is not None and hasattr(ops_engine, "send_telegram_message"):
            try:
                tg_res = await ops_engine.send_telegram_message(
                    brief["message_html"],
                    kind=f"briefing_{window}",
                    intel_engine=self.intel,
                )
                delivered_tg = 1 if tg_res.get("delivered") else 0
                if not delivered_tg:
                    err = str(tg_res.get("detail") or "telegram_delivery_failed")
            except Exception as exc:
                err = str(exc)[:180]

        if not dry_run:
            if brief["stories"]:
                self.record_story_deliveries(brief["stories"], window=window, now_iso=brief["generated_at"])
            with self._lock:
                with self._connect() as conn:
                    conn.execute(
                        """
                        INSERT OR REPLACE INTO briefing_deliveries
                            (delivery_key, briefing_date, window_name, status, story_ids_json, message_preview, word_count, delivered_telegram, error, created_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            dkey,
                            brief["briefing_date"],
                            window,
                            "delivered" if (delivered_tg or ops_engine is None) else "failed",
                            json.dumps(brief["story_ids"]),
                            brief["message_html"][:300],
                            brief["word_count"],
                            delivered_tg,
                            err,
                            brief["generated_at"],
                        ),
                    )
        return {
            **brief,
            "delivery_key": dkey,
            "delivered_telegram": bool(delivered_tg),
            "dry_run": dry_run,
            "error": err,
        }

    def due_window_for_time(self, now_dt: datetime | None = None) -> str | None:
        """Return the active due briefing window if within its delivery window and not yet sent."""
        prefs = self.get_preferences()
        try:
            tz = ZoneInfo(str(prefs.get("timezone") or "Asia/Jakarta"))
        except Exception:
            tz = WIB
        now = (now_dt or datetime.now(tz)).astimezone(tz)
        windows = prefs.get("windows") or DEFAULT_WINDOWS
        today = now.strftime("%Y-%m-%d")

        # Pick the latest enabled window whose scheduled time has passed today (consolidated catch-up, never multiple stale sends)
        due_name: str | None = None
        latest_mins = -1
        cur_mins = now.hour * 60 + now.minute
        for name, cfg in windows.items():
            if not cfg.get("enabled", True):
                continue
            sched_mins = int(cfg.get("hour", 7)) * 60 + int(cfg.get("minute", 0))
            if cur_mins >= sched_mins and sched_mins > latest_mins:
                dkey = f"{today}:{name}"
                with self._lock:
                    with self._connect() as conn:
                        row = conn.execute(
                            "SELECT status FROM briefing_deliveries WHERE delivery_key = ?",
                            (dkey,),
                        ).fetchone()
                if row is None or row["status"] != "delivered":
                    latest_mins = sched_mins
                    due_name = name
        return due_name

    def list_deliveries(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            with self._connect() as conn:
                rows = conn.execute(
                    "SELECT * FROM briefing_deliveries ORDER BY created_at DESC LIMIT ?",
                    (max(1, min(100, int(limit))),),
                ).fetchall()
        return [dict(r) for r in rows]
