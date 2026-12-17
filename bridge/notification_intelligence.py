"""Friday Telegram Notification Intelligence, Priority Engine, 12-Hour Digest & NL Preferences.

Reuses AOI's canonical SQLite database (`ops_state.db` via `PersonalOSEngine._connect()`)
with strictly additive tables — zero parallel databases, zero extra daemons.

Core responsibilities:
1. Priority classification (P0 Critical .. P4 Noise) with explainable reasons.
2. Event fingerprinting, cross-source deduplication, story clustering & cooldowns.
3. Location- and commute-aware weather & disaster rules (BMKG/BNPB/BPBD trusted sources).
4. Durable 12-hour editorial digest aggregation, quiet-hours deferral & restart recovery.
5. Persistent user preferences & natural-language preference/transparency management.
"""

from __future__ import annotations

import copy
import hashlib
import html as html_lib
import json
import os
import re
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Callable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DEFAULT_TIMEZONE = "Asia/Jakarta"

PRIORITY_ORDER = {"P0": 0, "P1": 1, "P2": 2, "P3": 3, "P4": 4}

TRUSTED_DISASTER_SOURCES = {
    "bmkg",
    "bnpb",
    "bpbd",
    "basarnas",
    "pvmbg",
    "kemenhub",
    "kai",
    "transjakarta",
    "jasamarga",
    "official",
    "government",
}

DISASTER_KEYWORDS = (
    "banjir",
    "flood",
    "gempa",
    "earthquake",
    "tsunami",
    "erupsi",
    "volcan",
    "longsor",
    "landslide",
    "badai",
    "severe storm",
    "angin puting beliung",
    "evakuasi",
    "evacuation",
    "peringatan dini",
    "red alert",
    "cuaca ekstrem",
    "extreme weather",
)

CRITICAL_SECURITY_KEYWORDS = (
    "unauthorized login",
    "compromise",
    "breach",
    "ransomware",
    "ssh intrusion",
    "token leaked",
    "account takeover",
    "critical outage",
    "service down",
    "aoi down",
    "disk full",
)

ROUTINE_NOISE_PATTERNS = (
    "heartbeat",
    "sync completed",
    "cache warmed",
    "routine check",
    "crawl cycle finished",
    "minor fluctuation",
    "rumor",
    "unverified",
)

CATEGORY_SECTION_MAP = {
    "disaster": ("01", "NEEDS YOUR ATTENTION"),
    "system_alerts": ("01", "NEEDS YOUR ATTENTION"),
    "cybersecurity": ("02", "TECHNOLOGY & AI"),
    "ai_tech": ("02", "TECHNOLOGY & AI"),
    "research": ("02", "TECHNOLOGY & AI"),
    "markets": ("03", "MARKETS & ECONOMY"),
    "indonesia_news": ("04", "INDONESIA & WORLD"),
    "international_news": ("04", "INDONESIA & WORLD"),
    "geopolitics": ("04", "INDONESIA & WORLD"),
    "academic_work": ("05", "PERSONAL CONTEXT"),
    "personal_reminders": ("05", "PERSONAL CONTEXT"),
    "habit_nudges": ("05", "PERSONAL CONTEXT"),
    "weather": ("06", "ENVIRONMENT & COMMUTE"),
    "general": ("07", "INTERESTING, BUT NOT URGENT"),
}

DEFAULT_PREFERENCES: dict[str, Any] = {
    "mode": "digest_and_critical",  # digest_only | digest_and_critical | balanced | custom
    "timezone": DEFAULT_TIMEZONE,
    "digest_cadence_hours": 12,
    "briefings": {
        "morning": {"enabled": True, "time": "06:30", "label": "Morning Briefing"},
        "midday": {"enabled": False, "time": "12:00", "label": "Midday Digest"},
        "evening": {"enabled": True, "time": "18:30", "label": "Evening Digest"},
        "overnight": {"enabled": False, "time": "06:00", "label": "Overnight Summary"},
    },
    "quiet_hours": {
        "enabled": True,
        "start": "23:00",
        "end": "06:00",
        "allow_p0_critical": True,
    },
    "categories": {
        "ai_tech": "digest",
        "cybersecurity": "critical_immediate",
        "indonesia_news": "digest",
        "international_news": "digest",
        "markets": "digest",
        "weather": "digest",
        "disaster": "critical_immediate",
        "geopolitics": "digest",
        "academic_work": "digest",
        "personal_reminders": "critical_immediate",
        "system_alerts": "critical_immediate",
        "research": "digest",
        "habit_nudges": "digest",
    },
    "locations": [
        {
            "id": "home",
            "label": "Home (Bekasi)",
            "area": "bekasi",
            "aliases": ["bekasi", "pekayon", "bekasi selatan", "jabodetabek"],
            "sensitivity": "normal",
        },
        {
            "id": "work",
            "label": "Workplace (Cikarang)",
            "area": "cikarang",
            "aliases": ["cikarang", "kabupaten bekasi", "jababeka", "kalimalang"],
            "sensitivity": "normal",
        },
        {
            "id": "campus",
            "label": "Campus (UNDIRA)",
            "area": "jakarta barat",
            "aliases": ["undira", "jakarta barat", "duri kepa", "tanjung duren", "jakarta"],
            "sensitivity": "normal",
        },
    ],
    "commute": {
        "enabled": True,
        "weekends_enabled": False,
        "morning_window": "06:00-08:30",
        "evening_window": "17:00-20:00",
        "flood_alert_enabled": True,
    },
    "personalization": {
        "conciseness": "balanced",  # compact | balanced | detailed
        "language": "id_en",  # id_en | id | en
        "formality": "casual",  # casual | neutral | formal
        "emoji": "minimal",  # none | minimal | normal
        "daily_regular_budget": 6,
    },
    "muted_topics": [],
}


def _safe_zone(tz_name: str | None) -> ZoneInfo:
    try:
        return ZoneInfo(tz_name or DEFAULT_TIMEZONE)
    except (ZoneInfoNotFoundError, Exception):
        return ZoneInfo(DEFAULT_TIMEZONE)


def _now_ms(override: int | None = None) -> int:
    return int(override) if override is not None else int(time.time() * 1000)


