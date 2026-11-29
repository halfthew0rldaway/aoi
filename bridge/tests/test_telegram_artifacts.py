from __future__ import annotations

import asyncio
import json
import re
import sqlite3
import time
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from artifacts.service import ArtifactService
from artifacts.store import ArtifactStore
from friday_api import create_app
from friday_tools import execute_friday_tool
from ops_engine import OpsEngine
from snapshot_store import SnapshotStore


TELEGRAM_FILE_LIMIT = 50 * 1024 * 1024


class FakeTelegramResponse:
    def __init__(self, status_code: int, payload: dict[str, Any]) -> None:
        self.status_code = status_code
        self._payload = payload
        self.text = json.dumps(payload)

    def json(self) -> dict[str, Any]:
        return self._payload


class FakeTelegramClient:
    def __init__(self, response: FakeTelegramResponse) -> None:
        self.response = response
        self.calls: list[dict[str, Any]] = []

    async def __aenter__(self) -> "FakeTelegramClient":
        return self

    async def __aexit__(self, *_args: object) -> None:
        return None

    async def post(self, url: str, **kwargs: Any) -> FakeTelegramResponse:
        captured = {"url": url, **kwargs}
        files = kwargs.get("files") or {}
        if "document" in files:
            field = files["document"]
            file_obj = field[1] if isinstance(field, tuple) else field
            captured["document_bytes"] = file_obj.read()
        self.calls.append(captured)
        return self.response


def _set_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123456:test-bot-token")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "-100123456")
    monkeypatch.delenv("AOI_TELEGRAM_INBOUND_TOKEN", raising=False)


