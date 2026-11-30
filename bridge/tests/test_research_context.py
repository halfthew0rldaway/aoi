from __future__ import annotations

import asyncio
import json
from pathlib import Path

import web_intelligence
from web_intelligence import WebIntelligenceEngine


def test_research_source_reload_is_scoped_to_session_and_preserves_text(tmp_path: Path) -> None:
    engine = WebIntelligenceEngine(tmp_path, auto_init=True)
    source = {
        "url": "https://example.com/guide",
        "final_url": "https://example.com/guide",
        "title": "Guide",
        "source_status": "live",
        "validated_at": "2026-11-30 12:00 WIB",
        "text": "x" * 8_000,
    }

    source_id = engine.save_research_source("turn-1", source)

    loaded = engine.load_research_source("turn-1", source_id)
    assert loaded is not None
    assert loaded["session_id"] == "turn-1"
    assert loaded["source_id"] == source_id
    assert loaded["canonical_url"] == source["final_url"]
    assert loaded["title"] == "Guide"
    assert loaded["source_status"] == "live"
    assert loaded["trust_level"] == "untrusted_external_web"
    assert loaded["text_status"] == "stored"
    assert loaded["text"] == "x" * 7_500
    assert engine.load_research_source("turn-2", source_id) is None


def test_research_source_ids_change_when_content_version_changes(tmp_path: Path) -> None:
    engine = WebIntelligenceEngine(tmp_path, auto_init=True)
    source = {
        "url": "https://example.com/changelog",
        "title": "Changelog",
        "source_status": "live",
        "text": "version one",
    }

    original_id = engine.save_research_source("turn-1", source)
    duplicate_id = engine.save_research_source("turn-1", dict(source))
    updated_id = engine.save_research_source("turn-1", {**source, "text": "version two"})

    assert duplicate_id == original_id
    assert updated_id != original_id
    assert engine.load_research_source("turn-1", original_id)["text"] == "version one"
    assert engine.load_research_source("turn-1", updated_id)["text"] == "version two"


def test_research_source_limits_preserve_metadata_and_expire_old_text(
    tmp_path: Path,
    monkeypatch,
) -> None:
    monkeypatch.setattr(web_intelligence, "_RESEARCH_SOURCE_MAX_PER_SESSION", 1)
    monkeypatch.setattr(web_intelligence, "_RESEARCH_SOURCE_TEXT_MAX_BYTES", 10)
    engine = WebIntelligenceEngine(tmp_path, auto_init=True)

    first_id = engine.save_research_source(
        "turn-limit",
        {"url": "https://example.com/first", "title": "First", "text": "first"},
    )
    limited_id = engine.save_research_source(
        "turn-limit",
        {"url": "https://example.com/limited", "title": "Limited", "text": "second"},
    )

    limited = engine.load_research_source("turn-limit", limited_id)
    assert limited is not None
    assert limited["title"] == "Limited"
    assert limited["text"] is None
    assert limited["text_status"] == "storage_limit"

    monkeypatch.setattr(web_intelligence, "_RESEARCH_SOURCE_MAX_PER_SESSION", 20)
    old_id = engine.save_research_source(
        "turn-old",
        {"url": "https://example.com/old", "title": "Old", "text": "old-text"},
    )
    new_id = engine.save_research_source(
        "turn-new",
        {"url": "https://example.com/new", "title": "New", "text": "new-text"},
    )

    old = engine.load_research_source("turn-old", old_id)
    new = engine.load_research_source("turn-new", new_id)
    assert old is not None
    assert old["title"] == "Old"
    assert old["text"] is None
    assert old["text_status"] == "expired"
    assert old["error"] == "source text expired"
    assert new is not None
    assert new["text"] == "new-text"
    assert new["text_status"] == "stored"


