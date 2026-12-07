from __future__ import annotations

import asyncio
import json
from contextlib import closing

import httpx
from fastapi.testclient import TestClient

import friday_api
from chat_references import collect_references
from google_monitor import poll_workspace, workspace_updates
from google_workspace import SCOPE_DRIVE_READONLY, SCOPE_GMAIL_READONLY, GoogleWorkspaceEngine


def connect(engine: GoogleWorkspaceEngine, account: str, scopes: list[str], *, monitor: bool = False) -> None:
    engine.ensure_schema()
    with closing(engine._connect()) as conn, conn:
        conn.execute(
            """UPDATE google_accounts SET status='connected',google_sub=?,email=?,scopes_json=?,
               tokens_json=?,auto_sync_enabled=? WHERE account_key=?""",
            (account, account + "@example.test", json.dumps(scopes),
             engine._seal_tokens({"access_token": account, "expires_at": 9_999_999_999}), monitor, account),
        )


def test_drive_discovery_falls_back_across_accounts(tmp_path):
    calls = []

    def provider(request: httpx.Request) -> httpx.Response:
        key = request.headers["Authorization"].split()[-1]
        query = request.url.params["q"]
        calls.append((key, query))
        if key == "college_workspace" and query.startswith("trashed = false and (name contains"):
            return httpx.Response(200, json={"files": [{"id": "college-proposal", "name": "Capstone", "mimeType": "text/plain"}]})
        if "'root' in parents" in query:
            return httpx.Response(200, json={"files": [{"id": "root-folder", "name": "Projects", "mimeType": "application/vnd.google-apps.folder"}]})
        return httpx.Response(200, json={"files": []})

    engine = GoogleWorkspaceEngine(tmp_path, http_transport=httpx.MockTransport(provider))
    for account in ("college_workspace", "personal_drive"):
        connect(engine, account, [SCOPE_DRIVE_READONLY])
    result = asyncio.run(engine.discover_drive(query="Tugas kuliah UNDIRA", alternatives=["Capstone"], academic=True))
    college, personal = result["accounts"]
    assert college["account_key"] == "college_workspace"
    assert college["files"][0]["id"] == "college-proposal"
    assert [entry["kind"] for entry in college["attempts"]] == ["name", "related_names"]
    assert personal["files"][0]["discovery"] == "root_context"
    assert personal["attempts"][0]["status"] == "no_matches"
    assert len(calls) == 6


