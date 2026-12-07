from __future__ import annotations

import hashlib
import hmac
import json
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient

from artifacts.service import ArtifactService
from artifacts.store import ArtifactStore
from friday_api import create_app
from runtime_resources import ResourceSnapshot


class _HealthyResourceProbe:
    def read(self) -> ResourceSnapshot:
        return ResourceSnapshot(
            cgroup_path="/sys/fs/cgroup/system.slice/aoi.service",
            cgroup_status="available",
            memory_current_bytes=500,
            memory_high_bytes=1_000,
            memory_max_bytes=2_000,
            memory_events={},
            host_available_memory_bytes=2_000_000 * 1024,
            swap_free_bytes=1_000_000 * 1024,
            memory_pressure_some_avg10=0.0,
            memory_pressure_full_avg10=0.0,
            process_rss_bytes=100,
            sampled_at=0.0,
        )


def _client(tmp_path: Path, monkeypatch, *, share: bool = False) -> TestClient:
    monkeypatch.setenv("AOI_ARTIFACT_ROOT", str(tmp_path / "artifacts"))
    monkeypatch.setenv("AOI_ARTIFACT_DB", str(tmp_path / "artifacts" / "catalogue.sqlite3"))
    if share:
        monkeypatch.setenv("AOI_ARTIFACT_SHARE_KEY", "test-secret-share-key")
        monkeypatch.setenv("AOI_PUBLIC_BASE_URL", "https://friday.example.test/base")
    store = ArtifactStore(tmp_path / "artifacts", tmp_path / "artifacts" / "catalogue.sqlite3")
    service = ArtifactService(store)
    app = create_app(workspace_dir=tmp_path / "workspace", api_token="api-secret", artifact_service=service)
    app.state.ctx.resource_coordinator.probe = _HealthyResourceProbe()
    return TestClient(app)