def _artifact_service(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ArtifactService:
    root = tmp_path / "artifacts"
    monkeypatch.setenv("AOI_ARTIFACT_ROOT", str(root))
    monkeypatch.setenv("AOI_ARTIFACT_DB", str(root / "catalogue.sqlite3"))
    return ArtifactService(ArtifactStore(root, root / "catalogue.sqlite3"))


def _create_artifact(service: ArtifactService, *, filename: str = "brief.txt"):
    from artifacts.models import ArtifactSpec

    return service.create(
        ArtifactSpec.model_validate(
            {"format": "txt", "filename": filename, "content": [{"type": "paragraph", "text": "Telegram artifact body"}]}
        ),
        conversation_id="conversation-1",
        turn_id="turn-1",
    )


def test_send_document_uploads_telegram_document_field_with_caption(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _set_credentials(monkeypatch)
    engine = OpsEngine(tmp_path / "workspace")
    artifact_path = tmp_path / "weekly brief.txt"
    artifact_path.write_bytes(b"hello telegram")
    fake = FakeTelegramClient(
        FakeTelegramResponse(
            200,
            {"ok": True, "result": {"message_id": 81, "document": {"file_id": "file-123", "file_unique_id": "unique-123"}}},
        )
    )
    monkeypatch.setattr("ops_engine.httpx.AsyncClient", lambda **_kwargs: fake)

    result = asyncio.run(
        engine.send_telegram_document(
            artifact_path,
            filename="weekly brief.txt",
            artifact_id="A" * 24,
            caption="The requested brief",
        )
    )

    assert result["ok"] is True
    assert result["delivered"] is True
    assert result["delivery_method"] == "telegram_document"
    assert result["message_id"] == 81
    assert result["document_received"] is True
    assert result["document_file_unique_id"] == "unique-123"
    assert fake.calls[0]["url"] == "https://api.telegram.org/bot123456:test-bot-token/sendDocument"
    assert fake.calls[0]["data"] == {"chat_id": "-100123456", "caption": "The requested brief"}
    assert fake.calls[0]["files"]["document"][0] == "weekly brief.txt"
    assert fake.calls[0]["document_bytes"] == b"hello telegram"


def test_document_upload_limit_and_signed_link_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _set_credentials(monkeypatch)
    monkeypatch.setenv("AOI_ARTIFACT_SHARE_KEY", "sufficiently-long-test-share-secret")
    monkeypatch.setenv("AOI_PUBLIC_BASE_URL", "https://friday.example.test/base")
    engine = OpsEngine(tmp_path / "workspace")
    oversized = tmp_path / "large.pdf"
    with oversized.open("wb") as output:
        output.truncate(TELEGRAM_FILE_LIMIT + 1)
    sent_messages: list[str] = []

    async def fake_send_message(
        text: str,
        *,
        kind: str = "custom",
        intel_engine: Any | None = None,
        delivery_method: str | None = None,
        artifact_id: str | None = None,
    ) -> dict[str, Any]:
        sent_messages.append(text)
        return {"ok": True, "delivered": True, "message_id": 82}

    monkeypatch.setattr(engine, "send_telegram_message", fake_send_message)

    result = asyncio.run(
        engine.send_telegram_document(oversized, filename="large.pdf", artifact_id="B" * 24, caption="Large report")
    )

    assert result["ok"] is True
    assert result["delivered"] is True
    assert result["delivery_method"] == "temporary_link"
    assert result["message_id"] == 82
    assert len(sent_messages) == 1
    parts = sent_messages[0].split()
    assert "Large report" in sent_messages[0]
    shared_url = next(part for part in parts if "/shared-download?" in part).replace("&amp;", "&")
    parsed = urlsplit(shared_url)
    assert parsed.scheme == "https"
    assert parsed.path == f"/base/api/artifacts/{'B' * 24}/shared-download"
    query = parse_qs(parsed.query)
    assert 0 < int(query["expires"][0]) - int(time.time()) <= 900
    assert re.fullmatch(r"[a-f0-9]{64}", query["sig"][0])


def test_oversized_document_without_share_config_fails_without_delivery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _set_credentials(monkeypatch)
    monkeypatch.delenv("AOI_ARTIFACT_SHARE_KEY", raising=False)
    monkeypatch.delenv("AOI_PUBLIC_BASE_URL", raising=False)
    engine = OpsEngine(tmp_path / "workspace")
    oversized = tmp_path / "large.pdf"
    with oversized.open("wb") as output:
        output.truncate(TELEGRAM_FILE_LIMIT + 1)
    monkeypatch.setattr(engine, "send_telegram_message", lambda *_args, **_kwargs: pytest.fail("must not send an unconfigured link"))

    result = asyncio.run(engine.send_telegram_document(oversized, filename="large.pdf", artifact_id="C" * 24))

    assert result["ok"] is False
    assert result["delivered"] is False
    assert result["delivery_method"] == "unavailable"
    assert "50 MB" in result["detail"]


@pytest.mark.parametrize(
    ("status_code", "payload"),
    [
        (503, {"ok": False, "description": "Telegram unavailable"}),
        (200, {"ok": False, "description": "Bot rejected document"}),
        (200, {"ok": True, "result": {"message_id": 83}}),
    ],
)
def test_document_failure_requires_success_and_document_receipt(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    status_code: int,
    payload: dict[str, Any],
) -> None:
    _set_credentials(monkeypatch)
    engine = OpsEngine(tmp_path / "workspace")
    artifact_path = tmp_path / "brief.txt"
    artifact_path.write_text("body", encoding="utf-8")
    fake = FakeTelegramClient(FakeTelegramResponse(status_code, payload))
    monkeypatch.setattr("ops_engine.httpx.AsyncClient", lambda **_kwargs: fake)

    result = asyncio.run(engine.send_telegram_document(artifact_path, filename="brief.txt", artifact_id="D" * 24))

    assert result["ok"] is False
    assert result["delivered"] is False
    events = engine.get_telegram_status()["events"]
    assert events[0]["ok"] is False


def test_document_send_reports_missing_credentials_without_upload(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    engine = OpsEngine(tmp_path / "workspace")
    artifact_path = tmp_path / "brief.txt"
    artifact_path.write_text("body", encoding="utf-8")

    result = asyncio.run(engine.send_telegram_document(artifact_path, filename="brief.txt", artifact_id="E" * 24))

    assert result["ok"] is False
    assert result["delivered"] is False
    assert result["delivery_method"] == "unavailable"
    assert result["error"] == "missing_credentials"
    assert engine.get_telegram_status()["events"][0]["ok"] is False


def test_telegram_event_schema_migrates_existing_database(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    db_path = workspace / "memory" / "aoi_ops.db"
    db_path.parent.mkdir(parents=True)
    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """CREATE TABLE telegram_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                direction TEXT NOT NULL,
                kind TEXT NOT NULL,
                summary TEXT NOT NULL,
                ok INTEGER NOT NULL DEFAULT 1,
                error TEXT,
                created_at TEXT NOT NULL
            )"""
        )
        connection.execute(
            "INSERT INTO telegram_events (direction, kind, summary, ok, created_at) VALUES (?, ?, ?, ?, ?)",
            ("outbound", "custom", "Existing event", 1, "2026-11-29 00:00:00 WIB"),
        )

    engine = OpsEngine(workspace, auto_init=False)
    event = engine.get_telegram_status()["events"][0]

    assert event["summary"] == "Existing event"
    assert event["delivery_method"] is None


def test_authenticated_artifact_endpoint_resolves_catalogue_path_and_never_accepts_a_path(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _set_credentials(monkeypatch)
    service = _artifact_service(tmp_path, monkeypatch)
    artifact = _create_artifact(service)
    app = create_app(workspace_dir=tmp_path / "workspace", api_token="api-secret", artifact_service=service)
    client = TestClient(app)
    calls: list[tuple[Path, dict[str, Any]]] = []

    async def fake_send(_engine: OpsEngine, artifact_path: Path, **kwargs: Any) -> dict[str, Any]:
        calls.append((artifact_path, kwargs))
        return {"ok": True, "delivered": True, "delivery_method": "telegram_document", "message_id": 84}

    monkeypatch.setattr(OpsEngine, "send_telegram_document", fake_send)
    url = "/api/ops/telegram/send-document"

    assert client.post(url, json={"artifact_id": artifact.id}).status_code == 401
    response = client.post(
        url,
        headers={"Authorization": "Bearer api-secret"},
        json={"artifact_id": artifact.id, "caption": "Send my brief"},
    )
    invalid = client.post(
        url,
        headers={"Authorization": "Bearer api-secret"},
        json={"artifact_id": artifact.id, "path": "/etc/passwd"},
    )

    assert response.status_code == 200, response.text
    assert response.json()["delivery_method"] == "telegram_document"
    assert calls[0][0] == service.store.resolve_path(artifact.id)
    assert calls[0][1]["artifact_id"] == artifact.id
    assert calls[0][1]["filename"] == artifact.filename
    assert calls[0][1]["caption"] == "Send my brief"
    assert invalid.status_code == 422


def test_failed_delivery_does_not_change_artifact_catalogue_status(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = _artifact_service(tmp_path, monkeypatch)
    artifact = _create_artifact(service)
    app = create_app(workspace_dir=tmp_path / "workspace", api_token="api-secret", artifact_service=service)
    client = TestClient(app)

    async def fail_send(_engine: OpsEngine, _artifact_path: Path, **_kwargs: Any) -> dict[str, Any]:
        return {"ok": False, "delivered": False, "delivery_method": "telegram_document", "error": "telegram_send_failed"}

    monkeypatch.setattr(OpsEngine, "send_telegram_document", fail_send)
    response = client.post(
        "/api/ops/telegram/send-document",
        headers={"Authorization": "Bearer api-secret"},
        json={"artifact_id": artifact.id},
    )

    assert response.status_code == 200
    assert response.json()["delivered"] is False
    assert service.get(artifact.id).status.value == "complete"
    assert "delivered" not in service.get(artifact.id).model_dump(mode="json")


def test_deliver_artifact_tool_sends_only_catalogued_artifacts(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    service = _artifact_service(tmp_path, monkeypatch)
    artifact = _create_artifact(service)
    calls: list[tuple[Path, dict[str, Any]]] = []

    async def fake_send(self: OpsEngine, artifact_path: Path, **kwargs: Any) -> dict[str, Any]:
        calls.append((artifact_path, kwargs))
        return {"ok": True, "delivered": True, "delivery_method": "telegram_document", "message_id": 85}

    monkeypatch.setattr(OpsEngine, "send_telegram_document", fake_send)
    store = SnapshotStore(workspace_dir=tmp_path / "workspace", live_mode=False)

    result = json.loads(
        asyncio.run(
            execute_friday_tool(
                "deliver_artifact",
                {"artifact_id": artifact.id, "caption": "Please send this"},
                store,
                artifact_service=service,
            )
        )
    )

    assert result["ok"] is True
    assert result["delivered"] is True
    assert result["delivery_method"] == "telegram_document"
    assert calls[0][0] == service.store.resolve_path(artifact.id)
    assert calls[0][1]["caption"] == "Please send this"