def test_google_monitor_updates_and_removes_sources(tmp_path):
    cycle = 0

    def provider(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        path = request.url.path
        if path.endswith("/profile"):
            return httpx.Response(200, json={"historyId": "1"})
        if path.endswith("/messages"):
            return httpx.Response(200, json={"messages": [{"id": "old"}]})
        if path.endswith("/history"):
            records = [{"messagesAdded": [{"message": {"id": "new"}}], "messagesDeleted": [{"message": {"id": "old"}}]}]
            if cycle == 2:
                assert request.url.params["startHistoryId"] == "2"
            return httpx.Response(200, json={"historyId": str(cycle + 1), "history": records})
        if "/messages/" in path:
            subject = "Capstone deadline revised" if path.endswith("/new") else "Capstone deadline"
            return httpx.Response(200, json={
                "internalDate": "1796400000000",
                "labelIds": ["INBOX", "UNREAD"],
                "payload": {"headers": [{"name": "Subject", "value": subject}]},
            })
        if path.endswith("/changes/startPageToken"):
            return httpx.Response(200, json={"startPageToken": "start"})
        if path.endswith("/changes"):
            assert request.url.params["pageToken"] == ("start" if cycle == 1 else "step")
            return httpx.Response(200, json={"newStartPageToken": "step", "changes": [{"fileId": "gone", "removed": True}]})
        raise AssertionError(path)

    engine = GoogleWorkspaceEngine(tmp_path, http_transport=httpx.MockTransport(provider))
    connect(engine, "college_workspace", [SCOPE_DRIVE_READONLY, SCOPE_GMAIL_READONLY], monitor=True)
    engine.index_document_content(account_key="college_workspace", file_id="gone", file_name="Proposal",
                                  mime_type="text/plain", source_url="https://drive.google.com/open?id=gone",
                                  raw_text="Searchable test proposal")
    for cycle in range(3):
        with closing(engine._connect()) as conn, conn:
            conn.execute("UPDATE google_monitor_state SET next_poll=0")
        asyncio.run(poll_workspace(engine))
    items = workspace_updates(engine)["items"]
    assert [(item["source_id"], item["category"]) for item in items] == [("new", "deadline_candidate")]
    assert not engine.search_indexed_knowledge("proposal")["results"]
    asyncio.run(engine.disconnect_account("college_workspace", revoke_remote=False))
    assert workspace_updates(engine)["items"] == []


def test_reference_stream_resolve_and_permission_changes(tmp_path, monkeypatch):
    def provider(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.headers["Authorization"] == "Bearer college_workspace"
        if request.url.path.endswith("/valid"):
            return httpx.Response(200, json={"id": "valid", "name": "Fixture proposal", "mimeType": "text/plain"})
        return httpx.Response(404)

    async def stream(**kwargs):
        refs = collect_references("discover_google_drive", json.dumps({
            "ok": True,
            "accounts": [{"account_key": "college_workspace", "files": [{"id": "valid", "name": "Fixture proposal"}]}],
        }))
        yield "meta", {"engine": "remote_llm", "turn_id": kwargs["turn_id"]}
        yield "reference", refs[0]
        yield "done", {"full_text": "Found a document."}

    monkeypatch.setattr(friday_api, "stream_friday_chat", stream)
    app = friday_api.create_app(workspace_dir=tmp_path, live_mode=False, api_token="fixture-only")
    engine = app.state.ctx.google_workspace
    engine.http_transport = httpx.MockTransport(provider)
    connect(engine, "college_workspace", [SCOPE_DRIVE_READONLY])
    auth = {"Authorization": "Bearer fixture-only"}
    with TestClient(app) as client:
        response = client.post("/api/chat/stream", headers=auth,
                               json={"thread_id": "thread-1", "messages": [{"role": "user", "content": "Look at Drive"}]})
        frames = [entry.split("\n") for entry in response.text.split("\n\n")]
        ref = next(json.loads(lines[1][6:]) for lines in frames if lines[0] == "event: reference")
        assert "college_workspace@example.test" not in json.dumps(ref)
        endpoint = "/api/chat/references/resolve"
        assert client.post(endpoint, json=ref).status_code == 401
        response = client.post(endpoint, json=ref, headers=auth)
        assert response.status_code == 200
        assert response.json()["file"]["id"] == "valid"
        assert client.post(endpoint, json=dict(ref, source_id="forged"), headers=auth).status_code == 404
        assert client.post(endpoint, json=dict(ref, conversation_id="other"), headers=auth).status_code == 404
        with closing(engine._connect()) as conn, conn:
            conn.execute("UPDATE google_accounts SET google_sub='replacement' WHERE account_key='college_workspace'")
        assert client.post(endpoint, json=ref, headers=auth).status_code == 404


def test_discover_drive_tokenizes_query_and_selects_drive_and_calendar_tools(tmp_path):
    from friday_chat import _select_tools_for_message
    from friday_tools import FRIDAY_TOOL_SCHEMAS

    seen_queries = []

    def provider(request: httpx.Request) -> httpx.Response:
        seen_queries.append(request.url.params["q"])
        return httpx.Response(200, json={"files": []})

    engine = GoogleWorkspaceEngine(tmp_path, http_transport=httpx.MockTransport(provider))
    connect(engine, "college_workspace", [SCOPE_DRIVE_READONLY])
    asyncio.run(engine.discover_drive(query="Tugas kuliah UNDIRA", academic=True))
    assert any("name contains 'Tugas'" in q and "name contains 'kuliah'" in q and "name contains 'UNDIRA'" in q for q in seen_queries)

    drive_names = {s["function"]["name"] for s in _select_tools_for_message(FRIDAY_TOOL_SCHEMAS, "Lihat isi folder di Drive aku", False)}
    assert "discover_google_drive" in drive_names

    cal_names = {s["function"]["name"] for s in _select_tools_for_message(FRIDAY_TOOL_SCHEMAS, "Cek agenda calendar saya besok", False)}
    assert "get_aoi_schedule" in cal_names