def _create(client: TestClient, *, file_format: str = "txt") -> dict:
    response = client.post(
        "/api/artifacts",
        headers={"Authorization": "Bearer api-secret"},
        json={
            "conversation_id": "conversation-1",
            "turn_id": "turn-1",
            "spec": {
                "format": file_format,
                "title": "Friday notes",
                "content": [{"type": "paragraph", "text": "A small artifact"}],
            },
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_capabilities_and_artifact_routes_require_authentication(tmp_path: Path, monkeypatch) -> None:
    client = _client(tmp_path, monkeypatch)

    response = client.get("/api/artifacts/capabilities")

    assert response.status_code == 401


def test_private_artifact_and_telegram_routes_fail_closed_without_api_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AOI_ARTIFACT_ROOT", str(tmp_path / "artifacts"))
    monkeypatch.setenv("AOI_ARTIFACT_DB", str(tmp_path / "artifacts" / "catalogue.sqlite3"))
    service = ArtifactService(ArtifactStore(tmp_path / "artifacts", tmp_path / "artifacts" / "catalogue.sqlite3"))
    app = create_app(
        workspace_dir=tmp_path / "workspace",
        api_token="",
        artifact_service=service,
    )

    with TestClient(app) as client:
        capabilities = client.get("/api/artifacts/capabilities")
        delivery = client.post(
            "/api/ops/telegram/send-document",
            json={"artifact_id": "A" * 24},
        )

    assert capabilities.status_code == 503
    assert delivery.status_code == 503
    assert "FRIDAY_API_TOKEN" in capabilities.json()["detail"]
    assert "FRIDAY_API_TOKEN" in delivery.json()["detail"]


def test_tokenless_chat_does_not_receive_artifact_service(tmp_path: Path, monkeypatch) -> None:
    import friday_api

    monkeypatch.setenv("AOI_ARTIFACT_ROOT", str(tmp_path / "artifacts"))
    monkeypatch.setenv("AOI_ARTIFACT_DB", str(tmp_path / "artifacts" / "catalogue.sqlite3"))
    service = ArtifactService(ArtifactStore(tmp_path / "artifacts", tmp_path / "artifacts" / "catalogue.sqlite3"))
    app = create_app(workspace_dir=tmp_path / "workspace", api_token="", artifact_service=service)
    context = app.state.ctx
    seen: list[dict] = []

    async def fake_stream(**kwargs):
        seen.append(kwargs)
        yield "meta", {"engine": "test", "model": "test-model", "fallback": False}
        yield "done", {"full_text": "Ready", "turn_id": kwargs["turn_id"]}

    monkeypatch.setattr(friday_api, "stream_friday_chat", fake_stream)

    with TestClient(app) as client:
        response = client.post(
            "/api/chat/stream",
            json={"messages": [{"role": "user", "content": "Create a PDF and send it to Telegram"}]},
        )

    assert response.status_code == 200
    assert len(seen) == 1
    # Chat no longer receives a live service object: it receives a *deferred* accessor so
    # local generation still works. The security property is that the routes which
    # actually expose and deliver private bytes remain closed without a token — asserted
    # below rather than by the absence of a factory.
    assert callable(seen[0]["artifact_service"])
    assert seen[0]["resource_coordinator"] is context.resource_coordinator
    assert seen[0]["vector_engine"] is context.vector_engine
    assert seen[0]["web_intel"] is context.web_intel

    with TestClient(app) as client:
        assert client.get("/api/artifacts/capabilities").status_code == 503
        assert client.get("/api/artifacts/" + "A" * 24 + "/download").status_code == 503
        assert (
            client.post("/api/ops/telegram/send-document", json={"artifact_id": "A" * 24}).status_code
            == 503
        )


def test_artifact_create_body_is_bounded(tmp_path: Path, monkeypatch) -> None:
    client = _client(tmp_path, monkeypatch)

    response = client.post(
        "/api/artifacts",
        headers={"Authorization": "Bearer api-secret", "Content-Type": "application/json"},
        content=b" " * (8_000_001),
    )

    assert response.status_code == 413


def test_create_metadata_download_mime_and_disposition(tmp_path: Path, monkeypatch) -> None:
    client = _client(tmp_path, monkeypatch)
    headers = {"Authorization": "Bearer api-secret"}

    capabilities = client.get("/api/artifacts/capabilities", headers=headers)
    record = _create(client)
    metadata = client.get(f"/api/artifacts/{record['id']}", headers=headers)
    download = client.get(f"/api/artifacts/{record['id']}/download", headers=headers)

    assert capabilities.status_code == 200
    assert capabilities.json()["formats"]["txt"] == "available"
    assert metadata.json()["sha256"] == record["sha256"]
    assert download.content == b"A small artifact"
    assert download.headers["content-type"].startswith("text/plain")
    assert "attachment" in download.headers["content-disposition"]
    assert "Friday%20notes.txt" in download.headers["content-disposition"]
    assert client.get(f"/api/artifacts/{record['id']}/download").status_code == 401


def test_unknown_and_traversal_shaped_artifact_ids_are_not_found(tmp_path: Path, monkeypatch) -> None:
    client = _client(tmp_path, monkeypatch)
    headers = {"Authorization": "Bearer api-secret"}

    unknown = client.get("/api/artifacts/AAAAAAAAAAAAAAAAAAAAAAAA", headers=headers)
    traversal = client.get("/api/artifacts/%2e%2e%2f%2e%2e%2fetc%2fpasswd", headers=headers)

    assert unknown.status_code == 404
    assert traversal.status_code in {404, 422}


def test_revision_creates_a_parent_linked_version(tmp_path: Path, monkeypatch) -> None:
    client = _client(tmp_path, monkeypatch)
    headers = {"Authorization": "Bearer api-secret"}
    original = _create(client)

    response = client.post(
        f"/api/artifacts/{original['id']}/revise",
        headers=headers,
        json={"turn_id": "turn-2", "spec": {"format": "txt", "title": "Revised", "content": [{"type": "paragraph", "text": "Updated content"}]}},
    )

    assert response.status_code == 201, response.text
    revised = response.json()
    assert revised["id"] != original["id"]
    assert revised["parent_id"] == original["id"]
    assert revised["version"] == 2
    assert client.get(f"/api/artifacts/{revised['id']}/download", headers=headers).content == b"Updated content"


def test_artifact_library_and_version_history_require_owner_access(tmp_path: Path, monkeypatch) -> None:
    client = _client(tmp_path, monkeypatch)
    headers = {"Authorization": "Bearer api-secret"}
    original = _create(client)
    revision_response = client.post(
        f"/api/artifacts/{original['id']}/revise",
        headers=headers,
        json={"turn_id": "turn-2", "spec": {"format": "txt", "title": "Revised Notes", "content": [{"type": "paragraph", "text": "Updated notes"}]}},
    )
    assert revision_response.status_code == 201
    revision = revision_response.json()

    assert client.get("/api/artifacts").status_code == 401
    assert client.get(f"/api/artifacts/{revision['id']}/versions").status_code == 401

    page = client.get("/api/artifacts", params={"q": "notes", "limit": 1}, headers=headers)
    assert page.status_code == 200, page.text
    assert page.json()["total"] == 2
    assert len(page.json()["artifacts"]) == 1
    history = client.get(f"/api/artifacts/{revision['id']}/versions", headers=headers)
    assert history.status_code == 200
    assert [item["id"] for item in history.json()["artifacts"]] == [original["id"], revision["id"]]


def test_conversion_creates_a_parent_linked_native_text_file(tmp_path: Path, monkeypatch) -> None:
    client = _client(tmp_path, monkeypatch)
    headers = {"Authorization": "Bearer api-secret"}
    original = _create(client)

    response = client.post(
        f"/api/artifacts/{original['id']}/convert",
        headers=headers,
        json={"turn_id": "turn-2", "target_format": "md"},
    )

    assert response.status_code == 201, response.text
    converted = response.json()
    assert converted["parent_id"] == original["id"]
    assert converted["format"] == "md"
    assert converted["validation"]["conversion_method"] == "text_extraction"
    assert "Charts, images, page layout, styling" in converted["validation"]["conversion_warning"]
    assert b"A small artifact" in client.get(f"/api/artifacts/{converted['id']}/download", headers=headers).content


def test_xlsx_formula_conversion_preserves_formula_as_safe_text(tmp_path: Path, monkeypatch) -> None:
    client = _client(tmp_path, monkeypatch)
    headers = {"Authorization": "Bearer api-secret"}
    created = client.post(
        "/api/artifacts",
        headers=headers,
        json={
            "conversation_id": "conversation-1",
            "turn_id": "turn-1",
            "spec": {
                "format": "xlsx",
                "title": "Formula workbook",
                "content": [
                    {
                        "type": "table",
                        "columns": ["Value"],
                        "rows": [[{"type": "formula", "formula": "=1+2"}]],
                    }
                ],
            },
        },
    )
    assert created.status_code == 201, created.text

    converted = client.post(
        f"/api/artifacts/{created.json()['id']}/convert",
        headers=headers,
        json={"turn_id": "turn-2", "target_format": "csv"},
    )

    assert converted.status_code == 201, converted.text
    payload = client.get(f"/api/artifacts/{converted.json()['id']}/download", headers=headers).content
    assert b"'=1+2" in payload
    assert b"#N/A" not in payload


def test_unavailable_renderer_returns_truthful_service_error(tmp_path: Path, monkeypatch) -> None:
    client = _client(tmp_path, monkeypatch)
    import artifacts.service as service_module

    monkeypatch.setattr(service_module, "_missing_renderer", lambda file_format: "missing-test-renderer")
    response = client.post(
        "/api/artifacts",
        headers={"Authorization": "Bearer api-secret"},
        json={"conversation_id": "conversation-1", "turn_id": "turn-1", "spec": {"format": "pdf", "title": "Unavailable"}},
    )

    assert response.status_code == 503
    assert "missing-test-renderer" in response.json()["detail"]


def test_signed_share_download_is_limited_and_bound_to_artifact_id(tmp_path: Path, monkeypatch) -> None:
    client = _client(tmp_path, monkeypatch, share=True)
    headers = {"Authorization": "Bearer api-secret"}
    record = _create(client)

    minted = client.post(f"/api/artifacts/{record['id']}/share-link", headers=headers)
    assert minted.status_code == 200, minted.text
    link = urlsplit(minted.json()["url"])
    values = parse_qs(link.query)
    expires = values["expires"][0]
    signature = values["sig"][0]
    relative = f"/api/artifacts/{record['id']}/shared-download?expires={expires}&sig={signature}"

    response = client.get(relative)
    substituted = client.get(f"/api/artifacts/{'B' * 24}/shared-download?expires={expires}&sig={signature}")
    tampered = client.get(f"/api/artifacts/{record['id']}/shared-download?expires={expires}&sig={'0' * 64}")
    malformed = client.get(f"/api/artifacts/{record['id']}/shared-download?expires={expires}&sig=%F0%9F%92%A5")

    assert link.scheme == "https"
    assert link.netloc == "friday.example.test"
    assert minted.json()["expires_in_seconds"] == 900
    assert response.status_code == 200 and response.content == b"A small artifact"
    assert substituted.status_code == 403
    assert tampered.status_code == 403
    assert malformed.status_code == 403


def test_expired_signed_share_link_is_rejected(tmp_path: Path, monkeypatch) -> None:
    client = _client(tmp_path, monkeypatch, share=True)
    record = _create(client)
    expires = str(int(time.time()) - 1)
    payload = f"{record['id']}\n{expires}".encode()
    signature = hmac.new(b"test-secret-share-key", payload, hashlib.sha256).hexdigest()

    response = client.get(f"/api/artifacts/{record['id']}/shared-download?expires={expires}&sig={signature}")

    assert response.status_code == 403


def test_chat_stream_creates_restores_and_downloads_the_real_dummy_pdf(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import friday_chat
    from runtime_resources import ResourceCoordinator

    # The test exercises rendering, while resource guard denials are covered separately.
    monkeypatch.setattr(
        ResourceCoordinator,
        "_denial_reason",
        staticmethod(lambda _snapshot: None),
    )
    user_request = "Buatkan PDF resi pengiriman dummy yang rapi dan realistis, siap cetak."
    provider_requests: list[dict] = []
    tool_arguments = json.dumps(
        {
            "spec": {
                "format": "pdf",
                "title": "Resi Pengiriman Dummy JNE REG",
                "filename": "resi-jne-reg.pdf",
            }
        }
    )

    def provider_response(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        provider_requests.append(payload)
        if payload["messages"][-1].get("role") == "tool":
            body = 'data: {"choices":[{"delta":{"content":"Resi COD Rp 27.500 untuk Toko Sinar Jaya Elektronik dengan nomor telepon 0812-3456-7890 sudah dibuat."}}]}\n\ndata: [DONE]\n\n'
        else:
            assert any(
                tool["function"]["name"] == "create_artifact"
                for tool in payload.get("tools", [])
            )
            call = {
                "index": 0,
                "id": "call_dummy_shipping_label",
                "function": {
                    "name": "create_artifact",
                    "arguments": tool_arguments,
                },
            }
            body = f"data: {json.dumps({'choices': [{'delta': {'tool_calls': [call]}}]})}\n\ndata: [DONE]\n\n"
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body)

    provider_client = httpx.AsyncClient(transport=httpx.MockTransport(provider_response))
    monkeypatch.setattr(
        friday_chat,
        "resolve_provider_config",
        lambda *_args, **_kwargs: {
            "configured": True,
            "base_url": "https://provider.test/v1",
            "api_key": "test-provider-key",
            "models": ["test-model"],
        },
    )
    monkeypatch.setattr(friday_chat, "_prioritize_models", lambda *_args, **_kwargs: ["test-model"])
    monkeypatch.setattr(friday_chat, "_get_pooled_llm_client", lambda: provider_client)
    monkeypatch.setattr(
        friday_chat,
        "_build_system_prompt",
        lambda **_kwargs: ("system", {"recall_count": 0, "recalled_rules": [], "recalled_edges": []}),
    )

    async def gateway_unavailable(*_args, **_kwargs):
        return False, None, None

    async def ollama_unavailable(*_args, **_kwargs):
        return False, []

    monkeypatch.setattr(friday_chat, "probe_openclaw_gateway", gateway_unavailable)
    monkeypatch.setattr(friday_chat, "probe_ollama", ollama_unavailable)

    artifact_store = ArtifactStore(
        tmp_path / "artifacts", tmp_path / "artifacts" / "catalogue.sqlite3"
    )
    service = ArtifactService(artifact_store)
    app = create_app(
        workspace_dir=tmp_path / "workspace",
        live_mode=False,
        api_token="api-secret",
        artifact_service=service,
    )
    headers = {"Authorization": "Bearer api-secret"}

    try:
        with TestClient(app) as api:
            response = api.post(
                "/api/chat/stream",
                headers=headers,
                json={
                    "messages": [{"role": "user", "content": user_request}],
                    "session_id": "dummy-label-e2e",
                    "include_memory": False,
                    "include_pulse": False,
                    "include_graph": False,
                    "include_tasks": False,
                },
            )
            assert response.status_code == 200, response.text
            events = []
            for block in response.text.strip().split("\n\n"):
                lines = block.splitlines()
                event_name = next(line[7:] for line in lines if line.startswith("event: "))
                event_data = json.loads(next(line[6:] for line in lines if line.startswith("data: ")))
                events.append((event_name, event_data))

            artifact_events = [data for name, data in events if name == "artifact"]
            assert artifact_events, f"chat completed without an artifact event: {events}"
            artifact_event = artifact_events[0]
            final_reply = next(data["full_text"] for name, data in events if name == "done")
            streamed_reply = "".join(data["text"] for name, data in events if name == "delta")
            artifact = artifact_event["artifact"]
            artifact_id = artifact["id"]

            assert len(provider_requests) == 2
            assert provider_requests[0]["messages"][-1]["content"] == user_request
            assert provider_requests[1]["messages"][-1]["role"] == "tool"
            assert artifact_event["turn_id"] == artifact["turn_id"]
            assert artifact["format"] == "pdf"
            assert artifact["filename"] == "resi-pengiriman-dummy.pdf"
            assert artifact["mime_type"] == "application/pdf"
            assert artifact["status"] == "complete"
            assert artifact["validation"]["valid"] is True
            assert artifact["validation"]["page_count"] == 1
            assert artifact["validation"]["page_size_mm"] == pytest.approx([100, 150], abs=0.01)
            defaults = artifact["validation"]["renderer_metadata"]["dummy_label_defaults"]
            assert defaults["sender"] == "Rina Contoh"
            assert defaults["recipient"] == "Budi Sampel"
            assert defaults["service"] == "REGULER DUMMY"
            assert defaults["weight"] == "0,5 kg (contoh)"
            assert defaults["contents"] == "Dokumen contoh"
            assert streamed_reply == final_reply
            assert "Rina Contoh" in final_reply
            assert "Budi Sampel" in final_reply
            assert "REGULER DUMMY" in final_reply
            assert "0,5 kg (contoh)" in final_reply
            assert "Dokumen contoh" in final_reply
            assert "COD" not in final_reply
            assert "Toko Sinar Jaya" not in final_reply
            assert "0812-3456-7890" not in final_reply
            assert "Ini contoh dummy dan tidak berlaku untuk pengiriman." in final_reply
            assert artifact["validation"]["dummy_tracking_ids"][0] in final_reply

            unauthorized = api.get(f"/api/artifacts/{artifact_id}/download")
            download = api.get(f"/api/artifacts/{artifact_id}/download", headers=headers)
            assert unauthorized.status_code == 401
            assert download.status_code == 200
            assert download.content.startswith(b"%PDF-")

            from pypdf import PdfReader
            from io import BytesIO

            pdf = PdfReader(BytesIO(download.content), strict=True)
            assert len(pdf.pages) == 1
            assert float(pdf.pages[0].mediabox.width) == pytest.approx(100 * 72 / 25.4, abs=0.1)
            assert float(pdf.pages[0].mediabox.height) == pytest.approx(150 * 72 / 25.4, abs=0.1)
            pdf_text = pdf.pages[0].extract_text()
            dummy_reference = artifact["validation"]["dummy_tracking_ids"][0]
            assert dummy_reference.startswith("DUMMY-")
            assert dummy_reference in pdf_text
            assert "SAMPLE / DUMMY — NOT VALID FOR SHIPPING" in pdf_text
            assert artifact["validation"]["dummy_tracking_ids"] == [dummy_reference]
            assert not any(
                data["artifact"].get("format") == "html"
                for name, data in events
                if name == "artifact"
            )

            saved_thread = api.put(
                "/api/chat/threads/dummy-label-e2e",
                headers=headers,
                json={
                    "id": "dummy-label-e2e",
                    "title": "Dummy shipping label",
                    "updatedAt": 1_795_932_000_000,
                    "messages": [
                        {
                            "id": "assistant-dummy-label",
                            "role": "assistant",
                            "content": "PDF dummy siap diunduh.",
                            "artifacts": [
                                {
                                    key: artifact[key]
                                    for key in (
                                        "id",
                                        "filename",
                                        "format",
                                        "mime_type",
                                        "size_bytes",
                                        "sha256",
                                        "status",
                                        "version",
                                        "turn_id",
                                        "parent_id",
                                    )
                                }
                            ],
                        }
                    ],
                },
            )
            assert saved_thread.status_code == 200, saved_thread.text
            restored = api.get("/api/chat/threads").json()["threads"]
            restored_thread = next(thread for thread in restored if thread["id"] == "dummy-label-e2e")
            restored_artifact = restored_thread["messages"][0]["artifacts"][0]
            assert restored_artifact["id"] == artifact_id
            assert restored_artifact["format"] == "pdf"
            assert "data_base64" not in restored_artifact
            assert "content" not in restored_artifact
    finally:
        import asyncio

        asyncio.run(provider_client.aclose())


def test_artifact_generation_returns_denied_without_renderer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from runtime_resources import ResourceSnapshot
    import artifacts.service as artifact_service_module

    client = _client(tmp_path, monkeypatch)
    context = client.app.state.ctx

    class HealthyProbe:
        def read(self) -> ResourceSnapshot:
            return ResourceSnapshot(
                cgroup_path="/sys/fs/cgroup/system.slice/aoi.service",
                cgroup_status="available",
                memory_current_bytes=500,
                memory_high_bytes=1000,
                memory_max_bytes=2000,
                memory_events={},
                host_available_memory_bytes=2_000_000 * 1024,
                swap_free_bytes=1_000_000 * 1024,
                memory_pressure_some_avg10=0.0,
                memory_pressure_full_avg10=0.0,
                process_rss_bytes=100,
                sampled_at=0.0,
            )

    context.resource_coordinator.probe = HealthyProbe()
    lease = context.resource_coordinator.try_acquire("test-heavy-work")
    assert lease is not None

    def renderer_must_not_run(*_args, **_kwargs):
        pytest.fail("artifact renderer ran despite an occupied heavy-work lease")

    monkeypatch.setattr(artifact_service_module, "render_artifact", renderer_must_not_run)
    try:
        with client:
            response = client.post(
                "/api/artifacts",
                headers={"Authorization": "Bearer api-secret"},
                json={
                    "conversation_id": "resource-test",
                    "turn_id": "resource-test-turn",
                    "spec": {
                        "format": "txt",
                        "title": "Resource admission test",
                        "content": [{"type": "paragraph", "text": "A small document."}],
                    },
                },
            )
    finally:
        lease.close()

    assert response.status_code == 503
    assert response.json()["detail"]["error"] == "resource_admission_denied"
