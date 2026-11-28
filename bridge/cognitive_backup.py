"""Portable, encrypted cognitive backup & verified restore for AOI / Friday.

Captures consistent online SQLite snapshots (via sqlite3.Connection.backup),
identity/personality files, and versioned SHA-256 manifests into an
Encrypt-then-MAC (.aoibak) archive using PBKDF2-HMAC-SHA256 (200k rounds).
Never includes .env, API keys, or plaintext credentials.
"""

from __future__ import annotations

import gzip
import hashlib
import hmac
import io
import json
import secrets
import shutil
import sqlite3
import tarfile
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

WIB = timezone(timedelta(hours=7))
MAGIC = b"AOIBAK1"
MANIFEST_VERSION = 1

PERSONA_FILES = ("IDENTITY.md", "SOUL.md", "USER.md", "mood.json")
COGNITIVE_DBS = (
    "aoi_learning.db",
    "ops_state.db",
    "second_brain.db",
    "intel_brain.db",
    "hermes_memory.db",
)


def _derive_keys(passphrase: str, salt: bytes) -> tuple[bytes, bytes]:
    if not passphrase or len(passphrase) < 8:
        raise ValueError("Passphrase must be at least 8 characters")
    dk = hashlib.pbkdf2_hmac("sha256", passphrase.encode("utf-8"), salt, 200_000, dklen=64)
    return dk[:32], dk[32:]


def _keystream_xor(enc_key: bytes, nonce: bytes, data: bytes) -> bytes:
    out = bytearray(len(data))
    counter = 0
    pos = 0
    mv = memoryview(data)
    while pos < len(data):
        block = hmac.new(enc_key, nonce + counter.to_bytes(8, "little"), hashlib.sha256).digest()
        chunk_len = min(32, len(data) - pos)
        for i in range(chunk_len):
            out[pos + i] = mv[pos + i] ^ block[i]
        pos += chunk_len
        counter += 1
    return bytes(out)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sqlite_snapshot_bytes(db_path: Path) -> bytes:
    with tempfile.TemporaryDirectory() as tmpdir:
        dest = Path(tmpdir) / db_path.name
        src_conn = sqlite3.connect(str(db_path), timeout=15.0)
        dst_conn = sqlite3.connect(str(dest))
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
            src_conn.close()
        return dest.read_bytes()


def create_cognitive_backup(
    workspace_dir: Path,
    passphrase: str,
    *,
    output_path: Path | None = None,
) -> dict[str, Any]:
    """Create an encrypted, integrity-verified cognitive backup bundle (.aoibak)."""
    ws = Path(workspace_dir)
    if not ws.is_dir():
        raise FileNotFoundError(f"Workspace directory not found: {ws}")

    entries: dict[str, bytes] = {}
    for rel in PERSONA_FILES:
        for candidate in (ws / rel, ws / "brain" / rel):
            if candidate.is_file():
                arc_name = f"persona/{rel}"
                if arc_name not in entries:
                    entries[arc_name] = candidate.read_bytes()

    for db_name in COGNITIVE_DBS:
        for candidate in (ws / db_name, ws / "memory" / db_name):
            if candidate.is_file():
                entries[f"db/{db_name}"] = _sqlite_snapshot_bytes(candidate)
                break

    manifest = {
        "manifest_version": MANIFEST_VERSION,
        "created_at": datetime.now(WIB).isoformat(timespec="seconds"),
        "files": {name: {"size": len(blob), "sha256": _sha256_bytes(blob)} for name, blob in entries.items()},
        "excludes": [".env", "credentials", "api_keys"],
    }
    manifest_bytes = json.dumps(manifest, indent=2, ensure_ascii=False).encode("utf-8")

    tar_buf = io.BytesIO()
    with tarfile.open(fileobj=tar_buf, mode="w") as tf:
        for name, blob in [("manifest.json", manifest_bytes), *entries.items()]:
            info = tarfile.TarInfo(name=name)
            info.size = len(blob)
            tf.addfile(info, io.BytesIO(blob))

    compressed = gzip.compress(tar_buf.getvalue(), compresslevel=6)
    salt = secrets.token_bytes(16)
    nonce = secrets.token_bytes(16)
    enc_key, mac_key = _derive_keys(passphrase, salt)
    ciphertext = _keystream_xor(enc_key, nonce, compressed)
    header_plus_ct = MAGIC + salt + nonce + ciphertext
    tag = hmac.new(mac_key, header_plus_ct, hashlib.sha256).digest()
    bundle = MAGIC + salt + nonce + tag + ciphertext

    if output_path is None:
        backup_dir = ws / "backups"
        backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(WIB).strftime("%Y%m%d_%H%M%S")
        output_path = backup_dir / f"friday_cognitive_{stamp}.aoibak"
    else:
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)

    output_path.write_bytes(bundle)
    return {
        "ok": True,
        "path": str(output_path),
        "size_bytes": len(bundle),
        "files_count": len(entries),
        "manifest": manifest,
    }