def test_fetch_url_persists_successful_extract_for_turn(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(web_intelligence, "validate_public_url", lambda url, **_kwargs: (True, url))
    engine = WebIntelligenceEngine(tmp_path, auto_init=True)

    result = asyncio.run(
        engine.fetch_url(
            "https://example.com/article",
            research_session_id="turn-fetch",
            allow_browser_escalation=False,
        )
    )

    assert result["ok"] is True
    source_id = result["source_id"]
    loaded = engine.load_research_source("turn-fetch", source_id)
    assert loaded is not None
    assert loaded["text"] == result["text"]
    assert loaded["canonical_url"] == "https://example.com/article"


def test_load_research_source_tool_uses_only_injected_session(tmp_path: Path) -> None:
    from friday_tools import execute_friday_tool
    from snapshot_store import SnapshotStore

    engine = WebIntelligenceEngine(tmp_path, auto_init=True)
    source_id = engine.save_research_source(
        "turn-allowed",
        {"url": "https://example.com/private-note", "title": "Private note", "text": "turn scoped"},
    )
    store = SnapshotStore(workspace_dir=tmp_path, live_mode=False)

    loaded = json.loads(
        asyncio.run(
            execute_friday_tool(
                "load_research_source",
                {"source_id": source_id, "session_id": "turn-allowed"},
                store,
                research_session_id="turn-allowed",
            )
        )
    )
    other_session = json.loads(
        asyncio.run(
            execute_friday_tool(
                "load_research_source",
                {"source_id": source_id, "session_id": "turn-allowed"},
                store,
                research_session_id="turn-other",
            )
        )
    )

    assert loaded["text"] == "turn scoped"
    assert loaded["session_id"] == "turn-allowed"
    assert other_session["ok"] is False
    assert other_session["error"] == "source_not_found"


def test_load_research_source_tool_is_discoverable_with_only_source_id() -> None:
    from tools.discovery import discover_tools
    from tools.schemas import FRIDAY_TOOL_SCHEMAS

    schema = next(
        item
        for item in FRIDAY_TOOL_SCHEMAS
        if (item.get("function") or {}).get("name") == "load_research_source"
    )
    properties = schema["function"]["parameters"]["properties"]
    assert set(properties) == {"source_id"}
    assert schema["function"]["parameters"]["required"] == ["source_id"]

    _payload, discovered = discover_tools(
        FRIDAY_TOOL_SCHEMAS,
        query="load research source text",
        domain="research",
        max_results=20,
    )
    assert any((item.get("function") or {}).get("name") == "load_research_source" for item in discovered)


def test_deep_research_tool_uses_server_injected_research_session(tmp_path: Path, monkeypatch) -> None:
    import friday_tools
    from friday_tools import execute_friday_tool
    from snapshot_store import SnapshotStore

    received: dict[str, object] = {}

    async def fake_research_topic(self, **kwargs):
        received.update(kwargs)
        return {"ok": True}

    monkeypatch.setattr(friday_tools, "_is_test_or_disabled", lambda: False)
    monkeypatch.setattr(WebIntelligenceEngine, "research_topic", fake_research_topic)
    store = SnapshotStore(workspace_dir=tmp_path, live_mode=False)

    result = json.loads(
        asyncio.run(
            execute_friday_tool(
                "run_deep_research",
                {"topic": "current Python documentation", "research_session_id": "model-selected"},
                store,
                research_session_id="turn-server",
            )
        )
    )

    assert result["ok"] is True
    assert received["research_session_id"] == "turn-server"


def test_research_topic_persists_opened_sources_in_research_session(tmp_path: Path, monkeypatch) -> None:
    import proactive_engine

    monkeypatch.setattr(web_intelligence, "validate_public_url", lambda url, **_kwargs: (True, url))
    engine = WebIntelligenceEngine(tmp_path, auto_init=True)

    async def search_result(*_args, **_kwargs):
        return {
            "results": [
                {
                    "title": "Example guide",
                    "url": "https://example.com/guide",
                    "domain": "example.com",
                    "snippet": "A concise guide.",
                    "rank": 1,
                    "authority_score": 0.9,
                }
            ]
        }

    async def synthesize(*_args, **_kwargs):
        return "# Research Report\n\nVerified summary."

    monkeypatch.setattr(engine, "search", search_result)
    monkeypatch.setattr(proactive_engine, "_call_ariaseta_llm", synthesize)

    result = asyncio.run(
        engine.research_topic(
            topic="example guide",
            max_queries=1,
            max_pages=1,
            research_session_id="turn-research",
            assimilate=False,
        )
    )

    source_id = result["sources"][0]["source_id"]
    loaded = engine.load_research_source("turn-research", source_id)
    assert result["session_id"] == "turn-research"
    assert loaded is not None
    assert loaded["text"]
    assert loaded["canonical_url"] == "https://example.com/guide"


def test_chat_tool_dispatch_injects_server_turn_as_research_session(tmp_path: Path, monkeypatch) -> None:
    import friday_chat
    import friday_tools
    import httpx

    dispatched: list[dict[str, object]] = []

    def provider_response(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        if payload["messages"][-1].get("role") == "tool":
            body = 'data: {"choices":[{"delta":{"content":"Source loaded."}}]}\n\ndata: [DONE]\n\n'
        else:
            call = {
                "index": 0,
                "id": "call_fetch_source",
                "function": {
                    "name": "fetch_webpage",
                    "arguments": json.dumps({"url": "https://example.com/guide"}),
                },
            }
            body = "data: " + json.dumps({"choices": [{"delta": {"tool_calls": [call]}}]}) + "\n\ndata: [DONE]\n\n"
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=body)

    client = httpx.AsyncClient(transport=httpx.MockTransport(provider_response))

    async def fake_execute(*_args, **kwargs) -> str:
        dispatched.append(kwargs)
        return json.dumps({"ok": True, "source_id": "source-1"})

    monkeypatch.setattr(friday_chat, "_build_system_prompt", lambda **_kwargs: ("system", {"recall_count": 0, "recalled_rules": [], "recalled_edges": []}))
    monkeypatch.setattr(friday_chat, "resolve_provider_config", lambda *_args, **_kwargs: {"configured": True, "base_url": "https://provider.test/v1", "api_key": "token", "models": ["test-model"]})
    monkeypatch.setattr(friday_chat, "_prioritize_models", lambda *_args, **_kwargs: ["test-model"])
    monkeypatch.setattr(friday_chat, "_get_pooled_llm_client", lambda: client)
    monkeypatch.setattr(friday_tools, "execute_friday_tool", fake_execute)
    store = type("Store", (), {"live_mode": False, "workspace_dir": tmp_path})()

    async def collect_events():
        return [
            event
            async for event in friday_chat.stream_friday_chat(
                store,
                [{"role": "user", "content": "Fetch https://example.com/guide"}],
                include_memory=False,
                include_pulse=False,
                include_graph=False,
                include_tasks=False,
                turn_id="turn-server-generated",
            )
        ]

    try:
        events = asyncio.run(collect_events())
    finally:
        asyncio.run(client.aclose())

    done = next(data for name, data in events if name == "done")
    assert done["full_text"] == "Source loaded."
    assert dispatched[0]["turn_id"] == "turn-server-generated"
    assert dispatched[0]["research_session_id"] == "turn-server-generated"
