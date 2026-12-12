"""Controlled multi-page crawling, robots.txt & sitemap discovery, incremental change detection, and resumable jobs."""

from __future__ import annotations

import asyncio
import contextlib
import csv
import io
import json
import sqlite3
import time
import urllib.parse
import urllib.robotparser
import uuid
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from web_intel.security import validate_public_url


def normalize_crawl_url(url: str) -> str:
    """Normalize scheme/host/fragment/trailing-slash for canonical crawl deduplication."""
    parsed = urllib.parse.urlparse((url or "").strip())
    scheme = (parsed.scheme or "https").lower()
    host = (parsed.hostname or "").lower().rstrip(".")
    port = f":{parsed.port}" if parsed.port and not ((scheme == "http" and parsed.port == 80) or (scheme == "https" and parsed.port == 443)) else ""
    path = parsed.path or "/"
    if path != "/" and path.endswith("/"):
        path = path[:-1]
    query = parsed.query
    return urllib.parse.urlunparse((scheme, f"{host}{port}", path, "", query, ""))


def parse_sitemap_xml(xml_text: str, *, base_domain: str = "", limit: int = 30) -> list[str]:
    """Extract bounded public http(s) URLs from a sitemap.xml string."""
    urls: list[str] = []
    try:
        root = ET.fromstring((xml_text or "").strip())
    except ET.ParseError:
        return []
    for elem in root.iter():
        if elem.tag.lower().endswith("loc") and elem.text:
            candidate = elem.text.strip()
            ok, _ = validate_public_url(candidate, resolve_dns=False)
            if not ok:
                continue
            if base_domain:
                host = (urllib.parse.urlparse(candidate).hostname or "").lower()
                if host != base_domain and not host.endswith("." + base_domain):
                    continue
            norm = normalize_crawl_url(candidate)
            if norm not in urls:
                urls.append(norm)
            if len(urls) >= limit:
                break
    return urls


class RobotsCache:
    """Lightweight per-domain robots.txt policy cache (fail-open only on 404/network, strict on Disallow)."""

    def __init__(self) -> None:
        self._cache: dict[str, tuple[float, urllib.robotparser.RobotFileParser | None]] = {}

    async def is_allowed(self, url: str, fetcher: Any, *, user_agent: str = "AOI") -> bool:
        parsed = urllib.parse.urlparse(url)
        origin = f"{parsed.scheme}://{parsed.netloc}".lower()
        now = time.time()
        cached = self._cache.get(origin)
        if cached and (now - cached[0]) < 1800:
            rp = cached[1]
            return True if rp is None else rp.can_fetch(user_agent, url)

        robots_url = f"{origin}/robots.txt"
        rp: urllib.robotparser.RobotFileParser | None = None
        try:
            res = await fetcher(robots_url)
            if res and int(res.get("status_code") or 0) == 200 and res.get("text"):
                rp = urllib.robotparser.RobotFileParser()
                rp.parse(str(res["text"]).splitlines())
        except Exception:
            rp = None
        self._cache[origin] = (now, rp)
        return True if rp is None else rp.can_fetch(user_agent, url)


