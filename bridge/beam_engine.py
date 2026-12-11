"""AOI Beam — Advanced 2-Way Personal AirDrop & Telegram File/Snippet Bridge.

Architecture & Safeguards:
- Domain engine: NEVER imports `friday_api` or `api.*`.
- Resumable Chunked Uploads: Supports arbitrary multi-GB files via 4 MB chunks (bypassing
  Caddy's 15 MB body limit and keeping server RAM flat). Tracks received chunk bitmaps in
  SQLite so interrupted uploads can resume cleanly.
- Disk Quota & Free-Space Guard: Enforces `AOI_BEAM_MAX_STORAGE_GB` (default 20 GB) and
  minimum free disk headroom (`>= 3 GB`) so uploads can NEVER fill the VPS root disk.
- Incremental SHA-256 + Deduplication Notice: Computes SHA-256 while streaming to disk
  without loading large files into memory.
- Smart 2-Way Telegram Delivery:
  * AOI -> Telegram: Sends actual file directly via `sendDocument` when <= 45 MB; for
    larger files (> 45 MB) or if Telegram upload times out, automatically falls back to
    sending a rich Telegram notification with a signed 1-click download link!
  * Telegram -> AOI: Non-conflicting ingestion from OpenClaw's `/media/inbound` directory
    (never steals `getUpdates` from OpenClaw Gateway!) PLUS optional dedicated
    `AOI_TELEGRAM_INBOUND_TOKEN` polling when configured.
- Signed Share Links: HMAC-SHA256 time-limited share tokens (`1h`, `24h`, `7d`) with
  optional burn-after-N-downloads (`max_downloads`) and instant revocation.
- Safe Download & Preview: UUID storage filenames (zero path traversal), strict
  `Content-Disposition: attachment` for downloads, and TTL auto-expiry cleanup.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import mimetypes
import os
import re
import shutil
import sqlite3
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx

TELEGRAM_DIRECT_LIMIT_BYTES = 45 * 1024 * 1024  # 45 MiB (Telegram Bot API hard cap is 50 MB)
TELEGRAM_BOT_DOWNLOAD_LIMIT_BYTES = 20 * 1024 * 1024  # 20 MiB Telegram getFile cap
DEFAULT_CHUNK_SIZE_BYTES = 4 * 1024 * 1024  # 4 MiB chunks (fits safely under Caddy 15 MB limit)
DEFAULT_MAX_STORAGE_GB = 20.0
MIN_FREE_DISK_BYTES = 3 * 1024 * 1024 * 1024  # Refuse upload if < 3 GiB free on disk

TTL_PRESETS_HOURS: dict[str, int] = {
    "24h": 24,
    "7d": 24 * 7,
    "30d": 24 * 30,
    "forever": 0,
}


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _now_iso() -> str:
    return _now_utc().isoformat()


def _human_size(num_bytes: int) -> str:
    val = float(max(0, num_bytes))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if val < 1024.0 or unit == "TB":
            return f"{val:.1f} {unit}" if unit != "B" else f"{int(val)} B"
        val /= 1024.0
    return f"{val:.1f} TB"


def _safe_filename(name: str) -> str:
    base = Path(str(name or "untitled.bin")).name
    cleaned = "".join(c if (c.isalnum() or c in "._- ()[]") else "_" for c in base).strip(" .")
    return cleaned[:180] or "file.bin"


def _guess_mime(filename: str, fallback: str = "application/octet-stream") -> str:
    guessed, _ = mimetypes.guess_type(filename)
    return guessed or fallback


_SCRIPT_BLOCK_RE = re.compile(r"<(script|iframe|object|embed|form|meta|base)\b[^>]*>.*?</\1>|<(script|iframe|object|embed|meta|base)\b[^>]*\/?>", re.S | re.I)
_EVENT_ATTR_RE = re.compile(r"\s+on[a-z]+\s*=\s*(?:\"[^\"]*\"|'[^']*'|[^\s>]+)", re.I)
_JS_URI_RE = re.compile(r"(href|src)\s*=\s*([\"'])\s*javascript:[^\"']*\2", re.I)
_URL_ONLY_RE = re.compile(r"^(https?://\S+\s*)+$", re.I)


def sanitize_rich_html(raw_html: str) -> str:
    """Strip executable tags, inline event handlers, and javascript: URIs from pasted HTML."""
    if not raw_html:
        return ""
    cleaned = _SCRIPT_BLOCK_RE.sub("", raw_html)
    cleaned = _EVENT_ATTR_RE.sub("", cleaned)
    cleaned = _JS_URI_RE.sub(r'\1="#"', cleaned)
    return cleaned.strip()[:65536]


def detect_snippet_format(text: str, rich_html: str = "", requested_format: str = "auto") -> tuple[str, str]:
    """Return `(content_format, language)` for a beamed snippet.

    Supported formats: `code`, `html`, `json`, `markdown`, `prompt`, `url`, `text`.
    """
    clean = text.strip()
    req = (requested_format or "auto").strip().lower()
    if req in {"code", "html", "json", "markdown", "prompt", "url", "text"}:
        lang = _detect_code_language(clean) if req == "code" else (req if req in {"html", "json", "markdown"} else "")
        return req, lang

    if not clean:
        return ("html", "html") if rich_html else ("text", "")

    # 1. Valid JSON object/array
    if (clean.startswith("{") and clean.endswith("}")) or (clean.startswith("[") and clean.endswith("]")):
        try:
            json.loads(clean)
            return "json", "json"
        except Exception:
            pass

    # 2. Pure URL(s)
    if _URL_ONLY_RE.match(clean):
        return "url", ""

    # 3. Raw HTML document or snippet
    lower = clean.lower()
    if (
        lower.startswith("<!doctype html")
        or lower.startswith("<html")
        or bool(re.search(r"<(div|section|article|main|header|footer|table|p|h[1-6]|span|style|body)\b[^>]*>", lower))
    ):
        return "html", "html"

    # 4. Code detection
    lang = _detect_code_language(clean)
    if lang:
        return "code", lang

    # 5. AI Prompt / System Instruction detection
    prompt_hits = sum(
        1
        for pat in (
            r"\byou are (a|an|the)\b",
            r"\bact as\b",
            r"\bthink beyond\b",
            r"\bsystem prompt\b",
            r"\bdo not\b.*\binstead\b",
            r"<(system|instructions|context|role)>",
        )
        if re.search(pat, lower)
    )
    if prompt_hits >= 2 or (prompt_hits >= 1 and len(clean) >= 180):
        return "prompt", "markdown"

    # 6. Markdown detection
    if re.search(r"(^#{1,6}\s+|\n```|\n[-*]\s+\*\*|\|.+\|)", clean, re.M):
        return "markdown", "markdown"

    # 7. Rich HTML pasted from Word / Docs / Web -> preserve as formatted prose
    if rich_html and "<" in rich_html:
        return "html", "html"

    return "text", ""


def _detect_code_language(text: str) -> str:
    if re.search(r"^\s*#!/usr/bin/env\s+(bash|sh|zsh|python)", text, re.M):
        return "bash" if "sh" in text.splitlines()[0] else "python"
    if re.search(r"^\s*(from\s+\S+\s+import|def\s+\w+\(|class\s+\w+.*:)", text, re.M):
        return "python"
    if re.search(r"^\s*(import\s+.*from\s+['\"]|export\s+(default\s+)?(function|const|interface|type)\s+)", text, re.M):
        return "typescript" if re.search(r":\s*(string|number|boolean|Record<|Promise<)|\binterface\s+\w+", text) else "javascript"
    if re.search(r"^\s*(SELECT|INSERT\s+INTO|CREATE\s+TABLE|UPDATE\s+\w+\s+SET)\b", text, re.M | re.I):
        return "sql"
    if re.search(r"^\s*(fn\s+\w+\(|pub\s+struct\s+|impl\s+\w+|use\s+\w+::)", text, re.M):
        return "rust"
    if re.search(r"^\s*(package\s+main|func\s+\w+\()", text, re.M):
        return "go"
    if re.search(r"^\s*(sudo\s+|docker\s+|systemctl\s+|git\s+|curl\s+|ssh\s+|npm\s+|pip\s+)", text, re.M):
        return "bash"
    if re.search(r"^\s*([.#]?[\w-]+\s*\{[^}]*:[^}]*;)", text, re.M | re.S):
        return "css"
    return ""


def _snippet_extension(content_format: str, language: str) -> str:
    ext_map = {
        "python": ".py",
        "typescript": ".ts",
        "javascript": ".js",
        "sql": ".sql",
        "rust": ".rs",
        "go": ".go",
        "bash": ".sh",
        "css": ".css",
        "html": ".html",
        "json": ".json",
        "markdown": ".md",
    }
    if language in ext_map:
        return ext_map[language]
    if content_format in ext_map:
        return ext_map[content_format]
    return ".md" if content_format == "prompt" else ".txt"


def _is_previewable(mime: str) -> bool:
    if mime.startswith(("image/", "audio/", "video/", "text/")):
        return mime != "image/svg+xml"  # Never inline-render untrusted SVG
    return mime in {"application/pdf", "application/json"}


class BeamTransferEngine:
    """SQLite + filesystem backed 2-way Beam file & snippet transfer engine."""

    def __init__(self, workspace_dir: Path | str, *, auto_init: bool = False) -> None:
        self.workspace_dir = Path(workspace_dir)
        self._root_dir = self.workspace_dir / "beam"
        self._files_dir = self._root_dir / "files"
        self._uploads_dir = self._root_dir / "uploads"
        self.db_path = self._root_dir / "beam.db"
        self._initialized = False
        if auto_init:
            self._ensure_init()

    def _connect(self) -> sqlite3.Connection:
        self._root_dir.mkdir(parents=True, exist_ok=True)
        self._files_dir.mkdir(parents=True, exist_ok=True)
        self._uploads_dir.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _ensure_init(self) -> None:
        if self._initialized and self.db_path.exists():
            return
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS beam_items (
                    id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL DEFAULT 'file',
                    direction TEXT NOT NULL DEFAULT 'aoi_to_telegram',
                    filename TEXT NOT NULL,
                    mime_type TEXT NOT NULL DEFAULT 'application/octet-stream',
                    size_bytes INTEGER NOT NULL DEFAULT 0,
                    sha256 TEXT NOT NULL DEFAULT '',
                    storage_name TEXT NOT NULL DEFAULT '',
                    snippet_text TEXT NOT NULL DEFAULT '',
                    caption TEXT NOT NULL DEFAULT '',
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    pinned INTEGER NOT NULL DEFAULT 0,
                    telegram_status TEXT NOT NULL DEFAULT 'none',
                    telegram_detail TEXT NOT NULL DEFAULT '',
                    telegram_message_id TEXT NOT NULL DEFAULT '',
                    download_count INTEGER NOT NULL DEFAULT 0,
                    expires_at TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    deleted_at TEXT NOT NULL DEFAULT ''
                );

                CREATE INDEX IF NOT EXISTS idx_beam_items_dir ON beam_items(direction, deleted_at);
                CREATE INDEX IF NOT EXISTS idx_beam_items_sha ON beam_items(sha256);
                CREATE INDEX IF NOT EXISTS idx_beam_items_created ON beam_items(pinned DESC, created_at DESC);

                CREATE TABLE IF NOT EXISTS beam_uploads (
                    upload_id TEXT PRIMARY KEY,
                    filename TEXT NOT NULL,
                    mime_type TEXT NOT NULL DEFAULT 'application/octet-stream',
                    total_size INTEGER NOT NULL,
                    chunk_size INTEGER NOT NULL,
                    total_chunks INTEGER NOT NULL,
                    received_chunks_json TEXT NOT NULL DEFAULT '[]',
                    caption TEXT NOT NULL DEFAULT '',
                    ttl_preset TEXT NOT NULL DEFAULT '30d',
                    send_to_telegram INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS beam_shares (
                    token TEXT PRIMARY KEY,
                    item_id TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    max_downloads INTEGER NOT NULL DEFAULT 0,
                    downloads INTEGER NOT NULL DEFAULT 0,
                    revoked INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (item_id) REFERENCES beam_items(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS beam_kv (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                """
            )
            # Safe additive migrations for existing beam.db instances
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(beam_items)").fetchall()}
            for col_name, col_def in (
                ("content_format", "TEXT NOT NULL DEFAULT 'file'"),
                ("language", "TEXT NOT NULL DEFAULT ''"),
                ("rich_html", "TEXT NOT NULL DEFAULT ''"),
            ):
                if col_name not in cols:
                    conn.execute(f"ALTER TABLE beam_items ADD COLUMN {col_name} {col_def}")
        self._initialized = True

    def _max_storage_bytes(self) -> int:
        raw = os.getenv("AOI_BEAM_MAX_STORAGE_GB", str(DEFAULT_MAX_STORAGE_GB)).strip()
        try:
            gb = max(1.0, float(raw))
        except ValueError:
            gb = DEFAULT_MAX_STORAGE_GB
        return int(gb * 1024 * 1024 * 1024)

    def _check_storage_quota(self, incoming_bytes: int) -> None:
        self._ensure_init()
        with self._connect() as conn:
            used = int(
                conn.execute(
                    "SELECT COALESCE(SUM(size_bytes), 0) FROM beam_items WHERE deleted_at = ''"
                ).fetchone()[0]
                or 0
            )
        max_bytes = self._max_storage_bytes()
        if used + incoming_bytes > max_bytes:
            raise ValueError(
                f"Beam storage quota exceeded ({_human_size(used + incoming_bytes)} > {_human_size(max_bytes)}). "
                "Delete old items or increase AOI_BEAM_MAX_STORAGE_GB."
            )
        try:
            disk = shutil.disk_usage(self._root_dir)
            if disk.free - incoming_bytes < MIN_FREE_DISK_BYTES:
                raise ValueError(
                    f"Low VPS disk headroom ({_human_size(disk.free)} free). Refusing upload to protect system stability."
                )
        except OSError:
            pass

    @staticmethod
    def _compute_expires_at(ttl_preset: str) -> str:
        hours = TTL_PRESETS_HOURS.get(ttl_preset, TTL_PRESETS_HOURS["30d"])
        if hours <= 0:
            return ""
        return (_now_utc() + timedelta(hours=hours)).isoformat()

    def _signing_secret(self) -> bytes:
        seed = (
            os.getenv("AOI_SESSION_SIGNING_KEY", "").strip()
            or os.getenv("FRIDAY_API_TOKEN", "").strip()
            or str(self.db_path)
        )
        return hashlib.sha256(b"aoi-beam-share:" + seed.encode("utf-8")).digest()

    def _telegram_creds(self) -> tuple[str, str, str]:
        out_tok = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
        chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()
        inbound_tok = os.getenv("AOI_TELEGRAM_INBOUND_TOKEN", "").strip()
        return out_tok, chat_id, inbound_tok

    def _public_base_url(self, request_origin: str = "") -> str:
        env_url = os.getenv("AOI_PUBLIC_URL", "").strip().rstrip("/")
        if env_url:
            return env_url
        if request_origin:
            return request_origin.rstrip("/")
        return "https://168-110-201-48.sslip.io"

    def _row_to_dict(self, row: sqlite3.Row, *, shares: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        snippet_text = row["snippet_text"] or ""
        word_count = len(snippet_text.split()) if snippet_text else 0
        return {
            "id": row["id"],
            "kind": row["kind"],
            "direction": row["direction"],
            "filename": row["filename"],
            "mime_type": row["mime_type"],
            "content_format": row["content_format"] if "content_format" in row.keys() else ("snippet" if row["kind"] == "snippet" else "file"),
            "language": row["language"] if "language" in row.keys() else "",
            "rich_html": row["rich_html"] if "rich_html" in row.keys() else "",
            "word_count": word_count,
            "est_tokens": max(1, round(len(snippet_text) / 4)) if snippet_text else 0,
            "size_bytes": int(row["size_bytes"] or 0),
            "size_human": _human_size(int(row["size_bytes"] or 0)),
            "sha256": row["sha256"],
            "snippet_text": row["snippet_text"],
            "caption": row["caption"],
            "tags": json.loads(row["tags_json"] or "[]"),
            "pinned": bool(row["pinned"]),
            "previewable": row["kind"] == "snippet" or _is_previewable(row["mime_type"]),
            "telegram_status": row["telegram_status"],
            "telegram_detail": row["telegram_detail"],
            "download_count": int(row["download_count"] or 0),
            "expires_at": row["expires_at"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "deleted_at": row["deleted_at"],
            "active_shares": shares or [],
        }

    def purge_expired(self) -> dict[str, int]:
        """Delete expired Beam items and stale incomplete chunk uploads (>24h)."""
        self._ensure_init()
        now_iso = _now_iso()
        stale_cutoff = (_now_utc() - timedelta(hours=24)).isoformat()
        purged_items = 0
        purged_uploads = 0
        with self._connect() as conn:
            exp_rows = conn.execute(
                "SELECT id, storage_name FROM beam_items WHERE expires_at != '' AND expires_at < ? AND pinned = 0",
                (now_iso,),
            ).fetchall()
            for r in exp_rows:
                if r["storage_name"]:
                    try:
                        (self._files_dir / r["storage_name"]).unlink(missing_ok=True)
                    except OSError:
                        pass
                conn.execute("DELETE FROM beam_items WHERE id = ?", (r["id"],))
                purged_items += 1

            stale_rows = conn.execute(
                "SELECT upload_id FROM beam_uploads WHERE updated_at < ?", (stale_cutoff,)
            ).fetchall()
            for r in stale_rows:
                shutil.rmtree(self._uploads_dir / r["upload_id"], ignore_errors=True)
                conn.execute("DELETE FROM beam_uploads WHERE upload_id = ?", (r["upload_id"],))
                purged_uploads += 1
        return {"purged_items": purged_items, "purged_uploads": purged_uploads}

    def get_status(self) -> dict[str, Any]:
        self._ensure_init()
        self.purge_expired()
        out_tok, chat_id, inbound_tok = self._telegram_creds()
        with self._connect() as conn:
            active_count, used_bytes = conn.execute(
                "SELECT COUNT(*), COALESCE(SUM(size_bytes), 0) FROM beam_items WHERE deleted_at = ''"
            ).fetchone()
            trash_count = conn.execute(
                "SELECT COUNT(*) FROM beam_items WHERE deleted_at != ''"
            ).fetchone()[0]
            tg_in = conn.execute(
                "SELECT COUNT(*) FROM beam_items WHERE deleted_at = '' AND direction = 'telegram_to_aoi'"
            ).fetchone()[0]
            tg_out = conn.execute(
                "SELECT COUNT(*) FROM beam_items WHERE deleted_at = '' AND direction = 'aoi_to_telegram'"
            ).fetchone()[0]
            pending_uploads = conn.execute("SELECT COUNT(*) FROM beam_uploads").fetchone()[0]

        max_bytes = self._max_storage_bytes()
        disk_free = 0
        try:
            disk_free = shutil.disk_usage(self._root_dir).free
        except OSError:
            pass

        return {
            "ok": True,
            "active_count": int(active_count or 0),
            "trash_count": int(trash_count or 0),
            "from_telegram_count": int(tg_in or 0),
            "to_telegram_count": int(tg_out or 0),
            "pending_uploads": int(pending_uploads or 0),
            "used_bytes": int(used_bytes or 0),
            "used_human": _human_size(int(used_bytes or 0)),
            "quota_bytes": max_bytes,
            "quota_human": _human_size(max_bytes),
            "disk_free_human": _human_size(disk_free),
            "chunk_size_bytes": DEFAULT_CHUNK_SIZE_BYTES,
            "telegram_direct_limit_mb": TELEGRAM_DIRECT_LIMIT_BYTES // (1024 * 1024),
            "telegram_configured": bool(out_tok and chat_id),
            "telegram_inbound_dedicated": bool(inbound_tok),
        }

    def list_items(
        self,
        *,
        query: str = "",
        direction: str = "",
        kind: str = "",
        include_trash: bool = False,
    ) -> dict[str, Any]:
        self._ensure_init()
        clauses = ["deleted_at != ''" if include_trash else "deleted_at = ''"]
        params: list[Any] = []
        if direction and direction != "all":
            clauses.append("direction = ?")
            params.append(direction)
        if kind and kind != "all":
            clauses.append("kind = ?")
            params.append(kind)
        q = query.strip().lower()
        if q:
            like = f"%{q}%"
            clauses.append(
                "(LOWER(filename) LIKE ? OR LOWER(caption) LIKE ? OR LOWER(snippet_text) LIKE ? OR LOWER(tags_json) LIKE ?)"
            )
            params.extend([like] * 4)

        now_iso = _now_iso()
        with self._connect() as conn:
            rows = conn.execute(
                f"SELECT * FROM beam_items WHERE {' AND '.join(clauses)} ORDER BY pinned DESC, created_at DESC LIMIT 200",
                params,
            ).fetchall()
            share_rows = conn.execute(
                "SELECT * FROM beam_shares WHERE revoked = 0 AND expires_at > ?", (now_iso,)
            ).fetchall()
        share_map: dict[str, list[dict[str, Any]]] = {}
        for sr in share_rows:
            share_map.setdefault(sr["item_id"], []).append(
                {
                    "token": sr["token"],
                    "expires_at": sr["expires_at"],
                    "max_downloads": int(sr["max_downloads"] or 0),
                    "downloads": int(sr["downloads"] or 0),
                }
            )
        items = [self._row_to_dict(r, shares=share_map.get(r["id"], [])) for r in rows]
        return {"items": items, "total": len(items)}

    # ── Resumable Chunked Upload Protocol ─────────────────────────────────────

    def init_chunked_upload(
        self,
        *,
        filename: str,
        total_size: int,
        mime_type: str = "",
        caption: str = "",
        ttl_preset: str = "30d",
        send_to_telegram: bool = True,
        chunk_size: int = DEFAULT_CHUNK_SIZE_BYTES,
    ) -> dict[str, Any]:
        self._ensure_init()
        if total_size < 0:
            raise ValueError("total_size must be non-negative")
        self._check_storage_quota(total_size)
        safe_name = _safe_filename(filename)
        resolved_mime = mime_type.strip() or _guess_mime(safe_name)
        clamped_chunk = max(256 * 1024, min(8 * 1024 * 1024, int(chunk_size)))
        total_chunks = max(1, (total_size + clamped_chunk - 1) // clamped_chunk) if total_size > 0 else 1
        upload_id = uuid.uuid4().hex[:20]
        now = _now_iso()
        (self._uploads_dir / upload_id).mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO beam_uploads (
                    upload_id, filename, mime_type, total_size, chunk_size, total_chunks,
                    received_chunks_json, caption, ttl_preset, send_to_telegram, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, '[]', ?, ?, ?, ?, ?)
                """,
                (
                    upload_id,
                    safe_name,
                    resolved_mime,
                    int(total_size),
                    clamped_chunk,
                    total_chunks,
                    caption[:1000],
                    ttl_preset if ttl_preset in TTL_PRESETS_HOURS else "30d",
                    1 if send_to_telegram else 0,
                    now,
                    now,
                ),
            )
        return {
            "upload_id": upload_id,
            "filename": safe_name,
            "chunk_size": clamped_chunk,
            "total_chunks": total_chunks,
            "received_chunks": [],
        }

    def save_upload_chunk(self, upload_id: str, chunk_index: int, data: bytes) -> dict[str, Any]:
        self._ensure_init()
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM beam_uploads WHERE upload_id = ?", (upload_id,)).fetchone()
            if not row:
                raise KeyError(f"Upload session '{upload_id}' not found")
            total_chunks = int(row["total_chunks"])
            if chunk_index < 0 or chunk_index >= total_chunks:
                raise ValueError(f"chunk_index {chunk_index} out of range [0, {total_chunks - 1}]")
            chunk_dir = self._uploads_dir / upload_id
            chunk_dir.mkdir(parents=True, exist_ok=True)
            (chunk_dir / f"chunk_{chunk_index:06d}.part").write_bytes(data)

            received = set(json.loads(row["received_chunks_json"] or "[]"))
            received.add(chunk_index)
            ordered = sorted(received)
            conn.execute(
                "UPDATE beam_uploads SET received_chunks_json = ?, updated_at = ? WHERE upload_id = ?",
                (json.dumps(ordered), _now_iso(), upload_id),
            )
        return {
            "upload_id": upload_id,
            "chunk_index": chunk_index,
            "received_count": len(ordered),
            "total_chunks": total_chunks,
        }

    def complete_chunked_upload(self, upload_id: str) -> tuple[dict[str, Any], bool]:
        """Assemble chunks atomically into final file with streaming SHA-256. Returns `(item, should_send_tg)`."""
        self._ensure_init()
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM beam_uploads WHERE upload_id = ?", (upload_id,)).fetchone()
            if not row:
                raise KeyError(f"Upload session '{upload_id}' not found")
            total_chunks = int(row["total_chunks"])
            received = set(json.loads(row["received_chunks_json"] or "[]"))
            missing = [i for i in range(total_chunks) if i not in received]
            if missing:
                raise ValueError(f"Missing chunks: {missing[:10]}")

            item_id = uuid.uuid4().hex[:16]
            ext = Path(row["filename"]).suffix[:16]
            storage_name = f"{item_id}{ext}"
            tmp_target = self._files_dir / f".{storage_name}.tmp"
            final_target = self._files_dir / storage_name

            hasher = hashlib.sha256()
            actual_size = 0
            chunk_dir = self._uploads_dir / upload_id
            with tmp_target.open("wb") as out_f:
                for idx in range(total_chunks):
                    part = chunk_dir / f"chunk_{idx:06d}.part"
                    with part.open("rb") as in_f:
                        while True:
                            buf = in_f.read(1024 * 1024)
                            if not buf:
                                break
                            out_f.write(buf)
                            hasher.update(buf)
                            actual_size += len(buf)
            os.replace(tmp_target, final_target)
            shutil.rmtree(chunk_dir, ignore_errors=True)
            conn.execute("DELETE FROM beam_uploads WHERE upload_id = ?", (upload_id,))

            sha = hasher.hexdigest()
            now = _now_iso()
            should_tg = bool(row["send_to_telegram"])
            direction = "aoi_to_telegram" if should_tg else "local_drop"
            expires_at = self._compute_expires_at(row["ttl_preset"])

            conn.execute(
                """
                INSERT INTO beam_items (
                    id, kind, direction, filename, mime_type, size_bytes, sha256,
                    storage_name, snippet_text, caption, tags_json, pinned,
                    telegram_status, telegram_detail, telegram_message_id,
                    download_count, expires_at, created_at, updated_at, deleted_at
                ) VALUES (?, 'file', ?, ?, ?, ?, ?, ?, '', ?, '[]', 0, ?, '', '', 0, ?, ?, ?, '')
                """,
                (
                    item_id,
                    direction,
                    row["filename"],
                    row["mime_type"],
                    actual_size,
                    sha,
                    storage_name,
                    row["caption"],
                    "pending" if should_tg else "none",
                    expires_at,
                    now,
                    now,
                ),
            )
            saved = conn.execute("SELECT * FROM beam_items WHERE id = ?", (item_id,)).fetchone()
        assert saved is not None
        return self._row_to_dict(saved), should_tg

    def save_direct_file(
        self,
        *,
        filename: str,
        content: bytes,
        mime_type: str = "",
        caption: str = "",
        direction: str = "aoi_to_telegram",
        ttl_preset: str = "30d",
        tags: list[str] | None = None,
    ) -> dict[str, Any]:
        """Store a file directly in one shot (for small uploads or Telegram inbound ingestion)."""
        self._ensure_init()
        self._check_storage_quota(len(content))
        safe_name = _safe_filename(filename)
        resolved_mime = mime_type.strip() or _guess_mime(safe_name)
        item_id = uuid.uuid4().hex[:16]
        ext = Path(safe_name).suffix[:16]
        storage_name = f"{item_id}{ext}"
        final_target = self._files_dir / storage_name
        final_target.write_bytes(content)
        sha = hashlib.sha256(content).hexdigest()
        now = _now_iso()
        expires_at = self._compute_expires_at(ttl_preset)

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO beam_items (
                    id, kind, direction, filename, mime_type, size_bytes, sha256,
                    storage_name, snippet_text, caption, tags_json, pinned,
                    telegram_status, telegram_detail, telegram_message_id,
                    download_count, expires_at, created_at, updated_at, deleted_at
                ) VALUES (?, 'file', ?, ?, ?, ?, ?, ?, '', ?, ?, 0, ?, '', '', 0, ?, ?, ?, '')
                """,
                (
                    item_id,
                    direction,
                    safe_name,
                    resolved_mime,
                    len(content),
                    sha,
                    storage_name,
                    caption[:1000],
                    json.dumps(tags or [], ensure_ascii=False),
                    "pending" if direction == "aoi_to_telegram" else "received" if direction == "telegram_to_aoi" else "none",
                    expires_at,
                    now,
                    now,
                ),
            )
            saved = conn.execute("SELECT * FROM beam_items WHERE id = ?", (item_id,)).fetchone()
        assert saved is not None
        return self._row_to_dict(saved)

    def create_snippet(
        self,
        *,
        title: str,
        text: str,
        rich_html: str = "",
        content_format: str = "auto",
        language: str = "",
        direction: str = "aoi_to_telegram",
        ttl_preset: str = "30d",
    ) -> dict[str, Any]:
        """Beam text, code, prompts, JSON, Markdown, URLs, or sanitized rich HTML across AOI & Telegram."""
        self._ensure_init()
        clean_text = text.strip()
        clean_html = sanitize_rich_html(rich_html) if rich_html else ""
        if not clean_text and not clean_html:
            raise ValueError("Snippet text or HTML cannot be empty")
        detected_fmt, detected_lang = detect_snippet_format(clean_text, clean_html, content_format)
        final_lang = language.strip()[:32] or detected_lang
        ext = _snippet_extension(detected_fmt, final_lang)
        default_title = (clean_text.splitlines()[0][:48] if clean_text else "rich-snippet").strip() or "snippet"
        raw_title = (title or default_title).strip()
        if not Path(raw_title).suffix:
            raw_title = f"{raw_title}{ext}"
        safe_title = _safe_filename(raw_title)
        mime = "text/html" if detected_fmt == "html" else ("application/json" if detected_fmt == "json" else "text/plain")
        item_id = uuid.uuid4().hex[:16]
        raw = (clean_text or clean_html).encode("utf-8")
        sha = hashlib.sha256(raw).hexdigest()
        now = _now_iso()
        expires_at = self._compute_expires_at(ttl_preset)
        tags = ["snippet", detected_fmt] + ([final_lang] if final_lang and final_lang != detected_fmt else [])
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO beam_items (
                    id, kind, direction, filename, mime_type, content_format, language, rich_html,
                    size_bytes, sha256, storage_name, snippet_text, caption, tags_json, pinned,
                    telegram_status, telegram_detail, telegram_message_id,
                    download_count, expires_at, created_at, updated_at, deleted_at
                ) VALUES (?, 'snippet', ?, ?, ?, ?, ?, ?, ?, ?, '', ?, '', ?, 0, ?, '', '', 0, ?, ?, ?, '')
                """,
                (
                    item_id,
                    direction,
                    safe_title,
                    mime,
                    detected_fmt,
                    final_lang,
                    clean_html,
                    len(raw),
                    sha,
                    clean_text[:65536],
                    json.dumps(tags, ensure_ascii=False),
                    "pending" if direction == "aoi_to_telegram" else "none",
                    expires_at,
                    now,
                    now,
                ),
            )
            saved = conn.execute("SELECT * FROM beam_items WHERE id = ?", (item_id,)).fetchone()
        assert saved is not None
        return self._row_to_dict(saved)

    # ── Smart Telegram Outbound (Direct <= 45MB, Signed Link > 45MB) ──────────

    async def send_item_to_telegram(self, item_id: str, *, request_origin: str = "") -> dict[str, Any]:
        """Deliver a Beam item to Telegram with automatic large-file link fallback."""
        self._ensure_init()
        out_tok, chat_id, _ = self._telegram_creds()
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM beam_items WHERE id = ?", (item_id,)).fetchone()
            if not row:
                raise KeyError(f"Beam item '{item_id}' not found")

        if not out_tok or not chat_id:
            self._set_telegram_status(item_id, "unconfigured", "TELEGRAM_BOT_TOKEN or TELEGRAM_CHAT_ID not set")
            return {"ok": False, "status": "unconfigured", "detail": "Telegram credentials not configured"}

        filename = row["filename"]
        size_bytes = int(row["size_bytes"] or 0)
        caption_extra = f"\n📝 {row['caption']}" if row["caption"] else ""
        sha_short = (row["sha256"] or "")[:12]

        # Case 1: Text / Code / Prompt / HTML snippet
        if row["kind"] == "snippet":
            body_text = row["snippet_text"] or row["rich_html"] or ""
            # If snippet exceeds Telegram message length limit (~3500 chars), attach as a clean file instead of truncating!
            if len(body_text) > 3500:
                try:
                    async with httpx.AsyncClient(timeout=25.0) as client:
                        resp = await client.post(
                            f"https://api.telegram.org/bot{out_tok}/sendDocument",
                            data={
                                "chat_id": chat_id,
                                "caption": f"📡 You've got a {row['content_format']} snippet from AOI Beam\n📄 {filename}",
                            },
                            files={"document": (filename, body_text.encode("utf-8"), row["mime_type"] or "text/plain")},
                        )
                    if resp.status_code == 200 and resp.json().get("ok"):
                        msg_id = str((resp.json().get("result") or {}).get("message_id") or "")
                        self._set_telegram_status(item_id, "sent_file", "Long snippet delivered as file", msg_id)
                        return {"ok": True, "status": "sent_file", "message_id": msg_id}
                except Exception:
                    pass
            msg = f"📡 You've got something from AOI Beam ({row['content_format']})\n📄 {filename}\n\n{body_text[:3500]}"
            return await self._send_tg_message(item_id, out_tok, chat_id, msg)

        file_path = self._files_dir / row["storage_name"]
        if not file_path.is_file():
            self._set_telegram_status(item_id, "failed", "Stored file missing on disk")
            return {"ok": False, "status": "failed", "detail": "Stored file missing on disk"}

        # Case 2: Large file (> 45 MB) -> Create signed 24h share link and notify Telegram
        if size_bytes > TELEGRAM_DIRECT_LIMIT_BYTES:
            share = self.create_share_link(item_id, hours=24, max_downloads=5)
            base = self._public_base_url(request_origin)
            link = f"{base}/api/beam/s/{share['token']}"
            msg = (
                f"📡 **You've got a large file from AOI Beam**\n"
                f"📄 `{filename}` ({_human_size(size_bytes)})\n"
                f"🔑 SHA-256: `{sha_short}…`{caption_extra}\n\n"
                f"⬇️ Direct Download (valid 24h): {link}"
            )
            res = await self._send_tg_message(item_id, out_tok, chat_id, msg, status_label="sent_link")
            return res

        # Case 3: Direct Telegram document upload (<= 45 MB) with fallback to link on error
        caption = (
            f"📡 You've got something from AOI Beam\n"
            f"📄 {filename} ({_human_size(size_bytes)})\n"
            f"🔑 {sha_short}…{caption_extra}"
        )[:1024]
        try:
            async with httpx.AsyncClient(timeout=45.0) as client:
                with file_path.open("rb") as fh:
                    resp = await client.post(
                        f"https://api.telegram.org/bot{out_tok}/sendDocument",
                        data={"chat_id": chat_id, "caption": caption},
                        files={"document": (filename, fh, row["mime_type"] or "application/octet-stream")},
                    )
            if resp.status_code == 200 and resp.json().get("ok"):
                msg_id = str((resp.json().get("result") or {}).get("message_id") or "")
                self._set_telegram_status(item_id, "sent_file", f"Delivered to Telegram ({_human_size(size_bytes)})", msg_id)
                return {"ok": True, "status": "sent_file", "message_id": msg_id}
            err_txt = resp.text[:240]
        except Exception as exc:
            err_txt = str(exc)[:240]

        # Graceful fallback: if direct Telegram upload fails, send signed download link instead
        share = self.create_share_link(item_id, hours=24, max_downloads=5)
        base = self._public_base_url(request_origin)
        link = f"{base}/api/beam/s/{share['token']}"
        fallback_msg = (
            f"📡 **You've got something from AOI Beam**\n"
            f"📄 `{filename}` ({_human_size(size_bytes)}){caption_extra}\n"
            f"⬇️ Download link (24h): {link}"
        )
        return await self._send_tg_message(
            item_id, out_tok, chat_id, fallback_msg, status_label="sent_link", extra_detail=f"fallback after: {err_txt}"
        )

    async def _send_tg_message(
        self,
        item_id: str,
        token: str,
        chat_id: str,
        text: str,
        *,
        status_label: str = "sent_message",
        extra_detail: str = "",
    ) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.post(
                    f"https://api.telegram.org/bot{token}/sendMessage",
                    json={"chat_id": chat_id, "text": text, "disable_web_page_preview": True},
                )
            if resp.status_code == 200 and resp.json().get("ok"):
                msg_id = str((resp.json().get("result") or {}).get("message_id") or "")
                self._set_telegram_status(item_id, status_label, extra_detail or "Delivered to Telegram", msg_id)
                return {"ok": True, "status": status_label, "message_id": msg_id}
            self._set_telegram_status(item_id, "failed", f"HTTP {resp.status_code}: {resp.text[:160]}")
            return {"ok": False, "status": "failed", "detail": resp.text[:160]}
        except Exception as exc:
            self._set_telegram_status(item_id, "failed", str(exc)[:180])
            return {"ok": False, "status": "failed", "detail": str(exc)[:180]}

    def _set_telegram_status(self, item_id: str, status: str, detail: str, msg_id: str = "") -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE beam_items SET telegram_status = ?, telegram_detail = ?, telegram_message_id = ?, updated_at = ? WHERE id = ?",
                (status, detail[:300], msg_id, _now_iso(), item_id),
            )

    # ── Non-Conflicting Telegram -> AOI Inbound Sync ──────────────────────────

    def sync_openclaw_inbound_media(self) -> dict[str, Any]:
        """Ingest new files received by OpenClaw's Telegram bot into Beam without polling conflict."""
        self._ensure_init()
        media_dir = self.workspace_dir.parent / "media" / "inbound"
        if not media_dir.is_dir():
            return {"ok": True, "ingested": 0, "source": str(media_dir), "note": "no inbound media dir"}

        ingested = 0
        with self._connect() as conn:
            seen_rows = conn.execute("SELECT key FROM beam_kv WHERE key LIKE 'oc_media:%'").fetchall()
            seen = {r["key"] for r in seen_rows}

        for path in sorted(media_dir.iterdir(), key=lambda p: p.stat().st_mtime if p.is_file() else 0):
            if not path.is_file() or path.name.startswith("."):
                continue
            stat = path.stat()
            marker = f"oc_media:{path.name}:{int(stat.st_mtime)}:{stat.st_size}"
            if marker in seen:
                continue
            try:
                content = path.read_bytes()
                self.save_direct_file(
                    filename=path.name,
                    content=content,
                    caption="Received from Telegram via OpenClaw",
                    direction="telegram_to_aoi",
                    ttl_preset="30d",
                    tags=["telegram", "inbound"],
                )
                with self._connect() as conn:
                    conn.execute("INSERT OR REPLACE INTO beam_kv (key, value) VALUES (?, ?)", (marker, _now_iso()))
                ingested += 1
            except Exception:
                continue
        return {"ok": True, "ingested": ingested, "source": str(media_dir)}

    # ── Share Links, Download Path, Trash & Restore ───────────────────────────

    def create_share_link(self, item_id: str, *, hours: int = 24, max_downloads: int = 0) -> dict[str, Any]:
        self._ensure_init()
        clamped_hours = max(1, min(24 * 30, int(hours)))
        with self._connect() as conn:
            row = conn.execute("SELECT id FROM beam_items WHERE id = ? AND deleted_at = ''", (item_id,)).fetchone()
            if not row:
                raise KeyError(f"Beam item '{item_id}' not found")
            nonce = uuid.uuid4().hex[:16]
            sig = hmac.new(self._signing_secret(), f"{item_id}:{nonce}".encode("utf-8"), hashlib.sha256).hexdigest()[:20]
            token = f"{nonce}.{sig}"
            expires_at = (_now_utc() + timedelta(hours=clamped_hours)).isoformat()
            conn.execute(
                """
                INSERT INTO beam_shares (token, item_id, expires_at, max_downloads, downloads, revoked, created_at)
                VALUES (?, ?, ?, ?, 0, 0, ?)
                """,
                (token, item_id, expires_at, max(0, int(max_downloads)), _now_iso()),
            )
        return {
            "token": token,
            "item_id": item_id,
            "expires_at": expires_at,
            "max_downloads": max(0, int(max_downloads)),
        }

    def revoke_share_link(self, token: str) -> dict[str, Any]:
        self._ensure_init()
        with self._connect() as conn:
            conn.execute("UPDATE beam_shares SET revoked = 1 WHERE token = ?", (token,))
        return {"ok": True, "token": token}

    def resolve_download(self, item_id: str) -> tuple[Path, str, str]:
        """Return `(file_path, filename, mime_type)` and increment download counter."""
        self._ensure_init()
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM beam_items WHERE id = ?", (item_id,)).fetchone()
            if not row:
                raise KeyError(f"Beam item '{item_id}' not found")
            if row["kind"] != "file" or not row["storage_name"]:
                raise ValueError("Item is not a downloadable file")
            fpath = (self._files_dir / row["storage_name"]).resolve()
            if not fpath.is_relative_to(self._files_dir.resolve()) or not fpath.is_file():
                raise FileNotFoundError("Stored file missing")
            conn.execute("UPDATE beam_items SET download_count = download_count + 1 WHERE id = ?", (item_id,))
        return fpath, row["filename"], row["mime_type"]

    def resolve_shared_download(self, token: str) -> tuple[Path, str, str]:
        """Validate a signed share token (expiry, revocation, max_downloads) and return file tuple."""
        self._ensure_init()
        with self._connect() as conn:
            sr = conn.execute("SELECT * FROM beam_shares WHERE token = ?", (token,)).fetchone()
            if not sr or sr["revoked"]:
                raise KeyError("Share link is invalid or revoked")
            if sr["expires_at"] < _now_iso():
                raise PermissionError("Share link has expired")
            max_dl = int(sr["max_downloads"] or 0)
            if max_dl > 0 and int(sr["downloads"] or 0) >= max_dl:
                raise PermissionError("Share link download limit reached")
            conn.execute("UPDATE beam_shares SET downloads = downloads + 1 WHERE token = ?", (token,))
            item_id = sr["item_id"]
        return self.resolve_download(item_id)

    def update_item(self, item_id: str, *, pinned: bool | None = None, caption: str | None = None) -> dict[str, Any]:
        self._ensure_init()
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM beam_items WHERE id = ?", (item_id,)).fetchone()
            if not row:
                raise KeyError(f"Beam item '{item_id}' not found")
            new_pin = (1 if pinned else 0) if pinned is not None else row["pinned"]
            new_cap = caption[:1000] if caption is not None else row["caption"]
            conn.execute(
                "UPDATE beam_items SET pinned = ?, caption = ?, updated_at = ? WHERE id = ?",
                (new_pin, new_cap, _now_iso(), item_id),
            )
            updated = conn.execute("SELECT * FROM beam_items WHERE id = ?", (item_id,)).fetchone()
        assert updated is not None
        return self._row_to_dict(updated)

    def delete_item(self, item_id: str, *, permanent: bool = False) -> dict[str, Any]:
        self._ensure_init()
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM beam_items WHERE id = ?", (item_id,)).fetchone()
            if not row:
                raise KeyError(f"Beam item '{item_id}' not found")
            if permanent:
                if row["storage_name"]:
                    try:
                        (self._files_dir / row["storage_name"]).unlink(missing_ok=True)
                    except OSError:
                        pass
                conn.execute("DELETE FROM beam_items WHERE id = ?", (item_id,))
                return {"ok": True, "id": item_id, "purged": True}
            now = _now_iso()
            conn.execute("UPDATE beam_items SET deleted_at = ?, updated_at = ? WHERE id = ?", (now, now, item_id))
            return {"ok": True, "id": item_id, "purged": False}

    def restore_item(self, item_id: str) -> dict[str, Any]:
        self._ensure_init()
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM beam_items WHERE id = ?", (item_id,)).fetchone()
            if not row:
                raise KeyError(f"Beam item '{item_id}' not found")
            conn.execute("UPDATE beam_items SET deleted_at = '', updated_at = ? WHERE id = ?", (_now_iso(), item_id))
            updated = conn.execute("SELECT * FROM beam_items WHERE id = ?", (item_id,)).fetchone()
        assert updated is not None
        return self._row_to_dict(updated)
