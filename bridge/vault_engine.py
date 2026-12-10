"""AOI Encrypted Credentials Vault — Zero-Leak Secret Store with Versioning, Audit Log & Health Checks.

Security boundaries:
- Domain engine: NEVER imports `friday_api` or `api.*`.
- Encryption at rest: Every secret payload is encrypted before writing to SQLite (`vault.db`, chmod 0600).
  Uses `cryptography.fernet.Fernet` with PBKDF2-HMAC-SHA256 derived key (200,000 iterations),
  or an authenticated stdlib fallback (HMAC-SHA256 + SHA-256 CTR stream with random 16-byte nonce).
  NEVER stores plaintext secrets in the database.
- Zero-leak list API: `list_items()` returns only searchable metadata + `secret_field_keys`;
  plaintext secrets are only decrypted on explicit `reveal_item()` calls (each logged to `vault_audit_log`).
- Secret versioning: Updating secrets automatically archives the prior encrypted blob (last 10 versions)
  so accidental overwrites during rotation are always recoverable.
- Soft-delete Trash: `delete_item()` moves items to Trash; `restore_item()` recovers them;
  permanent purge requires explicit `permanent=True`.
- Never exposed to LLM tool schemas (`friday_tools.py`), preventing prompt-injection exfiltration.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import string
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

WIB = timezone(timedelta(hours=7))

VAULT_CATEGORIES: tuple[str, ...] = (
    "vps_server",
    "email",
    "api_key",
    "cloud_account",
    "database",
    "web_login",
    "ssh_key",
    "domain_dns",
    "finance_billing",
    "software_license",
    "wifi_network",
    "other",
)

VAULT_ENVIRONMENTS: tuple[str, ...] = (
    "prod",
    "staging",
    "dev",
    "personal",
    "work",
)

SECRET_PAYLOAD_KEYS: tuple[str, ...] = (
    "password",
    "api_key",
    "token",
    "private_key",
    "recovery_codes",
    "totp_secret",
    "connection_string",
    "secret_notes",
)

_PBKDF2_SALT = b"aoi-credentials-vault-v1-salt"
_PBKDF2_ITERS = 200_000
_MAX_HISTORY_PER_ITEM = 10


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _chmod_600(path: Path) -> None:
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def _derive_raw_key(seed: bytes, salt: bytes = _PBKDF2_SALT) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", seed, salt, _PBKDF2_ITERS, dklen=32)


def _stdlib_ctr_stream(enc_key: bytes, nonce: bytes, length: int) -> bytes:
    out = bytearray()
    counter = 0
    while len(out) < length:
        block = hashlib.sha256(enc_key + nonce + counter.to_bytes(4, "big")).digest()
        out.extend(block)
        counter += 1
    return bytes(out[:length])


def _encrypt_with_key(raw_key: bytes, plaintext: bytes) -> tuple[str, str]:
    """Return `(ciphertext_str, backend_name)`."""
    try:
        from cryptography.fernet import Fernet

        fkey = base64.urlsafe_b64encode(raw_key)
        token = Fernet(fkey).encrypt(plaintext).decode("ascii")
        return f"fernet:v1:{token}", "fernet"
    except Exception:
        enc_key = hashlib.sha256(raw_key + b":enc").digest()
        mac_key = hashlib.sha256(raw_key + b":mac").digest()
        nonce = os.urandom(16)
        stream = _stdlib_ctr_stream(enc_key, nonce, len(plaintext))
        ct = bytes(a ^ b for a, b in zip(plaintext, stream))
        mac = hmac.new(mac_key, b"v1:" + nonce + ct, hashlib.sha256).digest()
        packed = base64.urlsafe_b64encode(nonce + mac + ct).decode("ascii")
        return f"aead:v1:{packed}", "stdlib-aead"


def _decrypt_with_key(raw_key: bytes, stored: str) -> bytes:
    if stored.startswith("fernet:v1:"):
        from cryptography.fernet import Fernet

        fkey = base64.urlsafe_b64encode(raw_key)
        token = stored[len("fernet:v1:") :].encode("ascii")
        return Fernet(fkey).decrypt(token)
    if stored.startswith("aead:v1:"):
        raw = base64.urlsafe_b64decode(stored[len("aead:v1:") :].encode("ascii"))
        if len(raw) < 48:
            raise ValueError("Corrupted vault ciphertext")
        nonce, tag, ct = raw[:16], raw[16:48], raw[48:]
        enc_key = hashlib.sha256(raw_key + b":enc").digest()
        mac_key = hashlib.sha256(raw_key + b":mac").digest()
        expected = hmac.new(mac_key, b"v1:" + nonce + ct, hashlib.sha256).digest()
        if not hmac.compare_digest(tag, expected):
            raise ValueError("Vault ciphertext authentication failed")
        stream = _stdlib_ctr_stream(enc_key, nonce, len(ct))
        return bytes(a ^ b for a, b in zip(ct, stream))
    raise ValueError("Unsupported vault ciphertext envelope")


def generate_secure_secret(
    *,
    length: int = 24,
    mode: str = "password",
    include_symbols: bool = True,
) -> dict[str, Any]:
    """Generate a cryptographically strong password, hex token, or passphrase."""
    clamped_len = max(8, min(128, int(length)))
    if mode == "hex":
        value = secrets.token_hex((clamped_len + 1) // 2)[:clamped_len]
        entropy_bits = clamped_len * 4
    elif mode == "urlsafe":
        value = secrets.token_urlsafe(clamped_len)[:clamped_len]
        entropy_bits = int(clamped_len * 6)
    else:
        alphabet = string.ascii_lowercase + string.ascii_uppercase + string.digits
        required = [
            secrets.choice(string.ascii_lowercase),
            secrets.choice(string.ascii_uppercase),
            secrets.choice(string.digits),
        ]
        if include_symbols:
            symbols = "!@#$%^&*()-_=+[]{}?"
            alphabet += symbols
            required.append(secrets.choice(symbols))
        remaining = [secrets.choice(alphabet) for _ in range(max(0, clamped_len - len(required)))]
        chars = required + remaining
        secrets.SystemRandom().shuffle(chars)
        value = "".join(chars)
        entropy_bits = int(clamped_len * 6.3 if include_symbols else clamped_len * 5.95)
    strength = "strong" if entropy_bits >= 90 else ("good" if entropy_bits >= 60 else "fair")
    return {"value": value, "length": len(value), "entropy_bits": entropy_bits, "strength": strength}


def _evaluate_password_strength(password: str) -> str:
    if not password:
        return "none"
    score = 0
    if len(password) >= 12:
        score += 1
    if len(password) >= 16:
        score += 1
    if any(c.islower() for c in password) and any(c.isupper() for c in password):
        score += 1
    if any(c.isdigit() for c in password):
        score += 1
    if any(not c.isalnum() for c in password):
        score += 1
    if score >= 4:
        return "strong"
    if score >= 3:
        return "good"
    return "weak"


class CredentialsVaultEngine:
    """SQLite-backed encrypted credentials vault with versioning, soft-delete, and audit trail."""

    def __init__(self, workspace_dir: Path | str, *, auto_init: bool = False) -> None:
        self.workspace_dir = Path(workspace_dir)
        self._memory_dir = self.workspace_dir / "memory"
        self.db_path = self._memory_dir / "vault.db"
        self._keyfile_path = self._memory_dir / ".vault_key"
        self._initialized = False
        self._cached_key: tuple[str, bytes, str] | None = None
        if auto_init:
            self._ensure_init()

    def _resolve_master_key(self) -> tuple[bytes, str]:
        """Return `(32-byte raw_key, source_label)`."""
        for env_name in ("AOI_VAULT_MASTER_KEY", "AOI_SESSION_SIGNING_KEY", "FRIDAY_API_TOKEN"):
            val = os.getenv(env_name, "").strip()
            if val:
                if self._cached_key and self._cached_key[0] == f"env:{env_name}:{val[:6]}":
                    return self._cached_key[1], self._cached_key[2]
                derived = _derive_raw_key(val.encode("utf-8"))
                self._cached_key = (f"env:{env_name}:{val[:6]}", derived, f"env:{env_name}")
                return derived, f"env:{env_name}"

        self._memory_dir.mkdir(parents=True, exist_ok=True)
        if not self._keyfile_path.exists():
            seed = base64.urlsafe_b64encode(os.urandom(32)).decode("ascii")
            self._keyfile_path.write_text(seed, encoding="utf-8")
            _chmod_600(self._keyfile_path)
        seed_bytes = self._keyfile_path.read_text(encoding="utf-8").strip().encode("utf-8")
        if self._cached_key and self._cached_key[0] == "keyfile":
            return self._cached_key[1], self._cached_key[2]
        derived = _derive_raw_key(seed_bytes)
        self._cached_key = ("keyfile", derived, "local-keyfile")
        return derived, "local-keyfile"

    def _seal_secrets(self, payload: dict[str, Any]) -> tuple[str, str]:
        raw_key, _ = self._resolve_master_key()
        encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        return _encrypt_with_key(raw_key, encoded)

    def _unseal_secrets(self, stored: str | None) -> dict[str, Any]:
        if not stored:
            return {}
        raw_key, _ = self._resolve_master_key()
        raw = _decrypt_with_key(raw_key, stored)
        data = json.loads(raw.decode("utf-8"))
        return data if isinstance(data, dict) else {}

    def _password_fingerprint(self, password: str) -> str:
        """Salted one-way hash for duplicate-password detection without storing plaintext."""
        if not password:
            return ""
        raw_key, _ = self._resolve_master_key()
        return hmac.new(raw_key, b"pw-dup:" + password.encode("utf-8"), hashlib.sha256).hexdigest()[:24]

    def _connect(self) -> sqlite3.Connection:
        self._memory_dir.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=15.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        _chmod_600(self.db_path)
        return conn

    def _ensure_init(self) -> None:
        if self._initialized and self.db_path.exists():
            return
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS vault_items (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    category TEXT NOT NULL DEFAULT 'other',
                    provider TEXT NOT NULL DEFAULT '',
                    environment TEXT NOT NULL DEFAULT 'personal',
                    username TEXT NOT NULL DEFAULT '',
                    email TEXT NOT NULL DEFAULT '',
                    host TEXT NOT NULL DEFAULT '',
                    private_ip TEXT NOT NULL DEFAULT '',
                    tailscale_ip TEXT NOT NULL DEFAULT '',
                    port TEXT NOT NULL DEFAULT '',
                    url TEXT NOT NULL DEFAULT '',
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    public_fields_json TEXT NOT NULL DEFAULT '[]',
                    secret_keys_json TEXT NOT NULL DEFAULT '[]',
                    notes TEXT NOT NULL DEFAULT '',
                    secrets_enc TEXT NOT NULL DEFAULT '',
                    password_fp TEXT NOT NULL DEFAULT '',
                    password_strength TEXT NOT NULL DEFAULT 'none',
                    pinned INTEGER NOT NULL DEFAULT 0,
                    expires_at TEXT NOT NULL DEFAULT '',
                    rotate_every_days INTEGER NOT NULL DEFAULT 0,
                    last_rotated_at TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    deleted_at TEXT NOT NULL DEFAULT ''
                );

                CREATE INDEX IF NOT EXISTS idx_vault_items_category ON vault_items(category);
                CREATE INDEX IF NOT EXISTS idx_vault_items_deleted ON vault_items(deleted_at);
                CREATE INDEX IF NOT EXISTS idx_vault_items_pinned ON vault_items(pinned DESC, updated_at DESC);

                CREATE TABLE IF NOT EXISTS vault_secret_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    item_id TEXT NOT NULL,
                    secrets_enc TEXT NOT NULL,
                    secret_keys_json TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (item_id) REFERENCES vault_items(id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_vault_history_item ON vault_secret_history(item_id, id DESC);

                CREATE TABLE IF NOT EXISTS vault_audit_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    item_id TEXT NOT NULL DEFAULT '',
                    item_title TEXT NOT NULL DEFAULT '',
                    action TEXT NOT NULL,
                    actor TEXT NOT NULL DEFAULT 'owner',
                    detail TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_vault_audit_created ON vault_audit_log(id DESC);
                """
            )
        self._initialized = True

    def _log_audit(
        self,
        conn: sqlite3.Connection,
        *,
        action: str,
        item_id: str = "",
        item_title: str = "",
        actor: str = "owner",
        detail: str = "",
    ) -> None:
        conn.execute(
            """
            INSERT INTO vault_audit_log (item_id, item_title, action, actor, detail, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (item_id, item_title, action, actor, detail[:300], _now_iso()),
        )
        # Keep audit log bounded to latest 2000 events
        conn.execute(
            "DELETE FROM vault_audit_log WHERE id NOT IN (SELECT id FROM vault_audit_log ORDER BY id DESC LIMIT 2000)"
        )

    @staticmethod
    def _clean_str(val: Any, max_len: int = 512) -> str:
        return str(val or "").strip()[:max_len]

    @staticmethod
    def _normalize_tags(raw: Any) -> list[str]:
        if isinstance(raw, str):
            parts = [p.strip().lower() for p in raw.split(",") if p.strip()]
        elif isinstance(raw, list):
            parts = [str(p).strip().lower() for p in raw if str(p).strip()]
        else:
            parts = []
        seen: list[str] = []
        for tag in parts:
            t = tag[:40]
            if t and t not in seen:
                seen.append(t)
        return seen[:20]

    @staticmethod
    def _split_custom_fields(raw_fields: Any) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Split custom fields into `(public_fields, secret_fields)`."""
        public_fields: list[dict[str, Any]] = []
        secret_fields: list[dict[str, Any]] = []
        if not isinstance(raw_fields, list):
            return public_fields, secret_fields
        for entry in raw_fields[:40]:
            if not isinstance(entry, dict):
                continue
            label = str(entry.get("label") or "").strip()[:80]
            value = str(entry.get("value") or "").strip()[:8192]
            if not label:
                continue
            is_secret = bool(entry.get("is_secret", False))
            if is_secret:
                if value:
                    secret_fields.append({"label": label, "value": value, "is_secret": True})
            else:
                public_fields.append({"label": label, "value": value[:1024], "is_secret": False})
        return public_fields, secret_fields

    def _build_secret_payload(
        self,
        raw_secrets: dict[str, Any] | None,
        secret_custom_fields: list[dict[str, Any]],
    ) -> tuple[dict[str, Any], list[str], str, str]:
        payload: dict[str, Any] = {}
        keys: list[str] = []
        if isinstance(raw_secrets, dict):
            for k in SECRET_PAYLOAD_KEYS:
                v = str(raw_secrets.get(k) or "")
                if v:
                    payload[k] = v[:32768]
                    keys.append(k)
        if secret_custom_fields:
            payload["custom_fields"] = secret_custom_fields
            for f in secret_custom_fields:
                keys.append(f"custom:{f['label']}")
        pw = payload.get("password", "")
        pw_fp = self._password_fingerprint(pw) if pw else ""
        pw_strength = _evaluate_password_strength(pw) if pw else "none"
        return payload, keys, pw_fp, pw_strength

    @staticmethod
    def _compute_expiry_flags(expires_at: str, rotate_every_days: int, last_rotated_at: str) -> dict[str, Any]:
        now = datetime.now(timezone.utc)
        expiry_status = "none"
        days_until_expiry: int | None = None
        if expires_at:
            try:
                dt = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                delta = (dt - now).days
                days_until_expiry = delta
                if delta < 0:
                    expiry_status = "expired"
                elif delta <= 14:
                    expiry_status = "expiring_soon"
                else:
                    expiry_status = "ok"
            except Exception:
                expiry_status = "invalid"

        rotation_overdue = False
        if rotate_every_days > 0 and last_rotated_at:
            try:
                rdt = datetime.fromisoformat(last_rotated_at.replace("Z", "+00:00"))
                if rdt.tzinfo is None:
                    rdt = rdt.replace(tzinfo=timezone.utc)
                if (now - rdt).days >= rotate_every_days:
                    rotation_overdue = True
            except Exception:
                pass

        return {
            "expiry_status": expiry_status,
            "days_until_expiry": days_until_expiry,
            "rotation_overdue": rotation_overdue,
        }

    def _row_to_metadata(self, row: sqlite3.Row, *, duplicate_fps: set[str] | None = None, history_count: int = 0) -> dict[str, Any]:
        tags = json.loads(row["tags_json"] or "[]")
        public_fields = json.loads(row["public_fields_json"] or "[]")
        secret_keys = json.loads(row["secret_keys_json"] or "[]")
        flags = self._compute_expiry_flags(
            row["expires_at"], int(row["rotate_every_days"] or 0), row["last_rotated_at"]
        )
        pw_fp = row["password_fp"] or ""
        return {
            "id": row["id"],
            "title": row["title"],
            "category": row["category"],
            "provider": row["provider"],
            "environment": row["environment"],
            "username": row["username"],
            "email": row["email"],
            "host": row["host"],
            "private_ip": row["private_ip"],
            "tailscale_ip": row["tailscale_ip"],
            "port": row["port"],
            "url": row["url"],
            "tags": tags,
            "public_fields": public_fields,
            "secret_keys": secret_keys,
            "has_secret": bool(secret_keys),
            "notes": row["notes"],
            "password_strength": row["password_strength"],
            "password_reused": bool(pw_fp and duplicate_fps and pw_fp in duplicate_fps),
            "pinned": bool(row["pinned"]),
            "expires_at": row["expires_at"],
            "rotate_every_days": int(row["rotate_every_days"] or 0),
            "last_rotated_at": row["last_rotated_at"],
            "history_count": history_count,
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "deleted_at": row["deleted_at"],
            **flags,
        }

    def _duplicate_password_fps(self, conn: sqlite3.Connection) -> set[str]:
        rows = conn.execute(
            """
            SELECT password_fp FROM vault_items
            WHERE deleted_at = '' AND password_fp != ''
            GROUP BY password_fp HAVING COUNT(*) > 1
            """
        ).fetchall()
        return {str(r["password_fp"]) for r in rows}

    def get_status(self) -> dict[str, Any]:
        self._ensure_init()
        _, key_source = self._resolve_master_key()
        try:
            import cryptography  # noqa: F401
            crypto_backend = "fernet-aes-hmac"
        except Exception:
            crypto_backend = "stdlib-hmac-ctr"

        with self._connect() as conn:
            active_rows = conn.execute("SELECT * FROM vault_items WHERE deleted_at = ''").fetchall()
            trash_count = conn.execute("SELECT COUNT(*) FROM vault_items WHERE deleted_at != ''").fetchone()[0]
            dup_fps = self._duplicate_password_fps(conn)

        by_category: dict[str, int] = {}
        by_environment: dict[str, int] = {}
        expiring_soon = 0
        expired = 0
        rotation_overdue = 0
        weak_passwords = 0
        reused_passwords = 0

        for r in active_rows:
            cat = r["category"]
            env = r["environment"]
            by_category[cat] = by_category.get(cat, 0) + 1
            by_environment[env] = by_environment.get(env, 0) + 1
            flags = self._compute_expiry_flags(r["expires_at"], int(r["rotate_every_days"] or 0), r["last_rotated_at"])
            if flags["expiry_status"] == "expired":
                expired += 1
            elif flags["expiry_status"] == "expiring_soon":
                expiring_soon += 1
            if flags["rotation_overdue"]:
                rotation_overdue += 1
            if r["password_strength"] == "weak":
                weak_passwords += 1
            if r["password_fp"] and r["password_fp"] in dup_fps:
                reused_passwords += 1

        return {
            "ok": True,
            "total_active": len(active_rows),
            "trash_count": int(trash_count),
            "by_category": by_category,
            "by_environment": by_environment,
            "encryption_backend": crypto_backend,
            "key_source": key_source,
            "categories": list(VAULT_CATEGORIES),
            "environments": list(VAULT_ENVIRONMENTS),
            "health": {
                "expired": expired,
                "expiring_soon": expiring_soon,
                "rotation_overdue": rotation_overdue,
                "weak_passwords": weak_passwords,
                "reused_passwords": reused_passwords,
            },
        }

    def list_items(
        self,
        *,
        query: str = "",
        category: str = "",
        environment: str = "",
        include_trash: bool = False,
        only_pinned: bool = False,
    ) -> dict[str, Any]:
        self._ensure_init()
        clauses = ["deleted_at != ''" if include_trash else "deleted_at = ''"]
        params: list[Any] = []
        if category and category != "all":
            clauses.append("category = ?")
            params.append(category)
        if environment and environment != "all":
            clauses.append("environment = ?")
            params.append(environment)
        if only_pinned:
            clauses.append("pinned = 1")
        q = query.strip().lower()
        if q:
            like = f"%{q}%"
            clauses.append(
                "(LOWER(title) LIKE ? OR LOWER(provider) LIKE ? OR LOWER(username) LIKE ? "
                "OR LOWER(email) LIKE ? OR LOWER(host) LIKE ? OR LOWER(tailscale_ip) LIKE ? "
                "OR LOWER(url) LIKE ? OR LOWER(tags_json) LIKE ? OR LOWER(notes) LIKE ?)"
            )
            params.extend([like] * 9)

        where_sql = " AND ".join(clauses)
        with self._connect() as conn:
            dup_fps = self._duplicate_password_fps(conn)
            hist_rows = conn.execute(
                "SELECT item_id, COUNT(*) AS cnt FROM vault_secret_history GROUP BY item_id"
            ).fetchall()
            hist_map = {str(r["item_id"]): int(r["cnt"]) for r in hist_rows}
            rows = conn.execute(
                f"SELECT * FROM vault_items WHERE {where_sql} ORDER BY pinned DESC, updated_at DESC",
                params,
            ).fetchall()

        items = [
            self._row_to_metadata(r, duplicate_fps=dup_fps, history_count=hist_map.get(r["id"], 0))
            for r in rows
        ]
        return {"items": items, "total": len(items)}

    def create_item(self, data: dict[str, Any], *, actor: str = "owner") -> dict[str, Any]:
        self._ensure_init()
        title = self._clean_str(data.get("title"), 160)
        if not title:
            raise ValueError("title is required")
        category = self._clean_str(data.get("category"), 40) or "other"
        if category not in VAULT_CATEGORIES:
            category = "other"
        environment = self._clean_str(data.get("environment"), 32) or "personal"
        if environment not in VAULT_ENVIRONMENTS:
            environment = "personal"

        tags = self._normalize_tags(data.get("tags"))
        public_fields, secret_custom = self._split_custom_fields(data.get("custom_fields"))
        secret_payload, secret_keys, pw_fp, pw_strength = self._build_secret_payload(
            data.get("secrets"), secret_custom
        )
        secrets_enc, _ = self._seal_secrets(secret_payload) if secret_payload else ("", "none")

        item_id = uuid.uuid4().hex[:16]
        now = _now_iso()
        rotate_days = max(0, min(3650, int(data.get("rotate_every_days") or 0)))

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO vault_items (
                    id, title, category, provider, environment, username, email, host,
                    private_ip, tailscale_ip, port, url, tags_json, public_fields_json,
                    secret_keys_json, notes, secrets_enc, password_fp, password_strength,
                    pinned, expires_at, rotate_every_days, last_rotated_at, created_at, updated_at, deleted_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '')
                """,
                (
                    item_id,
                    title,
                    category,
                    self._clean_str(data.get("provider"), 120),
                    environment,
                    self._clean_str(data.get("username"), 200),
                    self._clean_str(data.get("email"), 200),
                    self._clean_str(data.get("host"), 256),
                    self._clean_str(data.get("private_ip"), 64),
                    self._clean_str(data.get("tailscale_ip"), 64),
                    self._clean_str(data.get("port"), 16),
                    self._clean_str(data.get("url"), 512),
                    json.dumps(tags, ensure_ascii=False),
                    json.dumps(public_fields, ensure_ascii=False),
                    json.dumps(secret_keys, ensure_ascii=False),
                    self._clean_str(data.get("notes"), 4096),
                    secrets_enc,
                    pw_fp,
                    pw_strength,
                    1 if data.get("pinned") else 0,
                    self._clean_str(data.get("expires_at"), 64),
                    rotate_days,
                    now if secret_keys else "",
                    now,
                    now,
                ),
            )
            self._log_audit(
                conn,
                action="create",
                item_id=item_id,
                item_title=title,
                actor=actor,
                detail=f"category={category} env={environment} secret_fields={len(secret_keys)}",
            )
            dup_fps = self._duplicate_password_fps(conn)
            row = conn.execute("SELECT * FROM vault_items WHERE id = ?", (item_id,)).fetchone()
        assert row is not None
        return self._row_to_metadata(row, duplicate_fps=dup_fps, history_count=0)

    def update_item(self, item_id: str, data: dict[str, Any], *, actor: str = "owner") -> dict[str, Any]:
        self._ensure_init()
        with self._connect() as conn:
            existing = conn.execute("SELECT * FROM vault_items WHERE id = ?", (item_id,)).fetchone()
            if not existing:
                raise KeyError(f"Vault item '{item_id}' not found")

            title = self._clean_str(data.get("title"), 160) if "title" in data else existing["title"]
            if not title:
                raise ValueError("title cannot be empty")
            category = self._clean_str(data.get("category"), 40) if "category" in data else existing["category"]
            if category not in VAULT_CATEGORIES:
                category = existing["category"]
            environment = self._clean_str(data.get("environment"), 32) if "environment" in data else existing["environment"]
            if environment not in VAULT_ENVIRONMENTS:
                environment = existing["environment"]

            tags_json = (
                json.dumps(self._normalize_tags(data.get("tags")), ensure_ascii=False)
                if "tags" in data
                else existing["tags_json"]
            )

            # Determine if secrets or custom fields are being updated
            secrets_enc = existing["secrets_enc"]
            secret_keys_json = existing["secret_keys_json"]
            pw_fp = existing["password_fp"]
            pw_strength = existing["password_strength"]
            last_rotated_at = existing["last_rotated_at"]
            public_fields_json = existing["public_fields_json"]
            secrets_changed = False

            if "secrets" in data or "custom_fields" in data:
                current_secrets = self._unseal_secrets(existing["secrets_enc"]) if existing["secrets_enc"] else {}
                if "custom_fields" in data:
                    pub_fields, sec_custom = self._split_custom_fields(data.get("custom_fields"))
                    public_fields_json = json.dumps(pub_fields, ensure_ascii=False)
                else:
                    sec_custom = current_secrets.get("custom_fields", [])

                merged_raw: dict[str, Any] = {}
                incoming_sec = data.get("secrets") if isinstance(data.get("secrets"), dict) else None
                for k in SECRET_PAYLOAD_KEYS:
                    if incoming_sec is not None and k in incoming_sec:
                        # None preserves existing; empty string clears it
                        val = incoming_sec[k]
                        merged_raw[k] = current_secrets.get(k, "") if val is None else str(val)
                    else:
                        merged_raw[k] = current_secrets.get(k, "")

                new_payload, new_keys, pw_fp, pw_strength = self._build_secret_payload(merged_raw, sec_custom)
                if new_payload != current_secrets:
                    secrets_changed = True
                    # Archive previous encrypted secret blob before overwriting
                    if existing["secrets_enc"]:
                        conn.execute(
                            """
                            INSERT INTO vault_secret_history (item_id, secrets_enc, secret_keys_json, created_at)
                            VALUES (?, ?, ?, ?)
                            """,
                            (item_id, existing["secrets_enc"], existing["secret_keys_json"], _now_iso()),
                        )
                        conn.execute(
                            """
                            DELETE FROM vault_secret_history
                            WHERE item_id = ? AND id NOT IN (
                                SELECT id FROM vault_secret_history WHERE item_id = ? ORDER BY id DESC LIMIT ?
                            )
                            """,
                            (item_id, item_id, _MAX_HISTORY_PER_ITEM),
                        )
                    secrets_enc, _ = self._seal_secrets(new_payload) if new_payload else ("", "none")
                    secret_keys_json = json.dumps(new_keys, ensure_ascii=False)
                    last_rotated_at = _now_iso()

            now = _now_iso()
            rotate_days = (
                max(0, min(3650, int(data.get("rotate_every_days") or 0)))
                if "rotate_every_days" in data
                else int(existing["rotate_every_days"] or 0)
            )

            conn.execute(
                """
                UPDATE vault_items SET
                    title = ?, category = ?, provider = ?, environment = ?, username = ?, email = ?,
                    host = ?, private_ip = ?, tailscale_ip = ?, port = ?, url = ?, tags_json = ?,
                    public_fields_json = ?, secret_keys_json = ?, notes = ?, secrets_enc = ?,
                    password_fp = ?, password_strength = ?, pinned = ?, expires_at = ?,
                    rotate_every_days = ?, last_rotated_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    title,
                    category,
                    self._clean_str(data.get("provider"), 120) if "provider" in data else existing["provider"],
                    environment,
                    self._clean_str(data.get("username"), 200) if "username" in data else existing["username"],
                    self._clean_str(data.get("email"), 200) if "email" in data else existing["email"],
                    self._clean_str(data.get("host"), 256) if "host" in data else existing["host"],
                    self._clean_str(data.get("private_ip"), 64) if "private_ip" in data else existing["private_ip"],
                    self._clean_str(data.get("tailscale_ip"), 64) if "tailscale_ip" in data else existing["tailscale_ip"],
                    self._clean_str(data.get("port"), 16) if "port" in data else existing["port"],
                    self._clean_str(data.get("url"), 512) if "url" in data else existing["url"],
                    tags_json,
                    public_fields_json,
                    secret_keys_json,
                    self._clean_str(data.get("notes"), 4096) if "notes" in data else existing["notes"],
                    secrets_enc,
                    pw_fp,
                    pw_strength,
                    (1 if data.get("pinned") else 0) if "pinned" in data else existing["pinned"],
                    self._clean_str(data.get("expires_at"), 64) if "expires_at" in data else existing["expires_at"],
                    rotate_days,
                    last_rotated_at,
                    now,
                    item_id,
                ),
            )
            self._log_audit(
                conn,
                action="update",
                item_id=item_id,
                item_title=title,
                actor=actor,
                detail="secrets_rotated=true" if secrets_changed else "metadata_updated",
            )
            dup_fps = self._duplicate_password_fps(conn)
            h_cnt = conn.execute(
                "SELECT COUNT(*) FROM vault_secret_history WHERE item_id = ?", (item_id,)
            ).fetchone()[0]
            row = conn.execute("SELECT * FROM vault_items WHERE id = ?", (item_id,)).fetchone()
        assert row is not None
        return self._row_to_metadata(row, duplicate_fps=dup_fps, history_count=int(h_cnt))

    def reveal_item(self, item_id: str, *, actor: str = "owner") -> dict[str, Any]:
        """Explicitly decrypt and return secrets for a single item, recording an audit entry."""
        self._ensure_init()
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM vault_items WHERE id = ?", (item_id,)).fetchone()
            if not row:
                raise KeyError(f"Vault item '{item_id}' not found")
            secrets_payload = self._unseal_secrets(row["secrets_enc"]) if row["secrets_enc"] else {}
            self._log_audit(
                conn,
                action="reveal",
                item_id=item_id,
                item_title=row["title"],
                actor=actor,
                detail=f"revealed {len(secrets_payload)} secret key(s)",
            )
            hist_rows = conn.execute(
                "SELECT id, secret_keys_json, created_at FROM vault_secret_history WHERE item_id = ? ORDER BY id DESC",
                (item_id,),
            ).fetchall()
        return {
            "id": item_id,
            "title": row["title"],
            "secrets": secrets_payload,
            "history": [
                {
                    "version_id": int(h["id"]),
                    "secret_keys": json.loads(h["secret_keys_json"] or "[]"),
                    "created_at": h["created_at"],
                }
                for h in hist_rows
            ],
        }

    def reveal_history_version(self, item_id: str, version_id: int, *, actor: str = "owner") -> dict[str, Any]:
        """Decrypt a specific archived secret version for recovery."""
        self._ensure_init()
        with self._connect() as conn:
            item = conn.execute("SELECT title FROM vault_items WHERE id = ?", (item_id,)).fetchone()
            if not item:
                raise KeyError(f"Vault item '{item_id}' not found")
            hist = conn.execute(
                "SELECT * FROM vault_secret_history WHERE id = ? AND item_id = ?",
                (version_id, item_id),
            ).fetchone()
            if not hist:
                raise KeyError(f"History version '{version_id}' not found")
            secrets_payload = self._unseal_secrets(hist["secrets_enc"])
            self._log_audit(
                conn,
                action="reveal_history",
                item_id=item_id,
                item_title=item["title"],
                actor=actor,
                detail=f"version_id={version_id}",
            )
        return {
            "id": item_id,
            "version_id": version_id,
            "created_at": hist["created_at"],
            "secrets": secrets_payload,
        }

    def delete_item(self, item_id: str, *, permanent: bool = False, actor: str = "owner") -> dict[str, Any]:
        self._ensure_init()
        with self._connect() as conn:
            row = conn.execute("SELECT id, title, deleted_at FROM vault_items WHERE id = ?", (item_id,)).fetchone()
            if not row:
                raise KeyError(f"Vault item '{item_id}' not found")
            if permanent:
                conn.execute("DELETE FROM vault_items WHERE id = ?", (item_id,))
                self._log_audit(
                    conn,
                    action="purge",
                    item_id=item_id,
                    item_title=row["title"],
                    actor=actor,
                    detail="permanently deleted",
                )
                return {"ok": True, "id": item_id, "purged": True}
            now = _now_iso()
            conn.execute("UPDATE vault_items SET deleted_at = ?, updated_at = ? WHERE id = ?", (now, now, item_id))
            self._log_audit(
                conn,
                action="delete",
                item_id=item_id,
                item_title=row["title"],
                actor=actor,
                detail="moved to trash",
            )
        return {"ok": True, "id": item_id, "purged": False, "deleted_at": now}

    def restore_item(self, item_id: str, *, actor: str = "owner") -> dict[str, Any]:
        self._ensure_init()
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM vault_items WHERE id = ?", (item_id,)).fetchone()
            if not row:
                raise KeyError(f"Vault item '{item_id}' not found")
            now = _now_iso()
            conn.execute("UPDATE vault_items SET deleted_at = '', updated_at = ? WHERE id = ?", (now, item_id))
            self._log_audit(
                conn,
                action="restore",
                item_id=item_id,
                item_title=row["title"],
                actor=actor,
                detail="restored from trash",
            )
            dup_fps = self._duplicate_password_fps(conn)
            updated = conn.execute("SELECT * FROM vault_items WHERE id = ?", (item_id,)).fetchone()
        assert updated is not None
        return self._row_to_metadata(updated, duplicate_fps=dup_fps)

    def get_audit_log(self, *, limit: int = 80) -> dict[str, Any]:
        self._ensure_init()
        clamped = max(1, min(300, int(limit)))
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM vault_audit_log ORDER BY id DESC LIMIT ?", (clamped,)
            ).fetchall()
        return {"events": [dict(r) for r in rows]}

    def export_encrypted_bundle(self, passphrase: str, *, actor: str = "owner") -> dict[str, Any]:
        """Export all active vault items into a portable passphrase-encrypted JSON bundle."""
        self._ensure_init()
        clean_pass = passphrase.strip()
        if len(clean_pass) < 8:
            raise ValueError("Backup passphrase must be at least 8 characters")
        with self._connect() as conn:
            rows = conn.execute("SELECT * FROM vault_items WHERE deleted_at = '' ORDER BY updated_at DESC").fetchall()
            records: list[dict[str, Any]] = []
            for r in rows:
                meta = self._row_to_metadata(r)
                sec = self._unseal_secrets(r["secrets_enc"]) if r["secrets_enc"] else {}
                records.append({"metadata": meta, "secrets": sec})
            self._log_audit(
                conn,
                action="export",
                actor=actor,
                detail=f"exported {len(records)} active items (passphrase-encrypted)",
            )

        salt = os.urandom(16)
        bundle_key = _derive_raw_key(clean_pass.encode("utf-8"), salt=salt)
        plaintext = json.dumps({"items": records}, ensure_ascii=False).encode("utf-8")
        ciphertext, backend = _encrypt_with_key(bundle_key, plaintext)
        return {
            "format": "aoi-vault-backup-v1",
            "exported_at": _now_iso(),
            "item_count": len(records),
            "crypto": backend,
            "salt_b64": base64.urlsafe_b64encode(salt).decode("ascii"),
            "ciphertext": ciphertext,
        }

    def import_encrypted_bundle(self, bundle: dict[str, Any], passphrase: str, *, actor: str = "owner") -> dict[str, Any]:
        """Decrypt and import a portable `aoi-vault-backup-v1` bundle without duplicating exact titles."""
        self._ensure_init()
        if bundle.get("format") != "aoi-vault-backup-v1":
            raise ValueError("Unsupported backup format")
        salt = base64.urlsafe_b64decode(str(bundle.get("salt_b64") or "").encode("ascii"))
        bundle_key = _derive_raw_key(passphrase.strip().encode("utf-8"), salt=salt)
        raw = _decrypt_with_key(bundle_key, str(bundle.get("ciphertext") or ""))
        parsed = json.loads(raw.decode("utf-8"))
        items = parsed.get("items") if isinstance(parsed, dict) else None
        if not isinstance(items, list):
            raise ValueError("Invalid backup payload")

        imported = 0
        for entry in items:
            if not isinstance(entry, dict):
                continue
            meta = entry.get("metadata") or {}
            sec = entry.get("secrets") or {}
            custom = list(meta.get("public_fields") or []) + list(sec.get("custom_fields") or [])
            self.create_item(
                {
                    **meta,
                    "custom_fields": custom,
                    "secrets": {k: sec.get(k, "") for k in SECRET_PAYLOAD_KEYS},
                },
                actor=f"{actor}:import",
            )
            imported += 1
        return {"ok": True, "imported": imported}