def _normalize_text(text: str) -> str:
    cleaned = re.sub(r"https?://\S+", " ", str(text or "").lower())
    cleaned = re.sub(r"[^a-z0-9\s]", " ", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def _tokenize(text: str) -> set[str]:
    stop = {
        "the", "and", "for", "with", "from", "that", "this", "into", "over", "after",
        "yang", "dan", "untuk", "dari", "pada", "dengan", "atau", "akan", "telah",
        "hari", "ini", "ada", "di", "ke", "saat", "baru", "update", "news", "alert",
    }
    return {t for t in _normalize_text(text).split() if len(t) >= 3 and t not in stop}


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    union = a | b
    return len(a & b) / len(union) if union else 0.0


def _make_fingerprint(category: str, topic: str, title: str) -> str:
    tokens = sorted(_tokenize(f"{topic} {title}"))[:12]
    seed = f"{category.lower().strip()}|{' '.join(tokens) or _normalize_text(title)[:80]}"
    return hashlib.sha256(seed.encode("utf-8")).hexdigest()[:24]


def _parse_hhmm(value: str, fallback: tuple[int, int]) -> tuple[int, int]:
    m = re.match(r"^\s*(\d{1,2})[:.](\d{2})\s*$", str(value or ""))
    if not m:
        return fallback
    h, mn = int(m.group(1)), int(m.group(2))
    if 0 <= h <= 23 and 0 <= mn <= 59:
        return h, mn
    return fallback


def _in_hhmm_window(now_local: datetime, start_str: str, end_str: str) -> bool:
    sh, sm = _parse_hhmm(start_str, (23, 0))
    eh, em = _parse_hhmm(end_str, (6, 0))
    cur = now_local.hour * 60 + now_local.minute
    start = sh * 60 + sm
    end = eh * 60 + em
    if start == end:
        return False
    if start < end:
        return start <= cur < end
    # Wraps midnight (e.g. 23:00 -> 06:00)
    return cur >= start or cur < end


def _deep_merge(base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for k, v in patch.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def _map_raw_category(raw: str, title: str = "", summary: str = "") -> str:
    low = str(raw or "").lower().strip()
    blob = f"{low} {title} {summary}".lower()
    if low in CATEGORY_SECTION_MAP:
        return low
    if any(k in low for k in ("disaster", "flood", "banjir", "gempa", "bmkg", "bnpb")):
        return "disaster"
    if any(k in low for k in ("weather", "cuaca", "commute", "rain", "hujan")):
        return "weather"
    if any(k in low for k in ("geopolit", "conflict", "war", "military")):
        return "geopolitics"
    if any(k in low for k in ("ai", "ml", "silicon", "dev_tools", "laptop", "monitor", "audio", "tech")):
        return "ai_tech"
    if any(k in low for k in ("sec", "cve", "infra_security")):
        return "cybersecurity"
    if any(k in low for k in ("market", "crypto", "gold", "emas", "finance", "economy", "bom")):
        return "markets"
    if any(k in low for k in ("indonesia", "politics")):
        return "indonesia_news"
    if any(k in low for k in ("campus", "kulon", "undira", "academic", "work", "project")):
        return "academic_work"
    if any(k in low for k in ("habit", "nudge")):
        return "habit_nudges"
    if any(k in low for k in ("reminder", "task")):
        return "personal_reminders"
    if any(k in low for k in ("system", "doctor", "ops", "health", "outage")):
        return "system_alerts"
    if any(k in low for k in ("research", "arxiv", "paper")):
        return "research"
    if any(k in blob for k in DISASTER_KEYWORDS):
        return "disaster"
    return "general"


class NotificationIntelligenceEngine:
    """Unified priority classification, deduplication, 12h digest & NL preference engine."""

    def __init__(
        self,
        *,
        connect_fn: Callable[[], sqlite3.Connection],
        lock: threading.RLock | None = None,
        owner_key: str = "primary_owner",
    ) -> None:
        self._connect = connect_fn
        self._lock = lock or threading.RLock()
        self.owner_key = owner_key
        self._schema_ready = False
        self.ensure_schema()

    def ensure_schema(self) -> None:
        if self._schema_ready:
            return
        with self._lock:
            conn = self._connect()
            try:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS tg_notification_events (
                        id TEXT PRIMARY KEY,
                        fingerprint TEXT NOT NULL,
                        category TEXT NOT NULL,
                        topic TEXT NOT NULL DEFAULT '',
                        title TEXT NOT NULL,
                        summary TEXT NOT NULL DEFAULT '',
                        source TEXT NOT NULL DEFAULT 'aoi',
                        source_url TEXT NOT NULL DEFAULT '',
                        source_ts TEXT NOT NULL DEFAULT '',
                        detected_at_ms INTEGER NOT NULL,
                        geo_location TEXT NOT NULL DEFAULT '',
                        severity TEXT NOT NULL DEFAULT 'low',
                        confidence REAL NOT NULL DEFAULT 0.7,
                        priority TEXT NOT NULL DEFAULT 'P3',
                        priority_reason TEXT NOT NULL DEFAULT '',
                        personal_relevance REAL NOT NULL DEFAULT 0.5,
                        actionability TEXT NOT NULL DEFAULT 'none',
                        delivery_policy TEXT NOT NULL DEFAULT 'digest',
                        status TEXT NOT NULL DEFAULT 'detected',
                        digest_id TEXT,
                        related_event_ids_json TEXT NOT NULL DEFAULT '[]',
                        sources_json TEXT NOT NULL DEFAULT '[]',
                        metadata_json TEXT NOT NULL DEFAULT '{}',
                        updated_at_ms INTEGER NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_tg_ev_status_pri
                        ON tg_notification_events(status, priority, detected_at_ms);
                    CREATE INDEX IF NOT EXISTS idx_tg_ev_fp
                        ON tg_notification_events(fingerprint, detected_at_ms);

                    CREATE TABLE IF NOT EXISTS tg_notification_digests (
                        id TEXT PRIMARY KEY,
                        window_key TEXT UNIQUE NOT NULL,
                        window_label TEXT NOT NULL,
                        event_count INTEGER NOT NULL DEFAULT 0,
                        suppressed_count INTEGER NOT NULL DEFAULT 0,
                        dedup_count INTEGER NOT NULL DEFAULT 0,
                        rendered_text TEXT NOT NULL DEFAULT '',
                        status TEXT NOT NULL DEFAULT 'scheduled',
                        telegram_message_ids_json TEXT NOT NULL DEFAULT '[]',
                        scheduled_for_ms INTEGER NOT NULL,
                        sent_at_ms INTEGER,
                        error TEXT NOT NULL DEFAULT '',
                        created_at_ms INTEGER NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_tg_digests_created
                        ON tg_notification_digests(created_at_ms DESC);

                    CREATE TABLE IF NOT EXISTS tg_notification_prefs (
                        owner_key TEXT PRIMARY KEY,
                        prefs_json TEXT NOT NULL,
                        updated_at_ms INTEGER NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS tg_callback_tokens (
                        token TEXT PRIMARY KEY,
                        owner_id TEXT NOT NULL,
                        action TEXT NOT NULL,
                        payload_json TEXT NOT NULL DEFAULT '{}',
                        expires_at_ms INTEGER NOT NULL,
                        used_at_ms INTEGER
                    );
                    """
                )
                conn.commit()
                self._schema_ready = True
            finally:
                conn.close()

    # ── Persistent Preferences ────────────────────────────────────────────────

    def get_preferences(self) -> dict[str, Any]:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    "SELECT prefs_json FROM tg_notification_prefs WHERE owner_key = ?",
                    (self.owner_key,),
                ).fetchone()
            finally:
                conn.close()
        if not row:
            return copy.deepcopy(DEFAULT_PREFERENCES)
        try:
            saved = json.loads(row[0] or "{}")
            return _deep_merge(DEFAULT_PREFERENCES, saved if isinstance(saved, dict) else {})
        except Exception:
            return copy.deepcopy(DEFAULT_PREFERENCES)

    def update_preferences(self, patch: dict[str, Any], *, now_ms: int | None = None) -> dict[str, Any]:
        self.ensure_schema()
        merged = _deep_merge(self.get_preferences(), patch)
        ts = _now_ms(now_ms)
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO tg_notification_prefs (owner_key, prefs_json, updated_at_ms)
                    VALUES (?, ?, ?)
                    ON CONFLICT(owner_key) DO UPDATE SET prefs_json = excluded.prefs_json, updated_at_ms = excluded.updated_at_ms
                    """,
                    (self.owner_key, json.dumps(merged, ensure_ascii=False), ts),
                )
                conn.commit()
            finally:
                conn.close()
        return merged

    def reset_preferences(self, *, now_ms: int | None = None) -> dict[str, Any]:
        self.ensure_schema()
        fresh = copy.deepcopy(DEFAULT_PREFERENCES)
        ts = _now_ms(now_ms)
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO tg_notification_prefs (owner_key, prefs_json, updated_at_ms)
                    VALUES (?, ?, ?)
                    ON CONFLICT(owner_key) DO UPDATE SET prefs_json = excluded.prefs_json, updated_at_ms = excluded.updated_at_ms
                    """,
                    (self.owner_key, json.dumps(fresh, ensure_ascii=False), ts),
                )
                conn.commit()
            finally:
                conn.close()
        return fresh

    # ── Geographic & Commute Relevance Helpers ────────────────────────────────

    def _matches_user_location(self, geo: str, text_blob: str, prefs: dict[str, Any]) -> tuple[bool, str]:
        hay = f"{geo} {text_blob}".lower()
        for loc in prefs.get("locations") or []:
            aliases = [str(loc.get("area") or "").lower()] + [str(a).lower() for a in (loc.get("aliases") or [])]
            for alias in aliases:
                if alias and len(alias) >= 3 and alias in hay:
                    return True, str(loc.get("label") or loc.get("area") or alias)
        return False, ""

    def _is_commute_window(self, now_local: datetime, prefs: dict[str, Any]) -> bool:
        commute = prefs.get("commute") or {}
        if not commute.get("enabled", True):
            return False
        if now_local.weekday() >= 5 and not commute.get("weekends_enabled", False):
            return False
        for key in ("morning_window", "evening_window"):
            win = str(commute.get(key) or "")
            if "-" in win:
                s, e = win.split("-", 1)
                if _in_hhmm_window(now_local, s, e):
                    return True
        return False

    def is_quiet_hours(self, *, prefs: dict[str, Any] | None = None, now_ms: int | None = None) -> bool:
        cfg = prefs or self.get_preferences()
        qh = cfg.get("quiet_hours") or {}
        if not qh.get("enabled", True):
            return False
        tz = _safe_zone(cfg.get("timezone"))
        now_local = datetime.fromtimestamp(_now_ms(now_ms) / 1000.0, tz=tz)
        return _in_hhmm_window(now_local, str(qh.get("start", "23:00")), str(qh.get("end", "06:00")))

    # ── Deterministic + Explainable Priority Classification ───────────────────

    def classify_event(
        self,
        event: dict[str, Any],
        *,
        prefs: dict[str, Any] | None = None,
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        cfg = prefs or self.get_preferences()
        tz = _safe_zone(cfg.get("timezone"))
        ts = _now_ms(now_ms)
        now_local = datetime.fromtimestamp(ts / 1000.0, tz=tz)

        title = str(event.get("title") or "").strip()
        summary = str(event.get("summary") or event.get("message") or "").strip()
        category = _map_raw_category(str(event.get("category") or ""), title, summary)
        source = str(event.get("source") or "aoi").strip()
        source_low = source.lower()
        geo = str(event.get("geo_location") or "").strip()
        severity = str(event.get("severity") or "low").lower().strip()
        confidence = float(event.get("confidence") if event.get("confidence") is not None else 0.72)
        confidence = max(0.0, min(1.0, confidence))
        blob = f"{title} {summary}".lower()

        # Check muted topics first
        for muted in cfg.get("muted_topics") or []:
            m_clean = str(muted).strip().lower()
            if m_clean and m_clean in blob:
                return {
                    "category": category,
                    "priority": "P4",
                    "delivery_policy": "suppressed",
                    "reason": f"Suppressed because topic '{muted}' is muted by user preferences.",
                    "matched_location": "",
                    "personal_relevance": 0.05,
                }

        # Check category disabled / silent policy
        cat_policy = (cfg.get("categories") or {}).get(category, "digest")
        if cat_policy == "disabled":
            return {
                "category": category,
                "priority": "P4",
                "delivery_policy": "suppressed",
                "reason": f"Category '{category}' is disabled for Telegram.",
                "matched_location": "",
                "personal_relevance": 0.1,
            }
        if cat_policy == "silent":
            return {
                "category": category,
                "priority": "P4",
                "delivery_policy": "suppressed",
                "reason": f"Category '{category}' is set to silent/in-app only.",
                "matched_location": "",
                "personal_relevance": 0.2,
            }

        # Explicit noise / low-confidence filter
        if confidence < 0.45 or any(p in blob for p in ROUTINE_NOISE_PATTERNS):
            return {
                "category": category,
                "priority": "P4",
                "delivery_policy": "suppressed",
                "reason": "Low-confidence or routine background noise kept in AOI feed only.",
                "matched_location": "",
                "personal_relevance": 0.15,
            }

        loc_match, matched_label = self._matches_user_location(geo, blob, cfg)
        in_commute = self._is_commute_window(now_local, cfg)
        trusted_source = any(tsrc in source_low for tsrc in TRUSTED_DISASTER_SOURCES) or bool(
            event.get("official_alert")
        )
        mode = str(cfg.get("mode") or "digest_and_critical")

        # 1. Disaster / Severe Weather Emergency Evaluation (strict P0 gate)
        is_disaster_signal = category == "disaster" or any(k in blob for k in DISASTER_KEYWORDS)
        if is_disaster_signal:
            if severity in {"critical", "emergency", "high"} and trusted_source and confidence >= 0.75 and loc_match:
                policy = "immediate" if mode != "digest_only" else "digest"
                return {
                    "category": "disaster",
                    "priority": "P0",
                    "delivery_policy": policy,
                    "reason": f"Official {source} emergency/severe-weather warning affecting {matched_label} (confidence {confidence:.0%}).",
                    "matched_location": matched_label,
                    "personal_relevance": 0.98,
                }
            if severity in {"high", "warning"} and loc_match and in_commute and confidence >= 0.7:
                policy = "immediate" if (mode != "digest_only" and cat_policy == "critical_immediate") else "digest"
                return {
                    "category": category,
                    "priority": "P1",
                    "delivery_policy": policy,
                    "reason": f"High-impact weather/disruption along {matched_label} during active commute window.",
                    "matched_location": matched_label,
                    "personal_relevance": 0.88,
                }
            return {
                "category": category,
                "priority": "P2",
                "delivery_policy": "digest",
                "reason": "Weather or disaster report lacks imminent local emergency threshold; routed to digest.",
                "matched_location": matched_label,
                "personal_relevance": 0.6 if loc_match else 0.35,
            }

        # 2. Critical Security / Infrastructure Outage
        if category in {"cybersecurity", "system_alerts"}:
            if severity in {"critical", "emergency"} or (
                severity == "high" and any(k in blob for k in CRITICAL_SECURITY_KEYWORDS)
            ):
                policy = "immediate" if (mode != "digest_only" and cat_policy == "critical_immediate") else "digest"
                return {
                    "category": category,
                    "priority": "P0",
                    "delivery_policy": policy,
                    "reason": f"Critical {category.replace('_', ' ')} incident requiring immediate attention.",
                    "matched_location": matched_label,
                    "personal_relevance": 0.95,
                }
            return {
                "category": category,
                "priority": "P2",
                "delivery_policy": "digest",
                "reason": "Non-critical security/system update batched into next scheduled briefing.",
                "matched_location": matched_label,
                "personal_relevance": 0.65,
            }

        # 3. Urgent Personal Reminders / Deadlines
        if category == "personal_reminders" and severity in {"critical", "high", "urgent"}:
            policy = "immediate" if cat_policy == "critical_immediate" else "digest"
            return {
                "category": category,
                "priority": "P1",
                "delivery_policy": policy,
                "reason": "Time-sensitive personal reminder or urgent deadline.",
                "matched_location": matched_label,
                "personal_relevance": 0.92,
            }

        # 4. Geopolitics — strict non-interruption unless direct material safety/travel impact
        if category == "geopolitics":
            direct_impact = bool(event.get("direct_personal_impact")) and severity == "critical" and trusted_source
            if direct_impact and mode != "digest_only":
                return {
                    "category": "geopolitics",
                    "priority": "P1",
                    "delivery_policy": "immediate",
                    "reason": "Verified geopolitical escalation with direct material personal impact.",
                    "matched_location": matched_label,
                    "personal_relevance": 0.85,
                }
            return {
                "category": "geopolitics",
                "priority": "P2",
                "delivery_policy": "digest",
                "reason": "Geopolitical development has no direct immediate safety impact; included in digest.",
                "matched_location": matched_label,
                "personal_relevance": 0.55,
            }

        # 5. Ordinary Weather — NEVER emergency
        if category == "weather":
            if in_commute and loc_match and severity in {"high", "warning"}:
                return {
                    "category": "weather",
                    "priority": "P2",
                    "delivery_policy": "digest",
                    "reason": f"Commute rain heads-up for {matched_label}; placed prominently in briefing.",
                    "matched_location": matched_label,
                    "personal_relevance": 0.78,
                }
            return {
                "category": "weather",
                "priority": "P3",
                "delivery_policy": "digest",
                "reason": "Routine weather forecast batched into scheduled briefing.",
                "matched_location": matched_label,
                "personal_relevance": 0.5 if loc_match else 0.3,
            }

        # 6. Routine Intel, AI/Tech, Markets, Research, Academic, Habit Nudges -> ALWAYS Digest
        if category in {"ai_tech", "markets", "academic_work", "indonesia_news", "international_news"}:
            pri = "P2" if severity in {"high", "medium", "important"} or confidence >= 0.75 else "P3"
            return {
                "category": category,
                "priority": pri,
                "delivery_policy": "digest",
                "reason": f"Relevant {category.replace('_', ' ')} update aggregated for next 12-hour briefing.",
                "matched_location": matched_label,
                "personal_relevance": 0.72 if pri == "P2" else 0.5,
            }

        return {
            "category": category,
            "priority": "P3",
            "delivery_policy": "digest",
            "reason": "Informational update scheduled for next digest.",
            "matched_location": matched_label,
            "personal_relevance": 0.45,
        }

    # ── Event Ingestion, Deduplication, Story Merging & Delivery Routing ──────

    def ingest_event(
        self,
        event: dict[str, Any],
        *,
        send_fn: Callable[[str, dict[str, Any] | None], dict[str, Any]] | None = None,
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        """Evaluate, deduplicate, cluster, persist, and route a candidate notification event."""
        self.ensure_schema()
        ts = _now_ms(now_ms)
        prefs = self.get_preferences()
        title = str(event.get("title") or "Untitled Update").strip()[:220]
        summary = str(event.get("summary") or event.get("message") or "").strip()[:1200]
        topic = str(event.get("topic") or "").strip()[:120]
        source = str(event.get("source") or "aoi").strip()[:100]
        source_url = str(event.get("source_url") or event.get("url") or "").strip()[:500]
        source_ts = str(event.get("source_ts") or "").strip()[:64]
        geo = str(event.get("geo_location") or "").strip()[:120]
        severity = str(event.get("severity") or "low").lower().strip()
        confidence = float(event.get("confidence") if event.get("confidence") is not None else 0.72)

        classification = self.classify_event(event, prefs=prefs, now_ms=ts)
        category = classification["category"]
        priority = classification["priority"]
        policy = classification["delivery_policy"]
        reason = classification["reason"]
        fp = str(event.get("fingerprint") or _make_fingerprint(category, topic, title))

        incoming_tokens = _tokenize(f"{topic} {title} {summary[:180]}")
        window_cutoff_ms = ts - (18 * 3600 * 1000)

        with self._lock:
            conn = self._connect()
            try:
                recent = conn.execute(
                    """
                    SELECT id, fingerprint, category, topic, title, summary, severity, priority, status,
                           sources_json, related_event_ids_json
                    FROM tg_notification_events
                    WHERE detected_at_ms >= ?
                    ORDER BY detected_at_ms DESC
                    LIMIT 120
                    """,
                    (window_cutoff_ms,),
                ).fetchall()

                duplicate_row = None
                for row in recent:
                    if row[1] == fp:
                        duplicate_row = row
                        break
                    if row[2] == category:
                        existing_tokens = _tokenize(f"{row[3]} {row[4]} {row[5][:180]}")
                        if _jaccard(incoming_tokens, existing_tokens) >= 0.52:
                            duplicate_row = row
                            break

                if duplicate_row is not None:
                    existing_id = duplicate_row[0]
                    existing_sev = str(duplicate_row[6] or "low")
                    existing_pri = str(duplicate_row[7] or "P3")
                    existing_status = str(duplicate_row[8] or "queued")
                    sources_list = json.loads(duplicate_row[9] or "[]")
                    source_entry = {"source": source, "url": source_url, "title": title[:140], "ts": source_ts}
                    if not any(s.get("source") == source and s.get("url") == source_url for s in sources_list):
                        sources_list.append(source_entry)

                    # Only escalate an already-sent critical event if severity materially worsens
                    sev_rank = {"low": 1, "medium": 2, "warning": 3, "high": 4, "critical": 5, "emergency": 6}
                    material_escalation = (
                        priority == "P0"
                        and sev_rank.get(severity, 1) > sev_rank.get(existing_sev, 1)
                        and existing_status == "sent"
                    )
                    if not material_escalation:
                        conn.execute(
                            """
                            UPDATE tg_notification_events
                            SET sources_json = ?, updated_at_ms = ?
                            WHERE id = ?
                            """,
                            (json.dumps(sources_list, ensure_ascii=False), ts, existing_id),
                        )
                        conn.commit()
                        return {
                            "ok": True,
                            "event_id": existing_id,
                            "deduplicated": True,
                            "merged_into": existing_id,
                            "priority": existing_pri,
                            "status": "merged_duplicate",
                            "delivery_policy": "suppressed_duplicate",
                            "reason": f"Merged cross-source duplicate into existing event {existing_id} ({len(sources_list)} sources).",
                            "sent_immediately": False,
                        }

                # New event record
                ev_id = f"tev-{uuid.uuid4().hex[:10]}"
                sources_json = json.dumps(
                    [{"source": source, "url": source_url, "title": title[:140], "ts": source_ts}],
                    ensure_ascii=False,
                )
                status = "suppressed" if policy == "suppressed" else "queued"
                quiet_now = self.is_quiet_hours(prefs=prefs, now_ms=ts)
                allow_p0_quiet = bool((prefs.get("quiet_hours") or {}).get("allow_p0_critical", True))

                should_send_now = False
                if policy == "immediate":
                    if priority == "P0":
                        should_send_now = (not quiet_now) or allow_p0_quiet
                    else:
                        should_send_now = not quiet_now

                sent_immediately = False
                telegram_result: dict[str, Any] | None = None
                if should_send_now and send_fn is not None:
                    alert_text = self.format_critical_alert(
                        {
                            "id": ev_id,
                            "title": title,
                            "summary": summary,
                            "category": category,
                            "priority": priority,
                            "severity": severity,
                            "confidence": confidence,
                            "source": source,
                            "source_url": source_url,
                            "source_ts": source_ts,
                            "geo_location": classification.get("matched_location") or geo,
                            "reason": reason,
                        }
                    )
                    markup = {
                        "inline_keyboard": [
                            [
                                {"text": "Acknowledge", "callback_data": f"alert:ack:{ev_id}"},
                                {"text": "Why Urgent?", "callback_data": f"alert:why:{ev_id}"},
                            ]
                        ]
                    }
                    try:
                        telegram_result = send_fn(alert_text, markup)
                        if isinstance(telegram_result, dict) and (
                            telegram_result.get("delivered") or telegram_result.get("ok")
                        ):
                            status = "sent"
                            sent_immediately = True
                        else:
                            status = "failed"
                    except Exception:
                        status = "failed"
                elif policy == "immediate" and not should_send_now:
                    # Deferred due to quiet hours -> queue into next digest
                    status = "queued"
                    reason = f"{reason} Deferred during quiet hours into next briefing."

                conn.execute(
                    """
                    INSERT INTO tg_notification_events (
                        id, fingerprint, category, topic, title, summary, source, source_url,
                        source_ts, detected_at_ms, geo_location, severity, confidence, priority,
                        priority_reason, personal_relevance, actionability, delivery_policy,
                        status, related_event_ids_json, sources_json, metadata_json, updated_at_ms
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        ev_id,
                        fp,
                        category,
                        topic,
                        title,
                        summary,
                        source,
                        source_url,
                        source_ts,
                        ts,
                        classification.get("matched_location") or geo,
                        severity,
                        confidence,
                        priority,
                        reason,
                        float(classification.get("personal_relevance", 0.5)),
                        str(event.get("actionability") or ("immediate" if priority == "P0" else "review")),
                        policy,
                        status,
                        "[]",
                        sources_json,
                        json.dumps(event.get("metadata") or {}, ensure_ascii=False, default=str),
                        ts,
                    ),
                )
                conn.commit()
            finally:
                conn.close()

        return {
            "ok": True,
            "event_id": ev_id,
            "deduplicated": False,
            "category": category,
            "priority": priority,
            "status": status,
            "delivery_policy": policy,
            "reason": reason,
            "sent_immediately": sent_immediately,
            "telegram_result": telegram_result,
        }

    # ── Editorial Formatters ──────────────────────────────────────────────────

    def format_critical_alert(self, ev: dict[str, Any]) -> str:
        loc = html_lib.escape(str(ev.get("geo_location") or "Relevant Area"))
        src = html_lib.escape(str(ev.get("source") or "Verified Source"))
        title = html_lib.escape(str(ev.get("title") or "Critical Alert"))
        summary = html_lib.escape(str(ev.get("summary") or ""))
        sev = html_lib.escape(str(ev.get("severity") or "critical").upper())
        conf = f"{float(ev.get('confidence') or 0.85):.0%}"
        ts_note = f" ({html_lib.escape(str(ev['source_ts']))})" if ev.get("source_ts") else ""
        lines = [
            f"<b>FRIDAY · CRITICAL ALERT ({ev.get('priority', 'P0')})</b>",
            f"<b>{title}</b>",
            "",
            summary,
            "",
            f"• <b>Area:</b> {loc}",
            f"• <b>Severity / Confidence:</b> {sev} · {conf}",
            f"• <b>Source:</b> {src}{ts_note}",
        ]
        if ev.get("source_url"):
            lines.append(f"• <a href=\"{html_lib.escape(str(ev['source_url']))}\">Original source</a>")
        return "\n".join(line for line in lines if line is not None)

    def compose_digest(
        self,
        *,
        window_label: str = "12-Hour Briefing",
        now_ms: int | None = None,
        max_events: int = 24,
    ) -> dict[str, Any]:
        """Aggregate all queued digest-eligible events into an editorial Friday briefing."""
        self.ensure_schema()
        prefs = self.get_preferences()
        conciseness = str((prefs.get("personalization") or {}).get("conciseness") or "balanced")
        ts = _now_ms(now_ms)
        tz = _safe_zone(prefs.get("timezone"))
        now_local = datetime.fromtimestamp(ts / 1000.0, tz=tz)

        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT id, category, topic, title, summary, source, source_url,
                           priority, priority_reason, personal_relevance, sources_json, geo_location
                    FROM tg_notification_events
                    WHERE status = 'queued' AND priority IN ('P0', 'P1', 'P2', 'P3')
                    ORDER BY
                        CASE priority WHEN 'P0' THEN 0 WHEN 'P1' THEN 1 WHEN 'P2' THEN 2 ELSE 3 END ASC,
                        personal_relevance DESC,
                        detected_at_ms DESC
                    LIMIT ?
                    """,
                    (max_events,),
                ).fetchall()
                suppressed_count = conn.execute(
                    "SELECT COUNT(*) FROM tg_notification_events WHERE status = 'suppressed' AND detected_at_ms >= ?",
                    (ts - 12 * 3600 * 1000,),
                ).fetchone()[0]
            finally:
                conn.close()

        if not rows:
            return {
                "ok": True,
                "empty": True,
                "event_ids": [],
                "event_count": 0,
                "suppressed_count": int(suppressed_count or 0),
                "dedup_count": 0,
                "rendered_text": "",
                "chunks": [],
            }

        sections: dict[tuple[str, str], list[dict[str, Any]]] = {}
        event_ids: list[str] = []
        dedup_count = 0

        for r in rows:
            ev_id = r[0]
            cat = r[1]
            sources = json.loads(r[10] or "[]")
            if len(sources) > 1:
                dedup_count += len(sources) - 1
            sec_key = CATEGORY_SECTION_MAP.get(cat, ("07", "INTERESTING, BUT NOT URGENT"))
            if r[7] in {"P0", "P1"}:
                sec_key = ("01", "NEEDS YOUR ATTENTION")
            sections.setdefault(sec_key, []).append(
                {
                    "id": ev_id,
                    "category": cat,
                    "topic": r[2],
                    "title": r[3],
                    "summary": r[4],
                    "source": r[5],
                    "source_url": r[6],
                    "priority": r[7],
                    "reason": r[8],
                    "sources": sources,
                    "geo": r[11],
                }
            )
            event_ids.append(ev_id)

        max_per_section = 2 if conciseness == "compact" else (4 if conciseness == "balanced" else 6)
        date_stamp = now_local.strftime("%a, %d %b %Y · %H:%M WIB")
        p1_count = sum(1 for r in rows if r[7] in {"P0", "P1"})
        opening = (
            f"Ada {p1_count} hal prioritas tinggi dan {len(rows) - p1_count} perkembangan relevan yang sudah dirangkum dari periode terakhir."
            if p1_count > 0
            else f"Tidak ada emergency. Berikut {len(rows)} ringkasan paling relevan dalam periode ini."
        )

        lines: list[str] = [
            f"<b>FRIDAY — {html_lib.escape(window_label.upper())}</b>",
            f"<i>{html_lib.escape(date_stamp)}</i>",
            "",
            html_lib.escape(opening),
        ]

        for (sec_num, sec_title) in sorted(sections.keys()):
            items = sections[(sec_num, sec_title)][:max_per_section]
            lines.append("")
            lines.append(f"<b>{sec_num} — {html_lib.escape(sec_title)}</b>")
            for item in items:
                title_esc = html_lib.escape(item["title"])
                summary_trim = item["summary"].strip()
                if conciseness == "compact":
                    summary_trim = summary_trim[:110]
                else:
                    summary_trim = summary_trim[:200]
                src_count = len(item["sources"])
                src_note = (
                    f"{src_count} sources"
                    if src_count > 1
                    else (item["source"] or "AOI")
                )
                line = f"• <b>{title_esc}</b>"
                if summary_trim:
                    line += f" — {html_lib.escape(summary_trim)}"
                if item["source_url"]:
                    line += f' (<a href="{html_lib.escape(item["source_url"])}">{html_lib.escape(src_note)}</a>)'
                else:
                    line += f" <i>({html_lib.escape(src_note)})</i>"
                lines.append(line)

        footer_parts = [f"{len(rows)} items"]
        if dedup_count:
            footer_parts.append(f"{dedup_count} duplicates merged")
        if suppressed_count:
            footer_parts.append(f"{suppressed_count} low-signal suppressed")
        lines.append("")
        lines.append(f"<i>Summary: {' · '.join(footer_parts)}. Balas pesan ini untuk detail atau ubah jadwal digest.</i>")

        full_text = "\n".join(lines)
        chunks = self._split_telegram_chunks(full_text, max_len=3900)
        return {
            "ok": True,
            "empty": False,
            "event_ids": event_ids,
            "event_count": len(event_ids),
            "suppressed_count": int(suppressed_count or 0),
            "dedup_count": dedup_count,
            "rendered_text": full_text,
            "chunks": chunks,
        }

    @staticmethod
    def _split_telegram_chunks(text: str, *, max_len: int = 3900) -> list[str]:
        if len(text) <= max_len:
            return [text]
        chunks: list[str] = []
        current: list[str] = []
        cur_len = 0
        for line in text.split("\n"):
            add_len = len(line) + 1
            if cur_len + add_len > max_len and current:
                chunks.append("\n".join(current))
                current = [line]
                cur_len = len(line)
            else:
                current.append(line)
                cur_len += add_len
        if current:
            chunks.append("\n".join(current))
        return chunks

    def deliver_digest(
        self,
        *,
        window_key: str,
        window_label: str = "12-Hour Briefing",
        send_fn: Callable[[str, dict[str, Any] | None], dict[str, Any]] | None = None,
        dry_run: bool = False,
        respect_quiet_hours: bool = True,
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        """Idempotently deliver a digest for `window_key`, marking events aggregated only on confirmed send."""
        self.ensure_schema()
        ts = _now_ms(now_ms)
        prefs = self.get_preferences()

        if respect_quiet_hours and not dry_run and self.is_quiet_hours(prefs=prefs, now_ms=ts):
            return {
                "ok": True,
                "delivered": False,
                "deferred": True,
                "reason": "quiet_hours",
                "window_key": window_key,
            }

        with self._lock:
            conn = self._connect()
            try:
                existing = conn.execute(
                    "SELECT id, status, event_count, sent_at_ms FROM tg_notification_digests WHERE window_key = ?",
                    (window_key,),
                ).fetchone()
            finally:
                conn.close()
        if existing and existing[1] == "sent" and not dry_run:
            return {
                "ok": True,
                "delivered": False,
                "duplicate_window": True,
                "digest_id": existing[0],
                "window_key": window_key,
            }

        composed = self.compose_digest(window_label=window_label, now_ms=ts)
        if composed["empty"]:
            return {
                "ok": True,
                "delivered": False,
                "empty": True,
                "window_key": window_key,
                "event_count": 0,
            }

        if dry_run:
            return {
                "ok": True,
                "dry_run": True,
                "delivered": False,
                "window_key": window_key,
                **composed,
            }

        digest_id = existing[0] if existing else f"dig-{uuid.uuid4().hex[:10]}"
        msg_ids: list[Any] = []
        send_error = ""
        delivered_ok = False

        markup = {
            "inline_keyboard": [
                [
                    {"text": "Mark Read", "callback_data": f"digest:read:{digest_id}"},
                    {"text": "Settings", "callback_data": "menu:settings"},
                    {"text": "Next Digest", "callback_data": "digest:next"},
                ]
            ]
        }

        if send_fn is not None:
            all_sent = True
            chunks = composed["chunks"]
            for idx, chunk in enumerate(chunks):
                res = send_fn(chunk, markup if idx == len(chunks) - 1 else None)
                if isinstance(res, dict) and (res.get("delivered") or res.get("ok")):
                    if res.get("message_id") is not None:
                        msg_ids.append(res["message_id"])
                else:
                    all_sent = False
                    send_error = str((res or {}).get("detail") or (res or {}).get("error") or "telegram_send_failed")
                    break
            delivered_ok = all_sent

        status = "sent" if delivered_ok else "failed"
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO tg_notification_digests (
                        id, window_key, window_label, event_count, suppressed_count, dedup_count,
                        rendered_text, status, telegram_message_ids_json, scheduled_for_ms,
                        sent_at_ms, error, created_at_ms
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(window_key) DO UPDATE SET
                        event_count = excluded.event_count,
                        suppressed_count = excluded.suppressed_count,
                        dedup_count = excluded.dedup_count,
                        rendered_text = excluded.rendered_text,
                        status = excluded.status,
                        telegram_message_ids_json = excluded.telegram_message_ids_json,
                        sent_at_ms = excluded.sent_at_ms,
                        error = excluded.error
                    """,
                    (
                        digest_id,
                        window_key,
                        window_label,
                        composed["event_count"],
                        composed["suppressed_count"],
                        composed["dedup_count"],
                        composed["rendered_text"],
                        status,
                        json.dumps(msg_ids),
                        ts,
                        ts if delivered_ok else None,
                        send_error,
                        ts,
                    ),
                )
                if delivered_ok and composed["event_ids"]:
                    placeholders = ",".join("?" for _ in composed["event_ids"])
                    conn.execute(
                        f"UPDATE tg_notification_events SET status = 'aggregated', digest_id = ?, updated_at_ms = ? WHERE id IN ({placeholders})",
                        [digest_id, ts, *composed["event_ids"]],
                    )
                conn.commit()
            finally:
                conn.close()

        return {
            "ok": delivered_ok,
            "delivered": delivered_ok,
            "digest_id": digest_id,
            "window_key": window_key,
            "event_count": composed["event_count"],
            "suppressed_count": composed["suppressed_count"],
            "dedup_count": composed["dedup_count"],
            "message_ids": msg_ids,
            "error": send_error,
        }

    def next_briefing_info(self, *, now_ms: int | None = None) -> dict[str, Any]:
        prefs = self.get_preferences()
        tz = _safe_zone(prefs.get("timezone"))
        now_local = datetime.fromtimestamp(_now_ms(now_ms) / 1000.0, tz=tz)
        briefings = prefs.get("briefings") or {}
        candidates: list[tuple[datetime, str, str]] = []
        for slot_key, cfg in briefings.items():
            if not isinstance(cfg, dict) or not cfg.get("enabled"):
                continue
            h, mn = _parse_hhmm(str(cfg.get("time", "06:30")), (6, 30))
            dt = now_local.replace(hour=h, minute=mn, second=0, microsecond=0)
            if dt <= now_local:
                dt = dt + timedelta(days=1)
            candidates.append((dt, slot_key, str(cfg.get("label") or slot_key.title())))
        if not candidates:
            return {"enabled": False, "next_at": None, "slot": None, "label": "No briefings enabled"}
        candidates.sort(key=lambda x: x[0])
        nxt, slot, label = candidates[0]
        return {
            "enabled": True,
            "slot": slot,
            "label": label,
            "next_at": nxt.isoformat(),
            "next_at_human": nxt.strftime("%a %H:%M WIB"),
            "window_key": f"{nxt.strftime('%Y-%m-%d')}:{slot}",
        }

    def run_due_digest_if_ready(
        self,
        *,
        send_fn: Callable[[str, dict[str, Any] | None], dict[str, Any]] | None = None,
        now_ms: int | None = None,
    ) -> dict[str, Any]:
        """Called by PersistentScheduler loop every 30s; fires due briefings with restart recovery."""
        prefs = self.get_preferences()
        tz = _safe_zone(prefs.get("timezone"))
        ts = _now_ms(now_ms)
        now_local = datetime.fromtimestamp(ts / 1000.0, tz=tz)
        if self.is_quiet_hours(prefs=prefs, now_ms=ts):
            return {"ok": True, "ran": False, "reason": "quiet_hours"}

        briefings = prefs.get("briefings") or {}
        for slot_key, cfg in briefings.items():
            if not isinstance(cfg, dict) or not cfg.get("enabled"):
                continue
            h, mn = _parse_hhmm(str(cfg.get("time", "06:30")), (6, 30))
            sched_dt = now_local.replace(hour=h, minute=mn, second=0, microsecond=0)
            # Recovery window: within [0, +180 minutes] after scheduled time
            delta_min = (now_local - sched_dt).total_seconds() / 60.0
            if 0.0 <= delta_min <= 180.0:
                window_key = f"{sched_dt.strftime('%Y-%m-%d')}:{slot_key}"
                res = self.deliver_digest(
                    window_key=window_key,
                    window_label=str(cfg.get("label") or f"{slot_key.title()} Briefing"),
                    send_fn=send_fn,
                    respect_quiet_hours=True,
                    now_ms=ts,
                )
                if res.get("delivered") or res.get("error"):
                    return {"ok": bool(res.get("ok")), "ran": True, "slot": slot_key, "result": res}
        return {"ok": True, "ran": False, "reason": "no_due_window"}

    # ── Natural-Language Settings & Transparency Queries ──────────────────────

    def handle_nl_command(self, text: str, *, now_ms: int | None = None) -> dict[str, Any]:
        """Parse and execute conversational Telegram notification preference or audit requests."""
        raw = str(text or "").strip()
        low = raw.lower()
        prefs = self.get_preferences()

        # 1. Transparency / Audit queries
        if any(k in low for k in ("kenapa", "why", "alasan")) and any(k in low for k in ("alert", "kirim", "notif", "urgent")):
            status = self.get_observability_status(now_ms=now_ms)
            recent = status.get("recent_critical_alerts") or []
            if not recent:
                return {
                    "ok": True,
                    "kind": "explanation",
                    "reply": "Belum ada critical alert yang dikirim baru-baru ini. Semua update biasa masuk ke 12-hour digest.",
                }
            top = recent[0]
            return {
                "ok": True,
                "kind": "explanation",
                "event": top,
                "reply": f"Alert terakhir ({top['priority']}): \"{top['title']}\"\nAlasan: {top['priority_reason']}",
            }

        if any(k in low for k in ("suppress", "di-suppress", "disuppress", "diabaikan", "ditahan")):
            status = self.get_observability_status(now_ms=now_ms)
            return {
                "ok": True,
                "kind": "transparency",
                "suppressed_24h": status["suppressed_24h"],
                "reply": f"Dalam 24 jam terakhir, Friday menahan {status['suppressed_24h']} notifikasi noise/duplikat agar Telegram tetap bersih (tetap tersedia di AOI Intel Feed).",
            }

        if any(k in low for k in ("kapan digest", "next digest", "digest berikutnya", "briefing berikutnya")):
            nxt = self.next_briefing_info(now_ms=now_ms)
            status = self.get_observability_status(now_ms=now_ms)
            return {
                "ok": True,
                "kind": "schedule",
                "next_briefing": nxt,
                "reply": f"Digest berikutnya: {nxt['label']} ({nxt['next_at_human']}). Saat ini ada {status['pending_digest_events']} item dalam antrian.",
            }

        if any(k in low for k in ("urgent alert", "bakal lu kirim", "critical alert apa")):
            crit_cats = [k for k, v in (prefs.get("categories") or {}).items() if v == "critical_immediate"]
            return {
                "ok": True,
                "kind": "policy_explanation",
                "critical_categories": crit_cats,
                "reply": (
                    "Friday hanya menginterupsi langsung (P0/P1) untuk: "
                    + ", ".join(c.replace("_", " ") for c in crit_cats)
                    + " — dengan syarat severity tinggi, sumber terpercaya (BMKG/BNPB/sistem), dan relevan dengan lokasi/jadwal kamu. Berita biasa selalu masuk digest."
                ),
            }

        # 2. Preference mutations
        changes: list[str] = []
        patch: dict[str, Any] = {}

        if ("news ai" in low or "berita ai" in low or "ai news" in low) and "digest" in low:
            patch.setdefault("categories", {})["ai_tech"] = "digest"
            changes.append("AI & Tech -> Digest")

        if "market" in low and any(k in low for k in ("jangan kirim", "digest", "kecil")):
            patch.setdefault("categories", {})["markets"] = "digest"
            changes.append("Markets -> Digest only")

        if "banjir" in low or "flood" in low:
            patch.setdefault("categories", {})["disaster"] = "critical_immediate"
            patch.setdefault("commute", {})["flood_alert_enabled"] = True
            changes.append("Flood alerts along commute -> Critical Immediate")

        if "geopolit" in low and any(k in low for k in ("penting aja", "digest", "jangan")):
            patch.setdefault("categories", {})["geopolitics"] = "digest"
            changes.append("Geopolitics -> Digest (interrupt only on direct safety impact)")

        if ("nudge" in low or "kebiasaan" in low) and any(k in low for k in ("matikan", "off", "disable", "mute")):
            patch.setdefault("categories", {})["habit_nudges"] = "silent"
            changes.append("Habit nudges -> Silent")

        if "weekend" in low and "commute" in low and any(k in low for k in ("jangan", "off", "disable")):
            patch.setdefault("commute", {})["weekends_enabled"] = False
            changes.append("Weekend commute alerts -> Off")

        if any(k in low for k in ("lebih pendek", "ringkas", "compact", "singkat")) and "digest" in low:
            patch.setdefault("personalization", {})["conciseness"] = "compact"
            changes.append("Digest format -> Compact")

        # Digest evening / morning time change e.g. "Digest malam kirim jam 8" or "jam 20:00"
        m_time = re.search(r"jam\s*(\d{1,2})(?:[:.](\d{2}))?", low)
        if m_time and ("digest" in low or "briefing" in low):
            hr = int(m_time.group(1))
            mn = int(m_time.group(2) or 0)
            if "malam" in low or "evening" in low or "sore" in low:
                if hr < 12:
                    hr += 12
                hhmm = f"{hr:02d}:{mn:02d}"
                patch.setdefault("briefings", {}).setdefault("evening", {})["time"] = hhmm
                patch["briefings"]["evening"]["enabled"] = True
                changes.append(f"Evening digest -> {hhmm} WIB")
            elif "pagi" in low or "morning" in low:
                hhmm = f"{hr:02d}:{mn:02d}"
                patch.setdefault("briefings", {}).setdefault("morning", {})["time"] = hhmm
                patch["briefings"]["morning"]["enabled"] = True
                changes.append(f"Morning briefing -> {hhmm} WIB")

        if "cuaca" in low and "morning" in low:
            patch.setdefault("categories", {})["weather"] = "digest"
            changes.append("Weather -> Morning briefing digest")

        if changes:
            updated = self.update_preferences(patch, now_ms=now_ms)
            return {
                "ok": True,
                "kind": "preference_updated",
                "changes": changes,
                "preferences": updated,
                "reply": "Preferensi notifikasi Telegram diperbarui:\n" + "\n".join(f"• {c}" for c in changes),
            }

        return {
            "ok": False,
            "kind": "unmatched",
            "reply": "Belum mengenali perubahan pengaturan notifikasi dari pesan tersebut. Gunakan /settings atau sebutkan kategori/jadwal yang ingin diubah.",
        }

    # ── Event Acknowledgement & Observability ─────────────────────────────────

    def acknowledge_event(self, event_id: str, *, now_ms: int | None = None) -> dict[str, Any]:
        self.ensure_schema()
        ts = _now_ms(now_ms)
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    "UPDATE tg_notification_events SET status = 'acknowledged', updated_at_ms = ? WHERE id = ?",
                    (ts, event_id),
                )
                conn.commit()
                found = cur.rowcount > 0
            finally:
                conn.close()
        return {"ok": found, "event_id": event_id, "status": "acknowledged" if found else "not_found"}

    def get_observability_status(self, *, now_ms: int | None = None) -> dict[str, Any]:
        self.ensure_schema()
        ts = _now_ms(now_ms)
        day_ago = ts - 24 * 3600 * 1000
        week_ago = ts - 7 * 24 * 3600 * 1000
        with self._lock:
            conn = self._connect()
            try:
                pending_count = conn.execute(
                    "SELECT COUNT(*) FROM tg_notification_events WHERE status = 'queued'"
                ).fetchone()[0]
                suppressed_24h = conn.execute(
                    "SELECT COUNT(*) FROM tg_notification_events WHERE status = 'suppressed' AND detected_at_ms >= ?",
                    (day_ago,),
                ).fetchone()[0]
                critical_week = conn.execute(
                    """
                    SELECT id, title, category, priority, priority_reason, source, detected_at_ms, status
                    FROM tg_notification_events
                    WHERE priority IN ('P0', 'P1') AND status IN ('sent', 'acknowledged') AND detected_at_ms >= ?
                    ORDER BY detected_at_ms DESC
                    LIMIT 10
                    """,
                    (week_ago,),
                ).fetchall()
                last_digest = conn.execute(
                    """
                    SELECT id, window_key, window_label, event_count, suppressed_count, dedup_count, status, sent_at_ms
                    FROM tg_notification_digests
                    ORDER BY created_at_ms DESC
                    LIMIT 1
                    """
                ).fetchone()
                cat_rows = conn.execute(
                    """
                    SELECT category, COUNT(*) FROM tg_notification_events
                    WHERE detected_at_ms >= ?
                    GROUP BY category
                    """,
                    (day_ago,),
                ).fetchall()
                sent_7d = conn.execute(
                    "SELECT COUNT(*) FROM tg_notification_events WHERE status IN ('sent', 'aggregated') AND detected_at_ms >= ?",
                    (week_ago,),
                ).fetchone()[0]
            finally:
                conn.close()

        return {
            "ok": True,
            "mode": self.get_preferences().get("mode"),
            "quiet_hours_active": self.is_quiet_hours(now_ms=ts),
            "pending_digest_events": int(pending_count or 0),
            "suppressed_24h": int(suppressed_24h or 0),
            "next_briefing": self.next_briefing_info(now_ms=ts),
            "last_digest": (
                {
                    "id": last_digest[0],
                    "window_key": last_digest[1],
                    "window_label": last_digest[2],
                    "event_count": last_digest[3],
                    "suppressed_count": last_digest[4],
                    "dedup_count": last_digest[5],
                    "status": last_digest[6],
                    "sent_at_ms": last_digest[7],
                }
                if last_digest
                else None
            ),
            "recent_critical_alerts": [
                {
                    "id": r[0],
                    "title": r[1],
                    "category": r[2],
                    "priority": r[3],
                    "priority_reason": r[4],
                    "source": r[5],
                    "detected_at_ms": r[6],
                    "status": r[7],
                }
                for r in critical_week
            ],
            "category_distribution_24h": {r[0]: r[1] for r in cat_rows},
            "avg_events_per_day_7d": round(float(sent_7d or 0) / 7.0, 2),
        }
