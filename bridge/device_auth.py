"""Per-device revocable owner authentication tokens & short-lived pairing (`bridge/device_auth.py`).

Lets PocketDock Android, PocketDock Desktop, and companion devices pair securely
via short-lived, single-use pairing codes / QR URIs and authenticate at the
`owner` tier without ever storing or transmitting `FRIDAY_API_TOKEN`.
Tokens (`aoi_dev_`) and pairing codes are stored only as SHA-256 digests in
SQLite so a database read cannot recover raw credentials.
"""

from __future__ import annotations

import hashlib
import re
import secrets
import sqlite3
import threading
import time
import urllib.parse
import uuid
from typing import Any, Callable


TOKEN_PREFIX = "aoi_dev_"
PAIRING_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
DEFAULT_PAIRING_TTL_SECONDS = 300
ACTIVE_WINDOW_MS = 30 * 60 * 1000


class PairingError(ValueError):
    """Base error for pairing session claim failures."""

    def __init__(self, message: str, *, code: str = "invalid_code", http_status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.http_status = http_status


def _hash_secret(raw_value: str) -> str:
    return hashlib.sha256(raw_value.encode("utf-8")).hexdigest()


def _normalize_pairing_code(raw_code: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9]", "", str(raw_code or "")).upper()
    if cleaned.startswith("PKD"):
        cleaned = cleaned[3:]
    return cleaned


def _format_pairing_code(raw_chars: str) -> str:
    return f"PKD-{raw_chars[:4]}-{raw_chars[4:8]}"


def _now_ms() -> int:
    return int(time.time() * 1000)


def _render_qr_svg(payload: str) -> str:
    """Render a compact inline SVG QR code using installed `segno` if available."""
    try:
        import segno

        qr = segno.make(payload, error="m")
        return str(
            qr.svg_inline(
                scale=4,
                border=2,
                dark="#171717",
                light="#FFFDF7",
                omitsize=False,
            )
        )
    except Exception:
        return ""


class DeviceTokenStore:
    """Manages revocable per-device owner tokens and short-lived pairing sessions."""

    def __init__(
        self,
        *,
        connect_fn: Callable[[], sqlite3.Connection],
        lock: threading.RLock | threading.Lock,
        auto_init: bool = True,
    ) -> None:
        self._connect = connect_fn
        self._lock = lock
        self._schema_ready = False
        if auto_init:
            self.ensure_schema()

    def ensure_schema(self) -> None:
        if self._schema_ready:
            return
        with self._lock:
            if self._schema_ready:
                return
            conn = self._connect()
            try:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS aoi_device_tokens (
                        id TEXT PRIMARY KEY,
                        device_name TEXT NOT NULL,
                        device_id TEXT NOT NULL DEFAULT '',
                        platform TEXT NOT NULL DEFAULT 'android',
                        token_hash TEXT NOT NULL UNIQUE,
                        token_preview TEXT NOT NULL DEFAULT '',
                        scope TEXT NOT NULL DEFAULT 'owner',
                        created_at_ms INTEGER NOT NULL,
                        last_used_at_ms INTEGER,
                        last_sync_at_ms INTEGER,
                        revoked_at_ms INTEGER
                    );
                    CREATE INDEX IF NOT EXISTS idx_aoi_device_tokens_hash
                        ON aoi_device_tokens(token_hash);

                    CREATE TABLE IF NOT EXISTS aoi_pairing_sessions (
                        id TEXT PRIMARY KEY,
                        code_hash TEXT NOT NULL UNIQUE,
                        code_preview TEXT NOT NULL DEFAULT '',
                        server_url TEXT NOT NULL DEFAULT '',
                        suggested_name TEXT NOT NULL DEFAULT '',
                        platform TEXT NOT NULL DEFAULT 'android',
                        created_at_ms INTEGER NOT NULL,
                        expires_at_ms INTEGER NOT NULL,
                        claimed_at_ms INTEGER,
                        claimed_device_token_id TEXT
                    );
                    CREATE INDEX IF NOT EXISTS idx_aoi_pairing_sessions_hash
                        ON aoi_pairing_sessions(code_hash);
                    """
                )
                cols = {
                    str(r[1])
                    for r in conn.execute("PRAGMA table_info(aoi_device_tokens)").fetchall()
                }
                if "last_sync_at_ms" not in cols:
                    conn.execute("ALTER TABLE aoi_device_tokens ADD COLUMN last_sync_at_ms INTEGER")
                conn.commit()
                self._schema_ready = True
            finally:
                conn.close()

    # ── Short-Lived Single-Use Pairing Sessions ──────────────────────────────

    def create_pairing_session(
        self,
        *,
        server_url: str,
        device_name: str = "",
        platform: str = "android",
        ttl_seconds: int = DEFAULT_PAIRING_TTL_SECONDS,
    ) -> dict[str, Any]:
        self.ensure_schema()
        clean_url = str(server_url or "").strip().rstrip("/")
        if not clean_url:
            raise ValueError("server_url is required to generate a pairing session")
        clean_platform = str(platform or "android").strip().lower()[:32]
        if clean_platform not in {"android", "linux_desktop", "windows_desktop", "desktop", "ios", "cli"}:
            clean_platform = "android"
        clean_name = str(device_name or "").strip()[:80]
        ttl = max(60, min(900, int(ttl_seconds or DEFAULT_PAIRING_TTL_SECONDS)))

        raw_chars = "".join(secrets.choice(PAIRING_ALPHABET) for _ in range(8))
        pairing_code = _format_pairing_code(raw_chars)
        code_hash = _hash_secret(raw_chars)
        code_preview = f"PKD-{raw_chars[:2]}••-••{raw_chars[-2:]}"
        sid = f"pair-{uuid.uuid4().hex[:12]}"
        now = _now_ms()
        expires_at = now + ttl * 1000

        with self._lock:
            conn = self._connect()
            try:
                # Prune old expired sessions to keep table tidy
                conn.execute("DELETE FROM aoi_pairing_sessions WHERE expires_at_ms < ?", (now - 86_400_000,))
                conn.execute(
                    """
                    INSERT INTO aoi_pairing_sessions (
                        id, code_hash, code_preview, server_url, suggested_name,
                        platform, created_at_ms, expires_at_ms, claimed_at_ms, claimed_device_token_id
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL)
                    """,
                    (sid, code_hash, code_preview, clean_url, clean_name, clean_platform, now, expires_at),
                )
                conn.commit()
            finally:
                conn.close()

        query = urllib.parse.urlencode(
            {
                "url": clean_url,
                "code": pairing_code,
                **({"name": clean_name} if clean_name else {}),
            }
        )
        pairing_uri = f"pocketdock://pair?{query}"
        qr_svg = _render_qr_svg(pairing_uri)

        return {
            "id": sid,
            "pairing_code": pairing_code,
            "code_preview": code_preview,
            "pairing_uri": pairing_uri,
            "qr_svg": qr_svg,
            "server_url": clean_url,
            "suggested_name": clean_name,
            "platform": clean_platform,
            "ttl_seconds": ttl,
            "created_at_ms": now,
            "expires_at_ms": expires_at,
        }

    def claim_pairing_session(
        self,
        *,
        pairing_code: str,
        device_name: str = "",
        device_id: str = "",
        platform: str = "",
    ) -> dict[str, Any]:
        self.ensure_schema()
        normalized = _normalize_pairing_code(pairing_code)
        if len(normalized) < 8:
            raise PairingError("Enter the 8-character pairing code from Friday Web.", code="invalid_code", http_status=400)
        digest = _hash_secret(normalized)
        now = _now_ms()

        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    """
                    SELECT id, server_url, suggested_name, platform, expires_at_ms, claimed_at_ms
                    FROM aoi_pairing_sessions
                    WHERE code_hash = ?
                    """,
                    (digest,),
                ).fetchone()
                if row is None:
                    raise PairingError("Pairing code not recognized. Generate a fresh code in Friday Web.", code="invalid_code", http_status=400)
                if row["claimed_at_ms"] is not None:
                    raise PairingError("Pairing code has already been used. Generate a new code to pair another device.", code="code_already_used", http_status=410)
                if int(row["expires_at_ms"]) < now:
                    raise PairingError("Pairing code expired. Generate a fresh code in Friday Web.", code="code_expired", http_status=410)

                resolved_platform = str(platform or row["platform"] or "android").strip().lower()[:32]
                if resolved_platform not in {"android", "linux_desktop", "windows_desktop", "desktop", "ios", "cli"}:
                    resolved_platform = "android"
                resolved_name = (
                    str(device_name or "").strip()[:80]
                    or str(row["suggested_name"] or "").strip()[:80]
                    or ("PocketDock Desktop" if "desktop" in resolved_platform else "PocketDock Android")
                )
                resolved_dev_id = str(device_id or "").strip()[:96] or f"{resolved_platform}-{uuid.uuid4().hex[:8]}"

                raw_secret = f"{TOKEN_PREFIX}{secrets.token_urlsafe(32)}"
                tok_hash = _hash_secret(raw_secret)
                preview = f"{raw_secret[:14]}…{raw_secret[-4:]}"
                tid = f"devtok-{uuid.uuid4().hex[:12]}"

                cur = conn.execute(
                    """
                    UPDATE aoi_pairing_sessions
                    SET claimed_at_ms = ?, claimed_device_token_id = ?
                    WHERE id = ? AND claimed_at_ms IS NULL
                    """,
                    (now, tid, row["id"]),
                )
                if cur.rowcount == 0:
                    raise PairingError("Pairing code has already been used.", code="code_already_used", http_status=410)

                conn.execute(
                    """
                    INSERT INTO aoi_device_tokens (
                        id, device_name, device_id, platform, token_hash,
                        token_preview, scope, created_at_ms, last_used_at_ms, last_sync_at_ms, revoked_at_ms
                    ) VALUES (?, ?, ?, ?, ?, ?, 'owner', ?, ?, ?, NULL)
                    """,
                    (tid, resolved_name, resolved_dev_id, resolved_platform, tok_hash, preview, now, now, now),
                )
                conn.commit()
                server_url = str(row["server_url"] or "")
            finally:
                conn.close()

        return {
            "paired_at_ms": now,
            "server_url": server_url,
            "device": {
                "id": tid,
                "device_name": resolved_name,
                "device_id": resolved_dev_id,
                "platform": resolved_platform,
                "token": raw_secret,
                "token_preview": preview,
                "scope": "owner",
                "created_at_ms": now,
                "last_used_at_ms": now,
                "last_sync_at_ms": now,
                "active": True,
                "connection_status": "active",
            },
        }

    # ── Per-Device Tokens ────────────────────────────────────────────────────

    def mint_token(
        self,
        *,
        device_name: str,
        device_id: str = "",
        platform: str = "android",
    ) -> dict[str, Any]:
        self.ensure_schema()
        clean_name = str(device_name or "").strip()[:80]
        if not clean_name:
            raise ValueError("device_name is required")
        clean_platform = str(platform or "android").strip().lower()[:32]
        if clean_platform not in {"android", "linux_desktop", "windows_desktop", "desktop", "ios", "cli"}:
            clean_platform = "android"
        clean_dev_id = str(device_id or "").strip()[:96] or f"{clean_platform}-{uuid.uuid4().hex[:8]}"

        raw_secret = f"{TOKEN_PREFIX}{secrets.token_urlsafe(32)}"
        digest = _hash_secret(raw_secret)
        preview = f"{raw_secret[:14]}…{raw_secret[-4:]}"
        tid = f"devtok-{uuid.uuid4().hex[:12]}"
        now = _now_ms()

        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO aoi_device_tokens (
                        id, device_name, device_id, platform, token_hash,
                        token_preview, scope, created_at_ms, last_used_at_ms, last_sync_at_ms, revoked_at_ms
                    ) VALUES (?, ?, ?, ?, ?, ?, 'owner', ?, NULL, NULL, NULL)
                    """,
                    (tid, clean_name, clean_dev_id, clean_platform, digest, preview, now),
                )
                conn.commit()
            finally:
                conn.close()

        return {
            "id": tid,
            "device_name": clean_name,
            "device_id": clean_dev_id,
            "platform": clean_platform,
            "token": raw_secret,
            "token_preview": preview,
            "scope": "owner",
            "created_at_ms": now,
        }

    def verify_bearer(self, authorization: str | None) -> dict[str, Any] | None:
        if not authorization or not authorization.startswith("Bearer "):
            return None
        raw = authorization[7:].strip()
        if not raw.startswith(TOKEN_PREFIX):
            return None
        self.ensure_schema()
        digest = _hash_secret(raw)
        now = _now_ms()
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    """
                    SELECT id, device_name, device_id, platform, scope, revoked_at_ms, last_sync_at_ms
                    FROM aoi_device_tokens
                    WHERE token_hash = ?
                    """,
                    (digest,),
                ).fetchone()
                if row is None or row["revoked_at_ms"] is not None:
                    return None
                conn.execute(
                    "UPDATE aoi_device_tokens SET last_used_at_ms = ? WHERE id = ?",
                    (now, row["id"]),
                )
                conn.commit()
                return {
                    "id": row["id"],
                    "device_name": row["device_name"],
                    "device_id": row["device_id"],
                    "platform": row["platform"],
                    "scope": row["scope"],
                    "last_sync_at_ms": int(row["last_sync_at_ms"]) if row["last_sync_at_ms"] is not None else None,
                }
            finally:
                conn.close()

    def record_sync_by_bearer(self, authorization: str | None) -> dict[str, Any] | None:
        info = self.verify_bearer(authorization)
        if not info:
            return None
        now = _now_ms()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "UPDATE aoi_device_tokens SET last_sync_at_ms = ?, last_used_at_ms = ? WHERE id = ?",
                    (now, now, info["id"]),
                )
                conn.commit()
            finally:
                conn.close()
        info["last_sync_at_ms"] = now
        return info

    def rename_device(self, token_id: str, new_name: str) -> dict[str, Any] | None:
        self.ensure_schema()
        clean = str(new_name or "").strip()[:80]
        if len(clean) < 2:
            raise ValueError("Device name must be at least 2 characters")
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    "UPDATE aoi_device_tokens SET device_name = ? WHERE id = ? AND revoked_at_ms IS NULL",
                    (clean, token_id),
                )
                if cur.rowcount == 0:
                    return None
                conn.commit()
                row = conn.execute(
                    "SELECT id, device_name, device_id, platform, token_preview, scope, "
                    "created_at_ms, last_used_at_ms, last_sync_at_ms, revoked_at_ms "
                    "FROM aoi_device_tokens WHERE id = ?",
                    (token_id,),
                ).fetchone()
            finally:
                conn.close()
        return self._format_device_row(row) if row else None

    @staticmethod
    def _format_device_row(r: sqlite3.Row) -> dict[str, Any]:
        now = _now_ms()
        last_used = int(r["last_used_at_ms"]) if r["last_used_at_ms"] is not None else None
        last_sync = int(r["last_sync_at_ms"]) if r["last_sync_at_ms"] is not None else None
        revoked = int(r["revoked_at_ms"]) if r["revoked_at_ms"] is not None else None
        if revoked is not None:
            conn_status = "revoked"
        elif last_used is not None and (now - last_used) <= ACTIVE_WINDOW_MS:
            conn_status = "connected"
        elif last_used is not None:
            conn_status = "idle"
        else:
            conn_status = "awaiting_first_sync"
        return {
            "id": r["id"],
            "device_name": r["device_name"],
            "device_id": r["device_id"],
            "platform": r["platform"],
            "token_preview": r["token_preview"],
            "scope": r["scope"],
            "created_at_ms": int(r["created_at_ms"]),
            "last_used_at_ms": last_used,
            "last_sync_at_ms": last_sync,
            "revoked_at_ms": revoked,
            "active": revoked is None,
            "credential_status": "revoked" if revoked is not None else "active",
            "connection_status": conn_status,
        }

    def list_devices(self, *, include_revoked: bool = False) -> list[dict[str, Any]]:
        self.ensure_schema()
        with self._lock:
            conn = self._connect()
            try:
                sql = (
                    "SELECT id, device_name, device_id, platform, token_preview, scope, "
                    "created_at_ms, last_used_at_ms, last_sync_at_ms, revoked_at_ms FROM aoi_device_tokens"
                )
                if not include_revoked:
                    sql += " WHERE revoked_at_ms IS NULL"
                sql += " ORDER BY created_at_ms DESC"
                rows = conn.execute(sql).fetchall()
            finally:
                conn.close()
        return [self._format_device_row(r) for r in rows]

    def revoke_by_id(self, token_id: str) -> bool:
        self.ensure_schema()
        now = _now_ms()
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    "UPDATE aoi_device_tokens SET revoked_at_ms = ? WHERE id = ? AND revoked_at_ms IS NULL",
                    (now, token_id),
                )
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    def revoke_by_bearer(self, authorization: str | None) -> bool:
        info = self.verify_bearer(authorization)
        if not info:
            return False
        return self.revoke_by_id(str(info["id"]))
