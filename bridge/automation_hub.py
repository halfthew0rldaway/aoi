"""AOI Automation Hub — Fleet Radar (Beszel), Web Watchers, Renewal Radar, Kulon 24/7 & Capture Router.

Pure domain engine: NEVER imports `friday_api` or `api.*`.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

from web_intel.security import validate_public_url

_WATCHER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9,id;q=0.8",
}

_TAG_RE = re.compile(r"<script\b[^>]*>.*?</script>|<style\b[^>]*>.*?</style>|<[^>]+>", re.S | re.I)
_WS_RE = re.compile(r"\s+")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _extract_clean_text(html: str) -> str:
    stripped = _TAG_RE.sub(" ", html)
    return _WS_RE.sub(" ", stripped).strip()


class AutomationHubEngine:
    """Unified Ops Automation Hub: Fleet Radar, Web Watchers, Renewal Radar, Kulon 24/7, Capture Router."""

    def __init__(self, workspace_dir: Path | str, *, auto_init: bool = False) -> None:
        self.workspace_dir = Path(workspace_dir)
        self._memory_dir = self.workspace_dir / "memory"
        self.db_path = self._memory_dir / "automation_hub.db"
        self._initialized = False
        if auto_init:
            self._ensure_init()

    def _connect(self) -> sqlite3.Connection:
        self._memory_dir.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    def _ensure_init(self) -> None:
        if self._initialized and self.db_path.exists():
            return
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS web_watchers (
                    id TEXT PRIMARY KEY,
                    label TEXT NOT NULL,
                    url TEXT NOT NULL,
                    selector_keyword TEXT NOT NULL DEFAULT '',
                    check_interval_min INTEGER NOT NULL DEFAULT 60,
                    notify_telegram INTEGER NOT NULL DEFAULT 1,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    last_status INTEGER NOT NULL DEFAULT 0,
                    last_etag TEXT NOT NULL DEFAULT '',
                    last_hash TEXT NOT NULL DEFAULT '',
                    last_excerpt TEXT NOT NULL DEFAULT '',
                    last_checked_at TEXT NOT NULL DEFAULT '',
                    last_changed_at TEXT NOT NULL DEFAULT '',
                    change_count INTEGER NOT NULL DEFAULT 0,
                    last_error TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                """
            )
        self._initialized = True

    # ── #1 Kulon 24/7 Batam Autopilot Status ──────────────────────────────────

    async def get_kulon_autopilot_status(self, *, probe_live: bool = False) -> dict[str, Any]:
        cache_path = self.workspace_dir / "memory" / "campus_cache.json"
        if not cache_path.is_file():
            cache_path = self.workspace_dir / "campus_cache.json"
        cache_info: dict[str, Any] = {"present": False, "updated_at": "", "courses": 0, "pending_items": 0}
        if cache_path.is_file():
            try:
                raw = json.loads(cache_path.read_text(encoding="utf-8"))
                courses = raw.get("courses") or []
                pending = 0
                for c in courses:
                    for bucket in ("assignments", "quizzes", "forums"):
                        for it in c.get(bucket) or []:
                            if it.get("needs_action"):
                                pending += 1
                cache_info = {
                    "present": True,
                    "updated_at": str(raw.get("updated_at") or datetime.fromtimestamp(cache_path.stat().st_mtime, timezone.utc).isoformat()),
                    "courses": len(courses),
                    "pending_items": pending,
                }
            except Exception:
                cache_info["present"] = True

        live_probe: dict[str, Any] = {"checked": False}
        if probe_live and not os.getenv("PYTEST_CURRENT_TEST"):
            try:
                async with httpx.AsyncClient(timeout=8.0, headers=_WATCHER_HEADERS, follow_redirects=True) as client:
                    resp = await client.get("https://kuliahonline.undira.ac.id/login/index.php")
                live_probe = {
                    "checked": True,
                    "reachable": resp.status_code == 200 and "KULON UNDIRA" in resp.text,
                    "http_status": resp.status_code,
                    "cloudflare_blocked": resp.status_code in (403, 503) or "Just a moment" in resp.text[:1000],
                }
            except Exception as exc:
                live_probe = {"checked": True, "reachable": False, "error": str(exc)[:180]}

        return {
            "ok": True,
            "region": "ap-batam-1",
            "cache": cache_info,
            "live_probe": live_probe,
        }

    # ── #2 Multi-VPS Fleet Radar (Beszel Hub Integration) ─────────────────────

    async def get_fleet_radar(self) -> dict[str, Any]:
        beszel_url = os.getenv("AOI_BESZEL_URL", "http://43.156.98.225:4567").strip().rstrip("/")
        systems: list[dict[str, Any]] = []
        alerts: list[dict[str, Any]] = []
        source = "beszel"
        error = ""

        if not os.getenv("PYTEST_CURRENT_TEST"):
            try:
                async with httpx.AsyncClient(timeout=5.0) as client:
                    resp = await client.get(f"{beszel_url}/api/collections/systems/records?perPage=20")
                if resp.status_code == 200:
                    for item in resp.json().get("items") or []:
                        info = item.get("info") or {}
                        cpu = float(info.get("cpu") or 0.0)
                        mp = float(info.get("mp") or 0.0)
                        dp = float(info.get("dp") or 0.0)
                        status = str(item.get("status") or "unknown")
                        name = str(item.get("name") or item.get("host") or "unknown")
                        sys_entry = {
                            "id": str(item.get("id") or name),
                            "name": name,
                            "host": str(item.get("host") or ""),
                            "status": status,
                            "cpu_pct": round(cpu, 2),
                            "mem_pct": round(mp, 1),
                            "disk_pct": round(dp, 1),
                            "uptime_s": int(info.get("u") or 0),
                            "cores": int(info.get("c") or 0),
                            "agent_version": str(info.get("v") or ""),
                        }
                        systems.append(sys_entry)
                        if status != "up":
                            alerts.append({"severity": "critical", "system": name, "message": f"{name} is {status}"})
                        if dp >= 80.0:
                            alerts.append(
                                {
                                    "severity": "critical" if dp >= 90.0 else "warning",
                                    "system": name,
                                    "message": f"{name} disk usage is {dp:.1f}% (>= 80% threshold)",
                                }
                            )
                        if mp >= 90.0:
                            alerts.append(
                                {
                                    "severity": "warning",
                                    "system": name,
                                    "message": f"{name} RAM usage is {mp:.1f}% (>= 90% threshold)",
                                }
                            )
                else:
                    source = "beszel_auth_or_unavailable"
                    error = f"Beszel returned HTTP {resp.status_code}"
            except Exception as exc:
                source = "unreachable"
                error = str(exc)[:180]

        return {
            "ok": True,
            "beszel_url": beszel_url,
            "source": source,
            "error": error,
            "systems": systems,
            "alerts": alerts,
            "checked_at": _now_iso(),
        }

    # ── #3 Web & Price Watchers (Polite ETag + Content Diff) ──────────────────

    def list_watchers(self) -> dict[str, Any]:
        self._ensure_init()
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM web_watchers ORDER BY created_at DESC").fetchall()
        return {"watchers": [dict(r) for r in rows], "total": len(rows)}

    def add_watcher(
        self,
        *,
        label: str,
        url: str,
        selector_keyword: str = "",
        check_interval_min: int = 60,
        notify_telegram: bool = True,
    ) -> dict[str, Any]:
        self._ensure_init()
        clean_label = label.strip()[:120]
        clean_url = url.strip()[:512]
        if not clean_label or not clean_url:
            raise ValueError("label and url are required")
        # Strict SSRF check before saving any watched URL
        ok, reason = validate_public_url(clean_url)
        if not ok:
            raise ValueError(f"Blocked URL: {reason}")
        wid = uuid.uuid4().hex[:14]
        interval = max(15, min(1440, int(check_interval_min or 60)))
        now = _now_iso()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO web_watchers (
                    id, label, url, selector_keyword, check_interval_min, notify_telegram, enabled, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, 1, ?)
                """,
                (wid, clean_label, clean_url, selector_keyword.strip()[:120], interval, 1 if notify_telegram else 0, now),
            )
            row = conn.execute("SELECT * FROM web_watchers WHERE id = ?", (wid,)).fetchone()
        assert row is not None
        return dict(row)

    def delete_watcher(self, watcher_id: str) -> dict[str, Any]:
        self._ensure_init()
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM web_watchers WHERE id = ?", (watcher_id,))
            if cur.rowcount == 0:
                raise KeyError(f"Watcher '{watcher_id}' not found")
        return {"ok": True, "id": watcher_id}

    async def check_watcher(self, watcher_id: str) -> dict[str, Any]:
        """Fetch watched URL politely (ETag/If-None-Match + SSRF check) and detect real changes."""
        self._ensure_init()
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM web_watchers WHERE id = ?", (watcher_id,)).fetchone()
            if not row:
                raise KeyError(f"Watcher '{watcher_id}' not found")

        url = row["url"]
        ok, reason = validate_public_url(url)
        if not ok:
            raise ValueError(f"Blocked URL: {reason}")
        headers = dict(_WATCHER_HEADERS)
        if row["last_etag"]:
            headers["If-None-Match"] = row["last_etag"]

        now = _now_iso()
        changed = False
        try:
            async with httpx.AsyncClient(timeout=12.0, headers=headers, follow_redirects=True) as client:
                resp = await client.get(url)
            if resp.status_code == 304:
                with self._connect() as conn:
                    conn.execute(
                        "UPDATE web_watchers SET last_status = 304, last_checked_at = ?, last_error = '' WHERE id = ?",
                        (now, watcher_id),
                    )
                    updated = conn.execute("SELECT * FROM web_watchers WHERE id = ?", (watcher_id,)).fetchone()
                return {"ok": True, "changed": False, "watcher": dict(updated)}

            text = _extract_clean_text(resp.text)[:20000]
            keyword = (row["selector_keyword"] or "").strip()
            if keyword:
                idx = text.lower().find(keyword.lower())
                focused = text[max(0, idx - 80) : idx + 240] if idx >= 0 else f"[keyword '{keyword}' not found]"
            else:
                focused = text[:4000]

            new_hash = hashlib.sha256(focused.encode("utf-8")).hexdigest()[:24]
            prev_hash = row["last_hash"] or ""
            changed = bool(prev_hash and new_hash != prev_hash)
            new_etag = resp.headers.get("etag", "")[:120]

            with self._connect() as conn:
                conn.execute(
                    """
                    UPDATE web_watchers SET
                        last_status = ?, last_etag = ?, last_hash = ?, last_excerpt = ?,
                        last_checked_at = ?, last_changed_at = ?, change_count = change_count + ?, last_error = ''
                    WHERE id = ?
                    """,
                    (
                        resp.status_code,
                        new_etag,
                        new_hash,
                        focused[:360],
                        now,
                        now if changed else row["last_changed_at"],
                        1 if changed else 0,
                        watcher_id,
                    ),
                )
                updated = conn.execute("SELECT * FROM web_watchers WHERE id = ?", (watcher_id,)).fetchone()

            if changed and row["notify_telegram"]:
                await self._notify_telegram(
                    f"👁️ **AOI Watcher Change Detected**\n"
                    f"📌 {row['label']}\n🔗 {url}\n📝 {focused[:240]}"
                )
            return {"ok": True, "changed": changed, "watcher": dict(updated)}
        except Exception as exc:
            err = str(exc)[:240]
            with self._connect() as conn:
                conn.execute(
                    "UPDATE web_watchers SET last_checked_at = ?, last_error = ? WHERE id = ?",
                    (now, err, watcher_id),
                )
                updated = conn.execute("SELECT * FROM web_watchers WHERE id = ?", (watcher_id,)).fetchone()
            return {"ok": False, "changed": False, "error": err, "watcher": dict(updated)}

    async def _notify_telegram(self, text: str) -> bool:
        tok = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
        chat = os.getenv("TELEGRAM_CHAT_ID", "").strip()
        if not tok or not chat or os.getenv("PYTEST_CURRENT_TEST"):
            return False
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.post(
                    f"https://api.telegram.org/bot{tok}/sendMessage",
                    json={"chat_id": chat, "text": text, "disable_web_page_preview": True},
                )
            return resp.status_code == 200
        except Exception:
            return False

    # ── #4 Renewal & Expiry Radar (Zero-Leak Vault Metadata Integration) ──────

    @staticmethod
    def build_renewal_radar(vault_items: list[dict[str, Any]]) -> dict[str, Any]:
        """Aggregate expiring/expired credentials, VPS renewals & overdue rotations from Vault metadata."""
        urgent: list[dict[str, Any]] = []
        upcoming: list[dict[str, Any]] = []
        rotation_due: list[dict[str, Any]] = []

        for item in vault_items:
            exp_status = item.get("expiry_status", "none")
            days = item.get("days_until_expiry")
            entry = {
                "id": item["id"],
                "title": item["title"],
                "category": item["category"],
                "provider": item.get("provider", ""),
                "expires_at": item.get("expires_at", ""),
                "days_until_expiry": days,
                "expiry_status": exp_status,
                "rotation_overdue": bool(item.get("rotation_overdue")),
            }
            if exp_status == "expired" or (days is not None and days <= 7):
                urgent.append(entry)
            elif exp_status == "expiring_soon" or (days is not None and days <= 30):
                upcoming.append(entry)
            if item.get("rotation_overdue"):
                rotation_due.append(entry)

        urgent.sort(key=lambda x: x["days_until_expiry"] if x["days_until_expiry"] is not None else -999)
        upcoming.sort(key=lambda x: x["days_until_expiry"] if x["days_until_expiry"] is not None else 999)
        return {
            "ok": True,
            "urgent_count": len(urgent),
            "upcoming_count": len(upcoming),
            "rotation_due_count": len(rotation_due),
            "urgent": urgent,
            "upcoming": upcoming,
            "rotation_due": rotation_due,
        }

    # ── #5 Smart Capture Classifier ───────────────────────────────────────────

    @staticmethod
    def classify_capture(text: str) -> dict[str, Any]:
        """Classify a raw dropped text/URL/note into its best AOI destination."""
        clean = text.strip()
        lower = clean.lower()
        urls = re.findall(r"https?://[^\s<>\"']+", clean)
        if urls and any(k in lower for k in ("watch", "pantau", "harga", "monitor", "cek perubahan")):
            return {"route": "web_watcher", "confidence": "high", "extracted_url": urls[0]}
        if any(k in lower for k in ("password", "api key", "token", "ssh ", "vps", "expired", "perpanjang")):
            return {"route": "vault_or_renewal", "confidence": "medium", "extracted_url": urls[0] if urls else ""}
        if urls:
            return {"route": "beam_snippet", "confidence": "high", "extracted_url": urls[0]}
        return {"route": "beam_snippet", "confidence": "medium", "extracted_url": ""}
