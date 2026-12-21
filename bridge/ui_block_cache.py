"""Bounded SQLite cache for validated Generative UI (`aoi-block`) payloads.

Allows AOI to reuse structured visual cards (editorial spreads, news digests,
curated cards, code diffs, comparisons, timelines) without paying repeat LLM
output tokens on identical or closely repeated visual queries.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import time
from pathlib import Path
from typing import Any

ALLOWLISTED_BLOCK_TYPES = frozenset(
    {
        "editorial_spread",
        "editorial_weather",
        "news_editorial",
        "tech_comparison",
        "system_health_brief",
        "project_brief",
        "academic_lesson",
        "finance_brief",
        "travel_itinerary",
        "diagnostic_report",
        "daily_briefing",
        "news_digest",
        "curated_cards",
        "code_diff",
        "key_takeaways",
        "editorial_summary",
        "key_findings",
        "timeline",
        "comparison",
        "checklist",
        "scenario_calculator",
    }
)

_AOI_BLOCK_RE = re.compile(r"```aoi-block\s*\n(.*?)\n```", re.DOTALL | re.IGNORECASE)
_TIME_SENSITIVE_RE = re.compile(
    r"\b(berita|news|hari ini|today|terbaru|latest|harga|price|cuaca|weather|jadwal|schedule)\b",
    re.IGNORECASE,
)

MAX_CACHE_ENTRIES = 300
LIVE_TTL_SECONDS = 900       # 15 min for news / live topics
EVERGREEN_TTL_SECONDS = 86400  # 24 h for evergreen guides / diffs / comparisons


def _default_db_path() -> Path:
    base = Path(os.getenv("AOI_DATA_DIR") or Path(__file__).resolve().parent / "data")
    base.mkdir(parents=True, exist_ok=True)
    return base / "ui_block_cache.db"


def normalize_query_key(query: str) -> str:
    cleaned = re.sub(r"\s+", " ", (query or "").strip().lower())
    cleaned = re.sub(r"[^\w\s-]", "", cleaned)
    return hashlib.sha256(cleaned.encode("utf-8")).hexdigest()[:32]


def extract_aoi_blocks(markdown_text: str) -> list[dict[str, Any]]:
    """Extract and validate allowlisted `aoi-block` JSON objects from assistant Markdown."""
    if not markdown_text or "aoi-block" not in markdown_text.lower():
        return []
    blocks: list[dict[str, Any]] = []
    for match in _AOI_BLOCK_RE.finditer(markdown_text):
        raw = match.group(1).strip()
        if not raw or len(raw) > 24_000:
            continue
        try:
            obj = json.loads(raw)
        except ValueError:
            continue
        if isinstance(obj, dict) and obj.get("type") in ALLOWLISTED_BLOCK_TYPES:
            blocks.append(obj)
        if len(blocks) >= 6:
            break
    return blocks


def _connect(db_path: Path | None = None) -> sqlite3.Connection:
    path = db_path or _default_db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=5.0)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS ui_block_cache (
            query_key TEXT PRIMARY KEY,
            query_preview TEXT NOT NULL,
            blocks_json TEXT NOT NULL,
            created_at REAL NOT NULL,
            expires_at REAL NOT NULL,
            hit_count INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    return conn


def cache_ui_blocks(
    query: str,
    blocks: list[dict[str, Any]],
    *,
    is_time_sensitive: bool | None = None,
    db_path: Path | None = None,
) -> bool:
    """Persist validated UI blocks with bounded size and smart TTL."""
    if not query.strip() or not blocks:
        return False
    valid = [b for b in blocks if isinstance(b, dict) and b.get("type") in ALLOWLISTED_BLOCK_TYPES]
    if not valid:
        return False
    live = bool(_TIME_SENSITIVE_RE.search(query)) if is_time_sensitive is None else is_time_sensitive
    ttl = LIVE_TTL_SECONDS if live else EVERGREEN_TTL_SECONDS
    now = time.time()
    key = normalize_query_key(query)
    payload = json.dumps(valid, ensure_ascii=False)
    try:
        with _connect(db_path) as conn:
            conn.execute(
                """
                INSERT INTO ui_block_cache (query_key, query_preview, blocks_json, created_at, expires_at, hit_count)
                VALUES (?, ?, ?, ?, ?, 0)
                ON CONFLICT(query_key) DO UPDATE SET
                    blocks_json = excluded.blocks_json,
                    created_at = excluded.created_at,
                    expires_at = excluded.expires_at
                """,
                (key, query.strip()[:160], payload, now, now + ttl),
            )
            conn.execute("DELETE FROM ui_block_cache WHERE expires_at < ?", (now,))
            conn.execute(
                """
                DELETE FROM ui_block_cache
                WHERE query_key NOT IN (
                    SELECT query_key FROM ui_block_cache ORDER BY created_at DESC LIMIT ?
                )
                """,
                (MAX_CACHE_ENTRIES,),
            )
            conn.commit()
        return True
    except Exception:
        return False


def lookup_cached_ui_blocks(
    query: str,
    *,
    db_path: Path | None = None,
) -> list[dict[str, Any]] | None:
    """Return fresh cached UI blocks for a query, or None on miss/expiry."""
    if not query.strip():
        return None
    key = normalize_query_key(query)
    now = time.time()
    try:
        with _connect(db_path) as conn:
            row = conn.execute(
                "SELECT blocks_json, expires_at FROM ui_block_cache WHERE query_key = ?",
                (key,),
            ).fetchone()
            if not row:
                return None
            blocks_json, expires_at = row
            if float(expires_at) < now:
                conn.execute("DELETE FROM ui_block_cache WHERE query_key = ?", (key,))
                conn.commit()
                return None
            conn.execute(
                "UPDATE ui_block_cache SET hit_count = hit_count + 1 WHERE query_key = ?",
                (key,),
            )
            conn.commit()
            parsed = json.loads(blocks_json)
            return parsed if isinstance(parsed, list) else None
    except Exception:
        return None
