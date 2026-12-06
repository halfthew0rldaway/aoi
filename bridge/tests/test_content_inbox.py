"""Safety and behavior tests for staged personal content and universal search."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
import sys
from pathlib import Path
from typing import Any

BRIDGE_DIR = Path(__file__).resolve().parents[1]
if str(BRIDGE_DIR) not in sys.path:
    sys.path.insert(0, str(BRIDGE_DIR))

from brain_notes import SecondBrainStore
from friday_chat import _select_tools_for_message
import media_engine
from media_engine import resolve_shared_content_url
from ops_engine import OpsEngine
from personal_os import PersonalOSEngine, WIB
from tools.schemas import FRIDAY_TOOL_SCHEMAS
import web_intel.security as security


def test_shared_content_is_staged_until_an_explicit_decision(tmp_path: Path) -> None:
    personal_os = PersonalOSEngine(tmp_path)
    ops = OpsEngine(tmp_path)
    brain = SecondBrainStore(tmp_path)

    captured = personal_os.capture_content_item(
        content="https://example.com/raft-consensus - save for course review",
        source_channel="test",
    )
    item_id = captured["id"]
    assert captured["item"]["status"] == "pending_review"
    assert ops.list_pocketdock_tasks() == []
    duplicate = personal_os.capture_content_item(
        content="https://example.com/raft-consensus - save for course review",
        source_channel="test",
    )
    assert duplicate["duplicate"] is True
    assert duplicate["id"] == item_id

    kept = personal_os.decide_content_item(item_id, action="keep")
    assert kept["item"]["status"] == "saved"
    task_capture = personal_os.capture_content_item(content="Distributed systems reading: raft consensus")
    assert ops.list_pocketdock_tasks() == []
    converted = personal_os.decide_content_item(task_capture["id"], action="create_task", ops_engine=ops)
    assert converted["item"]["status"] == "converted_to_task"
    assert len(ops.list_pocketdock_tasks()) == 1

    knowledge_capture = personal_os.capture_content_item(content="Raft consensus notes: leader election and log replication")
    added = personal_os.decide_content_item(knowledge_capture["id"], action="add_to_knowledge", second_brain=brain)
    assert added["item"]["status"] == "added_to_knowledge"
    assert brain.list_notes(query="raft consensus", limit=5)


def test_unified_search_returns_source_attribution_and_exact_filtering(tmp_path: Path) -> None:
    personal_os = PersonalOSEngine(tmp_path)
    ops = OpsEngine(tmp_path)
    ops.upsert_pocketdock_tasks([{
        "id": "task-raft",
        "title": "Review raft consensus",
        "description": "Prepare distributed systems notes",
        "status": "todo",
    }])
    ops.upsert_chat_thread({
        "id": "chat-raft",
        "title": "Raft discussion",
        "updatedAt": 1796533200000,
        "messages": [{"role": "user", "content": "leader election"}],
    })

    class Drive:
        def search_indexed_knowledge(self, query: str, *, limit: int = 8) -> dict[str, Any]:
            assert "raft" in query
            return {
                "trust_level": "untrusted_private_document",
                "results": [{
                    "doc_key": "doc-1",
                    "section_ref": "p2",
                    "file_name": "Raft lecture.pdf",
                    "excerpt": "Raft consensus lecture notes",
                    "modified_time": "2026-12-05T12:00:00Z",
                    "account_key": "college_workspace",
                    "source_url": "https://drive.google.com/file/d/doc-1",
                }],
            }

    result = personal_os.unified_search(
        "raft consensus",
        ops_engine=ops,
        google_workspace=Drive(),
        mode="exact",
        limit=10,
    )
    assert {hit["source_type"] for hit in result["hits"]} >= {"task", "conversation", "google_drive"}
    drive_hit = next(hit for hit in result["hits"] if hit["source_type"] == "google_drive")
    assert drive_hit["account_key"] == "college_workspace"
    assert drive_hit["url"] == "https://drive.google.com/file/d/doc-1"

    filtered = personal_os.unified_search(
        "raft consensus",
        ops_engine=ops,
        google_workspace=Drive(),
        mode="exact",
        source_types=["conversation"],
    )
    assert filtered["count"] >= 1
    assert all(hit["source_type"] == "conversation" for hit in filtered["hits"])


def test_friday_exposes_personal_search_and_explicit_save_tools() -> None:
    names = {schema["function"]["name"] for schema in FRIDAY_TOOL_SCHEMAS}
    search = _select_tools_for_message(FRIDAY_TOOL_SCHEMAS, "search my chats for raft consensus", False)
    save = _select_tools_for_message(FRIDAY_TOOL_SCHEMAS, "save this link for later https://example.com/raft", False)
    gmail = _select_tools_for_message(FRIDAY_TOOL_SCHEMAS, "search Gmail for raft assignment", False)
    assert "search_second_brain" in {tool["function"]["name"] for tool in search}
    assert "save_shared_content" in names
    assert "save_shared_content" in {tool["function"]["name"] for tool in save}
    assert "google_gmail_search" in {tool["function"]["name"] for tool in gmail}



def test_daily_briefing_handles_date_only_and_pocketdock_epoch_deadlines(tmp_path: Path) -> None:
    personal_os = PersonalOSEngine(tmp_path)
    ops = OpsEngine(tmp_path)
    today = datetime.now(WIB).date().isoformat()
    future_ms = int((datetime.now(WIB) + timedelta(days=2)).timestamp() * 1000)
    ops.upsert_pocketdock_tasks([
        {"id": "due-today", "title": "Due today", "due_at": today, "status": "todo"},
        {"id": "future-epoch", "title": "Future PocketDock task", "dueAt": future_ms, "status": "todo"},
    ])

    briefing = personal_os.generate_daily_briefing(ops_engine=ops)
    assert briefing["overdue_deadlines"] == []
    assert {item["title"] for item in briefing["upcoming_deadlines"]} == {"Due today", "Future PocketDock task"}


def test_public_content_resolver_never_claims_video_or_transcript_access(monkeypatch) -> None:
    monkeypatch.setattr(security, "validate_public_url", lambda url, **kwargs: (True, url))

    async def fake_oembed(_client: Any, endpoint: str) -> dict[str, str]:
        assert endpoint.startswith("https://www.youtube.com/oembed?")
        return {
            "title": "Raft explainer",
            "author_name": "Example creator",
            "thumbnail_url": "https://i.ytimg.com/vi/example/hqdefault.jpg",
            "html": '<iframe src="https://www.youtube.com/embed/example"></iframe>',
        }

    monkeypatch.setattr(media_engine, "_fetch_oembed", fake_oembed)
    result = asyncio.run(resolve_shared_content_url("https://www.youtube.com/watch?v=example"))
    assert result["ok"] is True
    assert result["title"] == "Raft explainer"
    assert result["embed_url"] == "https://www.youtube.com/embed/example"
    assert result["available_transcript"] == ""
    assert result["actual_retrieved_media"] is False
    assert result["evidence_completeness"] == "metadata_only"


def test_public_content_resolver_blocks_private_url(monkeypatch) -> None:
    monkeypatch.setattr(security, "validate_public_url", lambda url, **kwargs: (False, "private host"))
    result = asyncio.run(resolve_shared_content_url("http://127.0.0.1/private"))
    assert result["ok"] is False
    assert "private host" in result["access_restrictions"][0]
    assert result["actual_retrieved_media"] is False
