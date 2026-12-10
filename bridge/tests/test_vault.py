"""Tests for the AOI Encrypted Credentials Vault (engine + FastAPI routes)."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from friday_api import create_app
from vault_engine import CredentialsVaultEngine, generate_secure_secret


def test_vault_encryption_at_rest_and_zero_leak_list(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AOI_VAULT_MASTER_KEY", "test-master-vault-key-super-secret")
    engine = CredentialsVaultEngine(tmp_path / "ws", auto_init=True)

    created = engine.create_item(
        {
            "title": "Oracle Batam 12GB",
            "category": "vps_server",
            "provider": "Oracle Cloud",
            "environment": "prod",
            "username": "ubuntu",
            "host": "168.110.201.48",
            "private_ip": "10.0.0.224",
            "tailscale_ip": "100.103.133.90",
            "port": "22",
            "tags": ["oracle", "batam", "arm64"],
            "custom_fields": [
                {"label": "OCID", "value": "ocid1.instance.test", "is_secret": False},
                {"label": "Recovery PIN", "value": "SUPER-SECRET-PIN-9911", "is_secret": True},
            ],
            "secrets": {
                "password": "MyUltraSecretPassword!42",
                "private_key": "-----BEGIN OPENSSH PRIVATE KEY-----\nSECRETKEYBODY\n-----END OPENSSH PRIVATE KEY-----",
            },
        }
    )

    assert created["has_secret"] is True
    assert "password" in created["secret_keys"]
    assert "private_key" in created["secret_keys"]
    assert "custom:Recovery PIN" in created["secret_keys"]
    assert "secrets" not in created
    assert "MyUltraSecretPassword!42" not in str(created)

    # Raw SQLite file must NEVER contain plaintext secrets
    raw_bytes = engine.db_path.read_bytes()
    assert b"MyUltraSecretPassword!42" not in raw_bytes
    assert b"SECRETKEYBODY" not in raw_bytes
    assert b"SUPER-SECRET-PIN-9911" not in raw_bytes

    # Explicit reveal decrypts everything and logs an audit event
    revealed = engine.reveal_item(created["id"])
    assert revealed["secrets"]["password"] == "MyUltraSecretPassword!42"
    assert "SECRETKEYBODY" in revealed["secrets"]["private_key"]
    assert revealed["secrets"]["custom_fields"][0]["value"] == "SUPER-SECRET-PIN-9911"

    audit = engine.get_audit_log()
    actions = [e["action"] for e in audit["events"]]
    assert "reveal" in actions
    assert "create" in actions


def test_vault_version_history_trash_and_health(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AOI_VAULT_MASTER_KEY", "test-master-vault-key-2")
    engine = CredentialsVaultEngine(tmp_path / "ws", auto_init=True)

    soon = (datetime.now(timezone.utc) + timedelta(days=5)).isoformat()
    item1 = engine.create_item(
        {
            "title": "Email 1",
            "category": "email",
            "email": "a@example.com",
            "expires_at": soon,
            "secrets": {"password": "weak"},
        }
    )
    item2 = engine.create_item(
        {
            "title": "Email 2",
            "category": "email",
            "email": "b@example.com",
            "secrets": {"password": "weak"},
        }
    )

    status = engine.get_status()
    assert status["health"]["weak_passwords"] == 2
    assert status["health"]["reused_passwords"] == 2
    assert status["health"]["expiring_soon"] == 1

    # Rotate password on item1 -> previous version archived
    updated = engine.update_item(item1["id"], {"secrets": {"password": "Strong!NewPassword99#"}})
    assert updated["history_count"] == 1
    assert updated["password_strength"] == "strong"

    revealed = engine.reveal_item(item1["id"])
    assert revealed["secrets"]["password"] == "Strong!NewPassword99#"
    assert len(revealed["history"]) == 1

    old_ver = engine.reveal_history_version(item1["id"], revealed["history"][0]["version_id"])
    assert old_ver["secrets"]["password"] == "weak"

    # Soft delete -> trash -> restore -> permanent purge
    del_res = engine.delete_item(item2["id"], permanent=False)
    assert del_res["purged"] is False
    assert engine.list_items()["total"] == 1
    assert engine.list_items(include_trash=True)["total"] == 1

    engine.restore_item(item2["id"])
    assert engine.list_items()["total"] == 2

    purge_res = engine.delete_item(item2["id"], permanent=True)
    assert purge_res["purged"] is True
    assert engine.list_items()["total"] == 1


def test_vault_encrypted_export_import_roundtrip(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AOI_VAULT_MASTER_KEY", "vault-key-src")
    src = CredentialsVaultEngine(tmp_path / "src", auto_init=True)
    src.create_item(
        {
            "title": "OpenAI API",
            "category": "api_key",
            "provider": "OpenAI",
            "secrets": {"api_key": "sk-test-1234567890abcdef"},
        }
    )
    bundle = src.export_encrypted_bundle("my-strong-backup-passphrase")
    assert bundle["format"] == "aoi-vault-backup-v1"
    assert "sk-test-1234567890abcdef" not in str(bundle)

    # Import into a brand new vault with a different master key
    monkeypatch.setenv("AOI_VAULT_MASTER_KEY", "vault-key-dst")
    dst = CredentialsVaultEngine(tmp_path / "dst", auto_init=True)
    res = dst.import_encrypted_bundle(bundle, "my-strong-backup-passphrase")
    assert res["imported"] == 1
    items = dst.list_items()["items"]
    assert len(items) == 1
    assert dst.reveal_item(items[0]["id"])["secrets"]["api_key"] == "sk-test-1234567890abcdef"


def test_vault_api_routes_auth_and_no_store_headers(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AOI_VAULT_MASTER_KEY", "route-test-key")
    app = create_app(workspace_dir=tmp_path / "ws", live_mode=False, api_token="secret-op-token")
    client = TestClient(app)

    # Unauthenticated request rejected
    unauth = client.get("/api/vault/items")
    assert unauth.status_code == 401

    headers = {"Authorization": "Bearer secret-op-token"}
    st = client.get("/api/vault/status", headers=headers)
    assert st.status_code == 200
    assert "no-store" in st.headers.get("cache-control", "")

    gen = client.post("/api/vault/generate", json={"length": 24, "mode": "password"}, headers=headers)
    assert gen.status_code == 200
    assert len(gen.json()["value"]) == 24

    created = client.post(
        "/api/vault/items",
        json={
            "title": "GitHub Deploy Token",
            "category": "api_key",
            "provider": "GitHub",
            "environment": "prod",
            "secrets": {"token": "ghp_super_secret_token_value"},
        },
        headers=headers,
    )
    assert created.status_code == 200
    item_id = created.json()["item"]["id"]

    listed = client.get("/api/vault/items?q=GitHub", headers=headers)
    assert listed.status_code == 200
    assert listed.json()["total"] == 1
    assert "ghp_super_secret_token_value" not in listed.text

    revealed = client.post(f"/api/vault/items/{item_id}/reveal", headers=headers)
    assert revealed.status_code == 200
    assert "no-store" in revealed.headers.get("cache-control", "")
    assert revealed.json()["secrets"]["token"] == "ghp_super_secret_token_value"

    # Generator unit sanity
    g_hex = generate_secure_secret(length=32, mode="hex")
    assert len(g_hex["value"]) == 32