class CrawlStore:
    """SQLite persistence for resumable crawl jobs and incremental content fingerprints."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS crawl_jobs (
                    job_id TEXT PRIMARY KEY,
                    seed_url TEXT NOT NULL,
                    status TEXT NOT NULL,
                    config_json TEXT NOT NULL,
                    queue_json TEXT NOT NULL,
                    visited_json TEXT NOT NULL,
                    total_bytes INTEGER NOT NULL DEFAULT 0,
                    pages_crawled INTEGER NOT NULL DEFAULT 0,
                    error TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS crawl_pages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_id TEXT NOT NULL,
                    url TEXT NOT NULL,
                    canonical_url TEXT NOT NULL,
                    depth INTEGER NOT NULL DEFAULT 0,
                    status_code INTEGER NOT NULL DEFAULT 0,
                    title TEXT NOT NULL DEFAULT '',
                    change_status TEXT NOT NULL DEFAULT 'new',
                    content_fingerprint TEXT NOT NULL DEFAULT '',
                    result_json TEXT NOT NULL,
                    crawled_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_crawl_pages_job ON crawl_pages(job_id);
                CREATE INDEX IF NOT EXISTS idx_crawl_pages_url ON crawl_pages(url);
                """
            )

    def create_job(self, seed_url: str, config: dict[str, Any], initial_queue: list[dict[str, Any]]) -> str:
        job_id = f"crawl_{uuid.uuid4().hex[:12]}"
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO crawl_jobs
                    (job_id, seed_url, status, config_json, queue_json, visited_json, created_at, updated_at)
                VALUES (?, ?, 'running', ?, ?, '[]', ?, ?)
                """,
                (job_id, seed_url, json.dumps(config), json.dumps(initial_queue), now, now),
            )
        return job_id

    def get_job(self, job_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM crawl_jobs WHERE job_id = ?", (job_id,)).fetchone()
            if not row:
                return None
            pages = conn.execute(
                "SELECT url, canonical_url, depth, status_code, title, change_status, content_fingerprint, result_json, crawled_at FROM crawl_pages WHERE job_id = ? ORDER BY id ASC",
                (job_id,),
            ).fetchall()
        return {
            "job_id": row["job_id"],
            "seed_url": row["seed_url"],
            "status": row["status"],
            "config": json.loads(row["config_json"]),
            "queue": json.loads(row["queue_json"]),
            "visited": json.loads(row["visited_json"]),
            "total_bytes": row["total_bytes"],
            "pages_crawled": row["pages_crawled"],
            "error": row["error"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "pages": [
                {
                    **json.loads(p["result_json"]),
                    "depth": p["depth"],
                    "change_status": p["change_status"],
                    "content_fingerprint": p["content_fingerprint"],
                    "crawled_at": p["crawled_at"],
                }
                for p in pages
            ],
        }

    def previous_fingerprint(self, url: str) -> str:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT content_fingerprint FROM crawl_pages WHERE url = ? AND content_fingerprint != '' ORDER BY id DESC LIMIT 1",
                (url,),
            ).fetchone()
            return str(row["content_fingerprint"]) if row else ""

    def save_page(
        self,
        job_id: str,
        *,
        url: str,
        canonical_url: str,
        depth: int,
        status_code: int,
        title: str,
        change_status: str,
        content_fingerprint: str,
        result: dict[str, Any],
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO crawl_pages
                    (job_id, url, canonical_url, depth, status_code, title, change_status, content_fingerprint, result_json, crawled_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    job_id,
                    url,
                    canonical_url,
                    depth,
                    status_code,
                    title[:200],
                    change_status,
                    content_fingerprint,
                    json.dumps(result, ensure_ascii=False),
                    now,
                ),
            )

    def update_job_state(
        self,
        job_id: str,
        *,
        status: str,
        queue: list[dict[str, Any]],
        visited: list[str],
        total_bytes: int,
        pages_crawled: int,
        error: str = "",
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE crawl_jobs
                SET status = ?, queue_json = ?, visited_json = ?, total_bytes = ?, pages_crawled = ?, error = ?, updated_at = ?
                WHERE job_id = ?
                """,
                (status, json.dumps(queue), json.dumps(visited), total_bytes, pages_crawled, error[:300], now, job_id),
            )


def export_crawl_pages(pages: list[dict[str, Any]], fmt: str = "json") -> str:
    """Export crawl results as JSON, Markdown, or CSV."""
    kind = (fmt or "json").strip().lower()
    if kind == "markdown":
        sections: list[str] = []
        for idx, p in enumerate(pages, 1):
            sections.append(
                f"## {idx}. {p.get('title') or p.get('url')}\n"
                f"- URL: {p.get('url')}\n"
                f"- Status: {p.get('status_code')} ({p.get('change_status', 'new')})\n\n"
                f"{p.get('markdown') or p.get('text') or ''}"
            )
        return "\n\n---\n\n".join(sections)
    if kind == "csv":
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(["url", "canonical_url", "status_code", "title", "change_status", "text_chars", "content_fingerprint"])
        for p in pages:
            writer.writerow([
                p.get("url", ""),
                p.get("canonical_url", ""),
                p.get("status_code", 0),
                p.get("title", ""),
                p.get("change_status", ""),
                p.get("text_chars", len(str(p.get("text") or ""))),
                p.get("content_fingerprint", ""),
            ])
        return buf.getvalue()
    return json.dumps(pages, ensure_ascii=False, indent=2)
