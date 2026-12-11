"""Tests for AOI Beam (resumable chunked transfer, share links, Telegram sync) & Automation Hub."""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from automation_hub import AutomationHubEngine
from beam_engine import BeamTransferEngine
from friday_api import create_app


def test_beam_resumable_chunked_upload_and_signed_share_burn_after_read(tmp_path: Path) -> None:
    engine = BeamTransferEngine(tmp_path / "ws", auto_init=True)
    payload = b"AOI-BEAM-TEST-DATA-" * 20_000  # ~380 KB
    expected_sha = hashlib.sha256(payload).hexdigest()

    init = engine.init_chunked_upload(
        filename="../evil/report final.pdf",
        total_size=len(payload),
        mime_type="application/pdf",
        caption="Semester report",
        ttl_preset="7d",
        send_to_telegram=False,
        chunk_size=256 * 1024,
    )
    assert init["filename"] == "report final.pdf"
    assert init["total_chunks"] == 2

    # Upload chunks out of order to verify resumability
    c0 = payload[: 256 * 1024]
    c1 = payload[256 * 1024 :]
    engine.save_upload_chunk(init["upload_id"], 1, c1)
    engine.save_upload_chunk(init["upload_id"], 0, c0)

    item, should_tg = engine.complete_chunked_upload(init["upload_id"])
    assert should_tg is False
    assert item["sha256"] == expected_sha
    assert item["size_bytes"] == len(payload)

    # Signed share link with max_downloads=1 (burn after 1 download)
    share = engine.create_share_link(item["id"], hours=24, max_downloads=1)
    fpath, fname, mime = engine.resolve_shared_download(share["token"])
    assert fpath.read_bytes() == payload
    assert fname == "report final.pdf"
    assert mime == "application/pdf"

    # Second download must be rejected
    try:
        engine.resolve_shared_download(share["token"])
        assert False, "Expected PermissionError after max_downloads reached"
    except PermissionError:
        pass


def test_beam_openclaw_inbound_media_ingestion(tmp_path: Path) -> None:
    ws = tmp_path / "openclaw" / "workspace"
    inbound = tmp_path / "openclaw" / "media" / "inbound"
    inbound.mkdir(parents=True)
    (inbound / "kuliah-slide.pdf").write_bytes(b"%PDF-1.4 sample")

    engine = BeamTransferEngine(ws, auto_init=True)
    res1 = engine.sync_openclaw_inbound_media()
    assert res1["ingested"] == 1
    # Idempotent second run
    res2 = engine.sync_openclaw_inbound_media()
    assert res2["ingested"] == 0

    listed = engine.list_items(direction="telegram_to_aoi")
    assert listed["total"] == 1
    assert listed["items"][0]["filename"] == "kuliah-slide.pdf"


def test_beam_and_hub_api_routes(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("AOI_VAULT_MASTER_KEY", "hub-test-key")
    app = create_app(workspace_dir=tmp_path / "ws", live_mode=False, api_token="op-tok")
    client = TestClient(app)
    headers = {"Authorization": "Bearer op-tok"}

    # Create a vault item expiring in 3 days to verify Renewal Radar
    soon = (datetime.now(timezone.utc) + timedelta(days=3)).isoformat()
    v_res = client.post(
        "/api/vault/items",
        json={"title": "Tencent VPS 4GB", "category": "vps_server", "expires_at": soon},
        headers=headers,
    )
    assert v_res.status_code == 200

    # Create a Beam snippet
    sn = client.post(
        "/api/beam/snippet",
        json={"title": "Deploy cmd", "text": "ssh ubuntu@100.103.133.90", "send_to_telegram": False},
        headers=headers,
    )
    assert sn.status_code == 200
    assert sn.json()["item"]["kind"] == "snippet"

    # Check Hub overview (Fleet + Kulon + Watchers + Renewals)
    ov = client.get("/api/hub/overview", headers=headers)
    assert ov.status_code == 200
    body = ov.json()
    assert body["renewals"]["urgent_count"] == 1
    assert body["kulon"]["region"] == "ap-batam-1"

    # Add a web watcher (blocks private/loopback URLs via SSRF guard!)
    bad_w = client.post(
        "/api/hub/watchers",
        json={"label": "SSRF Test", "url": "http://127.0.0.1:8080/secret"},
        headers=headers,
    )
    assert bad_w.status_code == 400

    # Smart capture classification
    hub = AutomationHubEngine(tmp_path / "ws", auto_init=True)
    assert hub.classify_capture("pantau harga https://example.com/gpu")["route"] == "web_watcher"
    assert hub.classify_capture("ingat perpanjang VPS tanggal 20")["route"] == "vault_or_renewal"


def test_beam_universal_snippet_auto_detection_and_html_sanitization(tmp_path: Path) -> None:
    engine = BeamTransferEngine(tmp_path / "ws", auto_init=True)

    # 1. Python code auto-detect
    py = engine.create_snippet(
        title="deploy helper",
        text="from pathlib import Path\ndef hello(name: str) -> str:\n    return f'hi {name}'",
        direction="local_drop",
    )
    assert py["content_format"] == "code"
    assert py["language"] == "python"
    assert py["filename"].endswith(".py")

    # 2. JSON auto-detect
    js = engine.create_snippet(title="config", text='{"ok": true, "port": 18895}', direction="local_drop")
    assert js["content_format"] == "json"
    assert js["filename"].endswith(".json")

    # 3. HTML auto-detect + XSS sanitization
    html_item = engine.create_snippet(
        title="landing",
        text='<div onclick="alert(1)"><p>Hello</p><script>evil()</script><a href="javascript:alert(2)">x</a></div>',
        rich_html='<div onclick="alert(1)"><p>Hello</p><script>evil()</script><a href="javascript:alert(2)">x</a></div>',
        direction="local_drop",
    )
    assert html_item["content_format"] == "html"
    assert "<script>" not in html_item["rich_html"]
    assert "onclick=" not in html_item["rich_html"]
    assert "javascript:" not in html_item["rich_html"]

    # 4. AI Prompt auto-detect
    pr = engine.create_snippet(
        title="system prompt",
        text="You are a senior systems engineer. Think beyond my request and always validate edge cases before returning code.",
        direction="local_drop",
    )
    assert pr["content_format"] == "prompt"
    assert pr["est_tokens"] > 0