def _decrypt_and_verify(bundle_bytes: bytes, passphrase: str) -> tuple[dict[str, Any], dict[str, bytes]]:
    min_len = len(MAGIC) + 16 + 16 + 32
    if len(bundle_bytes) < min_len or not bundle_bytes.startswith(MAGIC):
        raise ValueError("Invalid cognitive backup header")
    off = len(MAGIC)
    salt = bundle_bytes[off : off + 16]
    nonce = bundle_bytes[off + 16 : off + 32]
    tag = bundle_bytes[off + 32 : off + 64]
    ciphertext = bundle_bytes[off + 64 :]

    enc_key, mac_key = _derive_keys(passphrase, salt)
    expected_tag = hmac.new(mac_key, MAGIC + salt + nonce + ciphertext, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expected_tag):
        raise ValueError("Backup authentication failed (wrong passphrase or tampered archive)")

    compressed = _keystream_xor(enc_key, nonce, ciphertext)
    tar_bytes = gzip.decompress(compressed)

    extracted: dict[str, bytes] = {}
    with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:") as tf:
        for member in tf.getmembers():
            if not member.isfile() or ".." in member.name or member.name.startswith("/"):
                continue
            f = tf.extractfile(member)
            if f is not None:
                extracted[member.name] = f.read()

    if "manifest.json" not in extracted:
        raise ValueError("Missing manifest.json in backup")
    manifest = json.loads(extracted["manifest.json"].decode("utf-8"))
    for name, meta in manifest.get("files", {}).items():
        if name not in extracted:
            raise ValueError(f"Missing file in backup: {name}")
        if _sha256_bytes(extracted[name]) != meta.get("sha256"):
            raise ValueError(f"SHA-256 checksum mismatch for {name}")
    return manifest, extracted


def verify_cognitive_backup(bundle_path: Path, passphrase: str) -> dict[str, Any]:
    bundle_bytes = Path(bundle_path).read_bytes()
    manifest, _ = _decrypt_and_verify(bundle_bytes, passphrase)
    return {"ok": True, "verified": True, "manifest": manifest}


def restore_cognitive_backup(
    bundle_path: Path,
    passphrase: str,
    target_workspace: Path,
    *,
    dry_run: bool = False,
) -> dict[str, Any]:
    bundle_bytes = Path(bundle_path).read_bytes()
    manifest, extracted = _decrypt_and_verify(bundle_bytes, passphrase)
    target = Path(target_workspace)
    restored: list[str] = []

    if not dry_run:
        target.mkdir(parents=True, exist_ok=True)
        for name, blob in extracted.items():
            if name == "manifest.json":
                continue
            if name.startswith("persona/"):
                rel = name.split("/", 1)[1]
                dest = target / rel
                dest.write_bytes(blob)
                restored.append(str(dest))
            elif name.startswith("db/"):
                rel = name.split("/", 1)[1]
                dest = target / rel
                tmp_dest = target / f".{rel}.restore.tmp"
                tmp_dest.write_bytes(blob)
                shutil.move(str(tmp_dest), str(dest))
                restored.append(str(dest))

    return {
        "ok": True,
        "dry_run": dry_run,
        "restored_count": len(manifest.get("files", {})) if dry_run else len(restored),
        "restored_files": restored,
        "manifest": manifest,
    }
